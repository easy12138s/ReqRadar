"""Ingestion Service — 文档/代码/Git 数据摄取服务。

将原始数据转化为 L1 结构化事实，直接写入 PostgreSQL 和 ChromaDB。

端点：
  POST /internal/v2/ingest/document  — 文档摄取 (multipart/form-data)
  POST /internal/v2/ingest/code      — 代码摄取 (JSON)
  POST /internal/v2/ingest/git       — Git 历史摄取 (JSON)
  GET  /health                       — 健康检查
"""

from __future__ import annotations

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
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.ingestion.chunking.chunker import MarkdownChunker
from reqradar.ingestion.parsers.code_parser import CodeParser
from reqradar.ingestion.parsers.document_parser import DocumentParser
from reqradar.ingestion.parsers.git_parser import GitParser
from reqradar.ingestion.vectorizer import IngestionVectorizer, VectorizeInput, VectorizeResult
from reqradar.kernel.observability import (
    configure_service_logging,
    observe_request,
)

logger = logging.getLogger(__name__)

_start_time: float = 0.0
INTERNAL_API_KEY = os.environ.get("INTERNAL_API_KEY", "dev-internal-key")


def _vector_literal(vec: list[float]) -> str:
    return "[" + ",".join(f"{float(x):.9g}" for x in vec) + "]"


async def _apply_pg_vectors(
    session: AsyncSession,
    request: Request,
    table: str,
    vectors_by_id: dict[str, list[float]],
) -> None:
    """PostgreSQL 专用：参数化写入 embedding_vector（vector_ip_ops 检索列）。"""
    if not vectors_by_id or not getattr(request.app.state, "is_postgres", False):
        return
    from sqlalchemy import text

    for row_id, vec in vectors_by_id.items():
        await session.execute(
            text(f"UPDATE {table} SET embedding_vector = CAST(:vec AS vector) WHERE id = :id"),
            {"vec": _vector_literal(vec), "id": UUID(row_id)},
        )


# ── Pydantic 模型 ───────────────────────────────────────────────────────


class IngestCodeRequest(BaseModel):
    """代码摄取请求。"""

    project_id: str = Field(description="项目 ID")
    repo_path: str = Field(description="代码仓库路径")


class IngestGitRequest(BaseModel):
    """Git 摄取请求。"""

    project_id: str = Field(description="项目 ID")
    repo_path: str = Field(description="Git 仓库路径")
    max_commits: int = Field(default=500, description="最大提交数")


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


def build_document_identity(project_id: str, filename: str) -> tuple[str, str]:
    """按 (project_id, original_filename) 生成稳定文档身份与 freshness source_id。"""
    document_id = f"{project_id}:{filename}"
    return document_id, f"doc:{document_id}"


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

    logger.info("Ingestion Service 就绪: DB=%s", database_url[:50])

    yield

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


# ── 摄取端点 ────────────────────────────────────────────────────────────

_GENERIC_CODE_TOKENS = frozenset(
    {"main", "init", "app", "base", "util", "utils", "config", "settings", "index", "test"}
)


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
):
    """文档摄取 — 解析 → 切分 → 向量化 → PG 写入。

    支持格式: .md, .txt, .pdf, .docx, .html 等 (markitdown)
    """
    from reqradar.kernel.models import Chunk, RawContext

    if file is None:
        raise HTTPException(status_code=400, detail="请上传文档文件")

    project_uuid = UUID(project_id)

    vectorizer: IngestionVectorizer = request.app.state.vectorizer
    l0_path: Path = request.app.state.l0_storage_path

    # 1. 保存原始文件到 L0（仅保留 basename，拒绝路径穿越）
    content = await file.read()
    content_hash = hashlib.sha256(content).hexdigest()
    raw_name = str(file.filename or "document").replace("\\", "/").replace("\x00", "")
    filename = raw_name.rsplit("/", 1)[-1].strip()
    if not filename or filename in {".", ".."}:
        filename = "document"

    raw_dir = l0_path / project_id / datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    raw_dir.mkdir(parents=True, exist_ok=True)
    raw_file = (raw_dir / filename).resolve()
    try:
        raw_file.relative_to(raw_dir.resolve())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="非法文件名") from exc
    raw_file.write_bytes(content)

    # 2. 注册 raw_context 元数据
    # 文档版本身份使用 (project_id, original_filename) 稳定派生，raw_context_id 仅作定位字段；
    # 重新上传同名文档时 content_hash 变化可被 freshness reconcile 命中。
    document_id, document_source_id = build_document_identity(project_id, filename)
    raw_id = uuid4()
    raw_context = RawContext(
        id=raw_id,
        project_id=project_uuid,
        type="document",
        uri=str(raw_file),
        original_filename=filename,
        size_bytes=len(content),
        content_hash=content_hash,
        source="upload",
        metadata_={"document_id": document_id, "source_id": document_source_id},
    )
    session.add(raw_context)

    # 3. 解析文档
    parser = DocumentParser()
    markdown_text = parser.parse_file(raw_file)

    # 4. 切分
    chunker = MarkdownChunker()
    chunk_datas = chunker.chunk(markdown_text)

    # 5. 向量化（失败时降级，embedding 留空，后续可补索引）
    chunk_ids: list[str] = []
    vector_results: list[VectorizeResult] = []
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
        vector_results = vectorizer.vectorize(vector_inputs)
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

    # 2. 解析代码
    parser = CodeParser()
    modules = parser.parse_directory(repo_path)

    # 3. 向量化（失败时降级）
    module_ids: list[str] = []
    vector_results: list[VectorizeResult] = []
    try:
        vector_inputs = [
            VectorizeInput(
                id=str(uuid4()),
                content=f"{m.signature or m.short_name}\n{m.docstring or ''}",
                metadata={
                    "project_id": str(project_uuid),
                    "module_type": m.module_type,
                    "qualified_name": m.qualified_name,
                    "file_path": m.file_path,
                    "line_start": m.line_start,
                },
            )
            for m in modules
        ]
        vector_results = vectorizer.vectorize(vector_inputs)
        module_ids = [vr.id for vr in vector_results]
    except Exception as e:
        logger.warning("代码向量化失败（降级跳过）: %s", e)

    # 4. 写入 code_modules 表（file_path 持久化为仓库相对路径，便于与 code_refs 对齐）
    vec_map = {vr.id: vr.vector for vr in vector_results}
    model_name = vectorizer.model if vector_results else None
    signature = vectorizer.signature if vector_results else None
    created_module_ids: set[UUID] = set()
    repo_root = repo_path.resolve()

    def _relative_code_path(raw_path: str) -> str:
        try:
            return Path(raw_path).resolve().relative_to(repo_root).as_posix()
        except (ValueError, OSError):
            return raw_path

    for i, m in enumerate(modules):
        mid = module_ids[i] if i < len(module_ids) else str(uuid4())
        vec = vec_map.get(mid)
        module_uuid = UUID(mid)
        created_module_ids.add(module_uuid)
        code_mod = CodeModule(
            id=module_uuid,
            project_id=project_uuid,
            module_type=m.module_type,
            qualified_name=m.qualified_name,
            short_name=m.short_name,
            file_path=_relative_code_path(m.file_path),
            line_start=m.line_start,
            line_end=m.line_end,
            signature=m.signature,
            docstring=m.docstring,
            embedding={"v": vec, "model": model_name, "signature": signature} if vec else None,
            embedding_model=model_name if vec else None,
            embedding_signature=signature if vec else None,
        )
        session.add(code_mod)

    await session.flush()
    await _apply_pg_vectors(session, request, "code_modules", vec_map)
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
    )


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

    # 2. 解析 Git 历史
    parser = GitParser()
    commits = parser.parse_repo(repo_path, max_commits=req.max_commits)

    # 3. 写入 git_commits 表
    for c in commits:
        git_commit = GitCommit(
            id=uuid4(),
            project_id=project_uuid,
            commit_hash=c.commit_hash,
            author=c.author,
            author_email=c.author_email,
            committed_at=c.committed_at,
            message=c.message,
            changed_files=c.changed_files or [],
        )
        session.add(git_commit)

    await session.commit()

    return IngestResponse(
        raw_context_id=str(raw_id),
        items_count=len(commits),
    )
