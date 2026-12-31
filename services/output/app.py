"""Output Service — 报告生成 + 版本管理 + 模板热更新。"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from reqradar.kernel.enums import TaskStatus

logger = logging.getLogger(__name__)

_start_time: float = 0.0
INTERNAL_API_KEY = os.environ.get("INTERNAL_API_KEY", "dev-internal-key")


# ---------------------------------------------------------------------------
# 数据模型
# ---------------------------------------------------------------------------


class GenerateRequest(BaseModel):
    """报告生成请求（I-01 §4.1）。"""

    session_id: str = Field(description="Session ID")
    template_id: str | None = Field(default=None, description="模板 ID，null 使用默认模板")
    output_format: str = Field(default="markdown", description="输出格式（markdown/html/json）")
    triggered_by: str | None = Field(default=None, description="触发人/调用方标识")


class GenerateResponse(BaseModel):
    """报告生成响应（I-01 §4.1）。"""

    task_id: str = Field(description="任务 ID")
    status: str = Field(description="任务状态")
    estimated_duration_ms: int = Field(description="预估耗时（毫秒）")


class TaskStatusResponse(BaseModel):
    """任务状态响应（I-01 §4.2）。"""

    task_id: str = Field(description="任务 ID")
    status: str = Field(description="任务状态")
    output_uri: str | None = Field(default=None, description="报告输出 URI")
    format: str | None = Field(default=None, description="输出格式")
    size_bytes: int | None = Field(default=None, description="报告大小（字节）")
    completed_at: str | None = Field(default=None, description="完成时间")


class LatestReportResponse(BaseModel):
    """最新报告响应（I-01 §9.1）。"""

    session_id: str = Field(description="Session ID")
    output_uri: str | None = Field(default=None, description="报告 URI")
    format: str | None = Field(default=None, description="输出格式")
    size_bytes: int | None = Field(default=None, description="大小")
    generated_at: str | None = Field(default=None, description="生成时间")


# ---------------------------------------------------------------------------
# 任务存储（PG 主存储 + 内存缓存）
# ---------------------------------------------------------------------------


@dataclass
class ReportTask:
    """报告生成任务。"""

    task_id: str
    session_id: str
    status: str = TaskStatus.PENDING.value
    output_format: str = "markdown"
    template_id: str | None = None
    triggered_by: str | None = None
    output_uri: str | None = None
    content: str = ""
    size_bytes: int = 0
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    completed_at: datetime | None = None
    error: str = ""


class TaskStore:
    """任务存储 — PG 主存储 + 内存缓存层。

    内存字典 ``_tasks`` / ``_session_tasks`` 作为读缓存，PG 为持久化主存储。
    启动时从 PG 回填缓存；运行时写操作同时更新缓存与 PG。
    """

    def __init__(
        self, db_session_factory: object | None = None, max_cached_tasks: int | None = None
    ) -> None:
        self._db_session_factory = db_session_factory
        self._tasks: dict[str, ReportTask] = {}
        self._session_tasks: dict[str, list[str]] = {}
        self._max_cached_tasks = max(
            1,
            int(
                max_cached_tasks
                if max_cached_tasks is not None
                else os.environ.get("OUTPUT_TASK_CACHE_MAX", "200")
            ),
        )
        # 串行化 PG 写入，避免同一 task_id 的并发 merge 同时判定「行不存在」而抢插主键
        self._write_lock = threading.Lock()

    def set_session_factory(self, factory: object) -> None:
        """注入同步 DB 会话工厂，启用 PG 持久化。"""
        self._db_session_factory = factory

    def clear(self) -> None:
        self._tasks.clear()
        self._session_tasks.clear()

    def _cache_task(self, task: ReportTask) -> None:
        self._tasks.pop(task.task_id, None)
        self._tasks[task.task_id] = task
        task_ids = self._session_tasks.setdefault(task.session_id, [])
        if task.task_id in task_ids:
            task_ids.remove(task.task_id)
        task_ids.append(task.task_id)
        self._evict_if_needed()

    def _evict_if_needed(self) -> None:
        """缓存超过上限时优先淘汰最旧的已终结任务，保留运行中的任务。"""
        if len(self._tasks) <= self._max_cached_tasks:
            return
        for task_id in list(self._tasks):
            if len(self._tasks) <= self._max_cached_tasks:
                break
            task = self._tasks.get(task_id)
            if task is None:
                continue
            if task.status in {TaskStatus.COMPLETED.value, TaskStatus.FAILED.value}:
                self._tasks.pop(task_id, None)
                self._remove_session_task(task.session_id, task_id)

    def _remove_session_task(self, session_id: str, task_id: str) -> None:
        task_ids = self._session_tasks.get(session_id)
        if not task_ids:
            return
        if task_id in task_ids:
            task_ids.remove(task_id)
        if not task_ids:
            self._session_tasks.pop(session_id, None)

    def create(
        self,
        session_id: str,
        output_format: str = "markdown",
        template_id: str | None = None,
        triggered_by: str | None = None,
    ) -> ReportTask:
        task = ReportTask(
            task_id=str(uuid4()),
            session_id=session_id,
            output_format=output_format,
            template_id=template_id,
            triggered_by=triggered_by,
        )
        self._cache_task(task)

        # 首次落库由 _run_generation 以 RUNNING 状态执行，避免 create 与 runner 并发抢插同一主键；
        # 入队到后台任务之间若进程异常退出，最多丢失一条尚未运行的 pending 任务记录。
        return task

    def _save_to_pg_sync(self, task: ReportTask) -> None:
        """同步保存任务到 PG（INSERT 或 UPDATE，使用 merge 全字段覆盖）。

        Args:
            task: 报告任务对象，字段映射到 OutputTask ORM 行。
        """
        if not self._db_session_factory:
            return
        from reqradar.kernel.models import OutputTask

        session = None
        with self._write_lock:
            try:
                session = self._db_session_factory()
                session.merge(
                    OutputTask(
                        task_id=task.task_id,
                        session_id=task.session_id,
                        status=task.status,
                        output_format=task.output_format,
                        template_id=task.template_id,
                        output_uri=task.output_uri,
                        content=task.content,
                        size_bytes=task.size_bytes,
                        error=task.error,
                        created_at=task.created_at,
                        completed_at=task.completed_at,
                    )
                )
                session.commit()
            except Exception as e:
                logger.warning("OutputTask PG 持久化失败: %s", e, exc_info=True)
            finally:
                if session:
                    session.close()

    async def update(self, task: ReportTask) -> None:
        """异步更新任务到 PG（全字段 merge）。

        使用 asyncio.to_thread 包装同步 session 操作，避免阻塞事件循环。
        """
        await asyncio.to_thread(self._save_to_pg_sync, task)
        self._cache_task(task)
        self._evict_if_needed()

    @staticmethod
    def _task_from_row(row: Any, *, include_content: bool = True) -> ReportTask:
        return ReportTask(
            task_id=row.task_id,
            session_id=row.session_id,
            status=row.status,
            output_format=row.output_format,
            template_id=row.template_id,
            output_uri=row.output_uri,
            content=(row.content or "") if include_content else "",
            size_bytes=row.size_bytes,
            error=row.error or "",
            created_at=row.created_at,
            completed_at=row.completed_at,
        )

    def _load_from_pg_sync(self) -> list[ReportTask]:
        """启动时只加载最近 N 条任务元数据，正文按需从 PG 读取。"""
        if not self._db_session_factory:
            return []
        from reqradar.kernel.models import OutputTask

        session = None
        try:
            session = self._db_session_factory()
            rows = (
                session.query(OutputTask)
                .order_by(OutputTask.created_at.desc())
                .limit(self._max_cached_tasks)
                .all()
            )
            return [self._task_from_row(r, include_content=False) for r in reversed(rows)]
        except Exception as e:
            logger.warning("OutputTask PG 加载失败: %s", e, exc_info=True)
            return []
        finally:
            if session:
                session.close()

    def _load_task_from_pg_sync(
        self, task_id: str, *, include_content: bool = False
    ) -> ReportTask | None:
        if not self._db_session_factory:
            return None
        from reqradar.kernel.models import OutputTask

        session = None
        try:
            session = self._db_session_factory()
            row = session.query(OutputTask).filter_by(task_id=task_id).first()
            if row is None:
                return None
            return self._task_from_row(row, include_content=include_content)
        except Exception as e:
            logger.warning("OutputTask PG 查询失败: %s", e, exc_info=True)
            return None
        finally:
            if session:
                session.close()

    def _latest_completed_from_pg_sync(self, session_id: str) -> ReportTask | None:
        if not self._db_session_factory:
            return None
        from reqradar.kernel.models import OutputTask

        session = None
        try:
            session = self._db_session_factory()
            row = (
                session.query(OutputTask)
                .filter(
                    OutputTask.session_id == session_id,
                    OutputTask.status == TaskStatus.COMPLETED.value,
                )
                .order_by(OutputTask.created_at.desc())
                .first()
            )
            if row is None:
                return None
            return self._task_from_row(row, include_content=False)
        except Exception as e:
            logger.warning("OutputTask PG 最新报告查询失败: %s", e, exc_info=True)
            return None
        finally:
            if session:
                session.close()

    async def load_from_pg(self) -> None:
        """启动时从 PG 加载最近的元数据到内存缓存，正文按需查询。"""
        tasks = await asyncio.to_thread(self._load_from_pg_sync)
        for task in tasks:
            self._cache_task(task)
        if tasks:
            logger.info("从 PG 加载 %d 个 OutputTask 元数据到内存缓存", len(tasks))

    def get(self, task_id: str) -> ReportTask | None:
        return self._tasks.get(task_id)

    async def get_for_status(self, task_id: str) -> ReportTask | None:
        task = self._tasks.get(task_id)
        if task is not None:
            return task
        task = await asyncio.to_thread(self._load_task_from_pg_sync, task_id, include_content=False)
        if task is not None:
            self._cache_task(task)
        return task

    async def get_for_content(self, task_id: str) -> ReportTask | None:
        task = self._tasks.get(task_id)
        if task is not None and (task.status != TaskStatus.COMPLETED.value or task.content):
            return task
        loaded = await asyncio.to_thread(self._load_task_from_pg_sync, task_id, include_content=True)
        if loaded is not None:
            return loaded
        return task

    def get_latest_for_session(self, session_id: str) -> ReportTask | None:
        task_ids = self._session_tasks.get(session_id, [])
        if not task_ids:
            return None
        for tid in reversed(task_ids):
            task = self._tasks.get(tid)
            if task and task.status == TaskStatus.COMPLETED.value:
                return task
        return None

    async def get_latest_for_session_or_load(self, session_id: str) -> ReportTask | None:
        task = self.get_latest_for_session(session_id)
        if task is not None:
            return task
        task = await asyncio.to_thread(self._latest_completed_from_pg_sync, session_id)
        if task is not None:
            self._cache_task(task)
        return task


# ---------------------------------------------------------------------------
# 报告生成器
# ---------------------------------------------------------------------------


class ReportGenerator:
    """报告生成器 — LLM 驱动的报告生成，模板作为降级方案。"""

    def __init__(
        self,
        template_dir: str | Path | None = None,
        llm_client: Any | None = None,
        service_url: str = "",
        internal_api_key: str = "",
    ) -> None:
        self._template_dir = Path(template_dir) if template_dir else None
        self._templates: dict[str, str] = {}
        self._llm_client = llm_client
        self._service_url = service_url or os.environ.get(
            "COGNITIVE_RT_URL", "http://localhost:8002"
        )
        self._internal_api_key = internal_api_key or os.environ.get("INTERNAL_API_KEY", "")

    @property
    def template_count(self) -> int:
        return len(self._templates)

    def load_templates(self) -> int:
        if self._template_dir and self._template_dir.exists():
            for f in self._template_dir.glob("*.md.j2"):
                try:
                    template_key = f.name.removesuffix(".md.j2")
                    self._templates[template_key] = f.read_text(encoding="utf-8")
                    logger.info("模板加载: %s", f.name)
                except Exception as e:
                    logger.warning("模板加载失败: %s: %s", f.name, e)
        return len(self._templates)

    async def generate(
        self,
        session_id: str,
        template_id: str | None = None,
        output_format: str = "markdown",
        triggered_by: str | None = None,
    ) -> str:
        try:
            session_data, events, evidence = await self._fetch_session_data(session_id)
        except Exception as e:
            logger.warning("会话数据获取失败，降级到模板: %s", e)
            return self._generate_from_template(session_id, template_id, output_format)

        report_data = session_data.get("report_data") if isinstance(session_data, dict) else None
        if isinstance(report_data, dict) and report_data:
            # 分析阶段已保存结构化报告：直接渲染，禁止再次请求 LLM
            from reqradar.output_svc.report import (
                _INLINE_FALLBACK_TEMPLATE,
                ReportRenderer,
            )

            enriched = dict(report_data)
            session_timestamp = (
                session_data.get("finished_at")
                or session_data.get("started_at")
                or session_data.get("created_at")
                or ""
            )
            # 分析时间以会话真实时间戳为准，覆盖 LLM 可能输出的“未提供时间”占位文本
            enriched["timestamp"] = (
                str(session_timestamp).strip() or datetime.now(UTC).isoformat()
            )
            if not str(enriched.get("requirement_path") or "").strip():
                cfg = session_data.get("config") if isinstance(session_data.get("config"), dict) else {}
                requirement_text = str(
                    session_data.get("requirement_text") or cfg.get("requirement_text") or ""
                ).strip()
                enriched["requirement_path"] = (
                    requirement_text[:100] if requirement_text else "用户需求描述"
                )
            renderer = ReportRenderer(render_template_str=_INLINE_FALLBACK_TEMPLATE)
            return renderer.render_from_data(enriched)

        if self._llm_client and session_data:
            try:
                return await self._generate_with_llm(
                    session_id,
                    session_data,
                    events,
                    evidence,
                    output_format,
                    triggered_by=triggered_by,
                )
            except Exception as e:
                logger.warning("LLM 报告生成失败，降级到模板: %s", e)

        return self._generate_from_template(session_id, template_id, output_format)

    async def _fetch_session_data(
        self, session_id: str
    ) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
        headers = {"X-Internal-API-Key": self._internal_api_key}
        async with httpx.AsyncClient(timeout=30.0) as client:
            session_resp = await client.get(
                f"{self._service_url}/internal/v2/sessions/{session_id}",
                headers=headers,
            )
            session_resp.raise_for_status()
            session_data = session_resp.json()

            events_resp = await client.get(
                f"{self._service_url}/internal/v2/sessions/{session_id}/events",
                headers=headers,
                params={"limit": 200},
            )
            events_data = events_resp.json() if events_resp.status_code == 200 else {}
            events = events_data.get("events", []) if isinstance(events_data, dict) else events_data

            evidence_resp = await client.get(
                f"{self._service_url}/internal/v2/sessions/{session_id}/evidence",
                headers=headers,
            )
            evidence_data = evidence_resp.json() if evidence_resp.status_code == 200 else {}
            evidence = (
                evidence_data.get("items", []) if isinstance(evidence_data, dict) else evidence_data
            )

        return session_data, events, evidence

    async def _generate_with_llm(
        self,
        session_id: str,
        session_data: dict[str, Any],
        events: list[dict[str, Any]],
        evidence: list[dict[str, Any]],
        output_format: str,
        *,
        triggered_by: str | None = None,
    ) -> str:
        prompt = self._build_report_prompt(
            session_id, session_data, events, evidence, output_format
        )
        messages: list[dict[str, str]] = [
            {
                "role": "system",
                "content": (
                    "你是一名资深需求分析专家。根据提供的会话数据、事件和证据，"
                    "生成一份结构清晰、内容详实的 Markdown 分析报告。"
                    "报告应包含：摘要、关键发现、风险评估、建议措施。"
                ),
            },
            {"role": "user", "content": prompt},
        ]
        max_tokens = int(os.environ.get("LLM_REPORT_MAX_TOKENS", "8192"))
        actor = triggered_by or session_data.get("user_id")
        result = await self._llm_client.complete(
            messages,
            session_id=session_id,
            project_id=session_data.get("project_id"),
            triggered_by=str(actor) if actor else None,
            temperature=0.3,
            max_tokens=max_tokens,
        )
        if not result:
            raise ValueError("LLM 返回空内容")
        return result

    def _build_report_prompt(
        self,
        session_id: str,
        session_data: dict[str, Any],
        events: list[dict[str, Any]],
        evidence: list[dict[str, Any]],
        output_format: str,
    ) -> str:
        sections: list[str] = [
            f"## 会话信息\n- Session ID: {session_id}",
            f"- 状态: {session_data.get('status', 'unknown')}",
            f"- 创建时间: {session_data.get('created_at', 'N/A')}",
        ]

        if events:
            event_lines = []
            for e in events[:50]:
                etype = e.get("event_type", e.get("type", "?"))
                payload = e.get("payload", {})
                seq = e.get("sequence", "?")
                detail = payload.get("summary", payload.get("detail", payload.get("step", "")))
                event_lines.append(f"- [{seq}] {etype}: {detail}")
            sections.append("## 事件记录\n" + "\n".join(event_lines))

        if evidence:
            evidence_lines = []
            for ev in evidence[:30]:
                etype = ev.get("evidence_type", ev.get("source", "?"))
                content = ev.get("content", "")
                preview = content[:200] if isinstance(content, str) else str(content)[:200]
                evidence_lines.append(f"- [{etype}] {preview}")
            sections.append("## 证据列表\n" + "\n".join(evidence_lines))

        sections.append(
            f"## 输出要求\n- 格式: {output_format}\n- 语言: 中文\n- 请生成完整的分析报告。"
        )
        return "\n\n".join(sections)

    def _generate_from_template(
        self,
        session_id: str,
        template_id: str | None = None,
        output_format: str = "markdown",
    ) -> str:
        template_content = self._templates.get(template_id or "default", "")
        if not template_content:
            template_content = self._get_default_template(session_id, output_format)

        try:
            from jinja2 import Template

            tmpl = Template(template_content)
            return tmpl.render(
                session_id=session_id,
                timestamp=datetime.now(UTC).isoformat(),
                format=output_format,
            )
        except Exception as e:
            logger.warning("模板渲染失败: %s", e)
            return template_content

    def _get_default_template(self, session_id: str, output_format: str) -> str:
        return f"# 报告\n\n会话 {session_id} 的 {output_format} 报告内容"


# ---------------------------------------------------------------------------
# FastAPI 应用
# ---------------------------------------------------------------------------


_task_store = TaskStore()
_report_generator: ReportGenerator | None = None
_generate_sleep_sec = 0.5


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _report_generator, _start_time
    _start_time = time.time()
    _task_store.clear()

    # 初始化同步 DB 会话工厂（与 integration/index 服务一致的模式）
    database_url = os.environ.get("DATABASE_URL", "sqlite:///./reqradar_dev.db")
    sync_url = database_url.replace("+asyncpg", "").replace("+aiosqlite", "")
    sync_db_session_factory = sessionmaker(create_engine(sync_url))
    _task_store.set_session_factory(sync_db_session_factory)

    async_url = database_url
    if async_url.startswith("sqlite:///"):
        async_url = async_url.replace("sqlite:///", "sqlite+aiosqlite:///", 1)
    elif async_url.startswith("postgresql://"):
        async_url = async_url.replace("postgresql://", "postgresql+asyncpg://", 1)
    from reqradar.kernel.database import create_engine as create_async_engine
    from reqradar.kernel.database import create_session_factory as create_async_session_factory

    async_engine = create_async_engine(async_url)
    async_db_session_factory = create_async_session_factory(async_engine)
    app.state.async_engine = async_engine
    app.state.async_db_session_factory = async_db_session_factory
    try:
        from reqradar.llm.env_seed import seed_default_llm_config_sync

        seed_default_llm_config_sync(sync_db_session_factory)
    except Exception as exc:  # noqa: BLE001 - 初始化失败不阻断服务启动
        logger.warning("默认 LLM 配置幂等初始化失败: %s", exc)
    try:
        from reqradar.llm import records as llm_records

        threshold = int(os.environ.get("LLM_RUN_STALE_SECONDS", "3600"))
        async with async_db_session_factory() as recovery_session:
            recovered_sessions = await llm_records.recover_stale_running_runs(
                recovery_session, threshold_seconds=threshold, commit=True
            )
            if recovered_sessions:
                logger.warning(
                    "启动恢复：output-service 标记超时 running run 失败，关联会话 %s 由 cognitive-rt 统一处理",
                    recovered_sessions,
                )
    except Exception as exc:  # noqa: BLE001
        logger.warning("output-service 启动崩溃恢复扫描失败: %s", exc)

    # 从 PG 加载最近 7 天的历史任务到内存缓存
    await _task_store.load_from_pg()

    from reqradar.kernel.runtime_settings import read_llm_settings
    from services.output.llm_client import RuntimeReportLLMClient

    llm_client = RuntimeReportLLMClient(async_session_factory=async_db_session_factory)
    llm_client.apply_runtime_settings(read_llm_settings(sync_db_session_factory))
    app.state.llm_client = llm_client
    app.state.sync_db_session_factory = sync_db_session_factory
    _report_generator = ReportGenerator(
        template_dir=Path(__file__).parent / "templates",
        llm_client=llm_client,
    )
    logger.info("Output Service 启动")
    _report_generator.load_templates()
    yield
    await llm_client.close()
    await async_engine.dispose()
    _task_store.clear()
    logger.info("Output Service 关闭")


app = FastAPI(
    title="ReqRadar Output Service",
    version="2.0.0",
    lifespan=lifespan,
)


@app.middleware("http")
async def verify_internal_api_key(request, call_next):
    """校验入站请求的 X-Internal-API-Key 头。"""
    if request.url.path in ("/health", "/docs", "/openapi.json", "/redoc"):
        return await call_next(request)
    api_key = request.headers.get("X-Internal-API-Key", "")
    if api_key != INTERNAL_API_KEY:
        from starlette.responses import JSONResponse

        return JSONResponse(
            status_code=401,
            content={"error": {"code": "UNAUTHORIZED", "message": "Invalid Internal API Key"}},
        )
    return await call_next(request)


async def _run_generation(task: ReportTask) -> None:
    task.status = TaskStatus.RUNNING.value
    await _task_store.update(task)
    await asyncio.sleep(_generate_sleep_sec)
    try:
        if _report_generator is None:
            raise RuntimeError("ReportGenerator 未初始化")
        content = await _report_generator.generate(
            task.session_id,
            task.template_id,
            task.output_format,
            triggered_by=task.triggered_by,
        )
        task.content = content
        task.size_bytes = len(content.encode("utf-8"))
        task.output_uri = f"memory://reports/{task.session_id}/{task.task_id}.{task.output_format}"
        task.status = TaskStatus.COMPLETED.value
        task.completed_at = datetime.now(UTC)
    except Exception as e:
        task.status = TaskStatus.FAILED.value
        task.error = str(e)
        logger.error("报告生成失败: %s", e)
    # 无论成功/失败，同步最终状态到 PG
    await _task_store.update(task)


@app.post("/internal/v2/runtime/llm-config")
async def reload_runtime_llm_config(request: Request):
    """刷新默认 Provider/Model 凭据与 system_configs 配置（新调用生效，旧快照不变）。"""
    from reqradar.kernel.runtime_settings import read_llm_settings
    from reqradar.llm.env_seed import seed_default_llm_config_sync

    llm_client = getattr(request.app.state, "llm_client", None)
    if llm_client is None:
        raise HTTPException(status_code=503, detail={"error": {"code": "LLM_UNAVAILABLE"}})
    sync_factory = getattr(request.app.state, "sync_db_session_factory", None)
    if sync_factory is not None:
        try:
            seed_default_llm_config_sync(sync_factory)
        except Exception as exc:  # noqa: BLE001
            logger.warning("刷新默认 LLM 配置失败: %s", exc)
    stored = read_llm_settings(sync_factory)
    llm_client.apply_runtime_settings(stored)
    return {
        "reloaded": True,
        "model": llm_client._model,
        "base_url": llm_client._base_url,
        "reasoning_effort": llm_client._reasoning_effort,
        "max_tokens": llm_client._default_max_tokens,
    }


@app.get("/health")
async def health():
    return {"status": "ok", "service": "output", "uptime_seconds": int(time.time() - _start_time)}


@app.post("/internal/v2/reports/generate", status_code=202)
async def generate_report(req: GenerateRequest, background_tasks: BackgroundTasks):
    """请求生成报告（I-01 §4.1）— 异步，返回 task_id。"""
    task = _task_store.create(
        req.session_id, req.output_format, req.template_id, triggered_by=req.triggered_by
    )
    background_tasks.add_task(_run_generation, task)

    estimated = 5000 if req.output_format != "html" else 8000
    return GenerateResponse(
        task_id=task.task_id,
        status=TaskStatus.PENDING.value,
        estimated_duration_ms=estimated,
    )


@app.get("/internal/v2/reports/{task_id}/status")
async def get_report_status(task_id: str):
    """查询报告生成状态（I-01 §4.2）。"""
    task = await _task_store.get_for_status(task_id)
    if task is None:
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "TASK_NOT_FOUND", "message": f"任务不存在: {task_id}"}},
        )

    result: dict = {
        "task_id": task.task_id,
        "status": task.status,
    }
    if task.status == TaskStatus.COMPLETED.value:
        result.update(
            output_uri=task.output_uri,
            format=task.output_format,
            size_bytes=task.size_bytes,
            completed_at=task.completed_at.isoformat() if task.completed_at else None,
        )
    return result


@app.get("/internal/v2/reports/{session_id}/latest")
async def get_latest_report(session_id: str):
    """获取最新报告（I-01 §9.1，供 MCP 使用）。"""
    task = await _task_store.get_latest_for_session_or_load(session_id)
    if task is None:
        return {"session_id": session_id, "reports": []}
    return {
        "session_id": session_id,
        "task_id": task.task_id,
        "output_uri": task.output_uri,
        "format": task.output_format,
        "size_bytes": task.size_bytes,
        "generated_at": task.completed_at.isoformat() if task.completed_at else None,
    }


@app.post("/internal/v2/reports/reload-templates")
async def reload_templates():
    """热更新模板（不重启服务）。"""
    if _report_generator is None:
        return {"status": "error", "message": "ReportGenerator 未初始化"}
    count = _report_generator.load_templates()
    return {"status": "ok", "templates_loaded": count}


@app.get("/internal/v2/reports/{task_id}/content")
async def get_report_content(task_id: str):
    """获取报告内容。"""
    task = await _task_store.get_for_content(task_id)
    if task is None:
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "TASK_NOT_FOUND", "message": f"任务不存在: {task_id}"}},
        )
    if task.status != TaskStatus.COMPLETED.value:
        raise HTTPException(
            status_code=400,
            detail={
                "error": {"code": "TASK_NOT_COMPLETED", "message": f"任务未完成: {task.status}"}
            },
        )
    return {
        "task_id": task.task_id,
        "content": task.content,
    }
