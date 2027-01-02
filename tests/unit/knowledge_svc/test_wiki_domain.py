"""Project Wiki 领域单测（SQLite schema_translate_map；不依赖向量/embedding）。"""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from reqradar.knowledge_svc.db.base import Base
import reqradar.knowledge_svc.wiki.models  # noqa: F401
from reqradar.knowledge_svc.wiki import service as wiki_service


@pytest.fixture
async def wiki_db(tmp_path):
    db_path = tmp_path / "wiki.db"
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{db_path}",
        execution_options={"schema_translate_map": {"knowledge": None}},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    await engine.dispose()


async def test_project_wiki_fingerprint_dedup_and_conflict(wiki_db):
    project = "11111111-1111-1111-1111-111111111111"
    async with wiki_db() as db:
        a = await wiki_service.upsert_project_wiki_entry(
            db, project_id=project, section="domain", key="rule-1", content="同一业务规则  Rule",
            memory_type="FACT", source_refs=[{"session_id": "s1"}],
        )
        b = await wiki_service.upsert_project_wiki_entry(
            db, project_id=project, section="domain", key="rule-1b", content="同一业务规则 rule",
            memory_type="FACT", source_refs=[{"session_id": "s2"}],
        )
        c = await wiki_service.upsert_project_wiki_entry(
            db, project_id=project, section="domain", key="rule-2", content="相似但不同的规则：另一条",
            memory_type="ASSUMPTION", status="ACTIVE", source_refs=[{"session_id": "s3"}],
        )
        d = await wiki_service.upsert_project_wiki_entry(
            db, project_id=project, section="domain", key="rule-3", content="与规则一冲突的内容",
            memory_type="FINDING", conflicts_with=[a["id"]],
        )
        await db.commit()
    assert a["deduplicated"] is False and b["deduplicated"] is True and b["id"] == a["id"]
    assert len(b["source_refs"]) == 2
    assert c["unverified"] is True
    assert d["conflict"] is True and d["status"] == "CONFLICTED"


async def test_project_wiki_filter_search_and_status_policy(wiki_db):
    project = "22222222-2222-2222-2222-222222222222"
    async with wiki_db() as db:
        active = await wiki_service.upsert_project_wiki_entry(
            db, project_id=project, section="auth", key="k1", content="登录需要限流",
            memory_type="DECISION", status="ACTIVE", confidence=0.9,
        )
        await wiki_service.create_project_wiki_revision(
            db, active["id"], {"status": "SUPERSEDED"}
        )
        conflict = await wiki_service.upsert_project_wiki_entry(
            db, project_id=project, section="auth", key="k2", content="登录无需限流",
            memory_type="FACT", status="CONFLICTED", confidence=0.4,
        )
        await db.commit()
        default_hits = await wiki_service.search_project_wiki(db, project_id=project, keyword="登录")
        assert [h["id"] for h in default_hits] == [conflict["id"]]
        assert default_hits[0]["conflict"] is True
        history = await wiki_service.search_project_wiki(
            db, project_id=project, keyword="登录", include_history=True
        )
        assert {h["id"] for h in history} == {active["id"], conflict["id"]}
        by_type = await wiki_service.search_project_wiki(
            db, project_id=project, memory_type="DECISION", include_history=True
        )
        assert [h["id"] for h in by_type] == [active["id"]]


async def test_nomination_dedup_and_sources(wiki_db):
    project = "33333333-3333-3333-3333-333333333333"
    async with wiki_db() as db:
        n1 = await wiki_service.create_nomination(
            db, project_id=project, title="规则", content="规则 A 必须校验 token",
            knowledge_type="constraint", source_type="AGENT", session_id="s1", actor="agent",
        )
        n2 = await wiki_service.create_nomination(
            db, project_id=project, title="规则", content="规则 a 必须校验 token",
            knowledge_type="constraint", source_type="USER", session_id="s2", actor="u1",
        )
        n3 = await wiki_service.create_nomination(
            db, project_id=project, title="规则2", content="相近但不同：规则 B 必须校验 token",
            knowledge_type="constraint", source_type="USER", session_id="s2", actor="u1",
        )
        await db.commit()
    assert n1["id"] == n2["id"] and n2["deduplicated"] is True
    assert {s["source_type"] for s in n2["sources"]} == {"AGENT", "USER"}
    assert n3["id"] != n1["id"]


async def test_consumption_count_does_not_touch_confidence(wiki_db):
    project = "44444444-4444-4444-4444-444444444444"
    async with wiki_db() as db:
        r1 = await wiki_service.record_knowledge_consumption(
            db, knowledge_id="k1", project_id=project, session_id="s1", run_id="r1"
        )
        r2 = await wiki_service.record_knowledge_consumption(
            db, knowledge_id="k1", project_id=project, session_id="s1", run_id="r1"
        )
        await db.commit()
    assert r1["id"] == r2["id"] and r2["reference_count"] == 2


async def test_v13_analysis_router_cross_project_and_readonly_policy(wiki_db, monkeypatch):
    from uuid import UUID

    import importlib

    from reqradar.knowledge_svc.config import get_settings

    monkeypatch.setenv(
        "KNOWLEDGE_DATABASE_URL",
        "postgresql+psycopg_async://reqradar:reqradar_dev@localhost:5432/reqradar",
    )
    get_settings.cache_clear()

    from reqradar.knowledge_svc.application.principal import AuthorizationPolicy, PrincipalContext
    from reqradar.knowledge_svc.errors import ForbiddenError

    routes = importlib.import_module("services.knowledge.api.analysis_router")

    project_a = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
    project_b = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
    async with wiki_db() as db:
        entry_b = await wiki_service.upsert_project_wiki_entry(
            db, project_id=project_b, section="s", key="k", content="B_SECRET",
            memory_type="FACT", status="ACTIVE",
        )
        nom_b = await wiki_service.create_nomination(
            db, project_id=project_b, title="B", content="B nomination",
            knowledge_type="constraint", source_type="USER", actor="u-admin",
        )
        await db.commit()
        viewer_a = PrincipalContext(
            actor_id="viewer-a", role="viewer", project_scope=frozenset({UUID(project_a)}), read_only=True
        )
        policy = AuthorizationPolicy()
        with pytest.raises(ForbiddenError):
            await routes.wiki_revisions(
                entry_id=entry_b["id"], project_id=project_a, principal=viewer_a, policy=policy, db=db
            )
        with pytest.raises(ForbiddenError):
            await routes.submit_nomination(
                nomination_id=nom_b["id"],
                body=routes.NominationSubmitRequest(), principal=viewer_a, policy=policy, db=db,
            )
        with pytest.raises(ForbiddenError):
            await routes.update_nomination_processing(
                nomination_id=nom_b["id"],
                body=routes.NominationProcessingRequest(stage="approval", status="succeeded"),
                principal=viewer_a, policy=policy, db=db,
            )
        # 项目 B 数据未被修改
        row = await db.get(wiki_service.KnowledgeNomination, UUID(nom_b["id"]))
        assert row.status == "pending"
