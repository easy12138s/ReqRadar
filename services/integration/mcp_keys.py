"""MCP 访问密钥管理 — 生成、验证、撤销 API Key。"""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

try:
    import bcrypt

    _HAS_BCRYPT = True
except ImportError:
    _HAS_BCRYPT = False

logger = logging.getLogger(__name__)

_KEY_PREFIX = "rr_mcp_"
_KEY_ID_RE = re.compile(r"^[0-9a-f]{16}$")


def _sort_timestamp(value: datetime | None) -> float:
    """将 datetime（可能 naive）转为可比较排序时间戳。"""
    if value is None:
        return 0.0
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.timestamp()


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.isoformat()


def _safe_uuid(value: object) -> UUID | None:
    if isinstance(value, UUID):
        return value
    if not value:
        return None
    try:
        return UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return None


def normalize_mcp_role(role: str | None) -> str:
    normalized = str(role or "").strip().lower()
    if normalized in {"admin", "pm", "dev"}:
        return normalized
    if normalized in {"user", "member", "tester"}:
        return "pm"
    return "dev"


@dataclass
class AccessKey:
    """MCP 访问密钥元数据（不存储原始密钥）。"""

    key_id: str
    name: str
    key_hash: str
    key_prefix: str = ""
    scopes: list[str] = field(default_factory=lambda: ["read"])
    status: str = "active"
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    revoked_at: datetime | None = None
    last_used_at: datetime | None = None
    user_id: str | None = None
    project_id: str | None = None
    role: str = "dev"

    @property
    def revoked(self) -> bool:
        return self.status == "revoked"


class KeyManager:
    """MCP 密钥管理器 — PG 为主存储，内存字典作为缓存层。"""

    def __init__(self) -> None:
        self._keys: dict[str, AccessKey] = {}
        self._db_session_factory = None

    def set_session_factory(self, factory):
        self._db_session_factory = factory

    def clear(self) -> None:
        self._keys.clear()

    @staticmethod
    def _hash_key(raw_key: str) -> str:
        if _HAS_BCRYPT:
            return bcrypt.hashpw(raw_key.encode(), bcrypt.gensalt()).decode()
        return hashlib.sha256(raw_key.encode()).hexdigest()

    @staticmethod
    def _match_hash(raw_key: str, key_hash: str) -> bool:
        """检查原始密钥是否匹配给定哈希；兼容历史 SHA-256 与 bcrypt 哈希。"""
        if key_hash.startswith("$2"):
            if not _HAS_BCRYPT:
                return False
            try:
                return bcrypt.checkpw(raw_key.encode(), key_hash.encode())
            except ValueError:
                return False
        return hmac.compare_digest(
            hashlib.sha256(raw_key.encode()).hexdigest(), key_hash
        )

    @staticmethod
    def _access_key_from_row(pg_key: Any) -> AccessKey:
        return AccessKey(
            key_id=str(getattr(pg_key, "key_id", "")),
            name=str(getattr(pg_key, "name", "") or ""),
            key_hash=str(getattr(pg_key, "key_hash", "") or ""),
            key_prefix=str(getattr(pg_key, "key_prefix", "") or _KEY_PREFIX),
            scopes=list(getattr(pg_key, "scopes", None) or []),
            status="active" if getattr(pg_key, "is_active", False) else "revoked",
            created_at=getattr(pg_key, "created_at", datetime.now(UTC)),
            revoked_at=getattr(pg_key, "revoked_at", None),
            last_used_at=getattr(pg_key, "last_used_at", None),
            user_id=str(pg_key.user_id) if getattr(pg_key, "user_id", None) else None,
            project_id=(
                str(pg_key.project_id) if getattr(pg_key, "project_id", None) else None
            ),
            role=getattr(pg_key, "role", None) or "dev",
        )

    @staticmethod
    def _parse_key_id(raw_key: str) -> str | None:
        body = raw_key[len(_KEY_PREFIX) :] if raw_key.startswith(_KEY_PREFIX) else ""
        key_id, sep, _secret = body.partition("_")
        if sep and _KEY_ID_RE.fullmatch(key_id):
            return key_id
        return None

    def generate_key(
        self,
        name: str,
        scopes: list[str] | None = None,
        *,
        user_id: str | None = None,
        project_id: str | None = None,
        role: str | None = "dev",
    ) -> tuple[str, AccessKey]:
        """生成新 MCP 访问密钥，返回 (原始密钥, AccessKey 元数据)。

        身份绑定：user_id/project_id/role/scopes 随 Key 持久化；PG 写入失败时
        回滚内存并抛出异常，保证缓存与主存储一致。
        """
        token = secrets.token_urlsafe(32)
        key_id = secrets.token_hex(8)
        raw_key = f"{_KEY_PREFIX}{key_id}_{token}"
        user_uuid = _safe_uuid(user_id)
        project_uuid = _safe_uuid(project_id)
        ak = AccessKey(
            key_id=key_id,
            name=name,
            key_hash=self._hash_key(raw_key),
            key_prefix=raw_key[:10],
            scopes=list(scopes or ["read"]),
            user_id=str(user_uuid) if user_uuid else (str(user_id) if user_id else None),
            project_id=str(project_uuid)
            if project_uuid
            else (str(project_id) if project_id else None),
            role=normalize_mcp_role(role),
        )
        self._keys[ak.key_id] = ak
        # PG 持久化
        if self._db_session_factory:
            session = None
            try:
                from reqradar.kernel.models import MCPAccessKey

                session = self._db_session_factory()
                session.add(
                    MCPAccessKey(
                        key_id=ak.key_id,
                        user_id=user_uuid,
                        project_id=project_uuid,
                        role=ak.role,
                        key_prefix=ak.key_prefix or _KEY_PREFIX,
                        key_hash=ak.key_hash,
                        name=ak.name,
                        scopes=ak.scopes,
                        is_active=True,
                        created_at=ak.created_at,
                    )
                )
                session.commit()
            except Exception:
                # PG 写入失败：回滚事务 + 清理内存缓存，避免缓存与主存储不一致
                if session:
                    session.rollback()
                del self._keys[ak.key_id]
                logger.error("MCPKey PG 持久化失败: key_id=%s", ak.key_id, exc_info=True)
                raise
            finally:
                if session:
                    session.close()
        logger.info("MCP 密钥已生成: name=%s, key_id=%s", name, ak.key_id)
        return raw_key, ak

    def verify_key(self, raw_key: str) -> AccessKey | None:
        """验证原始密钥，返回 AccessKey 或 None。

        新 Key 自带 key_id，PG 可用时按 key_id 查询单行并检查 is_active；
        历史无 key_id 的 Key 才回退遍历 active keys。内存模式仅用于无 PG 的测试。
        """
        if not raw_key.startswith(_KEY_PREFIX):
            return None
        key_id = self._parse_key_id(raw_key)
        if self._db_session_factory:
            session = None
            try:
                from reqradar.kernel.models import MCPAccessKey

                session = self._db_session_factory()
                if key_id is not None:
                    pg_key = session.query(MCPAccessKey).filter_by(key_id=key_id).first()
                    candidates = [pg_key] if pg_key is not None and pg_key.is_active else []
                else:
                    candidates = session.query(MCPAccessKey).filter_by(is_active=True).all()
                for pg_key in candidates:
                    if self._match_hash(raw_key, pg_key.key_hash):
                        ak = self._access_key_from_row(pg_key)
                        ak.last_used_at = datetime.now(UTC)
                        cached = self._keys.get(ak.key_id)
                        if cached is not None:
                            cached.last_used_at = ak.last_used_at
                        return ak
                return None
            except Exception as e:
                # PG 查询失败 fail-closed，避免绕过撤销状态
                logger.warning("MCPKey verify PG 查询失败: %s", e)
                return None
            finally:
                if session:
                    session.close()
        if key_id is not None:
            ak = self._keys.get(key_id)
            if ak is not None and not ak.revoked and self._match_hash(raw_key, ak.key_hash):
                ak.last_used_at = datetime.now(UTC)
                return ak
            return None
        for ak in self._keys.values():
            if ak.revoked:
                continue
            if self._match_hash(raw_key, ak.key_hash):
                ak.last_used_at = datetime.now(UTC)
                return ak
        return None

    def revoke_key(self, key_id: str) -> bool:
        """撤销密钥。返回是否成功。

        PG 可用时以数据库为准，兼容其他 worker 创建/撤销的 Key。
        """
        ak = self._keys.get(key_id)
        if not self._db_session_factory:
            if ak is None or ak.status == "revoked":
                return False
            ak.status = "revoked"
            ak.revoked_at = datetime.now(UTC)
            logger.info("MCP 密钥已撤销: key_id=%s", key_id)
            return True
        if ak is not None and ak.status == "revoked":
            return False
        session = None
        try:
            from reqradar.kernel.models import MCPAccessKey

            session = self._db_session_factory()
            ak_db = session.query(MCPAccessKey).filter_by(key_id=key_id).first()
            if ak_db is None or not ak_db.is_active:
                if ak_db is not None:
                    revoked_at = ak_db.revoked_at or datetime.now(UTC)
                    if ak is None:
                        ak = self._access_key_from_row(ak_db)
                        self._keys[key_id] = ak
                    ak.status = "revoked"
                    ak.revoked_at = revoked_at
                return False
            revoked_at = datetime.now(UTC)
            ak_db.is_active = False
            ak_db.revoked_at = revoked_at
            session.commit()
            if ak is None:
                ak = self._access_key_from_row(ak_db)
                self._keys[key_id] = ak
            ak.status = "revoked"
            ak.revoked_at = revoked_at
        except Exception:
            if session:
                session.rollback()
            logger.error("MCPKey revoke PG 持久化失败: key_id=%s", key_id, exc_info=True)
            raise
        finally:
            if session:
                session.close()
        logger.info("MCP 密钥已撤销: key_id=%s", key_id)
        return True

    def rotate_key(self, key_id: str) -> tuple[str, AccessKey] | None:
        """轮换 Key：生成同权限新 Key 并原子撤销旧 Key（保留审计）。"""
        old = self._keys.get(key_id)
        if self._db_session_factory:
            session = None
            try:
                from reqradar.kernel.models import MCPAccessKey

                session = self._db_session_factory()
                old_db = session.query(MCPAccessKey).filter_by(key_id=key_id).first()
                if old_db is None or not old_db.is_active:
                    if old_db is not None:
                        if old is None:
                            old = self._access_key_from_row(old_db)
                            self._keys[key_id] = old
                        old.status = "revoked"
                        old.revoked_at = old_db.revoked_at or datetime.now(UTC)
                    return None
                if old is None:
                    old = self._access_key_from_row(old_db)
                    self._keys[key_id] = old
                token = secrets.token_urlsafe(32)
                new_key_id = secrets.token_hex(8)
                raw_key = f"{_KEY_PREFIX}{new_key_id}_{token}"
                new_ak = AccessKey(
                    key_id=new_key_id,
                    name=old.name,
                    key_hash=self._hash_key(raw_key),
                    key_prefix=raw_key[:10],
                    scopes=list(old.scopes),
                    user_id=old.user_id,
                    project_id=old.project_id,
                    role=old.role,
                )
                revoked_at = datetime.now(UTC)
                old_db.is_active = False
                old_db.revoked_at = revoked_at
                session.add(
                    MCPAccessKey(
                        key_id=new_ak.key_id,
                        user_id=_safe_uuid(new_ak.user_id),
                        project_id=_safe_uuid(new_ak.project_id),
                        role=new_ak.role,
                        key_prefix=new_ak.key_prefix or _KEY_PREFIX,
                        key_hash=new_ak.key_hash,
                        name=new_ak.name,
                        scopes=new_ak.scopes,
                        is_active=True,
                        created_at=new_ak.created_at,
                    )
                )
                session.commit()
                old.status = "revoked"
                old.revoked_at = revoked_at
            except Exception:
                if session:
                    session.rollback()
                logger.error("MCPKey 轮换 PG 持久化失败: key_id=%s", key_id, exc_info=True)
                raise
            finally:
                if session:
                    session.close()
        else:
            if old is None or old.revoked:
                return None
            token = secrets.token_urlsafe(32)
            new_key_id = secrets.token_hex(8)
            raw_key = f"{_KEY_PREFIX}{new_key_id}_{token}"
            new_ak = AccessKey(
                key_id=new_key_id,
                name=old.name,
                key_hash=self._hash_key(raw_key),
                key_prefix=raw_key[:10],
                scopes=list(old.scopes),
                user_id=old.user_id,
                project_id=old.project_id,
                role=old.role,
            )
            old.status = "revoked"
            old.revoked_at = datetime.now(UTC)
        self._keys[new_ak.key_id] = new_ak
        logger.info("MCP 密钥已轮换: old=%s new=%s", key_id, new_ak.key_id)
        return raw_key, new_ak

    def load_from_pg(self) -> None:
        """从 PG 加载所有 active 密钥到内存缓存。

        供 lifespan 启动时调用。PG 不可用时静默降级（仅记日志），
        不阻断启动流程——此时缓存为空，verify_key 会在 miss 时回查 PG。
        """
        if not self._db_session_factory:
            return
        session = None
        try:
            from reqradar.kernel.models import MCPAccessKey

            session = self._db_session_factory()
            # 加载全部密钥（含已撤销），保证重启后列表与状态一致
            pg_keys = session.query(MCPAccessKey).all()
            for pg_key in pg_keys:
                # 跳过已在缓存中的 key，避免覆盖运行时状态（如 last_used_at）
                if pg_key.key_id in self._keys:
                    continue
                self._keys[pg_key.key_id] = self._access_key_from_row(pg_key)
            logger.info("MCPKey 从 PG 加载 %d 条密钥", len(pg_keys))
        except Exception as e:
            # PG 不可用时不阻断启动，仅记日志
            logger.warning("MCPKey load_from_pg 失败: %s", e)
        finally:
            if session:
                session.close()

    def list_keys(self) -> list[dict]:
        """列出所有密钥元数据（按创建时间倒序，兼容 naive/aware datetime）。"""
        return [
            {
                "key_id": ak.key_id,
                "name": ak.name,
                "key_prefix": ak.key_prefix or _KEY_PREFIX,
                "scopes": ak.scopes,
                "status": ak.status,
                "is_active": ak.status == "active",
                "user_id": ak.user_id,
                "project_id": ak.project_id,
                "role": ak.role,
                "created_at": _iso(ak.created_at) or "",
                "last_used_at": _iso(ak.last_used_at),
                "revoked_at": _iso(ak.revoked_at),
            }
            for ak in sorted(
                self._keys.values(), key=lambda k: _sort_timestamp(k.created_at), reverse=True
            )
        ]
