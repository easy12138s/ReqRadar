"""v1.3 领域模型/状态机/服务测试（SQLite）。"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from reqradar.cognitive_rt.domain import conversation as conv_service
from reqradar.cognitive_rt.domain import run as run_service
from reqradar.cognitive_rt.domain import session as session_service
from reqradar.cognitive_rt.domain.audit import idempotent
from reqradar.cognitive_rt.domain.enums import (
    AnalysisSessionStatus as SS,
    ConversationStatus,
    RunStatus,
    RunType,
)
from reqradar.cognitive_rt.domain.models import Conversation, Message, Run, SessionInput
from reqradar.cognitive_rt.domain.state_machines import (
    SESSION_TRANSITIONS,
    StateTransitionError,
    assert_transition,
)


async def _mk(runtime_pg, seed_project, **kwargs):
    project_id = await seed_project(runtime_pg["async_factory"])
    async with runtime_pg["async_factory"]() as db:
        data = await session_service.create_session(
            db, project_id=project_id, user_id="00000000-0000-0000-0000-000000000001", **kwargs
        )
        await db.commit()
    return project_id, data


async def test_session_state_machine_and_source_reference(runtime_pg, seed_project):
    _, s1 = await _mk(runtime_pg, seed_project, title="S1")
    assert s1["status"] == "ACTIVE"
    project_id = s1["project_id"]
    async with runtime_pg["async_factory"]() as db:
        s2 = await session_service.create_session(
            db,
            project_id=project_id,
            user_id=s1["user_id"],
            source_session_id=s1["session_id"],
            source_artifact_revision_id="11111111-1111-1111-1111-111111111111",
        )
        await db.commit()
    assert s2["source_session_id"] == s1["session_id"]
    assert s2["status"] == "ACTIVE"
    assert s2["session_id"] != s1["session_id"]

    # 合法 ACTIVE→REVIEWABLE→ACTIVE
    async with runtime_pg["async_factory"]() as db:
        r = await session_service.transition_session(db, s1["session_id"], SS.REVIEWABLE)
        acc = await session_service.transition_session(db, s1["session_id"], SS.ACTIVE)
        await db.commit()
    assert r["status"] == "REVIEWABLE" and acc["status"] == "ACTIVE"

    # COMPLETED 后禁止回退
    async with runtime_pg["async_factory"]() as db:
        await session_service.transition_session(db, s1["session_id"], SS.FINALIZING)
        await session_service.transition_session(db, s1["session_id"], SS.COMPLETED)
        await db.commit()
        with pytest.raises(StateTransitionError):
            await session_service.transition_session(db, s1["session_id"], SS.ACTIVE)
        with pytest.raises(StateTransitionError) as exc:
            session_service.ensure_session_writable(await session_service.get_session_row(db, s1["session_id"]))
        assert exc.value.code == "SESSION_READ_ONLY"  # type: ignore[attr-defined]


async def test_conversation_one_to_one_and_message_sequence(runtime_pg, seed_project):
    project_id, s = await _mk(runtime_pg, seed_project)
    async with runtime_pg["async_factory"]() as db:
        with pytest.raises(conv_service.ConversationError):
            await conv_service.create_conversation(db, s["session_id"], project_id)
        conv = await conv_service.get_conversation_by_session(db, s["session_id"])
        assert conv.status == "OPEN"
        sess = await session_service.get_session_row(db, s["session_id"])
        m1 = await conv_service.append_message(
            db, session=sess, conversation=conv, role="user", content="hi", idempotency_key="m-1"
        )
        m1b = await conv_service.append_message(
            db, session=sess, conversation=conv, role="user", content="hi", idempotency_key="m-1"
        )
        m2 = await conv_service.append_message(db, session=sess, conversation=conv, role="assistant", content="yo")
        await db.commit()
    assert m1["id"] == m1b["id"] and m1["sequence"] == 1 and m2["sequence"] == 2
    async with runtime_pg["async_factory"]() as db:
        rows = (await db.execute(select(Message).where(Message.conversation_id == conv.id))).scalars().all()
        assert len(rows) == 2


async def test_completed_session_rejects_writes(runtime_pg, seed_project):
    _, s = await _mk(runtime_pg, seed_project)
    async with runtime_pg["async_factory"]() as db:
        await session_service.transition_session(db, s["session_id"], SS.REVIEWABLE)
        await session_service.transition_session(db, s["session_id"], SS.FINALIZING)
        await session_service.transition_session(db, s["session_id"], SS.COMPLETED)
        await db.commit()
        sess = await session_service.get_session_row(db, s["session_id"])
        conv = await conv_service.get_conversation_by_session(db, s["session_id"])
        with pytest.raises(StateTransitionError):
            await conv_service.append_message(db, session=sess, conversation=conv, role="user", content="x")
        with pytest.raises(StateTransitionError):
            await run_service.create_run(db, session_id=s["session_id"], run_type=RunType.FULL_ANALYSIS)
        with pytest.raises(StateTransitionError):
            await conv_service.save_session_input(db, session=sess, content="x")


async def test_single_active_run_and_budget_defaults(runtime_pg, seed_project):
    _, s = await _mk(runtime_pg, seed_project)
    async with runtime_pg["async_factory"]() as db:
        r1 = await run_service.create_run(
            db, session_id=s["session_id"], run_type=RunType.FULL_ANALYSIS, idempotency_key="r1"
        )
        assert r1["budget"]["max_rounds"] == 30
        with pytest.raises(run_service.ActiveRunExistsError):
            await run_service.create_run(db, session_id=s["session_id"], run_type=RunType.INCREMENTAL_EXPLORATION)
        await db.commit()
    # 结束 r1 后才能创建增量 Run，默认 12 轮
    async with runtime_pg["async_factory"]() as db:
        await run_service.cancel_run(db, r1["id"])
        r_inc = await run_service.create_run(
            db, session_id=s["session_id"], run_type=RunType.INCREMENTAL_EXPLORATION
        )
        assert r_inc["budget"]["max_rounds"] == 12
        await db.commit()
    _, s2 = await _mk(runtime_pg, seed_project)
    async with runtime_pg["async_factory"]() as db:
        r_p = await run_service.create_run(db, session_id=s2["session_id"], run_type=RunType.PLAN_GENERATION)
        assert r_p["budget"]["max_rounds"] == 12
        await db.commit()


async def test_cancel_run_preserves_state(runtime_pg, seed_project):
    _, s = await _mk(runtime_pg, seed_project)
    async with runtime_pg["async_factory"]() as db:
        r = await run_service.create_run(db, session_id=s["session_id"], run_type=RunType.FULL_ANALYSIS)
        await run_service.claim_run(db, r["id"], owner="worker-1")
        cancelled = await run_service.cancel_run(db, r["id"])
        await db.commit()
    assert cancelled["status"] == "CANCELLED"
    assert cancelled["termination_reason"] == "USER_CANCELLED"


async def test_input_snapshot_immutable(runtime_pg, seed_project):
    project_id = await seed_project(runtime_pg["async_factory"])
    inputs = [{"kind": "published", "release_id": 2, "selected_chunks": [{"chunk_id": "c1", "content": "v2"}]}]
    async with runtime_pg["async_factory"]() as db:
        s = await session_service.create_session(
            db, project_id=project_id, user_id="00000000-0000-0000-0000-000000000001",
            input_snapshot={"requirement_inputs": inputs, "analysis_focus": "focus", "depth": "deep"},
        )
        await db.commit()
    inputs[0]["selected_chunks"][0]["content"] = "mutated"
    assert s["input_snapshot"]["requirement_inputs"][0]["selected_chunks"][0]["content"] == "v2"
    async with runtime_pg["async_factory"]() as db:
        row = await session_service.get_session_row(db, s["session_id"])
        assert row.config["input_snapshot"]["requirement_inputs"][0]["selected_chunks"][0]["content"] == "v2"


async def test_idempotency_key_returns_first_result(runtime_pg):
    async with runtime_pg["async_factory"]() as db:
        calls = {"n": 0}

        async def action():
            calls["n"] += 1
            return {"value": calls["n"]}

        a, replayed_a = await idempotent(db, scope="t", key="k", payload={"x": 1}, action=action)
        b, replayed_b = await idempotent(db, scope="t", key="k", payload={"x": 1}, action=action)
        await db.commit()
        assert a == b == {"value": 1}
        assert calls["n"] == 1 and replayed_a is False and replayed_b is True
        with pytest.raises(Exception):
            await idempotent(db, scope="t", key="k", payload={"x": 2}, action=action)
