"""Ingestion Service — 文档/代码/Git 数据摄取服务。

将原始数据转化为 L1 结构化事实，直接写入 PostgreSQL 和 ChromaDB。

端点：
  POST /internal/v2/ingest/document  — 文档摄取 (multipart/form-data)
  POST /internal/v2/ingest/code      — 代码摄取 (JSON)
  POST /internal/v2/ingest/git       — Git 历史摄取 (JSON)
  POST /internal/v2/ingest/cleanup   — L0 补偿清理（仅限 document raw_context）
  GET  /health                       — 健康检查
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
import os
import time
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.ingestion.chunking.chunker import MARKDOWN_CHUNKER_VERSION, MarkdownChunker
from reqradar.ingestion.parsers.code_parser import CodeParser
from reqradar.ingestion.parsers.git_parser import GitParser
from reqradar.ingestion.requirement_docs import (
    ImageInterpreter,
    convert_requirement_document,
    public_asset,
    safe_storage_path,
)
from reqradar.ingestion.vectorizer import IngestionVectorizer, VectorizeInput, VectorizeResult
from reqradar.kernel.exceptions import IngestionException
from reqradar.kernel.observability import (
    configure_service_logging,
    observe_request,
)

logger = logging.getLogger(__name__)

_start_time: float = 0.0
INTERNAL_API_KEY = os.environ.get("INTERNAL_API_KEY", "dev-internal-key")


def _vector_literal(vec: list[float]) -> str:
    return "[" + ",".join(f"{float(x):.9g}" for x in vec) + "]"


async def _apply_pg_vectors_for(
    session: AsyncSession,
    *,
    is_postgres: bool,
    table: str,
    vectors_by_id: dict[str, list[float]],
) -> None:
    """PostgreSQL 专用：参数化写入 embedding_vector（vector_ip_ops 检索列）。"""
    if not vectors_by_id or not is_postgres:
        return
    from sqlalchemy import text

    items = [(UUID(row_id), _vector_literal(vec)) for row_id, vec in vectors_by_id.items()]
    for offset in range(0, len(items), 500):
        batch = items[offset : offset + 500]
        await session.execute(
            text(
                f"UPDATE {table} AS target "
                "SET embedding_vector = CAST(batch.vec AS vector) "
                "FROM unnest(CAST(:ids AS uuid[]), CAST(:vecs AS text[])) "
                "AS batch(id, vec) WHERE target.id = batch.id"
            ),
            {"ids": [row_id for row_id, _ in batch], "vecs": [vec for _, vec in batch]},
        )


async def _apply_pg_vectors(
    session: AsyncSession,
    request: Request,
    table: str,
    vectors_by_id: dict[str, list[float]],
) -> None:
    await _apply_pg_vectors_for(
        session,
        is_postgres=bool(getattr(request.app.state, "is_postgres", False)),
        table=table,
        vectors_by_id=vectors_by_id,
    )


async def _clear_pg_vectors(
    session: AsyncSession,
    request: Request,
    table: str,
    row_ids: set[UUID],
) -> None:
    """PostgreSQL 专用：清理失效 embedding_vector，避免旧向量继续被召回。"""
    if not row_ids or not getattr(request.app.state, "is_postgres", False):
        return
    from sqlalchemy import text

    ids = list(row_ids)
    for offset in range(0, len(ids), 500):
        batch = ids[offset : offset + 500]
        await session.execute(
            text(f"UPDATE {table} SET embedding_vector = NULL WHERE id = ANY(:ids)"),
            {"ids": batch},
        )


# ── Pydantic 模型 ───────────────────────────────────────────────────────


class IngestCodeRequest(BaseModel):
    """代码摄取请求。"""

    project_id: str = Field(description="项目 ID")
    repo_path: str = Field(description="代码仓库路径")
    source_id: str | None = Field(default=None, description="项目数据源 ID")
    path_prefix: str = Field(default="", description="写入 file_path 的仓库前缀（如仓库目录名）")
    include_patterns: list[str] | None = Field(default=None, description="包含 glob")
    exclude_patterns: list[str] | None = Field(default=None, description="排除 glob")
    max_files: int | None = Field(default=None, description="最大文件数（None 不限制）")
    extract_dependencies: bool = Field(default=True, description="是否提取代码依赖")
    embed: bool = Field(default=True, description="是否同步生成代码模块向量（大仓/低资源可延迟）")


class IngestGitRequest(BaseModel):
    """Git 摄取请求。"""

    project_id: str = Field(description="项目 ID")
    repo_path: str = Field(description="Git 仓库路径")
    source_id: str | None = Field(default=None, description="项目数据源 ID")
    max_commits: int | None = Field(default=None, description="最大提交数（None 使用解析器默认）")
    rev: str | None = Field(default=None, description="固定 commit SHA / 版本引用")
    since: str | None = Field(default=None, description="起始时间")
    until: str | None = Field(default=None, description="结束时间")
    first_parent: bool = Field(default=False, description="是否仅遍历第一父提交")


class IngestCleanupRequest(BaseModel):
    """L0 摄取补偿清理请求（跨服务失败回滚已写入的 raw_context/chunks）。"""

    project_id: str = Field(description="项目 ID")
    raw_context_ids: list[str] = Field(
        default_factory=list, max_length=1000, description="待清理的 raw_context ID 列表"
    )


class ChunkReindexRequest(BaseModel):
    """chunk 向量补建请求。"""

    project_id: str | None = Field(default=None, description="可选项目 ID")
    limit: int = Field(default=500, ge=1, le=2000, description="单次最多处理 chunk 数")


class IngestResponse(BaseModel):
    """摄取响应。"""

    raw_context_id: str = Field(description="L0 原始上下文 ID")
    items_count: int = Field(description="摄取条目数")
    embedding_ids: list[str] | None = Field(default=None, description="Chunk/Module ID 列表")
    content_hash: str | None = Field(default=None, description="文档内容哈希（版本绑定）")
    document_id: str | None = Field(
        default=None, description="稳定文档身份（project_id:original_filename，跨上传稳定）"
    )
    source_id: str | None = Field(default=None, description="文档 freshness 稳定 source_id")
    stats: dict | None = Field(default=None, description="摄取统计（文件/依赖等）")
    dependencies: dict | None = Field(default=None, description="依赖提取统计")
    role: str | None = Field(default=None, description="文档角色: requirement/attachment")
    title: str | None = Field(default=None, description="解析出的需求标题")
    markdown_preview: str | None = Field(default=None, description="转换 Markdown 预览")
    markdown_text: str | None = Field(default=None, description="转换 Markdown 全文（按需返回）")
    chunk_count: int | None = Field(default=None, description="切分 chunk 数量")
    section_count: int | None = Field(default=None, description="标题章节数量")
    assets: list[dict] = Field(default_factory=list, description="图片资产公开元数据")
    warnings: list[str] = Field(default_factory=list, description="转换/图片处理告警")
    converted_uri: str | None = Field(default=None, description="转换 Markdown 存储路径")
    converter: str | None = Field(default=None, description="转换器标识")
    converter_version: str | None = Field(default=None, description="转换器版本")


def build_document_identity(project_id: str, filename: str) -> tuple[str, str]:
    """按 (project_id, original_filename) 生成稳定文档身份与 freshness source_id。"""
    document_id = f"{project_id}:{filename}"
    return document_id, f"doc:{document_id}"


def _normalize_code_path(raw_path: str, repo_root: Path) -> str:
    """把代码路径规范为仓库相对 POSIX 路径，兼容历史绝对路径。"""
    value = str(raw_path or "").strip().replace("\\", "/")
    if not value:
        return value
    candidate = Path(value)
    if candidate.is_absolute():
        try:
            return candidate.resolve().relative_to(repo_root).as_posix()
        except (ValueError, OSError):
            return value
    while value.startswith("./"):
        value = value[2:]
    return value


def _plan_code_module_upserts(
    existing_rows: list,
    modules: list,
    *,
    repo_root: Path,
    path_prefix: str = "",
):
    """按 (路径, qualified_name, module_type) 规划幂等 upsert 与重复清理。"""
    prefix = str(path_prefix or "").strip().strip("/")
    existing_by_key: dict[tuple[str, str, str], list] = {}
    for row in existing_rows:
        normalized_path = _normalize_code_path(row.file_path, repo_root)
        # 兼容历史单源索引产生的无前缀 file_path，避免迁移默认源后重复建模块
        if prefix and not normalized_path.startswith(prefix + "/"):
            normalized_path = f"{prefix}/{normalized_path}"
        key = (
            normalized_path,
            row.qualified_name,
            row.module_type,
        )
        existing_by_key.setdefault(key, []).append(row)
    for bucket in existing_by_key.values():
        # 优先保留已经是相对路径的行，其次按 id 保持确定性
        bucket.sort(
            key=lambda row: (
                1 if Path(str(row.file_path or "")).is_absolute() else 0,
                str(row.id),
            )
        )

    used_ids: set = set()
    planned: list[dict] = []
    for module in modules:
        rel_path = _normalize_code_path(module.file_path, repo_root)
        path = f"{prefix}/{rel_path}" if prefix else rel_path
        key = (path, module.qualified_name, module.module_type)
        match = next(
            (row for row in existing_by_key.get(key, []) if row.id not in used_ids),
            None,
        )
        module_id = match.id if match is not None else uuid4()
        used_ids.add(module_id)
        planned.append(
            {
                "module": module,
                "rel_path": rel_path,
                "path": path,
                "row": match,
                "id": module_id,
            }
        )

    parsed_keys = {
        (item["path"], item["module"].qualified_name, item["module"].module_type)
        for item in planned
    }
    duplicate_ids = []
    for key in parsed_keys:
        for row in existing_by_key.get(key, []):
            if row.id not in used_ids:
                duplicate_ids.append(row.id)
    duplicate_id_set = set(duplicate_ids)
    stale_rows = [
        row
        for row in existing_rows
        if row.id not in used_ids and row.id not in duplicate_id_set
    ]
    return {
        "items": planned,
        "duplicate_ids": duplicate_ids,
        "stale_rows": stale_rows,
    }


# ── 应用生命周期 ────────────────────────────────────────────────────────


@asynccontextmanager
async def lifespan(app: FastAPI):
    """初始化/清理服务资源。"""
    global _start_time
    _start_time = time.time()
    configure_service_logging("ingestion-service")
    logger.info("Ingestion Service 启动 (port 8007)")

    database_url = os.environ.get("DATABASE_URL", "sqlite+aiosqlite:///./reqradar_dev.db")
    from reqradar.kernel.database import create_engine, create_session_factory

    engine = create_engine(database_url)
    app.state.db_session_factory = create_session_factory(engine)
    app.state.is_postgres = database_url.startswith("postgresql")
    app.state.vectorizer = IngestionVectorizer()

    l0_storage = os.environ.get("L0_STORAGE_PATH", "data/l0")
    app.state.l0_storage_path = Path(l0_storage)

    stop_event = asyncio.Event()
    worker_task: asyncio.Task | None = None
    if os.environ.get("COGNITION_BUILD_WORKER_ENABLED", "true").lower() not in {
        "0",
        "false",
        "no",
    }:
        from services.ingestion.cognition_build import worker_loop

        worker_task = asyncio.create_task(
            worker_loop(
                session_factory=app.state.db_session_factory,
                vectorizer=app.state.vectorizer,
                is_postgres=app.state.is_postgres,
                stop_event=stop_event,
            )
        )
    chunk_reindex_task: asyncio.Task | None = None
    if chunk_reindex_settings()[0]:
        chunk_reindex_task = asyncio.create_task(
            chunk_reindex_loop(
                session_factory=app.state.db_session_factory,
                vectorizer=app.state.vectorizer,
                is_postgres=app.state.is_postgres,
                stop_event=stop_event,
            )
        )

    logger.info("Ingestion Service 就绪: DB=%s", database_url[:50])

    yield

    stop_event.set()
    for task in (worker_task, chunk_reindex_task):
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
    await engine.dispose()
    logger.info("Ingestion Service 关闭")


# ── FastAPI App ─────────────────────────────────────────────────────────


app = FastAPI(
    title="ReqRadar Ingestion Service",
    version="2.0.0",
    lifespan=lifespan,
)


# ── 中间件 ──────────────────────────────────────────────────────────────


@app.middleware("http")
async def verify_internal_api_key(request: Request, call_next):
    """内部 API Key 验证中间件。"""
    if request.url.path in ("/health", "/metrics"):
        return await call_next(request)

    api_key = request.headers.get("X-Internal-API-Key", "")
    if api_key != INTERNAL_API_KEY:
        return JSONResponse(
            status_code=401,
            content={
                "error": {
                    "code": "UNAUTHORIZED",
                    "message": "缺少或无效的 X-Internal-API-Key",
                }
            },
        )
    return await call_next(request)


@app.middleware("http")
async def request_context_middleware(request: Request, call_next):
    return await observe_request(request, call_next, service="ingestion-service")


@app.exception_handler(HTTPException)
async def _http_exception_handler(_request: Request, exc: HTTPException):
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": {"code": "HTTP_ERROR", "message": exc.detail}},
    )


# ── DB 依赖 ─────────────────────────────────────────────────────────────


async def get_db_session(request: Request) -> AsyncSession:
    """获取数据库会话。"""
    factory = request.app.state.db_session_factory
    async with factory() as session:
        yield session


DBSession = Annotated[AsyncSession, Depends(get_db_session)]


# ── Health ──────────────────────────────────────────────────────────────


@app.get("/health")
async def health():
    """本地健康检查。"""
    return {
        "status": "ok",
        "service": "ingestion",
        "uptime_seconds": int(time.time() - _start_time),
    }


@app.get("/metrics")
async def metrics():
    """Prometheus 指标（内网可达）。"""
    try:
        from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
        from starlette.responses import Response

        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
    except Exception:  # noqa: BLE001
        from starlette.responses import PlainTextResponse

        return PlainTextResponse("", media_type="text/plain")


# ── 分析 v1.3 认知版本与审批消费 ────────────────────────────────────────


@app.get("/internal/v2/projects/{project_id}/cognition/version")
async def get_cognition_version(project_id: str, session: DBSession):
    """项目认知版本查询（BFF/cognitive-rt 只读内部接口）。"""
    from reqradar.ingestion.cognition_version import get_project_cognition_version

    return await get_project_cognition_version(session, project_id)


@app.post("/internal/v2/cognition/approval-events")
async def consume_approval_event(request: Request):
    """消费审批通过事件（幂等）：knowledge_index → reconcile → version bump。"""
    from reqradar.ingestion.cognition_version import consume_approval_event as consume

    body = await request.json()
    factory = request.app.state.db_session_factory
    return await consume(
        factory,
        project_id=body.get("project_id"),
        nomination_id=body.get("nomination_id"),
        approval_batch_id=body.get("approval_batch_id"),
        idempotency_key=str(body.get("idempotency_key") or body.get("operation_id") or ""),
        reconcile_fn=getattr(request.app.state, "reconcile_fn", None),
    )


# ── 摄取端点 ────────────────────────────────────────────────────────────

from reqradar.kernel.generic_tokens import GENERIC_LINK_TOKENS

_GENERIC_CODE_TOKENS = GENERIC_LINK_TOKENS | frozenset({"app"})


async def _link_requirement_code(
    session: AsyncSession,
    project_id: UUID,
    *,
    module_ids: set[UUID] | None = None,
    chunk_ids: set[UUID] | None = None,
    max_links: int = 200,
) -> int:
    """确定性建立需求文档 chunk → 代码模块的关联证据（rule_match/filename_match）。

    - 仅在同一项目内匹配；不跨项目；
    - 跳过已存在的 (chunk_id, code_module_id) 关联与 is_stale 记录；
    - 跳过过短/通用标识符，限制单次写入数量，避免噪声和无界增长；
    - 证据字符串保留命中的标识符，便于影响面分析追溯。
    """
    from reqradar.kernel.models import Chunk, CodeModule, RequirementCodeLink

    module_stmt = select(CodeModule).where(
        CodeModule.project_id == project_id,
        CodeModule.is_stale.is_(False),
    )
    if module_ids is not None:
        if not module_ids:
            return 0
        module_stmt = module_stmt.where(CodeModule.id.in_(list(module_ids)))
    modules = list((await session.execute(module_stmt.limit(500))).scalars().all())
    if not modules:
        return 0

    chunk_stmt = select(Chunk).where(
        Chunk.project_id == project_id,
        Chunk.is_stale.is_(False),
    )
    if chunk_ids is not None:
        if not chunk_ids:
            return 0
        chunk_stmt = chunk_stmt.where(Chunk.id.in_(list(chunk_ids)))
    chunks = list((await session.execute(chunk_stmt.limit(1000))).scalars().all())
    if not chunks:
        return 0

    existing_rows = (
        await session.execute(
            select(RequirementCodeLink.chunk_id, RequirementCodeLink.code_module_id).where(
                RequirementCodeLink.project_id == project_id,
                RequirementCodeLink.is_stale.is_(False),
            )
        )
    ).all()
    existing = {(row[0], row[1]) for row in existing_rows if row[0] and row[1]}

    module_tokens: list[tuple[CodeModule, str, str, str, float]] = []
    for module in modules:
        qualified_raw = (module.qualified_name or "").strip()
        short_raw = (module.short_name or "").strip()
        stem_raw = Path(module.file_path or "").stem.strip()
        qualified = qualified_raw.lower()
        short = short_raw.lower()
        stem = stem_raw.lower()
        if len(qualified) >= 4 and qualified not in _GENERIC_CODE_TOKENS:
            module_tokens.append((module, qualified, qualified_raw, "annotation", 0.8))
        for raw_token, token, link_type, confidence in (
            (short_raw, short, "filename_match", 0.65),
            (stem_raw, stem, "filename_match", 0.6),
        ):
            if len(token) >= 4 and token not in _GENERIC_CODE_TOKENS:
                module_tokens.append((module, token, raw_token, link_type, confidence))

    created = 0
    for chunk in chunks:
        content = (chunk.content or "").lower()
        if not content:
            continue
        matched_tokens: set[tuple[UUID, str]] = set()
        for module, token, display_token, link_type, confidence in module_tokens:
            if created >= max_links:
                break
            if (chunk.id, module.id) in existing or (module.id, token) in matched_tokens:
                continue
            if token not in content:
                continue
            matched_tokens.add((module.id, token))
            existing.add((chunk.id, module.id))
            session.add(
                RequirementCodeLink(
                    project_id=project_id,
                    chunk_id=chunk.id,
                    code_module_id=module.id,
                    link_type=link_type,
                    confidence=confidence,
                    evidence=f"需求片段命中代码标识符: {display_token}",
                )
            )
            created += 1
        if created >= max_links:
            break
    if created:
        await session.flush()
    return created


@app.post("/internal/v2/ingest/document")
async def ingest_document(
    session: DBSession,
    request: Request,
    project_id: str = Form(description="项目 ID"),
    file: UploadFile | None = None,
    embed: bool = Form(default=True, description="是否同步生成 chunk 向量（批量导入可延迟）"),
    role: str = Form(default="requirement", description="文档角色: requirement/attachment"),
    return_markdown: bool = Form(default=False, description="响应是否返回转换 Markdown 全文"),
):
    """文档摄取 — markitdown 转换 → 图片资产保存 → 切分 → 向量化 → PG 写入。"""
    from reqradar.kernel.models import Chunk, RawContext

    if file is None:
        raise HTTPException(status_code=400, detail="请上传文档文件")
    role_value = str(role if isinstance(role, str) and role else "requirement").strip().lower()
    if role_value not in {"requirement", "attachment"}:
        raise HTTPException(status_code=400, detail="role 仅支持 requirement 或 attachment")

    project_uuid = UUID(project_id)

    # 1. 保存原始文件到 L0（仅保留 basename，拒绝路径穿越；有界读取防止内存耗尽）
    max_doc_bytes = int(os.environ.get("DOCUMENT_UPLOAD_MAX_BYTES", str(10 * 1024 * 1024)))
    content = await file.read(max_doc_bytes + 1)
    if len(content) > max_doc_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"文档过大（上限 {max_doc_bytes // (1024 * 1024)}MB）",
        )

    vectorizer: IngestionVectorizer = request.app.state.vectorizer
    l0_path: Path = request.app.state.l0_storage_path
    content_hash = hashlib.sha256(content).hexdigest()
    raw_name = str(file.filename or "document").replace("\\", "/").replace("\x00", "")
    filename = raw_name.rsplit("/", 1)[-1].strip()
    if not filename or filename in {".", ".."}:
        filename = "document"

    raw_id = uuid4()
    raw_dir = (l0_path / project_id / str(raw_id)).resolve()
    raw_dir.mkdir(parents=True, exist_ok=True)
    raw_file = (raw_dir / filename).resolve()
    try:
        raw_file.relative_to(raw_dir.resolve())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="非法文件名") from exc
    raw_file.write_bytes(content)

    # 2. markitdown 转换 + 图片资产提取（失败时清理本次 L0 文件）
    try:
        interpreter = getattr(request.app.state, "image_interpreter", None)
        if interpreter is None:
            interpreter = ImageInterpreter()
        converted = await asyncio.to_thread(
            convert_requirement_document,
            raw_file,
            l0_root=l0_path,
            project_id=project_id,
            raw_context_id=str(raw_id),
            filename=filename,
            interpreter=interpreter,
        )
    except IngestionException as exc:
        import shutil as _shutil

        _shutil.rmtree(raw_dir, ignore_errors=True)
        raise HTTPException(
            status_code=422,
            detail={"error": {"code": "DOCUMENT_CONVERSION_FAILED", "message": exc.message}},
        ) from exc
    except Exception as exc:  # noqa: BLE001
        import shutil as _shutil

        _shutil.rmtree(raw_dir, ignore_errors=True)
        raise HTTPException(status_code=422, detail=f"文档转换失败: {exc}") from exc

    converted_file = raw_dir / "converted.md"
    converted_file.write_text(converted.markdown, encoding="utf-8")
    try:
        converted_rel = converted_file.resolve().relative_to(l0_path.resolve()).as_posix()
    except ValueError:
        converted_rel = str(converted_file)

    # 3. 注册 raw_context 元数据
    # 文档版本身份使用 (project_id, original_filename) 稳定派生，raw_context_id 仅作定位字段；
    # 重新上传同名文档时 content_hash 变化可被 freshness reconcile 命中。
    document_id, document_source_id = build_document_identity(project_id, filename)
    raw_context = RawContext(
        id=raw_id,
        project_id=project_uuid,
        type="document",
        uri=str(raw_file),
        original_filename=filename,
        size_bytes=len(content),
        content_hash=content_hash,
        source="upload",
        metadata_={
            "document_id": document_id,
            "source_id": document_source_id,
            "role": role_value,
            "converted_storage_path": converted_rel,
            "converter": converted.converter,
            "converter_version": converted.converter_version,
            "source_format": converted.source_format,
            "assets": converted.assets,
            "conversion_warnings": converted.warnings,
            "chunker_version": MARKDOWN_CHUNKER_VERSION,
        },
    )
    session.add(raw_context)

    # 4. 切分（使用转换后的 Markdown）
    chunker = MarkdownChunker()
    chunk_datas = chunker.chunk(converted.markdown)

    # 5. 向量化（失败时降级，embedding 留空，后续可补索引；embed=False 支持批量导入延迟向量）
    chunk_ids: list[str] = []
    vector_results: list[VectorizeResult] = []
    if embed:
        try:
            vector_inputs = [
                VectorizeInput(
                    id=str(uuid4()),
                    content=cd.content,
                    metadata={
                        "project_id": str(project_uuid),
                        "chunk_type": cd.chunk_type,
                        "section_path": cd.section_path or "",
                    },
                )
                for cd in chunk_datas
            ]
            vector_results = await asyncio.to_thread(vectorizer.vectorize, vector_inputs)
            chunk_ids = [vr.id for vr in vector_results]
        except Exception as e:
            logger.warning("向量化失败（降级跳过）: %s", e)

    # 6. 写入 chunks 表（embedding JSON + PG embedding_vector + profile 元数据）
    vec_map = {vr.id: vr.vector for vr in vector_results}
    model_name = vectorizer.model if vector_results else None
    signature = vectorizer.signature if vector_results else None
    created_chunk_ids: set[UUID] = set()
    for i, cd in enumerate(chunk_datas):
        cid = chunk_ids[i] if i < len(chunk_ids) else str(uuid4())
        vec = vec_map.get(cid)
        chunk_uuid = UUID(cid)
        created_chunk_ids.add(chunk_uuid)
        chunk = Chunk(
            id=chunk_uuid,
            project_id=project_uuid,
            raw_context_id=raw_id,
            chunk_type=cd.chunk_type,
            content=cd.content,
            text_uri=str(raw_file),
            position=cd.position,
            offset_start=cd.offset_start,
            offset_end=cd.offset_end,
            section_path=cd.section_path,
            embedding={"v": vec, "model": model_name, "signature": signature} if vec else None,
            embedding_model=model_name if vec else None,
            embedding_signature=signature if vec else None,
        )
        session.add(chunk)

    await session.flush()
    await _apply_pg_vectors(session, request, "chunks", vec_map)
    try:
        await _link_requirement_code(
            session,
            project_uuid,
            chunk_ids=created_chunk_ids,
        )
    except Exception as exc:  # noqa: BLE001 - 关联失败不阻断文档摄取
        logger.warning("需求-代码关联生成失败: %s", exc)
    await session.commit()

    return IngestResponse(
        raw_context_id=str(raw_id),
        items_count=len(chunk_datas),
        embedding_ids=chunk_ids,
        content_hash=content_hash,
        document_id=document_id,
        source_id=document_source_id,
        role=role_value,
        title=converted.title,
        markdown_preview=converted.markdown[:500],
        markdown_text=converted.markdown if return_markdown else None,
        chunk_count=len(chunk_datas),
        section_count=converted.section_count,
        assets=[public_asset(asset) for asset in converted.assets],
        warnings=list(converted.warnings),
        converted_uri=converted_rel,
        converter=converted.converter,
        converter_version=converted.converter_version,
    )


async def _sync_code_dependencies(
    session: AsyncSession,
    project_id: UUID,
    planned_items: list[dict],
    *,
    stale_module_ids: set[UUID] | None = None,
) -> dict:
    """按当前解析结果幂等 upsert 代码依赖，并将失效依赖标记 stale。"""
    from reqradar.ingestion.dependencies import extract_dependencies
    from reqradar.kernel.models import CodeDependency

    resolution = extract_dependencies(planned_items)
    existing_deps = list(
        (
            await session.execute(
                select(CodeDependency).where(CodeDependency.project_id == project_id)
            )
        )
        .scalars()
        .all()
    )
    existing_by_key = {
        (dep.source_module_id, dep.target_module_id, dep.dep_type): dep
        for dep in existing_deps
    }
    generated: set[tuple[UUID, UUID, str]] = set()
    planned_ids = {item["id"] for item in planned_items}
    touched_ids = planned_ids | set(stale_module_ids or set())
    now = datetime.now(UTC)
    for row in resolution.rows:
        source_id = UUID(str(row["source_module_id"]))
        target_id = UUID(str(row["target_module_id"]))
        key = (source_id, target_id, row["dep_type"])
        generated.add(key)
        dep = existing_by_key.get(key)
        if dep is None:
            dep = CodeDependency(
                id=uuid4(),
                project_id=project_id,
                source_module_id=source_id,
                target_module_id=target_id,
                dep_type=row["dep_type"],
            )
            session.add(dep)
        dep.confidence = float(row.get("confidence", 0.7))
        dep.evidence = dict(row.get("evidence") or {})
        dep.rule_version = str(row.get("rule_version") or "")
        dep.is_stale = False
        dep.updated_at = now
    for dep in existing_deps:
        key = (dep.source_module_id, dep.target_module_id, dep.dep_type)
        if key in generated:
            continue
        if dep.source_module_id in touched_ids or dep.target_module_id in touched_ids:
            if not dep.is_stale:
                dep.is_stale = True
                dep.updated_at = now
    return resolution.stats


async def reindex_missing_chunk_vectors(
    session: AsyncSession,
    *,
    vectorizer: IngestionVectorizer,
    is_postgres: bool,
    project_id: str | None = None,
    limit: int = 500,
) -> dict:
    """补建缺失或 embedding 签名过期的 chunk 向量（失败时保留旧数据等待下次重试）。"""
    from sqlalchemy import or_

    from reqradar.kernel.models import Chunk

    current_signature = getattr(vectorizer, "signature", None)
    stmt = select(Chunk).where(
        Chunk.is_stale.is_(False),
        or_(Chunk.embedding.is_(None), Chunk.embedding_signature != current_signature),
    )
    if project_id:
        try:
            stmt = stmt.where(Chunk.project_id == UUID(project_id))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="无效的项目 ID") from exc
    chunks = list(
        (
            await session.execute(
                stmt.order_by(Chunk.created_at.asc()).limit(max(1, min(int(limit), 2000)))
            )
        )
        .scalars()
        .all()
    )
    if not chunks:
        return {"checked": 0, "updated": 0, "failed": 0, "signature": current_signature}
    vector_inputs = [
        VectorizeInput(
            id=str(chunk.id),
            content=str(chunk.content or ""),
            metadata={
                "project_id": str(chunk.project_id),
                "chunk_type": chunk.chunk_type,
                "section_path": chunk.section_path or "",
            },
        )
        for chunk in chunks
    ]
    try:
        results = await asyncio.to_thread(vectorizer.vectorize, vector_inputs)
    except Exception as exc:  # noqa: BLE001 - 补建失败可重试
        logger.warning("chunk 向量补建失败: %s", exc)
        return {
            "checked": len(chunks),
            "updated": 0,
            "failed": len(chunks),
            "signature": current_signature,
        }
    vec_by_id = {vr.id: vr.vector for vr in results if getattr(vr, "vector", None)}
    model_name = getattr(vectorizer, "model", None) if results else None
    updated = 0
    vec_map: dict[str, list[float]] = {}
    for chunk in chunks:
        vec = vec_by_id.get(str(chunk.id))
        if not vec:
            continue
        chunk.embedding = {"v": vec, "model": model_name, "signature": current_signature}
        chunk.embedding_model = model_name
        chunk.embedding_signature = current_signature
        vec_map[str(chunk.id)] = vec
        updated += 1
    await session.flush()
    if vec_map:
        await _apply_pg_vectors_for(
            session, is_postgres=is_postgres, table="chunks", vectors_by_id=vec_map
        )
    await session.commit()
    return {
        "checked": len(chunks),
        "updated": updated,
        "failed": len(chunks) - updated,
        "signature": current_signature,
    }


def _env_flag(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() not in {"0", "false", "no", "off", ""}


def chunk_reindex_settings() -> tuple[bool, float, int]:
    enabled = _env_flag("CHUNK_VECTOR_REINDEX_ENABLED", True)
    try:
        interval = max(1.0, float(os.environ.get("CHUNK_VECTOR_REINDEX_INTERVAL_SECONDS", "60")))
    except ValueError:
        interval = 60.0
    try:
        limit = max(1, min(int(os.environ.get("CHUNK_VECTOR_REINDEX_BATCH_LIMIT", "500")), 2000))
    except ValueError:
        limit = 500
    return enabled, interval, limit


async def chunk_reindex_loop(
    *,
    session_factory,
    vectorizer: IngestionVectorizer,
    is_postgres: bool,
    stop_event: asyncio.Event,
    interval_seconds: float | None = None,
    limit: int | None = None,
) -> None:
    """后台周期补建 chunk 向量；embedding 服务不可用时下一周期重试。"""
    _enabled, configured_interval, configured_limit = chunk_reindex_settings()
    interval = configured_interval if interval_seconds is None else max(0.01, float(interval_seconds))
    batch_limit = configured_limit if limit is None else max(1, min(int(limit), 2000))
    while not stop_event.is_set():
        try:
            async with session_factory() as session:
                result = await reindex_missing_chunk_vectors(
                    session,
                    vectorizer=vectorizer,
                    is_postgres=is_postgres,
                    limit=batch_limit,
                )
            if result.get("updated") or result.get("failed"):
                logger.info(
                    "chunk 向量后台补建: checked=%s updated=%s failed=%s",
                    result.get("checked"),
                    result.get("updated"),
                    result.get("failed"),
                )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - 后台循环不因单次失败退出
            logger.warning("chunk 向量后台补建失败: %s", exc)
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval)
        except TimeoutError:
            pass


@app.post("/internal/v2/reindex/chunks")
async def reindex_chunks(
    req: ChunkReindexRequest,
    session: DBSession,
    request: Request,
):
    """补建缺失或 embedding 签名过期的 chunk 向量（失败时保留旧数据等待下次重试）。"""
    return await reindex_missing_chunk_vectors(
        session,
        vectorizer=request.app.state.vectorizer,
        is_postgres=bool(getattr(request.app.state, "is_postgres", False)),
        project_id=req.project_id,
        limit=req.limit,
    )


@app.post("/internal/v2/ingest/code")
async def ingest_code(
    req: IngestCodeRequest,
    session: DBSession,
    request: Request,
):
    """代码摄取 — AST 解析 → 向量化 → PG 写入。"""
    from reqradar.kernel.models import CodeModule, RawContext

    project_uuid = UUID(req.project_id)
    vectorizer: IngestionVectorizer = request.app.state.vectorizer

    repo_path = Path(req.repo_path)
    if not repo_path.exists():
        raise HTTPException(status_code=400, detail=f"路径不存在: {req.repo_path}")

    # 1. 注册 raw_context
    raw_id = uuid4()
    raw_context = RawContext(
        id=raw_id,
        project_id=project_uuid,
        type="repo_snapshot",
        uri=str(repo_path),
        original_filename=repo_path.name,
        size_bytes=0,
        content_hash="",
        source="cli",
    )
    session.add(raw_context)

    # 2. 解析代码（支持 include/exclude；在线程池执行避免阻塞事件循环）
    parser = CodeParser()
    modules, parse_stats = await asyncio.to_thread(
        parser.parse_directory_with_stats,
        repo_path,
        max_files=req.max_files,
        include_patterns=req.include_patterns,
        exclude_patterns=req.exclude_patterns,
    )

    # 3. 规划幂等 upsert：按 source 范围加载既有行，避免多仓库互相标 stale
    repo_root = repo_path.resolve()
    source_uuid = UUID(req.source_id) if req.source_id else None
    existing_stmt = select(CodeModule).where(CodeModule.project_id == project_uuid)
    if source_uuid is not None:
        existing_stmt = existing_stmt.where(CodeModule.source_id == source_uuid)
    else:
        existing_stmt = existing_stmt.where(CodeModule.source_id.is_(None))
    existing_rows = list((await session.execute(existing_stmt)).scalars().all())
    plan = _plan_code_module_upserts(
        existing_rows,
        modules,
        repo_root=repo_root,
        path_prefix=req.path_prefix,
    )
    planned_items: list[dict] = plan["items"]
    module_ids = [str(item["id"]) for item in planned_items]

    # 4. 增量向量化：新行/内容变化/缺失向量/模型签名变化才重算；
    # embed=False 时跳过代码向量化，保留既有模块向量，新模块向量留空供后续补建
    current_signature = getattr(vectorizer, "signature", None)
    vector_items = []
    if req.embed:
        vector_items = [
            item
            for item in planned_items
            if (
                item["row"] is None
                or item["row"].content_hash != item["module"].content_hash
                or item["row"].embedding is None
                or item["row"].embedding_signature != current_signature
            )
        ]
    vector_results: list[VectorizeResult] = []
    try:
        vector_inputs = [
            VectorizeInput(
                id=str(item["id"]),
                content=(
                    f"{item['module'].signature or item['module'].short_name}\n"
                    f"{item['module'].docstring or ''}"
                ),
                metadata={
                    "project_id": str(project_uuid),
                    "module_type": item["module"].module_type,
                    "qualified_name": item["module"].qualified_name,
                    "file_path": item["path"],
                    "line_start": item["module"].line_start,
                },
            )
            for item in vector_items
        ]
        if vector_inputs:
            vector_results = await asyncio.to_thread(vectorizer.vectorize, vector_inputs)
    except Exception as e:
        logger.warning("代码向量化失败（降级跳过）: %s", e)

    # 5. 写入/更新 code_modules 表（file_path 持久化为仓库相对路径或 <source_key>/<path>）
    vec_map = {vr.id: vr.vector for vr in vector_results}
    vectorized_ids = {item["id"] for item in vector_items if str(item["id"]) in vec_map}
    attempted_vector_ids = {item["id"] for item in vector_items}
    model_name = vectorizer.model if vector_inputs else None
    signature = vectorizer.signature if vector_inputs else None
    created_module_ids: set[UUID] = set()
    cleared_vector_ids: set[UUID] = set()
    now = datetime.now(UTC)
    for item in planned_items:
        m = item["module"]
        module_uuid = item["id"]
        vec = vec_map.get(str(module_uuid))
        code_mod = item["row"]
        content_changed = code_mod is not None and code_mod.content_hash != m.content_hash
        if code_mod is None:
            code_mod = CodeModule(id=module_uuid, project_id=project_uuid)
            session.add(code_mod)
        code_mod.source_id = source_uuid
        code_mod.module_type = m.module_type
        code_mod.qualified_name = m.qualified_name
        code_mod.short_name = m.short_name
        code_mod.file_path = item["path"]
        code_mod.line_start = m.line_start
        code_mod.line_end = m.line_end
        code_mod.signature = m.signature
        code_mod.docstring = m.docstring
        if module_uuid in vectorized_ids:
            code_mod.embedding = (
                {"v": vec, "model": model_name, "signature": signature} if vec else None
            )
            code_mod.embedding_model = model_name if vec else None
            code_mod.embedding_signature = signature if vec else None
        elif module_uuid in attempted_vector_ids or (not req.embed and content_changed):
            # 需要重算但本次嵌入失败/部分返回，或延迟向量化时内容已变化：
            # 清空旧向量，确保旧向量不再被召回且下次 embed=True 会重新计算
            code_mod.embedding = None
            code_mod.embedding_model = None
            code_mod.embedding_signature = None
            cleared_vector_ids.add(module_uuid)
        code_mod.content_hash = m.content_hash
        code_mod.is_stale = False
        code_mod.updated_at = now
        created_module_ids.add(module_uuid)

    duplicate_ids = plan["duplicate_ids"]
    if duplicate_ids:
        from reqradar.kernel.models import CodeDependency, RequirementCodeLink

        await session.execute(
            delete(RequirementCodeLink).where(
                RequirementCodeLink.code_module_id.in_(duplicate_ids)
            )
        )
        await session.execute(
            delete(CodeDependency).where(
                or_(
                    CodeDependency.source_module_id.in_(duplicate_ids),
                    CodeDependency.target_module_id.in_(duplicate_ids),
                )
            )
        )
        await session.execute(delete(CodeModule).where(CodeModule.id.in_(duplicate_ids)))
    for row in plan["stale_rows"]:
        if not row.is_stale:
            row.is_stale = True
            row.updated_at = now

    await session.flush()
    await _apply_pg_vectors(
        session,
        request,
        "code_modules",
        {
            str(item["id"]): vec_map[str(item["id"])]
            for item in planned_items
            if str(item["id"]) in vec_map
        },
    )
    await _clear_pg_vectors(session, request, "code_modules", cleared_vector_ids)

    dependency_stats: dict = {}
    if req.extract_dependencies:
        try:
            dependency_stats = await _sync_code_dependencies(
                session,
                project_uuid,
                planned_items,
                stale_module_ids={row.id for row in plan["stale_rows"]},
            )
        except Exception as exc:  # noqa: BLE001 - 依赖提取失败不阻断代码摄取
            logger.warning("代码依赖提取失败: %s", exc)
            dependency_stats = {"error": str(exc)[:200]}

    try:
        await _link_requirement_code(
            session,
            project_uuid,
            module_ids=created_module_ids,
        )
    except Exception as exc:  # noqa: BLE001 - 关联失败不阻断代码摄取
        logger.warning("需求-代码关联生成失败: %s", exc)
    await session.commit()

    return IngestResponse(
        raw_context_id=str(raw_id),
        items_count=len(modules),
        embedding_ids=module_ids,
        stats={"parse": parse_stats},
        dependencies=dependency_stats,
    )


@app.post("/internal/v2/ingest/cleanup")
async def ingest_cleanup(
    req: IngestCleanupRequest,
    session: DBSession,
    request: Request,
):
    """补偿清理指定 raw_context 的 L0 数据（切片、需求关联与原始文件）。

    仅按 project_id + raw_context_ids 精确删除，供需求归档等跨服务批处理
    在后续步骤失败时回滚已提交的 L0 副作用。
    """
    from reqradar.kernel.models import Chunk, RawContext, RequirementCodeLink

    try:
        project_uuid = UUID(req.project_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="无效的项目 ID") from exc
    raw_ids: list[UUID] = []
    for raw in req.raw_context_ids:
        try:
            raw_ids.append(UUID(str(raw)))
        except ValueError:
            continue
    if not raw_ids:
        return {
            "deleted_raw_contexts": 0,
            "deleted_chunks": 0,
            "deleted_links": 0,
            "deleted_files": 0,
            "failed_files": [],
        }
    rows = list(
        (
            await session.execute(
                select(RawContext).where(
                    RawContext.project_id == project_uuid,
                    RawContext.type == "document",
                    RawContext.id.in_(raw_ids),
                )
            )
        )
        .scalars()
        .all()
    )
    deleted_chunks = 0
    deleted_links = 0
    deleted_raw_contexts = 0
    deleted_files = 0
    failed_files: list[dict[str, str]] = []
    try:
        l0_path = Path(request.app.state.l0_storage_path).resolve()
    except (OSError, RuntimeError, ValueError):
        l0_path = None

    # 先删除文件并确定可安全清理的 raw_context；文件删除失败的记录保留在库中，
    # 以便调用方重试 cleanup 时能够再次命中并回收，避免孤儿文件永久残留。
    removable_ids: list[UUID] = []
    for row in rows:
        try:
            if l0_path is None:
                raise ValueError("l0_root_unavailable")
            raw_file = Path(row.uri).resolve()
            try:
                raw_file.relative_to(l0_path)
            except ValueError:
                failed_files.append(
                    {"raw_context_id": str(row.id), "reason": "outside_l0_root"}
                )
                continue
            paths_to_delete: list[Path] = [raw_file]
            metadata = row.metadata_ if isinstance(row.metadata_, dict) else {}
            converted_rel = metadata.get("converted_storage_path")
            if isinstance(converted_rel, str) and converted_rel.strip():
                try:
                    paths_to_delete.append(safe_storage_path(l0_path, converted_rel))
                except ValueError:
                    failed_files.append(
                        {"raw_context_id": str(row.id), "reason": "invalid_converted_path"}
                    )
                    continue
            assets = metadata.get("assets") if isinstance(metadata.get("assets"), list) else []
            for asset in assets:
                if not isinstance(asset, dict):
                    continue
                storage_path = asset.get("storage_path")
                if not isinstance(storage_path, str) or not storage_path.strip():
                    continue
                try:
                    paths_to_delete.append(safe_storage_path(l0_path, storage_path))
                except ValueError:
                    failed_files.append(
                        {"raw_context_id": str(row.id), "reason": "invalid_asset_path"}
                    )
                    paths_to_delete = []
                    break
            if not paths_to_delete and assets:
                continue
            for target in dict.fromkeys(paths_to_delete):
                if target.is_file():
                    target.unlink()
                    deleted_files += 1
            removable_ids.append(row.id)
        except (OSError, RuntimeError, ValueError) as exc:
            failed_files.append(
                {
                    "raw_context_id": str(row.id),
                    "reason": f"{type(exc).__name__}: {str(exc)[:120]}",
                }
            )

    if removable_ids:
        # RawContext.superseded_by 为自引用外键：先解除指向待删除行的引用，避免 FK 失败。
        await session.execute(
            update(RawContext)
            .where(
                RawContext.project_id == project_uuid,
                RawContext.superseded_by.in_(removable_ids),
            )
            .values(superseded_by=None)
        )
        chunk_ids = list(
            (
                await session.execute(
                    select(Chunk.id).where(
                        Chunk.project_id == project_uuid,
                        Chunk.raw_context_id.in_(removable_ids),
                    )
                )
            )
            .scalars()
            .all()
        )
        if chunk_ids:
            result = await session.execute(
                delete(RequirementCodeLink).where(
                    RequirementCodeLink.project_id == project_uuid,
                    RequirementCodeLink.chunk_id.in_(chunk_ids),
                )
            )
            deleted_links = int(result.rowcount or 0)
            result = await session.execute(
                delete(Chunk).where(
                    Chunk.project_id == project_uuid,
                    Chunk.id.in_(chunk_ids),
                )
            )
            deleted_chunks = int(result.rowcount or 0)
        result = await session.execute(
            delete(RawContext).where(
                RawContext.project_id == project_uuid,
                RawContext.type == "document",
                RawContext.id.in_(removable_ids),
            )
        )
        deleted_raw_contexts = int(result.rowcount or 0)
    await session.commit()

    if failed_files:
        logger.warning(
            "ingest cleanup file removal incomplete: project=%s failed=%s",
            project_uuid,
            failed_files[:10],
        )
    return {
        "deleted_raw_contexts": deleted_raw_contexts,
        "deleted_chunks": deleted_chunks,
        "deleted_links": deleted_links,
        "deleted_files": deleted_files,
        "failed_files": failed_files,
    }


@app.post("/internal/v2/ingest/git")
async def ingest_git(
    req: IngestGitRequest,
    session: DBSession,
    request: Request,
):
    """Git 历史摄取 — git log 解析 → PG 写入。"""
    from reqradar.kernel.models import GitCommit, RawContext

    project_uuid = UUID(req.project_id)
    repo_path = Path(req.repo_path)
    git_dir = repo_path / ".git"
    if not git_dir.exists():
        raise HTTPException(status_code=400, detail=f"不是 Git 仓库: {req.repo_path}")

    # 1. 注册 raw_context
    raw_id = uuid4()
    raw_context = RawContext(
        id=raw_id,
        project_id=project_uuid,
        type="git_history",
        uri=str(repo_path),
        size_bytes=0,
        content_hash="",
        source="cli",
    )
    session.add(raw_context)

    # 2. 解析 Git 历史（支持固定 rev / 时间窗 / first-parent）
    parser = GitParser()
    commits = parser.parse_repo(
        repo_path,
        max_commits=req.max_commits,
        rev=req.rev,
        since=req.since,
        until=req.until,
        first_parent=req.first_parent,
    )

    # 3. 按 (project_id, source_id, commit_hash) 幂等 upsert
    source_uuid = UUID(req.source_id) if req.source_id else None
    existing_stmt = select(GitCommit).where(GitCommit.project_id == project_uuid)
    if source_uuid is None:
        existing_stmt = existing_stmt.where(GitCommit.source_id.is_(None))
    else:
        existing_stmt = existing_stmt.where(GitCommit.source_id == source_uuid)
    existing_by_hash = {
        row.commit_hash: row
        for row in (await session.execute(existing_stmt)).scalars().all()
    }
    for c in commits:
        git_commit = existing_by_hash.get(c.commit_hash)
        if git_commit is None:
            git_commit = GitCommit(
                id=uuid4(),
                project_id=project_uuid,
                source_id=source_uuid,
                commit_hash=c.commit_hash,
            )
            session.add(git_commit)
        git_commit.source_id = source_uuid
        git_commit.author = c.author
        git_commit.author_email = c.author_email
        git_commit.committed_at = c.committed_at
        git_commit.message = c.message
        git_commit.changed_files = c.changed_files or []
        git_commit.is_stale = False

    await session.commit()

    return IngestResponse(
        raw_context_id=str(raw_id),
        items_count=len(commits),
        stats={"commits": len(commits)},
    )
