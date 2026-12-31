"""principal 签名协议与无 principal/跨项目拒绝测试。"""

from __future__ import annotations

import time

import pytest
from fastapi import HTTPException

from reqradar.cognitive_rt.domain.principal import (
    PrincipalError,
    require_principal_from_headers,
    sign_principal,
)


def test_principal_sign_verify_and_reject_missing(monkeypatch):
    monkeypatch.setenv("PRINCIPAL_SIGNING_KEY", "test-signing-key")
    headers = sign_principal(
        user_id="u1", project_id="p1", roles=["owner"], request_id="r1", method="POST", path="/x"
    )
    p = require_principal_from_headers(headers, method="POST", path="/x", write=True)
    assert p.user_id == "u1" and p.project_id == "p1" and p.can_write()

    with pytest.raises(PrincipalError) as exc:
        require_principal_from_headers({}, method="POST", path="/x", write=True)
    assert exc.value.code == "PRINCIPAL_REQUIRED"

    tampered = {**headers, "X-Principal-Project-Id": "p2"}
    with pytest.raises(PrincipalError) as exc:
        require_principal_from_headers(tampered, method="POST", path="/x", write=True)
    assert exc.value.code == "PRINCIPAL_INVALID"

    expired = sign_principal(
        user_id="u1", project_id="p1", roles=["owner"], method="POST", path="/x",
        timestamp=int(time.time()) - 1000,
    )
    with pytest.raises(PrincipalError) as exc:
        require_principal_from_headers(expired, method="POST", path="/x", write=True)
    assert exc.value.code == "PRINCIPAL_EXPIRED"


def test_principal_role_and_cross_project_enforcement(monkeypatch):
    monkeypatch.setenv("PRINCIPAL_SIGNING_KEY", "test-signing-key")
    viewer = require_principal_from_headers(
        sign_principal(user_id="u1", project_id="p1", roles=["viewer"]), write=False
    )
    with pytest.raises(PrincipalError) as exc:
        require_principal_from_headers(
            sign_principal(user_id="u1", project_id="p1", roles=["viewer"]), write=True
        )
    assert exc.value.code == "READ_ONLY"
    with pytest.raises(PrincipalError) as exc2:
        viewer.ensure_project("p2", write=False)
    assert exc2.value.code == "PROJECT_FORBIDDEN"
    dev = require_principal_from_headers(
        sign_principal(user_id="u1", project_id="p1", roles=["dev"]), write=True
    )
    dev.ensure_project("p1", write=True)
    with pytest.raises(PrincipalError):
        dev.ensure_project("p2", write=True)
