"""凭据加密：AES-GCM 信封、主密钥 keyring 与轮换。"""

from __future__ import annotations

import base64
import json
import os
from dataclasses import dataclass, field

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


class MasterKeyError(ValueError):
    """主密钥配置错误（不包含任何明文/密钥内容）。"""


class MasterKeyNotConfiguredError(MasterKeyError):
    """未配置 LLM_CREDENTIAL_MASTER_KEY。"""


class CryptoError(ValueError):
    """密文解密失败。"""


_AAD = b"reqradar-llm-credential-v1"


@dataclass
class Keyring:
    active: str
    keys: dict[str, bytes] = field(default_factory=dict)

    def key_bytes(self, kid: str) -> bytes:
        try:
            return self.keys[kid]
        except KeyError as exc:
            raise CryptoError(f"unknown key id: {kid}") from exc


def _decode_key(value: str) -> bytes:
    raw = str(value or "").strip()
    if not raw:
        raise MasterKeyError("主密钥不能为空")
    try:
        decoded = base64.b64decode(raw, validate=True)
    except Exception as exc:  # noqa: BLE001
        raise MasterKeyError("主密钥必须为 base64 编码的 32 字节密钥") from exc
    if len(decoded) != 32:
        raise MasterKeyError("主密钥长度必须为 32 字节")
    return decoded


def parse_master_key(raw: str | None) -> Keyring:
    """解析单密钥（kid=v1）或 JSON keyring。"""
    value = (raw if raw is not None else os.environ.get("LLM_CREDENTIAL_MASTER_KEY", "")).strip()
    if not value:
        raise MasterKeyNotConfiguredError("未配置 LLM_CREDENTIAL_MASTER_KEY")
    if value.startswith("{"):
        try:
            data = json.loads(value)
        except json.JSONDecodeError as exc:
            raise MasterKeyError("LLM_CREDENTIAL_MASTER_KEY keyring 不是合法 JSON") from exc
        active = str(data.get("active") or "").strip()
        keys_raw = data.get("keys")
        if not active or not isinstance(keys_raw, dict) or not keys_raw:
            raise MasterKeyError("keyring 必须包含 active 与 keys")
        keys = {str(kid): _decode_key(str(secret)) for kid, secret in keys_raw.items()}
        if active not in keys:
            raise MasterKeyError("keyring.active 未在 keys 中定义")
        return Keyring(active=active, keys=keys)
    return Keyring(active="v1", keys={"v1": _decode_key(value)})


def get_master_keyring(raw: str | None = None) -> Keyring:
    """读取并解析主密钥；未配置时抛出明确配置错误。"""
    return parse_master_key(raw)


def encrypt_secret(plaintext: str, raw_key: str | Keyring | None = None) -> dict[str, str]:
    """加密明文为 JSON 信封 ``{alg,kid,nonce,ciphertext}``。"""
    keyring = raw_key if isinstance(raw_key, Keyring) else parse_master_key(raw_key)
    nonce = os.urandom(12)
    cipher = AESGCM(keyring.key_bytes(keyring.active))
    ciphertext = cipher.encrypt(nonce, str(plaintext).encode("utf-8"), _AAD)
    return {
        "alg": "AES-GCM",
        "kid": keyring.active,
        "nonce": base64.b64encode(nonce).decode("ascii"),
        "ciphertext": base64.b64encode(ciphertext).decode("ascii"),
    }


def decrypt_secret(envelope: dict[str, str] | str | None, raw_key: str | Keyring | None = None) -> str:
    """按密文 kid 解密；错误密钥或损坏密文不泄露明文。"""
    if not envelope:
        raise CryptoError("密文为空")
    if isinstance(envelope, str):
        try:
            envelope = json.loads(envelope)
        except json.JSONDecodeError as exc:
            raise CryptoError("密文信封不是合法 JSON") from exc
    if not isinstance(envelope, dict):
        raise CryptoError("密文信封格式无效")
    if envelope.get("alg") != "AES-GCM":
        raise CryptoError("不支持的加密算法")
    kid = str(envelope.get("kid") or "")
    keyring = raw_key if isinstance(raw_key, Keyring) else parse_master_key(raw_key)
    key = keyring.key_bytes(kid)
    try:
        nonce = base64.b64decode(str(envelope.get("nonce") or ""), validate=True)
        ciphertext = base64.b64decode(str(envelope.get("ciphertext") or ""), validate=True)
        plaintext = AESGCM(key).decrypt(nonce, ciphertext, _AAD)
    except (InvalidTag, ValueError, TypeError) as exc:
        raise CryptoError("密文校验失败或主密钥不匹配") from exc
    return plaintext.decode("utf-8")


def reencrypt_envelope(
    envelope: dict[str, str] | str,
    raw_key: str | Keyring | None = None,
) -> dict[str, str]:
    """使用 keyring 的 active 密钥重新加密已有密文（轮换）。"""
    plaintext = decrypt_secret(envelope, raw_key)
    return encrypt_secret(plaintext, raw_key)


def decrypt_provider_material(
    *,
    credentials_encrypted: dict | str | None,
    headers_encrypted: dict | str | None = None,
    proxy_encrypted: dict | str | None = None,
) -> tuple[dict[str, str], dict[str, str], str | None]:
    """解密 Provider 的凭据、Header 与代理，供 Runtime 与管理端共用。"""
    credentials: dict[str, str] = {}
    if credentials_encrypted:
        raw = decrypt_secret(credentials_encrypted)
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            credentials = {"api_key": raw}
        else:
            if isinstance(parsed, dict):
                credentials = {str(k): str(v) for k, v in parsed.items()}
            else:
                credentials = {"api_key": str(parsed)}
    headers: dict[str, str] = {}
    if headers_encrypted:
        parsed_headers = json.loads(decrypt_secret(headers_encrypted))
        if isinstance(parsed_headers, dict):
            headers = {str(k): str(v) for k, v in parsed_headers.items()}
    proxy = decrypt_secret(proxy_encrypted) if proxy_encrypted else None
    return credentials, headers, proxy


def mask_secret(secret: str | None) -> str:
    """仅展示后 4 位。"""
    value = str(secret or "")
    if not value:
        return ""
    return f"****{value[-4:]}" if len(value) > 4 else "****"


def mask_last4(last4: str | None) -> str:
    value = str(last4 or "")
    return f"****{value[-4:]}" if value else ""
