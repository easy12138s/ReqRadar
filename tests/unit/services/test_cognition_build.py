"""认知构建任务 worker 端到端测试（SQLite + 临时 Git 仓库）。"""

from __future__ import annotations

import asyncio
import subprocess
import uuid
from pathlib import Path

from sqlalchemy import func, select

from reqradar.cognition.tasks import create_cognition_build_task
from reqradar.kernel.models import (
    CodeDependency,
    CodeModule,
    CognitionBuildStep,
    CognitionBuildTask,
    GitCommit,
    OperationAuditLog,
    ProjectSource,
    RequirementCodeLink,
)
from services.ingestion.cognition_build import execute_build_task


class _FakeVectorizer:
    model = "fake-embedding"
    signature = "fake-signature"

    def vectorize(self, inputs):
        from reqradar.ingestion.vectorizer import VectorizeResult

        return [VectorizeResult(id=item.id, vector=[0.1, 0.2, 0.3]) for item in inputs]


class _FakeKnowledgeClient:
    service_id = "ingestion-service"

    def __init__(self, requirement_id: str):
        self.requirement_id = requirement_id
        self.recompute_calls = 0
        self.submissions: list[dict] = []

    async def list_nodes(self, principal, *, params=None):
        node_type = (params or {}).get("node_type")
        if node_type == "Requirement":
            return {
                "items": [
                    {
                        "node_id": self.requirement_id,
                        "requirement_key": "REQ-001",
                        "title": "登录服务",
                        "content": "LoginService 需要校验 token 并调用 verify_token",
                        "properties": {"priority": "P1", "module": "auth"},
                        "source": {"origin": "import", "doc_ref": {"raw_context_id": "r", "content_hash": "h"}},
                    }
                ],
                "has_more": False,
            }
        return {"items": [], "has_more": False}

    async def recompute_governance(self, principal, project_id, *, dry_run=False, limit=500):
        self.recompute_calls += 1
        return {"checked": 1, "changed": 0, "dry_run": dry_run}

    async def submit(self, principal, *, project_id, operation_id, items, batch_type="submit_knowledge"):
        self.submissions.append(
            {
                "project_id": project_id,
                "operation_id": operation_id,
                "items": items,
                "batch_type": batch_type,
            }
        )
        return {"status": "pending_review", "batch_id": "b-candidate"}

    async def close(self):
        pass


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True)


def _init_repo(repo: Path) -> str:
    repo.mkdir(parents=True)
    _git(repo, "init")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Tester")
    (repo / "service.py").write_text(
        "def verify_token(token):\n"
        "    return bool(token)\n\n"
        "class LoginService:\n"
        "    def login(self, token):\n"
        "        return verify_token(token)\n",
        encoding="utf-8",
    )
    _git(repo, "add", "service.py")
    _git(repo, "commit", "-m", "init")
    out = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    )
    return out.stdout.strip()


async def test_execute_build_task_runs_all_steps(runtime_pg, seed_project, tmp_path, monkeypatch):
    factory = runtime_pg["async_factory"]
    project_id = await seed_project(factory, name="build-e2e")
    repo = tmp_path / "repo"
    commit = _init_repo(repo)
    monkeypatch.setenv("PROJECT_SOURCE_ROOTS", str(tmp_path))
    monkeypatch.setenv("PROJECT_DATA_DIR", str(tmp_path / "data"))

    async with factory() as session:
        session.add(
            ProjectSource(
                project_id=uuid.UUID(project_id),
                source_key="demo-repo",
                source_type="git",
                location=str(repo),
                pinned_commit=commit,
                branch="master",
                index_git=True,
                is_active=True,
            )
        )
        task = await create_cognition_build_task(
            session,
            project_id=uuid.UUID(project_id),
            actor="tester",
            idempotency_key="build-1",
        )
        await session.commit()
        task_id = str(task.id)

    requirement_id = str(uuid.uuid4())
    client = _FakeKnowledgeClient(requirement_id)
    result = await execute_build_task(
        task_id,
        session_factory=factory,
        vectorizer=_FakeVectorizer(),
        is_postgres=False,
        knowledge_client=client,
    )
    assert result["status"] == "succeeded", result
    assert client.recompute_calls == 1

    async with factory() as session:
        task = await session.get(CognitionBuildTask, uuid.UUID(task_id))
        assert task is not None and task.status == "succeeded"
        steps = list(
            (
                await session.execute(
                    select(CognitionBuildStep).where(CognitionBuildStep.task_id == uuid.UUID(task_id))
                )
            )
            .scalars()
            .all()
        )
        assert {s.step_key for s in steps} == {
            "index_code",
            "ingest_git",
            "build_requirement_code_links",
            "recompute_governance",
            "audit",
        }
        assert all(s.status == "succeeded" for s in steps)

        modules = list(
            (
                await session.execute(
                    select(CodeModule).where(CodeModule.project_id == uuid.UUID(project_id))
                )
            )
            .scalars()
            .all()
        )
        assert modules
        assert all(m.file_path.startswith("demo-repo/") for m in modules)
        assert all(m.content_hash for m in modules)
        dep_rows = list((await session.execute(select(CodeDependency))).scalars().all())
        assert dep_rows
        assert any(dep.dep_type == "call" for dep in dep_rows)
        commits = int(
            (await session.execute(select(func.count()).select_from(GitCommit))).scalar_one()
        )
        assert commits == 1
        links = list((await session.execute(select(RequirementCodeLink))).scalars().all())
        assert links == []
        assert client.submissions
        submitted_items = client.submissions[-1]["items"]
        assert any(
            item["item_type"] == "node" and item["entity_type"] == "CodeSnippet"
            for item in submitted_items
        )
        assert any(
            item["item_type"] == "edge"
            and item["payload"]["to_ref"] == requirement_id
            and item["payload"]["properties"]["relation_basis"] == "rule_candidate_requires_review"
            for item in submitted_items
        )
        source_row = (
            await session.execute(
                select(ProjectSource).where(ProjectSource.project_id == uuid.UUID(project_id))
            )
        ).scalar_one()
        assert source_row.last_indexed_commit == commit
        assert source_row.last_indexed_at is not None
        audits = list(
            (await session.execute(select(OperationAuditLog))).scalars().all()
        )
        assert any(a.action == "cognition_build_completed" for a in audits)


async def test_multi_source_build_does_not_stale_other_sources(
    runtime_pg, seed_project, tmp_path, monkeypatch
):
    factory = runtime_pg["async_factory"]
    project_id = await seed_project(factory, name="build-multi")
    repo_a = tmp_path / "repo-a"
    repo_b = tmp_path / "repo-b"
    commit_a = _init_repo(repo_a)
    commit_b = _init_repo(repo_b)
    monkeypatch.setenv("PROJECT_SOURCE_ROOTS", str(tmp_path))
    monkeypatch.setenv("PROJECT_DATA_DIR", str(tmp_path / "data"))

    async with factory() as session:
        session.add_all(
            [
                ProjectSource(
                    project_id=uuid.UUID(project_id),
                    source_key="repo-a",
                    source_type="git",
                    location=str(repo_a),
                    pinned_commit=commit_a,
                    index_git=False,
                    is_active=True,
                ),
                ProjectSource(
                    project_id=uuid.UUID(project_id),
                    source_key="repo-b",
                    source_type="git",
                    location=str(repo_b),
                    pinned_commit=commit_b,
                    index_git=False,
                    is_active=True,
                ),
            ]
        )
        task = await create_cognition_build_task(
            session,
            project_id=uuid.UUID(project_id),
            actor="tester",
            idempotency_key="build-multi",
        )
        await session.commit()
        task_id = str(task.id)

    result = await execute_build_task(
        task_id,
        session_factory=factory,
        vectorizer=_FakeVectorizer(),
        is_postgres=False,
        knowledge_client=_FakeKnowledgeClient(str(uuid.uuid4())),
    )
    assert result["status"] == "succeeded", result
    async with factory() as session:
        rows = list(
            (
                await session.execute(
                    select(CodeModule).where(CodeModule.project_id == uuid.UUID(project_id))
                )
            )
            .scalars()
            .all()
        )
    assert rows
    assert {m.file_path.split("/", 1)[0] for m in rows} == {"repo-a", "repo-b"}
    assert all(not m.is_stale for m in rows)
    assert len({m.source_id for m in rows}) == 2


class _NoVectorizer:
    model = "fake-embedding"
    signature = "fake-signature"

    def vectorize(self, inputs):
        raise AssertionError("embed_code=false 时不应调用代码向量化")


async def test_build_task_can_defer_code_embeddings(
    runtime_pg, seed_project, tmp_path, monkeypatch
):
    factory = runtime_pg["async_factory"]
    project_id = await seed_project(factory, name="build-no-embed")
    repo = tmp_path / "repo"
    commit = _init_repo(repo)
    monkeypatch.setenv("PROJECT_SOURCE_ROOTS", str(tmp_path))
    monkeypatch.setenv("PROJECT_DATA_DIR", str(tmp_path / "data"))
    async with factory() as session:
        session.add(
            ProjectSource(
                project_id=uuid.UUID(project_id),
                source_key="demo-repo",
                source_type="git",
                location=str(repo),
                pinned_commit=commit,
                index_git=False,
                is_active=True,
            )
        )
        task = await create_cognition_build_task(
            session,
            project_id=uuid.UUID(project_id),
            actor="tester",
            options={"embed_code": False},
            idempotency_key="build-no-embed",
        )
        await session.commit()
        task_id = str(task.id)

    result = await execute_build_task(
        task_id,
        session_factory=factory,
        vectorizer=_NoVectorizer(),
        is_postgres=False,
        knowledge_client=_FakeKnowledgeClient(str(uuid.uuid4())),
    )
    assert result["status"] == "succeeded", result
    async with factory() as session:
        modules = list(
            (
                await session.execute(
                    select(CodeModule).where(CodeModule.project_id == uuid.UUID(project_id))
                )
            )
            .scalars()
            .all()
        )
    assert modules
    assert all(m.embedding is None for m in modules)


async def test_long_step_honors_cancellation_and_releases_lease(
    runtime_pg, seed_project, monkeypatch
):
    from services.ingestion import cognition_build as cb

    factory = runtime_pg["async_factory"]
    project_id = await seed_project(factory, name="build-cancel")
    async with factory() as session:
        task = await create_cognition_build_task(
            session,
            project_id=uuid.UUID(project_id),
            actor="tester",
            idempotency_key="build-cancel",
        )
        await session.commit()
        task_id = str(task.id)

    started = asyncio.Event()
    cancelled = False

    async def fake_step(*_args, **_kwargs):
        nonlocal cancelled
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled = True
            raise

    monkeypatch.setattr(cb, "_step_index_code", fake_step)
    monkeypatch.setattr(cb, "HEARTBEAT_INTERVAL_SECONDS", 0.05)

    runner = asyncio.create_task(
        execute_build_task(
            task_id,
            session_factory=factory,
            vectorizer=_NoVectorizer(),
            is_postgres=False,
            knowledge_client=_FakeKnowledgeClient(str(uuid.uuid4())),
        )
    )
    await asyncio.wait_for(started.wait(), timeout=2)
    async with factory() as session:
        db_task = await session.get(CognitionBuildTask, uuid.UUID(task_id))
        assert db_task is not None
        db_task.status = "cancelled"
        db_task.lease_owner = None
        db_task.lease_expires_at = None
        await session.commit()
    result = await asyncio.wait_for(runner, timeout=2)
    assert result["status"] == "cancelled"
    assert cancelled is True
    async with factory() as session:
        db_task = await session.get(CognitionBuildTask, uuid.UUID(task_id))
        assert db_task is not None
        assert db_task.status == "cancelled"
        assert db_task.lease_owner is None
        step = (
            await session.execute(
                select(CognitionBuildStep).where(
                    CognitionBuildStep.task_id == uuid.UUID(task_id),
                    CognitionBuildStep.step_key == "index_code",
                )
            )
        ).scalar_one()
        assert step.status == "cancelled"


async def test_heartbeat_renews_lease_for_long_running_step(
    runtime_pg, seed_project, monkeypatch
):
    from datetime import UTC, datetime, timedelta

    from services.ingestion import cognition_build as cb

    factory = runtime_pg["async_factory"]
    project_id = await seed_project(factory, name="build-heartbeat")
    async with factory() as session:
        task = await create_cognition_build_task(
            session,
            project_id=uuid.UUID(project_id),
            actor="tester",
            idempotency_key="build-heartbeat",
        )
        await session.commit()
        task_id = str(task.id)

    started = asyncio.Event()
    release = asyncio.Event()

    async def fake_step(*_args, **_kwargs):
        started.set()
        await release.wait()
        return {}, [], 0, 0

    monkeypatch.setattr(cb, "_step_index_code", fake_step)
    monkeypatch.setattr(cb, "HEARTBEAT_INTERVAL_SECONDS", 0.05)

    runner = asyncio.create_task(
        execute_build_task(
            task_id,
            session_factory=factory,
            vectorizer=_NoVectorizer(),
            is_postgres=False,
            knowledge_client=_FakeKnowledgeClient(str(uuid.uuid4())),
        )
    )
    await asyncio.wait_for(started.wait(), timeout=2)
    expired_at = datetime.now(UTC) - timedelta(seconds=10)
    async with factory() as session:
        db_task = await session.get(CognitionBuildTask, uuid.UUID(task_id))
        assert db_task is not None
        db_task.lease_expires_at = expired_at
        await session.commit()
    await asyncio.sleep(0.2)
    async with factory() as session:
        db_task = await session.get(CognitionBuildTask, uuid.UUID(task_id))
        assert db_task is not None
        assert db_task.lease_expires_at is not None
        expires_at = db_task.lease_expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        assert expires_at > datetime.now(UTC)
    release.set()
    result = await asyncio.wait_for(runner, timeout=5)
    assert result["status"] == "succeeded", result


async def test_lost_lease_owner_failure_does_not_overwrite_new_owner(
    runtime_pg, seed_project, monkeypatch
):
    from reqradar.kernel.models import Project
    from services.ingestion import cognition_build as cb

    factory = runtime_pg["async_factory"]
    project_id = await seed_project(factory, name="build-lost-lease")
    async with factory() as session:
        task = await create_cognition_build_task(
            session,
            project_id=uuid.UUID(project_id),
            actor="tester",
            idempotency_key="build-lost-lease",
        )
        await session.commit()
        task_id = str(task.id)

    started = asyncio.Event()
    proceed = asyncio.Event()

    async def fake_step(*_args, **_kwargs):
        started.set()
        await proceed.wait()
        raise RuntimeError("old worker failed after takeover")

    monkeypatch.setattr(cb, "_step_index_code", fake_step)
    monkeypatch.setattr(cb, "HEARTBEAT_INTERVAL_SECONDS", 30)

    runner = asyncio.create_task(
        execute_build_task(
            task_id,
            session_factory=factory,
            vectorizer=_NoVectorizer(),
            is_postgres=False,
            knowledge_client=_FakeKnowledgeClient(str(uuid.uuid4())),
        )
    )
    await asyncio.wait_for(started.wait(), timeout=2)
    async with factory() as session:
        db_task = await session.get(CognitionBuildTask, uuid.UUID(task_id))
        assert db_task is not None
        db_task.lease_owner = "new-worker-owner"
        await session.commit()
    proceed.set()
    result = await asyncio.wait_for(runner, timeout=3)
    assert result["status"] == "lost_lease"

    async with factory() as session:
        db_task = await session.get(CognitionBuildTask, uuid.UUID(task_id))
        assert db_task is not None
        assert db_task.status == "running"
        assert db_task.lease_owner == "new-worker-owner"
        assert db_task.error is None
        project = await session.get(Project, uuid.UUID(project_id))
        assert project is not None and project.status == "ready"
        step = (
            await session.execute(
                select(CognitionBuildStep).where(
                    CognitionBuildStep.task_id == uuid.UUID(task_id),
                    CognitionBuildStep.step_key == "index_code",
                )
            )
        ).scalar_one()
        assert step.status == "running"


async def test_cancelled_task_failure_does_not_overwrite_cancelled_state(
    runtime_pg, seed_project, monkeypatch
):
    from reqradar.kernel.models import Project
    from services.ingestion import cognition_build as cb

    factory = runtime_pg["async_factory"]
    project_id = await seed_project(factory, name="build-cancel-race")
    async with factory() as session:
        task = await create_cognition_build_task(
            session,
            project_id=uuid.UUID(project_id),
            actor="tester",
            idempotency_key="build-cancel-race",
        )
        await session.commit()
        task_id = str(task.id)

    started = asyncio.Event()
    proceed = asyncio.Event()

    async def fake_step(*_args, **_kwargs):
        started.set()
        await proceed.wait()
        raise RuntimeError("old worker failed after cancellation")

    monkeypatch.setattr(cb, "_step_index_code", fake_step)
    monkeypatch.setattr(cb, "HEARTBEAT_INTERVAL_SECONDS", 30)

    runner = asyncio.create_task(
        execute_build_task(
            task_id,
            session_factory=factory,
            vectorizer=_NoVectorizer(),
            is_postgres=False,
            knowledge_client=_FakeKnowledgeClient(str(uuid.uuid4())),
        )
    )
    await asyncio.wait_for(started.wait(), timeout=2)
    async with factory() as session:
        db_task = await session.get(CognitionBuildTask, uuid.UUID(task_id))
        assert db_task is not None
        db_task.status = "cancelled"
        db_task.lease_owner = None
        db_task.lease_expires_at = None
        await session.commit()
    proceed.set()
    result = await asyncio.wait_for(runner, timeout=3)
    assert result["status"] == "cancelled"
    async with factory() as session:
        db_task = await session.get(CognitionBuildTask, uuid.UUID(task_id))
        assert db_task is not None
        assert db_task.status == "cancelled"
        assert db_task.error is None
        project = await session.get(Project, uuid.UUID(project_id))
        assert project is not None and project.status == "ready"


async def test_outer_cancel_waits_for_handler_cleanup(
    runtime_pg, seed_project, monkeypatch
):
    from services.ingestion import cognition_build as cb

    factory = runtime_pg["async_factory"]
    project_id = await seed_project(factory, name="build-outer-cancel")
    async with factory() as session:
        task = await create_cognition_build_task(
            session,
            project_id=uuid.UUID(project_id),
            actor="tester",
            idempotency_key="build-outer-cancel",
        )
        await session.commit()
        task_id = str(task.id)

    started = asyncio.Event()
    cleanup_done = False

    async def fake_step(*_args, **_kwargs):
        nonlocal cleanup_done
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            await asyncio.sleep(0.05)
            cleanup_done = True
            raise

    monkeypatch.setattr(cb, "_step_index_code", fake_step)
    monkeypatch.setattr(cb, "HEARTBEAT_INTERVAL_SECONDS", 0.05)

    runner = asyncio.create_task(
        execute_build_task(
            task_id,
            session_factory=factory,
            vectorizer=_NoVectorizer(),
            is_postgres=False,
            knowledge_client=_FakeKnowledgeClient(str(uuid.uuid4())),
        )
    )
    await asyncio.wait_for(started.wait(), timeout=2)
    runner.cancel()
    try:
        await runner
    except asyncio.CancelledError:
        pass
    assert cleanup_done is True


async def test_outer_cancel_wins_over_heartbeat_abort(runtime_pg, seed_project):
    import uuid as _uuid
    from datetime import UTC, datetime, timedelta

    from services.ingestion import cognition_build as cb

    factory = runtime_pg["async_factory"]
    project_id = await seed_project(factory, name="build-cancel-race2")
    task_id = _uuid.uuid4()
    async with factory() as session:
        task = await create_cognition_build_task(
            session,
            project_id=uuid.UUID(project_id),
            actor="tester",
            idempotency_key="build-cancel-race2",
        )
        task_id = task.id
        task.status = "running"
        task.lease_owner = "worker-owner"
        task.lease_expires_at = datetime.now(UTC) + timedelta(seconds=60)
        await session.commit()

    started = asyncio.Event()
    cleanup_started = asyncio.Event()

    async def handler():
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cleanup_started.set()
            await asyncio.sleep(0.05)
            raise

    runner = asyncio.create_task(
        cb._run_handler_with_heartbeat(
            handler,
            task_id=task_id,
            lease_owner="worker-owner",
            session_factory=factory,
            interval_seconds=0.02,
        )
    )
    await asyncio.wait_for(started.wait(), timeout=2)
    async with factory() as session:
        db_task = await session.get(CognitionBuildTask, task_id)
        assert db_task is not None
        db_task.status = "cancelled"
        db_task.lease_owner = None
        await session.commit()
    await asyncio.wait_for(cleanup_started.wait(), timeout=2)
    runner.cancel()
    try:
        await asyncio.wait_for(runner, timeout=2)
    except asyncio.CancelledError:
        pass
    else:
        raise AssertionError("outer cancellation must propagate even when heartbeat aborted")


async def test_materialized_source_scope_cleans_up_after_cancellation(
    tmp_path, monkeypatch
):
    import threading
    import time

    from services.ingestion import cognition_build as cb

    started = threading.Event()
    cleaned: list[dict] = []

    def fake_materialize(**kwargs):
        started.set()
        time.sleep(0.15)
        return {"_temp_root": str(tmp_path / "temp"), "work_dir": str(tmp_path / "work")}

    def fake_cleanup(materialized):
        cleaned.append(materialized)

    monkeypatch.setattr(cb, "materialize_source", fake_materialize)
    monkeypatch.setattr(cb, "cleanup_source_tree", fake_cleanup)

    async def runner():
        async with cb._materialized_source_scope(
            source_key="demo",
            source_type="local",
            location="/tmp/demo",
            work_root=tmp_path,
        ):
            await asyncio.Event().wait()

    task = asyncio.create_task(runner())
    await asyncio.wait_for(asyncio.to_thread(started.wait, 2), timeout=3)
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    await asyncio.sleep(0.35)
    assert len(cleaned) == 1
