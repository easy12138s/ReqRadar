"""内部服务级可信 Principal 鉴权测试（伪造/篡改/过期/跨服务）。"""

from __future__ import annotations

import time
import uuid

import pytest

from reqradar.knowledge_svc.application.internal_auth import (
    HEADER_PRINCIPAL,
    HEADER_SERVICE,
    HEADER_SIGNATURE,
    HEADER_TIMESTAMP,
    build_signed_headers,
    decode_principal_token,
    issue_principal_token,
    resolve_service_credential,
    sign_json_request,
    verify_internal_request,
)
from reqradar.knowledge_svc.application.principal import PrincipalContext
from reqradar.knowledge_svc.config import Settings
from reqradar.knowledge_svc.errors import UnauthorizedError


@pytest.fixture()
def settings() -> Settings:
    return Settings(
        KNOWLEDGE_SERVICE_CREDENTIALS={
            "api-service": "api-secret",
            "cognitive-rt": "cog-secret",
            "integration-service": "int-secret",
        },
        KNOWLEDGE_TRUSTED_SERVICES=[
            "api-service",
            "cognitive-rt",
            "integration-service",
        ],
        PRINCIPAL_TOKEN_TTL_SECONDS=120,
        INTERNAL_SIGNATURE_TOLERANCE_SECONDS=300,
    )


def _principal(service: str = "api-service", **kwargs) -> PrincipalContext:
    return PrincipalContext(
        actor_id="user-1",
        role="pm",
        project_scope=frozenset({uuid.uuid4()}),
        display_name="Alice",
        caller_service=service,
        **kwargs,
    )


def _headers(
    principal,
    settings,
    method="POST",
    path="/internal/v2/knowledge/submit",
    query="",
    body=b"{}",
    now=None,
):
    return build_signed_headers(
        principal,
        method=method,
        path=path,
        query=query,
        body=body,
        settings=settings,
        now=now,
    )


def _verify(
    headers,
    settings,
    method="POST",
    path="/internal/v2/knowledge/submit",
    query="",
    body=b"{}",
    now=None,
):
    return verify_internal_request(
        method=method,
        path=path,
        query=query,
        headers=headers,
        body=body,
        settings=settings,
        now=now,
    )


def test_valid_signed_request_roundtrip(settings):
    p = _principal()
    headers = _headers(p, settings)
    out = _verify(headers, settings)
    assert out.actor_id == "user-1"
    assert out.role == "pm"
    assert out.project_scope == p.project_scope
    assert out.caller_service == "api-service"
    assert out.display_name == "Alice"


def test_bare_principal_headers_rejected(settings):
    headers = {
        "X-Principal-User-Id": "user-1",
        "X-Principal-Role": "admin",
        "X-Principal-Project-Scope": "*",
        "X-User-Id": "user-1",
    }
    with pytest.raises(UnauthorizedError):
        _verify(headers, settings)


def test_missing_signature_rejected(settings):
    p = _principal()
    headers = _headers(p, settings)
    headers.pop(HEADER_SIGNATURE)
    with pytest.raises(UnauthorizedError):
        _verify(headers, settings)


def test_forged_service_signature_rejected(settings):
    p = _principal()
    headers = _headers(p, settings)
    headers[HEADER_SIGNATURE] = "0" * 64
    with pytest.raises(UnauthorizedError):
        _verify(headers, settings)


def test_tampered_body_rejected(settings):
    p = _principal()
    headers = _headers(p, settings, body=b'{"a":1}')
    with pytest.raises(UnauthorizedError):
        _verify(headers, settings, body=b'{"a":2}')


def test_tampered_query_rejected(settings):
    p = _principal()
    headers = _headers(p, settings, query="project_id=1")
    with pytest.raises(UnauthorizedError):
        _verify(headers, settings, query="project_id=2")


def test_untrusted_caller_rejected(settings):
    p = _principal("rogue-service")
    token = issue_principal_token(p, service_id="rogue-service", credential="x", ttl_seconds=120)
    headers = {
        HEADER_SERVICE: "rogue-service",
        HEADER_TIMESTAMP: str(int(time.time())),
        HEADER_SIGNATURE: "0" * 64,
        HEADER_PRINCIPAL: token,
    }
    with pytest.raises(UnauthorizedError) as exc:
        _verify(headers, settings, method="GET", path="/internal/v2/knowledge/nodes", body=b"")
    assert exc.value.code == "UNTRUSTED_CALLER"


def test_cross_service_principal_token_rejected(settings):
    """用 api-service 凭据签发的 token 冒充 cognitive-rt 请求。"""
    p = _principal("api-service")
    token = issue_principal_token(
        p,
        service_id="api-service",
        credential="api-secret",
        ttl_seconds=120,
    )
    with pytest.raises(UnauthorizedError):
        decode_principal_token(
            token,
            service_id="cognitive-rt",
            credential="cog-secret",
            settings=settings,
        )


def test_expired_token_rejected(settings):
    p = _principal()
    token = issue_principal_token(
        p,
        service_id="api-service",
        credential="api-secret",
        ttl_seconds=1,
        now=time.time() - 100,
    )
    with pytest.raises(UnauthorizedError) as exc:
        decode_principal_token(
            token,
            service_id="api-service",
            credential="api-secret",
            settings=settings,
        )
    assert "过期" in exc.value.message


def test_stale_timestamp_rejected(settings):
    p = _principal()
    now = time.time()
    headers = _headers(p, settings, now=now - 1000)
    with pytest.raises(UnauthorizedError) as exc:
        _verify(headers, settings, now=now)
    assert exc.value.code == "STALE_REQUEST"


def test_principal_claims_cannot_be_tampered(settings):
    p = _principal()
    headers = _headers(p, settings)
    token = headers[HEADER_PRINCIPAL]
    prefix, payload, sig = token.split(".")
    # 篡改 payload 但保留旧签名
    tampered = f"{prefix}.{payload[:-2]}AA.{sig}"
    headers[HEADER_PRINCIPAL] = tampered
    with pytest.raises(UnauthorizedError):
        _verify(headers, settings)


def test_credentials_configured_vs_derived(settings):
    assert resolve_service_credential("api-service", settings) == "api-secret"
    derived = resolve_service_credential("other-service", settings)
    assert derived and derived != "api-secret"


def test_default_trusted_services_include_ingestion_worker(monkeypatch):
    monkeypatch.delenv("KNOWLEDGE_TRUSTED_SERVICES", raising=False)
    settings = Settings(_env_file=None)
    assert "ingestion-service" in settings.KNOWLEDGE_TRUSTED_SERVICES
    p = _principal("ingestion-service")
    headers = _headers(p, settings)
    out = _verify(headers, settings)
    assert out.caller_service == "ingestion-service"


def test_sign_json_request_helper(settings):
    p = _principal()
    headers, body = sign_json_request(
        p,
        method="POST",
        path="/internal/v2/knowledge/search",
        payload={"query": "鉴权"},
        settings=settings,
    )
    out = _verify(headers, settings, method="POST", path="/internal/v2/knowledge/search", body=body)
    assert out.actor_id == "user-1"
