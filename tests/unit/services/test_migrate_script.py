"""scripts/migrate.py 参数与目标 revision 语义测试。"""

from __future__ import annotations

import pytest

from scripts import migrate


def test_both_domains_run_with_separate_revisions(monkeypatch):
    calls: list[tuple[str, str]] = []

    def fake_run(ini, revision, *, env=None):
        calls.append((ini.name, revision))
        return 0

    monkeypatch.setattr(migrate, "run_alembic", fake_run)
    rc = migrate.main(
        ["--main", "--knowledge", "--main-revision", "m1", "--knowledge-revision", "k1"]
    )
    assert rc == 0
    assert calls == [("alembic.ini", "m1"), ("alembic.ini", "k1")]


def test_both_flags_do_not_disable_knowledge(monkeypatch):
    calls: list[tuple[str, str]] = []

    def fake_run(ini, revision, *, env=None):
        calls.append((str(ini), revision))
        return 0

    monkeypatch.setattr(migrate, "run_alembic", fake_run)
    assert migrate.main(["--main", "--knowledge"]) == 0
    assert len(calls) == 2
    assert all(rev == "head" for _, rev in calls)
    assert calls[1][0].endswith("services\\knowledge\\alembic.ini") or calls[1][0].endswith(
        "services/knowledge/alembic.ini"
    )


def test_single_domain_accepts_positional_revision(monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(migrate, "run_alembic", lambda ini, rev, **kw: calls.append(rev) or 0)
    assert migrate.main(["--knowledge", "abc123"]) == 0
    assert calls == ["abc123"]


def test_both_domains_reject_ambiguous_positional_revision(monkeypatch, capsys):
    monkeypatch.setattr(migrate, "run_alembic", lambda *a, **kw: 0)
    with pytest.raises(SystemExit) as exc:
        migrate.main(["--main", "--knowledge", "abc123"])
    assert exc.value.code == 2
    assert "--main-revision" in capsys.readouterr().err


def test_skip_knowledge_conflicts_with_knowledge_flag(capsys):
    with pytest.raises(SystemExit):
        migrate.main(["--skip-knowledge", "--knowledge"])
    assert "--skip-knowledge" in capsys.readouterr().err
