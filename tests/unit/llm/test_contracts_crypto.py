"""契约、序列化与加密单测。"""

from __future__ import annotations

import base64
import json

import pytest

from reqradar.llm.contracts import (
    AdapterMeta,
    CapabilityDeclaration,
    ExecutionContext,
    LegacyExecutionContext,
    LLMError,
    LLMErrorType,
    ModelRequest,
    ModelResponse,
    TaskType,
    Usage,
    build_io_meta,
    compute_model_config_hash,
    llm_error_from_http_status,
    merge_usage,
)
from reqradar.llm.crypto import (
    CryptoError,
    MasterKeyError,
    MasterKeyNotConfiguredError,
    decrypt_secret,
    encrypt_secret,
    mask_secret,
    parse_master_key,
    reencrypt_envelope,
)


def _key(byte: int) -> str:
    return base64.b64encode(bytes([byte]) * 32).decode()


def test_context_roundtrip_and_legacy():
    ctx = ExecutionContext(
        run_id="11111111-1111-1111-1111-111111111111",
        task_type=TaskType.REPORT_GENERATION,
        project_id="p1",
        session_id="s1",
        step_index=2,
        metadata={"a": 1},
    )
    restored = ExecutionContext.from_dict(ctx.to_dict())
    assert restored.task_type == "report_generation"
    assert restored.step_index == 2
    assert restored.to_dict()["metadata"] == {"a": 1}
    legacy = LegacyExecutionContext(run_id="r1")
    assert legacy.agent_id is None and legacy.profile_id is None
    assert legacy.task_type == "requirement_analysis"
    assert legacy.metadata["legacy"] is True
    assert {t.value for t in TaskType} == {
        "requirement_analysis",
        "primary_analysis",
        "report_generation",
        "conversation_intent",
        "conversation_reply",
        "report_review",
        "review_quality",
        "wiki_organize",
        "knowledge_candidate_detection",
        "auxiliary_retrieval",
        "auxiliary_summary",
        "auxiliary_wiki",
        "capability_test",
        "connection_test",
    }


def test_capability_defaults_prompt_json_and_hash_stable():
    cap = CapabilityDeclaration.from_dict({"supports_tool_calling": True})
    assert cap.structured_output_kind == "prompt_json"
    data = cap.to_dict()
    assert data["structured_output_kind"] == "prompt_json"
    h1 = compute_model_config_hash(cap, {"temperature": 0.2}, "pid")
    h2 = compute_model_config_hash(cap.to_dict(), {"temperature": 0.2}, "pid")
    assert h1 == h2 and len(h1) == 64


def test_error_mapping_and_format():
    assert len(list(LLMErrorType)) == 9
    err = LLMError(LLMErrorType.RATE_LIMIT_ERROR, "slow down", retry_after_ms=1500)
    assert err.retryable is True
    assert err.retry_after_ms == 1500
    assert str(err) == "rate_limit_error: slow down"
    assert err.to_dict()["retryable"] is True
    assert llm_error_from_http_status(401, "bad key").error_type == "auth_error"
    assert llm_error_from_http_status(401, "bad key").retryable is False
    assert llm_error_from_http_status(429, "limit", retry_after_ms=200).retry_after_ms == 200
    assert llm_error_from_http_status(429, "limit").retryable is True
    assert llm_error_from_http_status(400, "context length exceeded").error_type == "context_length_error"
    assert llm_error_from_http_status(400, "content filter").error_type == "content_filter_error"
    assert llm_error_from_http_status(503, "down").error_type == "provider_error"
    assert llm_error_from_http_status(400, "bad").error_type == "invalid_request_error"
    assert llm_error_from_http_status(408, "timeout").error_type == "timeout_error"
    assert LLMError(LLMErrorType.CAPABILITY_ERROR, "no tools").retryable is False


def test_usage_request_response_serialization():
    usage = Usage.from_dict({"input_tokens": 10, "output_tokens": 5})
    assert usage.cached_input_tokens is None
    assert usage.reasoning_tokens is None
    assert usage.to_dict()["total_tokens"] == 15
    merged = merge_usage({"input_tokens": 1, "cached_input_tokens": None}, usage)
    assert merged["input_tokens"] == 11 and merged["cached_input_tokens"] is None
    req = ModelRequest(
        model_id="m1",
        messages=[{"role": "user", "content": "hi"}],
        tools=[{"name": "t"}],
        response_format={"kind": "prompt_json", "schema": {"type": "object"}},
        temperature=0.2,
        max_output_tokens=100,
        metadata={"x": 1},
    )
    assert ModelRequest.from_dict(req.to_dict()).to_dict() == req.to_dict()
    resp = ModelResponse(
        content="ok",
        reasoning_content="think",
        tool_calls=[{"id": "c1", "name": "t", "arguments": "{}"}],
        structured_output={"a": 1},
        finish_reason="stop",
        usage=usage,
        adapter_meta=AdapterMeta(protocol="fake", latency_ms=12, ttft_ms=None, ttft_source=None),
        assistant_message={"role": "assistant", "content": "ok"},
    )
    restored = ModelResponse.from_dict(resp.to_dict())
    assert restored.tool_calls[0]["name"] == "t"
    assert restored.adapter_meta.latency_ms == 12
    assert restored.usage.cached_input_tokens is None
    io_meta = build_io_meta("secret prompt", "answer")
    assert set(io_meta) == {
        "input_chars",
        "output_chars",
        "input_hash",
        "output_hash",
        "input_redacted",
        "output_redacted",
    }
    assert "secret prompt" not in str(io_meta)


def test_crypto_roundtrip_rotation_and_errors(monkeypatch):
    key1 = _key(1)
    key2 = _key(2)
    envelope = encrypt_secret("sk-secret-value-1234", key1)
    assert envelope["alg"] == "AES-GCM" and envelope["kid"] == "v1"
    assert decrypt_secret(envelope, key1) == "sk-secret-value-1234"
    with pytest.raises(CryptoError) as wrong:
        decrypt_secret(envelope, key2)
    assert "sk-secret" not in str(wrong.value)

    keyring_json = f'{{"active":"v2","keys":{{"v1":"{key1}","v2":"{key2}"}}}}'
    keyring = parse_master_key(keyring_json)
    assert decrypt_secret(envelope, keyring) == "sk-secret-value-1234"
    rotated = reencrypt_envelope(envelope, keyring)
    assert rotated["kid"] == "v2"
    assert decrypt_secret(rotated, keyring) == "sk-secret-value-1234"
    with pytest.raises(CryptoError):
        decrypt_secret(envelope, parse_master_key(key2))

    monkeypatch.delenv("LLM_CREDENTIAL_MASTER_KEY", raising=False)
    with pytest.raises(MasterKeyNotConfiguredError):
        encrypt_secret("x")
    with pytest.raises(MasterKeyError):
        parse_master_key("not-base64")
    with pytest.raises(MasterKeyError):
        parse_master_key(base64.b64encode(b"short").decode())
    from reqradar.llm.crypto import decrypt_provider_material

    creds_env = encrypt_secret(json.dumps({"api_key": "sk-db"}), key1)
    headers_env = encrypt_secret(json.dumps({"X-Tenant": "t1"}), key1)
    proxy_env = encrypt_secret("http://proxy.example.com:8080", key1)
    monkeypatch.setenv("LLM_CREDENTIAL_MASTER_KEY", key1)
    material = decrypt_provider_material(
        credentials_encrypted=creds_env,
        headers_encrypted=headers_env,
        proxy_encrypted=proxy_env,
    )
    assert material == ({"api_key": "sk-db"}, {"X-Tenant": "t1"}, "http://proxy.example.com:8080")
    monkeypatch.delenv("LLM_CREDENTIAL_MASTER_KEY", raising=False)
    with pytest.raises(MasterKeyNotConfiguredError):
        decrypt_provider_material(credentials_encrypted=creds_env)
    assert mask_secret("sk-secret-value-1234") == "****1234"
    assert mask_secret("abc") == "****"
    assert mask_secret("") == ""
