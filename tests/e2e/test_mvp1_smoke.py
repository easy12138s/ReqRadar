"""MVP-1 端到端冒烟测试 — Mock LLM 全链路验证。

测试链路：
1. 等待 test-runner 可达的服务健康（有限 HTTP 重试）
2. 上传含 auth.py sentinel 的小型项目 ZIP
3. 上传需求文档并触发摄取（Embedding 来自 mock-llm）
4. 创建 Session（需求文本 + quick 深度）
5. 启动真实 ReAct Runner，由 mock-llm 的 OpenAI 兼容响应驱动
6. 验证状态、计数、工具事件、证据、七维与 Checkpoint
7. 生成报告并读取正文（Output 直接渲染已保存报告）
8. 验证历史列表与 Mock 调用记录

运行方式（独立 test-runner 容器）：
    docker compose -f docker-compose.yml -f docker-compose.test.yml up --build \
        --abort-on-container-exit --exit-code-from test-runner test-runner
"""

from __future__ import annotations

import io
import os
import time
import uuid
import zipfile

import httpx
import pytest

from tests.mock_llm import (
    AUTH_FILE_SENTINEL,
    DEFAULT_REQUIREMENT_TEXT,
)

# 仅在完整 compose 测试栈（test-runner 容器）中执行；CI 单测 job 自动跳过
pytestmark = pytest.mark.skipif(
    os.environ.get("REQRADAR_E2E") != "1",
    reason="container E2E only (set REQRADAR_E2E=1 in compose test-runner)",
)

# ── 配置（由 docker-compose.test.yml 注入）────────────────────────

AUTH_SERVICE_URL = os.environ.get("AUTH_SERVICE_URL", "http://auth-service:8001")
BFF_URL = os.environ.get("BFF_URL", "http://api-service:8000")
COGNITIVE_RT_URL = os.environ.get("COGNITIVE_RT_URL", "http://cognitive-rt:8002")
OUTPUT_SERVICE_URL = os.environ.get("OUTPUT_SERVICE_URL", "http://output-service:8004")
INGESTION_SERVICE_URL = os.environ.get("INGESTION_SERVICE_URL", "http://ingestion-service:8007")
MOCK_LLM_URL = os.environ.get("MOCK_LLM_URL", "http://mock-llm:8000")
INTERNAL_API_KEY = os.environ.get("INTERNAL_API_KEY", "dev-internal-key-change-in-production")
TEST_USER_ID = "00000000-0000-0000-0000-000000000001"

MAX_STATE_WAIT = 300
MAX_REPORT_WAIT = 120
POLL_INTERVAL = 1


def _wait_for_health(client: httpx.Client, base_url: str, service: str) -> None:
    """有限 HTTP health retry，替代固定长 sleep。"""
    deadline = time.monotonic() + 120
    last_error = ""
    while time.monotonic() < deadline:
        try:
            resp = client.get(f"{base_url}/health")
            if resp.status_code == 200:
                return
            last_error = f"status={resp.status_code}"
        except httpx.HTTPError as exc:
            last_error = str(exc)
        time.sleep(POLL_INTERVAL)
    raise AssertionError(f"{service} 健康检查超时: {last_error}")


def _branch_project_zip() -> bytes:
    """生成含 sentinel 的小型项目 ZIP。"""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "auth.py",
            "def login(email, password):\n"
            f'    """认证入口 {AUTH_FILE_SENTINEL}"""\n'
            "    return email and password\n",
        )
        archive.writestr(
            "README.md",
            "# Demo Auth\n\n邮箱登录示例项目。\n",
        )
    return buffer.getvalue()


@pytest.fixture(scope="module")
def jwt_token() -> str:
    """通过 auth-service 内部 API 签发 JWT Token。"""
    with httpx.Client(timeout=30) as client:
        resp = client.post(
            f"{AUTH_SERVICE_URL}/internal/v2/auth/issue",
            json={
                "user_id": TEST_USER_ID,
                "username": "e2e_tester",
                "is_superuser": True,
            },
            headers={"X-Internal-API-Key": INTERNAL_API_KEY},
        )
        assert resp.status_code == 200, f"签发 token 失败: {resp.text}"
        return resp.json()["token"]


@pytest.fixture(scope="module")
def auth_headers(jwt_token: str) -> dict[str, str]:
    """带 JWT 的请求头。"""
    return {"Authorization": f"Bearer {jwt_token}"}


def test_mvp1_full_flow(jwt_token: str, auth_headers: dict[str, str]):
    """MVP-1 端到端全链路冒烟测试。"""
    with httpx.Client(timeout=300) as client:
        # ── Step 1: 服务健康 ──
        for base_url, name in (
            (BFF_URL, "api-service"),
            (AUTH_SERVICE_URL, "auth-service"),
            (COGNITIVE_RT_URL, "cognitive-rt"),
            (OUTPUT_SERVICE_URL, "output-service"),
            (INGESTION_SERVICE_URL, "ingestion-service"),
            (MOCK_LLM_URL, "mock-llm"),
        ):
            _wait_for_health(client, base_url, name)
        print("\n[1/10] 服务健康检查 ✅")

        reset_resp = client.post(f"{MOCK_LLM_URL}/__mock__/reset")
        assert reset_resp.status_code == 200, reset_resp.text

        # ── Step 2: 上传小型项目 ZIP ──
        project_name = f"E2E-{uuid.uuid4().hex[:8]}"
        resp = client.post(
            f"{BFF_URL}/api/v2/projects/upload",
            files={"file": ("demo-auth.zip", _branch_project_zip(), "application/zip")},
            data={"name": project_name, "description": "MVP-1 mock E2E"},
            headers=auth_headers,
        )
        assert resp.status_code == 201, f"上传项目失败: {resp.text}"
        project = resp.json()
        project_id = project["id"]
        assert project["status"] == "ready"
        assert project["repo_path"]
        print(f"[2/10] 上传项目 ✅ id={project_id}")

        # ── Step 3: 上传需求文档并触发摄取 ──
        test_doc = (
            "# 邮箱登录需求\n\n"
            "## 用户认证\n\n"
            "1. 用户可以通过邮箱和密码登录系统\n"
            "2. 连续 5 次登录失败后锁定账户 30 分钟\n"
            "3. 登录成功后创建会话\n"
        )
        resp = client.post(
            f"{BFF_URL}/api/v2/projects/{project_id}/ingest",
            files={"file": ("requirements.md", test_doc.encode(), "text/markdown")},
            data={"project_id": project_id},
            headers=auth_headers,
        )
        assert resp.status_code == 200, f"文档摄取失败: {resp.text}"
        ingest_data = resp.json()
        assert len(ingest_data.get("embedding_ids", [])) > 0, ingest_data
        print(f"[3/10] 文档摄取 ✅ embedding_ids={len(ingest_data['embedding_ids'])}")

        # ── Step 4: 创建 Session ──
        resp = client.post(
            f"{BFF_URL}/api/v2/sessions",
            json={
                "project_id": project_id,
                "requirement_text": DEFAULT_REQUIREMENT_TEXT,
                "config": {"depth": "quick"},
            },
            headers=auth_headers,
        )
        assert resp.status_code == 201, f"创建 Session 失败: {resp.text}"
        created = resp.json()
        session_id = created["session_id"]
        assert created["status"] in ("CREATED", "READY")
        assert created["requirement_text"] == DEFAULT_REQUIREMENT_TEXT
        assert created["config"]["depth"] == "quick"
        print(f"[4/10] 创建 Session ✅ id={session_id}")

        # ── Step 5: 启动 Session（不传覆盖值，必须复用创建时配置）──
        resp = client.post(
            f"{BFF_URL}/api/v2/sessions/{session_id}/start",
            json={},
            headers=auth_headers,
        )
        assert resp.status_code == 200, f"启动 Session 失败: {resp.text}"
        started = resp.json()
        assert started["status"] == "RUNNING"
        assert started["requirement_text"] == DEFAULT_REQUIREMENT_TEXT
        assert started["config"]["depth"] == "quick"
        print("[5/10] 启动真实 ReAct Runner ✅")

        # ── Step 6: 有限状态轮询等待完成 ──
        deadline = time.monotonic() + MAX_STATE_WAIT
        session_data = started
        while time.monotonic() < deadline:
            resp = client.get(f"{BFF_URL}/api/v2/sessions/{session_id}", headers=auth_headers)
            assert resp.status_code == 200, resp.text
            session_data = resp.json()
            if session_data["status"] in ("COMPLETED", "FAILED", "ABORTED", "CANCELLED"):
                break
            time.sleep(POLL_INTERVAL)

        assert session_data["status"] == "COMPLETED", session_data
        assert session_data["total_reasoning_steps"] == 3
        assert session_data["total_tool_calls"] == 1
        assert session_data["last_checkpoint_version"] >= 1
        assert session_data["report_data"]["requirement_title"] == "邮箱登录需求分析"
        print(
            "[6/10] Session 完成 ✅ steps=3 tools=1 "
            f"checkpoint={session_data['last_checkpoint_version']}"
        )

        # ── Step 7: 工具事件 / 证据 / 七维 ──
        resp = client.get(f"{BFF_URL}/api/v2/sessions/{session_id}/events", headers=auth_headers)
        assert resp.status_code == 200, resp.text
        events = resp.json()["events"]
        tool_returned = [event for event in events if event["event_type"] == "TOOL_RETURNED"]
        assert tool_returned, "缺少 TOOL_RETURNED 事件"
        assert any(
            event["payload"]["success"] and AUTH_FILE_SENTINEL in event["payload"]["result_preview"]
            for event in tool_returned
        ), "工具成功事件未包含 auth.py sentinel"

        resp = client.get(f"{BFF_URL}/api/v2/sessions/{session_id}/evidence", headers=auth_headers)
        assert resp.status_code == 200, resp.text
        evidence_items = resp.json()["items"]
        assert evidence_items, "证据为空"
        assert any("auth.py" in item["content"] for item in evidence_items), evidence_items

        resp = client.get(
            f"{BFF_URL}/api/v2/sessions/{session_id}/dimensions", headers=auth_headers
        )
        assert resp.status_code == 200, resp.text
        dimensions = resp.json()["dimensions"]
        assert len(dimensions) == 7
        assert all(status == "sufficient" for status in dimensions.values())
        print("[7/10] 工具/证据/七维 ✅")

        # ── Step 8: 生成报告并读取正文 ──
        resp = client.post(
            f"{BFF_URL}/api/v2/reports/generate",
            json={"session_id": session_id},
            headers=auth_headers,
        )
        assert resp.status_code == 202, f"生成报告失败: {resp.text}"
        task_id = resp.json()["task_id"]

        deadline = time.monotonic() + MAX_REPORT_WAIT
        report_status = "pending"
        while time.monotonic() < deadline:
            resp = client.get(f"{BFF_URL}/api/v2/reports/{task_id}/status", headers=auth_headers)
            assert resp.status_code == 200, resp.text
            report_status = resp.json()["status"]
            if report_status in ("completed", "failed"):
                break
            time.sleep(POLL_INTERVAL)

        assert report_status == "completed", resp.text
        resp = client.get(f"{BFF_URL}/api/v2/reports/{task_id}/content", headers=auth_headers)
        assert resp.status_code == 200, resp.text
        report_content = resp.json()["content"]
        assert "邮箱登录需求分析" in report_content
        assert "邮箱登录" in report_content
        assert "的 markdown 报告内容" not in report_content
        print(f"[8/10] 报告正文 ✅ {len(report_content)} chars")

        # ── Step 9: 历史列表按 project_id 过滤 ──
        resp = client.get(
            f"{BFF_URL}/api/v2/sessions?project_id={project_id}",
            headers=auth_headers,
        )
        assert resp.status_code == 200, resp.text
        sessions = resp.json()["sessions"]
        assert any(item["session_id"] == session_id for item in sessions)
        assert all(item["project_id"] == project_id for item in sessions)
        print(f"[9/10] 历史查询 ✅ sessions={len(sessions)}")

        # ── Step 10: Mock 调用记录 ──
        resp = client.get(f"{MOCK_LLM_URL}/__mock__/calls")
        assert resp.status_code == 200, resp.text
        calls = resp.json()
        kinds = {call["kind"] for call in calls["calls"]}
        assert "chat.completion" in kinds, kinds
        # 共享 embedding 契约：/embed 记为 embed（兼容旧 /v1/embeddings 记为 embeddings）
        assert kinds & {"embed", "embeddings"}, kinds
        assert calls["total"] > 0
        print(f"[10/10] Mock 调用 ✅ total={calls['total']} kinds={sorted(kinds)}")

        print("\n" + "=" * 50)
        print("MVP-1 Mock LLM E2E 全链路测试通过!")
        print(f"  项目: {project_name} ({project_id})")
        print(f"  Session: {session_id}")
        print(f"  报告: {len(report_content)} chars")
        print("=" * 50)
