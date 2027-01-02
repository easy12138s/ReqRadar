"""Cognitive-RT 服务入口 — 处理来自 BFF 的内部 API 请求。"""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import create_engine as create_sync_engine
from sqlalchemy.orm import sessionmaker as sync_sessionmaker

# 日志配置：uvicorn 只配置自身 logger，需显式配置应用 logger 以输出 INFO 日志
_log_level = os.environ.get("LOG_LEVEL", "INFO").upper()
logging.basicConfig(
    level=_log_level,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logging.getLogger("reqradar").setLevel(_log_level)

from reqradar.cognitive_rt.cognition.llm_client import LiteLLMClient
from reqradar.cognitive_rt.runtime.checkpoint import CheckpointManager
from reqradar.cognitive_rt.runtime.checkpoint_storage import CheckpointStorage
from reqradar.cognitive_rt.runtime.event_bus import InMemoryEventBus
from reqradar.cognitive_rt.runtime.events import EventPublisher
from reqradar.cognitive_rt.runtime.runner_factory import (
    create_runner_components,
)
from reqradar.cognitive_rt.runtime.session_api import (
    CheckpointNotFoundError,
    SessionInfo,
    SessionService,
)
from reqradar.kernel.database import create_engine, create_session_factory
from reqradar.kernel.observability import (
    configure_service_logging,
    observe_request,
)

logger = logging.getLogger(__name__)

INTERNAL_API_KEY = os.environ.get("INTERNAL_API_KEY", "dev-internal-key")


DATABASE_URL = os.environ.get("DATABASE_URL", "sqlite+aiosqlite:///./reqradar_dev.db")


# ── Pydantic 请求/响应模型 ────────────────────────────────────────────────


class CreateSessionRequest(BaseModel):
    """创建 Session 请求。"""

    project_id: str = Field(description="项目 ID")
    user_id: str = Field(default="system", description="用户 ID")
    requirement_text: str = Field(default="", description="需求文本")
    config: dict | None = Field(default=None, description="会话配置")


class StartSessionRequest(BaseModel):
    """启动 Session 请求。"""

    requirement_text: str | None = Field(default=None, description="需求文本覆盖值")
    resume_from: int | None = Field(default=None, description="从指定步骤恢复")
    config: dict | None = Field(default=None, description="运行配置覆盖值")


class CheckpointRequest(BaseModel):
    """创建 Checkpoint 请求。"""

    checkpoint_type: str = Field(default="step_complete", description="Checkpoint 类型")
    current_step: int = Field(default=0, description="当前步骤")
    evidence_count: int = Field(default=0, description="证据数量")
    dimension_status: dict | None = Field(default=None, description="维度状态")


class WikiEntryRequest(BaseModel):
    """Runtime Wiki 条目 upsert 请求。"""

    project_id: str | None = Field(default=None, description="项目 ID（跨项目校验）")
    section: str = Field(description="章节（findings/decisions/open_questions 等）")
    key: str = Field(description="条目键（同 section 内唯一）")
    content: str = Field(description="条目内容")
    tags: list[str] = Field(default_factory=list, description="标签")
    source_refs: list[dict] = Field(default_factory=list, description="来源引用")
    confidence: float | None = Field(default=None, ge=0.0, le=1.0, description="置信度")
    expected_revision: int | None = Field(default=None, description="乐观版本期望")


class WikiDocumentRequest(BaseModel):
    """Runtime Wiki 整文档写入请求。"""

    project_id: str | None = Field(default=None, description="项目 ID（跨项目校验）")
    content: dict = Field(description="整文档快照 content")
    expected_revision: int | None = Field(default=None, description="乐观版本期望")


class WikiRestoreRequest(BaseModel):
    """Runtime Wiki 恢复到指定 revision 请求。"""

    revision: int = Field(description="目标 revision")
    project_id: str | None = Field(default=None, description="项目 ID（跨项目校验）")


class WikiPromoteRequest(BaseModel):
    """Runtime Wiki 条目提炼为长期知识候选请求。"""

    project_id: str | None = Field(default=None, description="项目 ID（跨项目校验）")
    entity_type: str = Field(description="目标知识节点类型（本体 canonical 名）")
    title: str = Field(description="知识标题")
    content: str | None = Field(default=None, description="知识正文（缺省取条目 content）")
    properties: dict = Field(default_factory=dict, description="类型特有属性")
    tags: list[str] | None = Field(default=None, description="标签（缺省取条目 tags）")
    requested_by: str | None = Field(default=None, description="发起人 ID")


class SessionResponse(BaseModel):
    """Session 信息响应。"""

    session_id: str = Field(description="Session ID")
    project_id: str = Field(description="项目 ID")
    user_id: str = Field(description="用户 ID")
    status: str = Field(description="状态")
    created_at: str | None = Field(default=None, description="创建时间")
    started_at: str | None = Field(default=None, description="启动时间")
    finished_at: str | None = Field(default=None, description="完成时间")
    requirement_text: str = Field(default="", description="需求文本")
    config: dict = Field(default_factory=dict, description="会话配置")
    error_message: str | None = Field(default=None, description="错误信息")
    report_data: dict | None = Field(default=None, description="最终结构化报告")
    total_reasoning_steps: int = Field(default=0, description="推理步数")
    total_tool_calls: int = Field(default=0, description="工具调用次数")
    last_checkpoint_version: int = Field(default=0, description="最后 Checkpoint 版本")


class LLMChatRequest(BaseModel):
    """内部 LLM 文本补全请求。"""

    messages: list[dict] = Field(description="OpenAI 兼容消息列表")
    max_tokens: int = Field(default=512, description="最大输出 token")
    temperature: float = Field(default=0.2, description="采样温度")


class EventResponse(BaseModel):
    """事件信息响应。"""

    event_id: str = Field(description="事件 ID")
    session_id: str = Field(description="Session ID")
    sequence: int = Field(description="序号")
    event_type: str = Field(description="事件类型")
    event_level: str = Field(description="事件层级")
    timestamp: str = Field(description="时间戳")
    producer: str = Field(description="生产者")
    payload: dict = Field(default_factory=dict, description="负载")


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_service_logging("cognitive-rt")
    logger.info("Cognitive-RT Service 启动")

    engine = create_engine(DATABASE_URL)
    app.state.db_session_factory = create_session_factory(engine)
    try:
        from reqradar.llm.env_seed import seed_default_llm_config_async

        await seed_default_llm_config_async(app.state.db_session_factory)
    except Exception as exc:  # noqa: BLE001 - 初始化失败不阻断服务启动
        logger.warning("默认 LLM 配置幂等初始化失败: %s", exc)

    # 创建同步引擎和会话工厂（用于 asyncio.to_thread 线程中的同步 PG 查询/状态更新）
    sync_database_url = DATABASE_URL.replace("sqlite+aiosqlite", "sqlite").replace(
        "postgresql+asyncpg", "postgresql+psycopg2"
    )
    sync_engine_kwargs: dict = {"echo": False}
    if sync_database_url.startswith("sqlite"):
        # SQLite 需允许跨线程访问（asyncio.to_thread 会在不同线程中调用）
        sync_engine_kwargs["connect_args"] = {"check_same_thread": False}
    else:
        sync_engine_kwargs["pool_size"] = 5
        sync_engine_kwargs["max_overflow"] = 10
        sync_engine_kwargs["pool_pre_ping"] = True
    sync_engine = create_sync_engine(sync_database_url, **sync_engine_kwargs)
    app.state.sync_db_session_factory = sync_sessionmaker(bind=sync_engine, expire_on_commit=False)

    app.state.llm_client = LiteLLMClient()
    from reqradar.kernel.runtime_settings import read_llm_settings

    await app.state.llm_client.apply_runtime_settings(
        read_llm_settings(app.state.sync_db_session_factory)
    )

    # 注入 EventBus（Redis Stream 模式，降级为内存模式）
    redis_url = os.environ.get("REDIS_URL", "")
    _event_bus = InMemoryEventBus(redis_url=redis_url)
    await _event_bus.connect()

    from reqradar.infrastructure.knowledge import KnowledgeServiceClient, build_service_principal
    from reqradar.infrastructure.knowledge_outbox import OutboxWorker

    knowledge_client = KnowledgeServiceClient(service_id="cognitive-rt")
    app.state.knowledge_client = knowledge_client
    outbox_worker = OutboxWorker(app.state.db_session_factory, knowledge_client)
    outbox_worker.start()
    app.state.outbox_worker = outbox_worker

    from reqradar.infrastructure.knowledge import build_service_principal

    async def _wiki_reference_checker(session_id: str, wiki_revision: int, project_id: str) -> bool:
        """check knowledge-service 是否有长期知识来源引用该 Wiki 快照。"""
        try:
            principal = build_service_principal(
                actor_id="system:wiki-cleanup",
                project_id=project_id,
                caller_service="cognitive-rt",
            )
            result = await knowledge_client.wiki_references(
                principal,
                project_id=project_id,
                session_id=session_id,
                wiki_revision=wiki_revision,
            )
            return bool(result.get("referenced"))
        except Exception as exc:  # noqa: BLE001 - 查询失败时保守保护不删除
            logger.warning("Wiki 引用保护检查失败，跳过清理: %s", exc)
            return True

    app.state.wiki_reference_checker = _wiki_reference_checker

    # 注入 db_session_factory 到所有需要 PG 持久化的组件
    _publisher.set_bus(_event_bus)
    _publisher.set_db_session_factory(app.state.db_session_factory)
    _checkpoint_storage.set_db_session_factory(app.state.db_session_factory)
    _service.set_db_session_factory(app.state.db_session_factory)
    _service.set_sync_db_session_factory(app.state.sync_db_session_factory)
    _service.set_llm_client(app.state.llm_client)
    _service.set_knowledge_client(knowledge_client)

    # ── v1.3 生产运行依赖装配（Run/Conversation/Quality/Report/Wiki/Tool） ──
    from sqlalchemy import select as sa_select

    from reqradar.cognitive_rt.conversation.dispatcher import ActionDispatcher
    from reqradar.cognitive_rt.finalization import service as finalization_service
    from reqradar.cognitive_rt.finalization.candidates import detect_candidates_from_session
    from reqradar.cognitive_rt.runtime.llm_callbacks import build_task_llm_callback
    from reqradar.cognitive_rt.runtime.run_tools import build_project_wiki_search, build_tool_executor
    from reqradar.cognitive_rt.runtime.run_worker import RunWorker
    from reqradar.kernel.models import AnalysisRunRecord, LLMModel, LLMProvider, RuntimeWiki, RuntimeWikiEntry
    from reqradar.llm import roles as v13_llm_roles

    v13_llm_call = build_task_llm_callback(app.state.db_session_factory)
    app.state.run_llm_call = v13_llm_call
    app.state.conversation_llm_call = v13_llm_call
    app.state.semantic_review_llm_call = v13_llm_call
    app.state.report_llm_call = v13_llm_call
    app.state.tool_executor = build_tool_executor(
        app.state.db_session_factory,
        knowledge_client=knowledge_client,
        wiki_service_provider=_service.get_wiki_service,
    )
    app.state.project_wiki_search = build_project_wiki_search(knowledge_client)

    async with app.state.db_session_factory() as v13_db:
        intent_resolved = await v13_llm_roles.resolve_role_config(v13_db, "conversation_intent")
        reply_resolved = await v13_llm_roles.resolve_role_config(v13_db, "conversation_reply")
        app.state.conversation_intent_agent = (
            (intent_resolved or {}).get("agent")
            or {"system_prompt": v13_llm_roles.DEFAULT_TASK_PROMPTS["conversation_intent"]}
        )
        app.state.conversation_reply_agent = (
            (reply_resolved or {}).get("agent")
            or {"system_prompt": v13_llm_roles.DEFAULT_TASK_PROMPTS["conversation_reply"]}
        )
        app.state.conversation_confidence_threshold = 0.7
        app.state.conversation_dispatcher = ActionDispatcher(
            project_wiki_search=app.state.project_wiki_search,
            finalize_trigger=lambda **kw: finalization_service.trigger_finalization(
                kw["db"], kw["session_row"], actor=kw["principal"].user_id,
                idempotency_key=kw.get("idempotency_key"),
            )
        )

    async def _project_wiki_processor(*, db, session_row):
        wiki = (
            await db.execute(
                sa_select(RuntimeWiki).where(RuntimeWiki.session_id == session_row.session_id)
            )
        ).scalar_one_or_none()
        if wiki is None:
            return {"processed": 0}
        entries = (
            await db.execute(sa_select(RuntimeWikiEntry).where(RuntimeWikiEntry.wiki_id == wiki.id))
        ).scalars().all()
        # 先物化只读数据并释放 DB 事务/连接，再逐条调用 knowledge-service，避免外呼期间持有事务
        payloads = [
            {
                "section": e.section,
                "key": e.key,
                "content": e.content,
                "memory_type": str(getattr(e, "memory_type", None) or "FACT"),
                "confidence": float(e.confidence or 0.5),
                "source_refs": list(e.source_refs or []),
            }
            for e in entries
            if str(e.status or "").upper() == "ACTIVE"
        ]
        await db.commit()
        principal = build_service_principal(
            actor_id="system:finalization-wiki",
            project_id=str(session_row.project_id),
            caller_service="cognitive-rt",
        )
        processed = 0
        failures: list[str] = []
        for item in payloads:
            try:
                await knowledge_client.project_wiki_upsert(
                    principal,
                    project_id=str(session_row.project_id),
                    status="ACTIVE",
                    created_by="finalization",
                    **item,
                )
                processed += 1
            except Exception as exc:  # noqa: BLE001 - 单条失败不阻塞其余条目，但汇总上抛供阶段重试
                failures.append(f"{item['key']}: {type(exc).__name__}")
                logger.warning("Project Wiki 写入失败: key=%s error=%s", item["key"], exc)
        if failures:
            raise RuntimeError(f"Project Wiki 写入失败 {len(failures)} 条（已写入 {processed} 条）: {failures[0]}")
        return {"processed": processed}

    async def _candidate_detector(*, db, session_row):
        # 先在本地只读检测候选并释放事务，再调用 knowledge-service 创建 Knowledge Nomination
        candidates = await detect_candidates_from_session(db, session_row)
        await db.commit()
        created = []
        principal = build_service_principal(
            actor_id="system:finalization-candidates",
            project_id=str(session_row.project_id),
            caller_service="cognitive-rt",
        )
        for cand in candidates:
            created.append(
                await knowledge_client.create_nomination(
                    principal,
                    project_id=str(session_row.project_id),
                    title=cand["title"],
                    content=cand["content"],
                    knowledge_type=cand["knowledge_type"],
                    source_type=cand["source_type"],
                    session_id=str(session_row.session_id),
                    source_refs=cand["source_refs"],
                )
            )
        return {
            "candidates": len(candidates),
            "created_nominations": len(created),
            "items": candidates,
            "formal_knowledge_written": False,
        }

    async def _usage_aggregator(*, db, session_row):
        rows = (
            await db.execute(
                sa_select(AnalysisRunRecord).where(
                    AnalysisRunRecord.session_id == session_row.session_id
                )
            )
        ).scalars().all()
        return {
            "runs": len(rows),
            "calls": sum(int(r.call_count or 0) for r in rows),
            "usage": {"runs": len(rows)},
            "cost_total": {},
        }

    app.state.project_wiki_processor = _project_wiki_processor
    app.state.candidate_detector = _candidate_detector
    app.state.usage_aggregator = _usage_aggregator

    # 就绪检查：必需 hook 已装配且至少存在可用 LLM Provider/Model 配置
    missing_v13_hooks = [
        name for name in (
            "run_llm_call", "tool_executor", "report_llm_call", "conversation_llm_call",
            "semantic_review_llm_call", "conversation_dispatcher", "conversation_intent_agent",
            "conversation_reply_agent", "project_wiki_search", "project_wiki_processor",
            "candidate_detector", "usage_aggregator",
        )
        if getattr(app.state, name, None) is None
    ]
    async with app.state.db_session_factory() as ready_db:
        providers = (
            await ready_db.execute(
                sa_select(LLMProvider).where(
                    LLMProvider.enabled.is_(True),
                    LLMProvider.delete_state == "active",
                )
            )
        ).scalars().all()
        models = (
            await ready_db.execute(
                sa_select(LLMModel).where(
                    LLMModel.enabled.is_(True),
                    LLMModel.delete_state == "active",
                )
            )
        ).scalars().all()
    has_llm = bool(providers and models) and bool(
        os.environ.get("LLM_API_KEY") or any(getattr(p, "api_key_last4", None) or p.credentials_encrypted for p in providers)
    )
    if not has_llm:
        missing_v13_hooks.append("llm_config")
    app.state.v13_readiness_missing = missing_v13_hooks
    if missing_v13_hooks:
        logger.warning("v1.3 运行依赖未就绪: %s", missing_v13_hooks)

    # 崩溃恢复：扫描超时 running run → failed；关联非终态 Session 统一 FAILED 并写事件。先于 load_active_sessions 执行，避免把矛盾状态载入内存或自动续跑。
    try:
        from reqradar.llm import records as llm_records

        threshold = int(os.environ.get("LLM_RUN_STALE_SECONDS", "3600"))
        async with app.state.db_session_factory() as recovery_session:
            recovered_session_ids = await llm_records.recover_stale_running_runs(
                recovery_session, threshold_seconds=threshold
            )
            if recovered_session_ids:
                marked = await llm_records.mark_crashed_sessions_failed(
                    recovery_session, recovered_session_ids
                )
                await recovery_session.commit()
                logger.warning(
                    "启动崩溃恢复：标记失败 session=%s（不自动续跑）", marked
                )
            else:
                await recovery_session.commit()
    except Exception as exc:  # noqa: BLE001
        logger.warning("启动崩溃恢复扫描失败: %s", exc)

    # 从 PG 恢复活跃 Session（仅旧运行时兼容层，不处理 v1.3 状态；见 session_api 过滤）
    loaded_count = await _service.load_active_sessions()
    if loaded_count > 0:
        logger.info("恢复 %d 个活跃 Session", loaded_count)

    app.state.run_worker = None
    if os.environ.get("ANALYSIS_RUN_WORKER_ENABLED", "1").strip().lower() not in ("0", "false", "no"):
        app.state.run_worker = RunWorker(
            app.state.db_session_factory,
            llm_call=app.state.run_llm_call,
            review_llm_call=app.state.semantic_review_llm_call,
            tool_executor=app.state.tool_executor,
            project_wiki_processor=app.state.project_wiki_processor,
            candidate_detector=app.state.candidate_detector,
            usage_aggregator=app.state.usage_aggregator,
        )
        app.state.run_worker.start()

    yield

    if getattr(app.state, "run_worker", None) is not None:
        await app.state.run_worker.stop()
    await outbox_worker.stop()
    await knowledge_client.close()
    await _event_bus.close()
    await engine.dispose()
    sync_engine.dispose()
    logger.info("Cognitive-RT Service 关闭")


app = FastAPI(
    title="Cognitive-RT Service",
    version="2.0.0",
    lifespan=lifespan,
)

from reqradar.cognitive_rt.runtime import analysis_router  # noqa: E402

app.include_router(analysis_router.router)


# ── Internal API Key 中间件 ──────────────────────────────────────────────


@app.middleware("http")
async def verify_internal_api_key(request: Request, call_next):
    """校验入站请求的 X-Internal-API-Key 头。"""
    if request.url.path in ("/health", "/ready", "/docs", "/openapi.json", "/redoc"):
        return await call_next(request)
    api_key = request.headers.get("X-Internal-API-Key", "")
    if api_key != INTERNAL_API_KEY:
        return JSONResponse(
            status_code=401,
            content={"error": {"code": "UNAUTHORIZED", "message": "Invalid Internal API Key"}},
        )
    return await call_next(request)


@app.middleware("http")
async def request_context_middleware(request: Request, call_next):
    return await observe_request(request, call_next, service="cognitive-rt")


# ── 共享基础设施（单例）─────────────────────────────────────────────────


_checkpoint_storage = CheckpointStorage()
_checkpoint_mgr = CheckpointManager(storage=_checkpoint_storage)
_publisher = EventPublisher()
_service = SessionService(
    event_publisher=_publisher,
    checkpoint_manager=_checkpoint_mgr,
    checkpoint_storage=_checkpoint_storage,
)


# ── 健康检查 ────────────────────────────────────────────────────────────


@app.get("/health")
async def health():
    """服务健康检查。"""
    return {"status": "ok", "service": "cognitive-rt"}


@app.get("/ready")
async def ready(request: Request):
    """v1.3 运行依赖就绪检查；缺模型配置或关键 hook 时返回 503。"""
    missing = list(getattr(request.app.state, "v13_readiness_missing", []))
    if missing:
        return JSONResponse(
            status_code=503,
            content={"status": "not_ready", "service": "cognitive-rt", "missing": missing},
        )
    return {"status": "ready", "service": "cognitive-rt"}


@app.post("/internal/v2/runtime/llm-config")
async def reload_runtime_llm_config(request: Request):
    """刷新默认 Provider/Model 凭据与 system_configs 配置；新调用生效，旧快照不变。"""
    from reqradar.kernel.runtime_settings import read_llm_settings
    from reqradar.llm.env_seed import seed_default_llm_config_async

    client = getattr(request.app.state, "llm_client", None)
    if client is None:
        raise HTTPException(status_code=503, detail={"error": {"code": "LLM_UNAVAILABLE"}})
    session_factory = getattr(request.app.state, "db_session_factory", None)
    if session_factory is not None:
        try:
            await seed_default_llm_config_async(session_factory)
        except Exception as exc:  # noqa: BLE001
            logger.warning("刷新默认 LLM 配置失败: %s", exc)
    stored = read_llm_settings(getattr(request.app.state, "sync_db_session_factory", None))
    await client.apply_runtime_settings(stored)
    return {
        "reloaded": True,
        "model": getattr(client, "_model", ""),
        "base_url": getattr(client, "_base_url", ""),
        "reasoning_effort": getattr(client, "_reasoning_effort", ""),
        "max_tokens": getattr(client, "_default_max_tokens", 0),
    }


@app.post("/internal/v2/llm/chat")
async def internal_llm_chat(body: LLMChatRequest, request: Request):
    """内部 LLM 文本补全（供 BFF 项目画像等场景调用）。"""
    client = getattr(request.app.state, "llm_client", None)
    if client is None or not getattr(client, "_api_key", ""):
        raise HTTPException(
            status_code=503,
            detail={"error": {"code": "LLM_NOT_CONFIGURED", "message": "LLM 未配置"}},
        )
    try:
        content = await client.complete(
            body.messages, max_tokens=body.max_tokens, temperature=body.temperature
        )
    except Exception as e:
        logger.warning("内部 LLM 调用失败: %s", e)
        raise HTTPException(
            status_code=502,
            detail={"error": {"code": "LLM_CALL_FAILED", "message": str(e)}},
        ) from e
    return {"content": content or ""}


# ── Session 端点 (I-01 §3.1-3.2) ────────────────────────────────────────


@app.post("/internal/v2/sessions", status_code=201)
async def create_session(body: CreateSessionRequest):
    """创建 Session。"""
    from reqradar.cognitive_rt.cognition.llm_client import LLMError

    try:
        info = await _service.create(
            project_id=body.project_id,
            user_id=body.user_id,
            config=body.config,
            requirement_text=body.requirement_text,
        )
    except LLMError as e:
        raise HTTPException(
            status_code=400,
            detail={"error": {"code": "LLM_NOT_CONFIGURED", "message": str(e)}},
        ) from e
    return _info_to_dict(info)


@app.get("/internal/v2/sessions")
async def list_sessions(
    project_id: str | None = None,
    project_ids: list[str] | None = Query(default=None),
    status: str | None = None,
    limit: int = 50,
):
    """列出 Session，可选按项目/项目集合/状态过滤；历史记录来自 PG。"""
    from reqradar.kernel.enums import SessionStatus

    status_filter = SessionStatus(status) if status else None
    sessions = await _service.list_sessions(
        project_id=project_id,
        project_ids=project_ids,
        status=status_filter,
        limit=limit,
    )
    return {"sessions": [_info_to_dict(s) for s in sessions]}


@app.post("/internal/v2/sessions/{session_id}/start")
async def start_session(session_id: str, body: StartSessionRequest, request: Request):
    """启动 Session — 创建 Runner 组件并触发真实推理。"""
    try:
        info = await _service.get(session_id)
    except KeyError as e:
        raise HTTPException(
            status_code=404, detail={"error": {"code": "SESSION_NOT_FOUND", "message": str(e)}}
        ) from e

    project_id = info.project_id if hasattr(info, "project_id") else "default"
    user_id = info.user_id if hasattr(info, "user_id") else "system"

    saved_config = dict(getattr(info, "config", None) or {})
    override_config = body.config or {}
    merged_config = {**saved_config, **override_config}
    if body.requirement_text is not None:
        requirement_text = body.requirement_text
    else:
        requirement_text = getattr(info, "requirement_text", "") or ""

    # 查询项目源码路径与已摄取文档，注入到 ReAct 工具与系统上下文
    from reqradar.cognitive_rt.cognition.requirement_inputs import (
        format_requirement_inputs,
        release_ids_from_inputs,
    )

    repo_path = await _service.get_project_repo_path(str(project_id))
    bound_raw_context_ids = merged_config.get("raw_context_ids")
    requirement_inputs = merged_config.get("requirement_inputs")
    analysis_focus = str(merged_config.get("analysis_focus") or "").strip()
    requirement_text_for_agent = format_requirement_inputs(
        requirement_inputs,
        analysis_focus=analysis_focus,
        fallback_text=requirement_text,
    )
    retrieval_query = requirement_text_for_agent.strip()
    project_documents = await _service.get_analysis_documents(
        str(project_id),
        raw_context_ids=bound_raw_context_ids if isinstance(bound_raw_context_ids, list) else None,
        query=retrieval_query,
    )

    agent, llm_client, tool_registry = create_runner_components(
        session_id=session_id,
        requirement_text=requirement_text_for_agent,
        project_id=str(project_id),
        user_id=str(user_id),
        config=merged_config,
        repo_path=repo_path,
        llm_client=getattr(request.app.state, "llm_client", None),
        wiki_service=_service.get_wiki_service(),
        knowledge_client=getattr(request.app.state, "knowledge_client", None),
        project_documents=project_documents,
    )
    from reqradar.cognitive_rt.cognition.project_documents import format_documents_for_prompt
    from reqradar.cognitive_rt.cognition.requirement_code_evidence import (
        format_requirement_code_evidence,
    )

    code_evidence = await _service.get_requirement_code_evidence(
        str(project_id),
        release_ids_from_inputs(requirement_inputs),
        knowledge_client=getattr(request.app.state, "knowledge_client", None),
    )
    agent.requirement_code_evidence = code_evidence
    agent.project_documents_text = format_documents_for_prompt(project_documents)
    code_evidence_text = format_requirement_code_evidence(code_evidence)
    if code_evidence_text:
        agent.project_documents_text = "\n\n".join(
            part for part in (agent.project_documents_text, code_evidence_text) if part
        )

    # 从检查点恢复后再启动时，把检查点快照注入新的 Agent，保证恢复真正生效
    try:
        snapshot = await _service.get_restore_snapshot(session_id)
        if snapshot and hasattr(agent, "restore_from_snapshot"):
            agent.restore_from_snapshot(snapshot)
            logger.info(
                "Session 已注入检查点快照: session=%s resume_from=%s",
                session_id,
                body.resume_from,
            )
    except Exception as e:
        logger.warning("注入检查点快照失败: session=%s error=%s", session_id, e)

    try:
        info = await _service.start(
            session_id,
            agent=agent,
            llm_client=llm_client,
            tool_registry=tool_registry,
            config=merged_config,
            requirement_text=requirement_text,
            resume_from=body.resume_from,
        )
    except KeyError as e:
        raise HTTPException(
            status_code=404, detail={"error": {"code": "SESSION_NOT_FOUND", "message": str(e)}}
        ) from e
    except Exception as e:
        # LLMError 等：返回 400 而非 409，因为这不是状态冲突而是配置缺失
        error_code = "LLM_NOT_CONFIGURED" if "LLM_API_KEY" in str(e) else "SESSION_INVALID_STATE"
        status_code = 400 if error_code == "LLM_NOT_CONFIGURED" else 409
        raise HTTPException(
            status_code=status_code, detail={"error": {"code": error_code, "message": str(e)}}
        ) from e

    return _info_to_dict(info)


@app.get("/internal/v2/sessions/{session_id}")
async def get_session(session_id: str):
    """查询 Session。"""
    try:
        info = await _service.get(session_id)
    except KeyError as e:
        raise HTTPException(
            status_code=404, detail={"error": {"code": "SESSION_NOT_FOUND", "message": str(e)}}
        ) from e
    return _info_to_dict(info)


@app.post("/internal/v2/sessions/{session_id}/cancel", status_code=202)
async def cancel_session(session_id: str):
    """取消 Session。"""
    try:
        info = await _service.cancel(session_id)
    except KeyError as e:
        raise HTTPException(
            status_code=404, detail={"error": {"code": "SESSION_NOT_FOUND", "message": str(e)}}
        ) from e
    except Exception as e:
        raise HTTPException(
            status_code=409, detail={"error": {"code": "SESSION_INVALID_STATE", "message": str(e)}}
        ) from e
    return _info_to_dict(info)


@app.post("/internal/v2/sessions/{session_id}/checkpoint")
async def create_checkpoint(session_id: str):
    """手动创建 Checkpoint。"""
    try:
        cp_id = await _service.checkpoint(session_id)
    except KeyError as e:
        raise HTTPException(
            status_code=404, detail={"error": {"code": "SESSION_NOT_FOUND", "message": str(e)}}
        ) from e
    except Exception as e:
        logger.error("Checkpoint 持久化失败: session=%s error=%s", session_id, e, exc_info=True)
        raise HTTPException(
            status_code=500,
            detail={
                "error": {
                    "code": "CHECKPOINT_PERSIST_FAILED",
                    "message": "检查点保存失败，请稍后重试",
                }
            },
        ) from e
    return {"checkpoint_id": cp_id}


def _normalize_event_for_api(evt) -> dict:
    """将内存 EventRecord 或 PG dict 统一为前端事件契约。

    同时保留旧字段别名（event_id/event_level/timestamp）以兼容现有调用方。
    """
    if isinstance(evt, dict):
        event_id = evt.get("event_id") or evt.get("id")
        session_id = evt.get("session_id", "")
        sequence = evt.get("sequence", 0)
        event_type = evt.get("event_type", "")
        event_level = evt.get("event_level") or evt.get("level", "")
        timestamp = evt.get("timestamp") or evt.get("created_at") or ""
        producer = evt.get("producer", "")
        payload = evt.get("payload") or {}
    else:
        event_id = getattr(evt, "event_id", "")
        session_id = getattr(evt, "session_id", "")
        sequence = getattr(evt, "sequence", 0)
        event_type = getattr(evt, "event_type", "")
        event_type = event_type.value if hasattr(event_type, "value") else str(event_type)
        event_level = getattr(evt, "event_level", "")
        event_level = event_level.value if hasattr(event_level, "value") else str(event_level)
        ts = getattr(evt, "timestamp", "")
        timestamp = ts.isoformat() if hasattr(ts, "isoformat") else str(ts or "")
        producer = getattr(evt, "producer", "")
        payload = getattr(evt, "payload", None) or {}

    ts_str = timestamp.isoformat() if hasattr(timestamp, "isoformat") else str(timestamp or "")
    return {
        "id": str(event_id),
        "event_id": str(event_id),
        "session_id": str(session_id),
        "sequence": sequence,
        "event_type": str(event_type),
        "level": str(event_level),
        "event_level": str(event_level),
        "producer": producer,
        "payload": payload,
        "timestamp": ts_str,
        "created_at": ts_str,
    }


@app.get("/internal/v2/sessions/{session_id}/checkpoints")
async def list_session_checkpoints(
    session_id: str,
    limit: int = 20,
    offset: int = 0,
    type: str | None = None,
):
    """查询会话检查点版本链（供 BFF / 前端检查点页使用）。"""
    try:
        await _service.get(session_id)
    except KeyError as e:
        raise HTTPException(
            status_code=404, detail={"error": {"code": "SESSION_NOT_FOUND", "message": str(e)}}
        ) from e
    return await _service.list_checkpoints(
        session_id, limit=limit, offset=offset, checkpoint_type=type
    )


@app.get("/internal/v2/sessions/{session_id}/checkpoints/{version}")
async def get_session_checkpoint(session_id: str, version: int):
    """查询单个版本的检查点详情。"""
    try:
        return await _service.get_checkpoint(session_id, version)
    except CheckpointNotFoundError as e:
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "CHECKPOINT_NOT_FOUND", "message": str(e)}},
        ) from e


@app.post("/internal/v2/sessions/{session_id}/checkpoints/{version}/restore")
async def restore_session_checkpoint(session_id: str, version: int):
    """从检查点恢复会话状态（含 Runtime Wiki revision 对齐）。"""
    from reqradar.cognitive_rt.runtime.wiki import WikiError

    try:
        return await _service.restore_checkpoint(session_id, version)
    except CheckpointNotFoundError as e:
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "CHECKPOINT_NOT_FOUND", "message": str(e)}},
        ) from e
    except WikiError as e:
        raise HTTPException(
            status_code=e.status_code,
            detail={"error": {"code": e.code, "message": e.message}},
        ) from e
    except RuntimeError as e:
        raise HTTPException(
            status_code=409,
            detail={"error": {"code": "SESSION_INVALID_STATE", "message": str(e)}},
        ) from e


# ── Runtime Wiki 端点 ───────────────────────────────────────────────────


async def _resolve_wiki_project(session_id: str, project_id: str | None) -> str:
    """校验 Session 存在并返回 Wiki 项目范围；显式 project_id 与 Session 不一致则拒绝。"""
    try:
        info = await _service.get(session_id)
    except KeyError as e:
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "SESSION_NOT_FOUND", "message": str(e)}},
        ) from e
    session_project = str(getattr(info, "project_id", "") or "")
    if project_id and session_project and str(project_id) != session_project:
        raise HTTPException(
            status_code=403,
            detail={
                "error": {
                    "code": "WIKI_ACCESS_DENIED",
                    "message": "Session 不属于指定项目",
                }
            },
        )
    return str(project_id or session_project)


def _wiki_http_error(exc: Exception) -> HTTPException:
    from reqradar.cognitive_rt.runtime.wiki import WikiError

    if isinstance(exc, WikiError):
        return HTTPException(
            status_code=exc.status_code,
            detail={"error": {"code": exc.code, "message": exc.message}},
        )
    return HTTPException(
        status_code=500,
        detail={"error": {"code": "WIKI_ERROR", "message": str(exc)}},
    )


@app.get("/internal/v2/sessions/{session_id}/wiki")
async def get_session_wiki(session_id: str, project_id: str | None = None):
    """读取当前 Session 的 Runtime Wiki（只读；外部 MCP 默认不写）。"""
    from reqradar.cognitive_rt.runtime.wiki import WikiError

    resolved_project = await _resolve_wiki_project(session_id, project_id)
    try:
        return await _service.get_wiki_service().get_wiki(session_id, project_id=resolved_project)
    except WikiError as e:
        raise _wiki_http_error(e) from e


@app.put("/internal/v2/sessions/{session_id}/wiki/entries")
async def upsert_session_wiki_entry(session_id: str, body: WikiEntryRequest):
    """写入/更新 Runtime Wiki 条目（仅 cognitive-rt 内部/工具调用）。"""
    from reqradar.cognitive_rt.runtime.wiki import WikiError

    resolved_project = await _resolve_wiki_project(session_id, body.project_id)
    try:
        return await _service.get_wiki_service().upsert_entry(
            session_id,
            resolved_project,
            section=body.section,
            key=body.key,
            content=body.content,
            tags=body.tags,
            source_refs=body.source_refs,
            confidence=body.confidence,
            expected_revision=body.expected_revision,
        )
    except WikiError as e:
        raise _wiki_http_error(e) from e


@app.put("/internal/v2/sessions/{session_id}/wiki/document")
async def write_session_wiki_document(session_id: str, body: WikiDocumentRequest):
    """整文档写入 Runtime Wiki content 快照。"""
    from reqradar.cognitive_rt.runtime.wiki import WikiError

    resolved_project = await _resolve_wiki_project(session_id, body.project_id)
    try:
        return await _service.get_wiki_service().write_document(
            session_id,
            resolved_project,
            content=body.content,
            expected_revision=body.expected_revision,
        )
    except WikiError as e:
        raise _wiki_http_error(e) from e


@app.delete("/internal/v2/sessions/{session_id}/wiki/entries/{entry_id}")
async def archive_session_wiki_entry(session_id: str, entry_id: str, project_id: str | None = None):
    """归档 Runtime Wiki 条目（软删除，保留条目记录）。"""
    from reqradar.cognitive_rt.runtime.wiki import WikiError

    resolved_project = await _resolve_wiki_project(session_id, project_id)
    try:
        return await _service.get_wiki_service().archive_entry(
            entry_id, session_id=session_id, project_id=resolved_project
        )
    except WikiError as e:
        raise _wiki_http_error(e) from e


@app.get("/internal/v2/sessions/{session_id}/wiki/revisions")
async def list_session_wiki_revisions(session_id: str, project_id: str | None = None):
    """列出 Runtime Wiki revision 快照。"""
    from reqradar.cognitive_rt.runtime.wiki import WikiError

    resolved_project = await _resolve_wiki_project(session_id, project_id)
    try:
        revisions = await _service.get_wiki_service().list_revisions(
            session_id, project_id=resolved_project
        )
        return {"session_id": session_id, "revisions": revisions}
    except WikiError as e:
        raise _wiki_http_error(e) from e


@app.post("/internal/v2/sessions/{session_id}/wiki/freeze")
async def freeze_session_wiki(session_id: str):
    """冻结 Runtime Wiki（Session 完成自动调用；亦支持显式调用）。"""
    from reqradar.cognitive_rt.runtime.wiki import WikiError

    await _resolve_wiki_project(session_id, None)
    try:
        return await _service.get_wiki_service().freeze_wiki(session_id)
    except WikiError as e:
        raise _wiki_http_error(e) from e


@app.post("/internal/v2/sessions/{session_id}/wiki/restore")
async def restore_session_wiki(session_id: str, body: WikiRestoreRequest):
    """显式将 Runtime Wiki 对齐到指定 revision。"""
    from reqradar.cognitive_rt.runtime.wiki import WikiError

    resolved_project = await _resolve_wiki_project(session_id, body.project_id)
    try:
        return await _service.get_wiki_service().restore_to_revision(
            session_id, body.revision, project_id=resolved_project
        )
    except WikiError as e:
        raise _wiki_http_error(e) from e


@app.post("/internal/v2/sessions/{session_id}/wiki/entries/{entry_id}/promote")
async def promote_session_wiki_entry(
    session_id: str, entry_id: str, body: WikiPromoteRequest, request: Request
):
    """显式提炼 Runtime Wiki 条目为长期知识候选（幂等提交 knowledge-service）。"""
    from reqradar.cognitive_rt.runtime.wiki import (
        WikiError,
        build_wiki_promotion_item,
    )
    from reqradar.infrastructure.knowledge import (
        KnowledgeServiceError,
        build_service_principal,
    )

    resolved_project = await _resolve_wiki_project(session_id, body.project_id)
    wiki_service = _service.get_wiki_service()
    try:
        entry = await wiki_service.get_entry(
            entry_id, session_id=session_id, project_id=resolved_project
        )
        wiki = await wiki_service.get_wiki(
            session_id, project_id=resolved_project, include_entries=False
        )
        entry = {**entry, "project_id": resolved_project}
        operation_id, items = build_wiki_promotion_item(
            entry=entry,
            session_id=session_id,
            wiki_revision=int(wiki.get("revision", 0)),
            entity_type=body.entity_type,
            title=body.title,
            content=body.content,
            properties=body.properties,
            tags=body.tags,
            requested_by=body.requested_by,
        )
    except WikiError as e:
        raise _wiki_http_error(e) from e

    knowledge_client = getattr(request.app.state, "knowledge_client", None)
    if knowledge_client is None:
        raise HTTPException(
            status_code=503,
            detail={
                "error": {
                    "code": "KNOWLEDGE_UNAVAILABLE",
                    "message": "knowledge-service 客户端未初始化",
                }
            },
        )
    principal = build_service_principal(
        actor_id=f"system:analysis:{session_id}",
        project_id=resolved_project,
        caller_service="cognitive-rt",
        request_id=request.headers.get("X-Request-ID"),
    )
    try:
        result = await knowledge_client.submit(
            principal,
            project_id=resolved_project,
            operation_id=operation_id,
            items=items,
            batch_type="submit_knowledge",
        )
    except KnowledgeServiceError as e:
        raise HTTPException(
            status_code=e.status_code if e.status_code >= 400 else 503,
            detail={"error": {"code": e.code, "message": e.message, "details": e.details}},
        ) from e
    return {
        "operation_id": operation_id,
        "wiki_revision": int(wiki.get("revision", 0)),
        "result": result,
    }


@app.post("/internal/v2/wiki/cleanup")
async def cleanup_runtime_wikis(retention_days: int = 30, request: Request = None):
    """按保留期清理已冻结 Runtime Wiki（引用保护由注入 checker 决定）。"""
    checker = getattr(request.app.state, "wiki_reference_checker", None)
    return await _service.get_wiki_service().cleanup_expired(
        retention_days=retention_days,
        reference_checker=checker,
    )


@app.get("/internal/v2/sessions/{session_id}/events")
async def get_events(
    session_id: str,
    type: str | None = None,
    level: str | None = None,
    since: int | None = None,
    limit: int = 100,
):
    """查询事件流：优先内存缓存，服务重启后内存为空时回查 PG。"""
    try:
        await _service.get(session_id)
    except KeyError as e:
        raise HTTPException(
            status_code=404, detail={"error": {"code": "SESSION_NOT_FOUND", "message": str(e)}}
        ) from e

    events = _service.get_events(session_id)
    items = [_normalize_event_for_api(e) for e in events]
    if not items:
        items = await _service.load_events_from_pg(
            session_id, event_type=type, level=level, since=since, limit=0
        )
        items = [_normalize_event_for_api(e) for e in items]

    if type:
        items = [e for e in items if e["event_type"] == type]
    if level:
        items = [e for e in items if e["level"] == level]
    if since is not None:
        items = [e for e in items if e.get("sequence", 0) >= since]

    total = len(items)
    if limit and limit > 0:
        items = items[-limit:]
    return {"session_id": session_id, "events": items, "total": total}


@app.get("/internal/v2/sessions/{session_id}/evidence")
async def get_evidence(
    session_id: str,
    type: str | None = None,
    limit: int = 50,
    offset: int = 0,
):
    """获取 Session 的证据列表 (I-01 §6.5)。"""
    try:
        items = await _service.get_evidence(
            session_id, evidence_type=type, limit=limit, offset=offset
        )
        total = await _service.get_evidence_count(session_id, evidence_type=type)
    except KeyError as e:
        raise HTTPException(
            status_code=404, detail={"error": {"code": "SESSION_NOT_FOUND", "message": str(e)}}
        ) from e
    return {"session_id": session_id, "items": items, "total": total, "offset": offset}


@app.get("/internal/v2/sessions/{session_id}/dimensions")
async def get_dimensions(session_id: str):
    """获取 Session 的七维度状态 (I-01 §6.6)。"""
    try:
        data = await _service.get_dimensions(session_id)
        evidence_counts = await _service.get_dimension_evidence_counts(session_id)
    except KeyError as e:
        raise HTTPException(
            status_code=404, detail={"error": {"code": "SESSION_NOT_FOUND", "message": str(e)}}
        ) from e
    return {
        "session_id": session_id,
        "dimensions": data,
        "dimension_evidence": evidence_counts,
    }


@app.get("/internal/v2/sessions/{session_id}/trace")
async def get_trace(session_id: str):
    """查询推理链 Trace。"""
    try:
        await _service.get(session_id)
    except KeyError as e:
        raise HTTPException(
            status_code=404, detail={"error": {"code": "SESSION_NOT_FOUND", "message": str(e)}}
        ) from e

    events = _service.get_events(session_id) if hasattr(_service, "get_events") else []
    if not events:
        try:
            events = await _service.load_events_from_pg(session_id, limit=0)
        except Exception as e:  # noqa: BLE001 - trace 降级为空步骤
            logger.debug("Trace 回查 PG 事件失败: session=%s error=%s", session_id, e)

    steps = []
    current_step = None
    for evt in events:
        evt_type = (
            evt.get("event_type", "") if isinstance(evt, dict) else getattr(evt, "event_type", "")
        )
        payload = evt.get("payload", {}) if isinstance(evt, dict) else getattr(evt, "payload", {})
        created_at = (
            evt.get("created_at", "") if isinstance(evt, dict) else getattr(evt, "created_at", "")
        )

        if evt_type == "STEP_STARTED":
            current_step = {
                "step_id": payload.get("step_id", ""),
                "started_at": str(created_at),
                "tools": [],
            }
        elif evt_type == "STEP_COMPLETED" and current_step:
            current_step["completed_at"] = str(created_at)
            current_step["result_summary"] = payload.get("result_summary", "")
            steps.append(current_step)
            current_step = None

    return {"session_id": session_id, "steps": steps, "total": len(steps)}


# ── 工具函数 ─────────────────────────────────────────────────────────────


def _info_to_dict(info: SessionInfo) -> dict:
    """SessionInfo 转字典。"""
    return {
        "session_id": info.session_id,
        "project_id": info.project_id,
        "user_id": info.user_id,
        "status": info.status.value,
        "created_at": info.created_at.isoformat(),
        "started_at": info.started_at.isoformat() if info.started_at else None,
        "finished_at": info.finished_at.isoformat() if info.finished_at else None,
        "requirement_text": info.requirement_text,
        "config": info.config,
        "error_message": info.error_message,
        "report_data": info.report_data,
        "total_reasoning_steps": info.total_reasoning_steps,
        "total_tool_calls": info.total_tool_calls,
        "last_checkpoint_version": info.last_checkpoint_version,
    }
