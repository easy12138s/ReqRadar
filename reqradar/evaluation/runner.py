"""评测运行器协议与执行编排（A/B/C 共用同一输出 Schema 与评分）。"""

from __future__ import annotations

import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from reqradar.evaluation.protocol import score_output, validate_output_schema

# Subject 接收 (task, arm) 返回统一输出与运行元数据：
# {"output": {...claims...}, "trace": {...}, "tokens": int, "duration_ms": int,
#  "model": str, "harness_version": str, "config": {...}}
Subject = Callable[[dict[str, Any], str], Awaitable[dict[str, Any]]]


async def run_one(
    task: dict[str, Any],
    arm: str,
    subject: Subject,
    *,
    repeat_index: int = 1,
) -> dict[str, Any]:
    started = time.perf_counter()
    result = await subject(task, arm)
    duration_ms = int(result.get("duration_ms") or (time.perf_counter() - started) * 1000)
    output = result.get("output") if isinstance(result.get("output"), dict) else {}
    schema_errors = validate_output_schema(output)
    score = score_output(task, output)
    return {
        "id": str(uuid.uuid4()),
        "task_id": task.get("id"),
        "arm": arm,
        "repeat_index": repeat_index,
        "status": "succeeded" if not schema_errors else "invalid_output",
        "model": result.get("model"),
        "harness_version": result.get("harness_version"),
        "config": result.get("config") if isinstance(result.get("config"), dict) else {},
        "output": output,
        "trace": result.get("trace") if isinstance(result.get("trace"), dict) else {},
        "tokens": int(result.get("tokens") or 0),
        "duration_ms": int(duration_ms),
        "score": score,
    }


async def run_experiment(
    tasks: list[dict[str, Any]],
    subjects: dict[str, Subject],
    *,
    repeats: int = 1,
) -> list[dict[str, Any]]:
    """交错执行任务×组别×重复，返回运行记录列表（不直接写库）。"""
    records: list[dict[str, Any]] = []
    for repeat_index in range(1, max(1, repeats) + 1):
        for task in tasks:
            task_id = str(task.get("id") or task.get("task_key") or "")
            if not task_id:
                continue
            for arm in ("A", "B", "C"):
                subject = subjects.get(arm)
                if subject is None:
                    continue
                record = await run_one(task, arm, subject, repeat_index=repeat_index)
                records.append(record)
    return records


class ApiEvaluationClient:
    """通过公开产品 API 读写评测任务与运行记录的轻量客户端（评测 CLI/runner 使用）。"""

    def __init__(self, base_url: str, token: str, *, timeout: float = 60.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"}

    async def list_tasks(self, project_id: str, *, include_holdout: bool = False) -> list[dict]:
        import httpx

        async with httpx.AsyncClient(timeout=self.timeout, headers=self._headers()) as client:
            resp = await client.get(
                f"{self.base_url}/api/v2/projects/{project_id}/evaluation/tasks",
                params={"include_holdout": str(include_holdout).lower(), "limit": 200},
            )
            resp.raise_for_status()
            return list(resp.json().get("items") or [])

    async def submit_run(self, project_id: str, record: dict[str, Any]) -> dict:
        import httpx

        payload = {
            "task_id": record["task_id"],
            "arm": record["arm"],
            "repeat_index": record.get("repeat_index", 1),
            "status": record.get("status", "succeeded"),
            "model": record.get("model"),
            "harness_version": record.get("harness_version"),
            "config": record.get("config") or {},
            "output": record.get("output") or {},
            "trace": record.get("trace") or {},
            "tokens": int(record.get("tokens") or 0),
            "duration_ms": int(record.get("duration_ms") or 0),
            "score": record.get("score") or {},
        }
        async with httpx.AsyncClient(timeout=self.timeout, headers=self._headers()) as client:
            resp = await client.post(
                f"{self.base_url}/api/v2/projects/{project_id}/evaluation/runs",
                json=payload,
            )
            resp.raise_for_status()
            return resp.json()
