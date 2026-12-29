"""Auth Service — JWT 签发/验证 + 用户 CRUD。"""

from __future__ import annotations

import logging
import os
import time
from contextlib import asynccontextmanager
from uuid import NAMESPACE_DNS, UUID, uuid5

import bcrypt
from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field
from starlette.responses import JSONResponse

from reqradar.kernel.database import create_engine, create_session_factory
from reqradar.kernel.models import User

logger = logging.getLogger(__name__)


def _hash_password(password: str) -> str:
    """使用 bcrypt 对密码进行哈希。"""
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def _verify_password(password: str, hashed: str) -> bool:
    """校验明文密码与 bcrypt 哈希是否匹配。"""
    return bcrypt.checkpw(password.encode("utf-8"), hashed.encode("utf-8"))


_start_time: float = 0.0
_INSECURE_DEV_JWT_SECRET = "dev-secret-not-for-production"
_INSECURE_DEV_ADMIN_PASSWORD = "admin123"
INTERNAL_API_KEY = os.environ.get("INTERNAL_API_KEY", "dev-internal-key")


def _is_production() -> bool:
    env = (os.environ.get("REQRADAR_ENV") or os.environ.get("APP_ENV") or "development").strip()
    return env.lower() in {"prod", "production"}


def _get_jwt_secret() -> str:
    """读取 JWT 密钥；生产环境缺失时 fail-fast，开发环境允许本地回退。"""
    secret = os.environ.get("JWT_SECRET", "").strip()
    if secret:
        return secret
    if _is_production():
        raise RuntimeError("JWT_SECRET 未配置，生产环境拒绝启动")
    logger.warning("JWT_SECRET 未配置，使用不安全的开发默认密钥")
    return _INSECURE_DEV_JWT_SECRET


def _get_default_admin_password(*, seeding: bool) -> str:
    """读取默认管理员初始密码；生产环境首次创建管理员时要求显式配置。"""
    password = os.environ.get("REQRADAR_DEFAULT_ADMIN_PASSWORD", "").strip()
    if password:
        return password
    if _is_production() and seeding:
        raise RuntimeError("REQRADAR_DEFAULT_ADMIN_PASSWORD 未配置，生产环境拒绝创建默认管理员")
    if seeding:
        logger.warning("REQRADAR_DEFAULT_ADMIN_PASSWORD 未配置，使用开发默认密码")
    return _INSECURE_DEV_ADMIN_PASSWORD


def _default_admin_email() -> str:
    return os.environ.get("REQRADAR_DEFAULT_ADMIN_EMAIL", "admin@reqradar.local")


class _LoginThrottle:
    """按 IP + 用户名记录登录失败并在阈值后指数退避。"""

    def __init__(
        self,
        max_failures: int = 5,
        window_seconds: float = 300.0,
        max_entries: int = 10000,
    ) -> None:
        self._max_failures = max_failures
        self._window_seconds = window_seconds
        self._max_entries = max(1, int(max_entries))
        self._failures: dict[tuple[str, str], tuple[int, float, float]] = {}

    def clear(self) -> None:
        self._failures.clear()

    def _prune(self, now: float) -> None:
        expired = [
            key
            for key, (count, first_at, blocked_until) in self._failures.items()
            if now - first_at > self._window_seconds and now >= blocked_until
        ]
        for key in expired:
            self._failures.pop(key, None)
        while len(self._failures) >= self._max_entries:
            oldest = min(
                self._failures,
                key=lambda item: self._failures[item][1],
            )
            self._failures.pop(oldest, None)

    def check(self, key: tuple[str, str], now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        if len(self._failures) > self._max_entries // 2:
            self._prune(now)
        entry = self._failures.get(key)
        if entry is None:
            return
        count, first_at, blocked_until = entry
        if now - first_at > self._window_seconds and now >= blocked_until:
            self._failures.pop(key, None)
            return
        if blocked_until > now:
            retry_after = max(1, int(blocked_until - now))
            raise HTTPException(
                status_code=429,
                detail={
                    "error": {
                        "code": "TOO_MANY_ATTEMPTS",
                        "message": "登录失败次数过多，请稍后重试",
                    }
                },
                headers={"Retry-After": str(retry_after)},
            )

    def record_failure(self, key: tuple[str, str], now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        entry = self._failures.get(key)
        if entry is None or (now - entry[1] > self._window_seconds and now >= entry[2]):
            if entry is None and len(self._failures) >= self._max_entries:
                self._prune(now)
            count, first_at, blocked_until = 0, now, 0.0
        else:
            count, first_at, blocked_until = entry
        count += 1
        if count >= self._max_failures:
            delay = min(30.0 * (2 ** (count - self._max_failures)), 900.0)
            blocked_until = now + delay
            first_at = now
        self._failures[key] = (count, first_at, blocked_until)

    def reset(self, key: tuple[str, str]) -> None:
        self._failures.pop(key, None)


_login_throttle = _LoginThrottle()


def _client_ip(request: Request) -> str:
    # 仅显式开启可信代理时读取转发头，避免直连 auth-service 伪造 IP 绕过限流
    trusted_proxy = os.environ.get("REQRADAR_TRUST_PROXY_HEADERS", "").strip().lower()
    if trusted_proxy in {"1", "true", "yes", "on"}:
        forwarded = request.headers.get("X-Real-IP") or request.headers.get("X-Forwarded-For", "")
        if forwarded:
            return forwarded.split(",", 1)[0].strip()
    return request.client.host if request.client else "unknown"


class VerifyRequest(BaseModel):
    """JWT 验证请求。"""

    token: str = Field(description="JWT Token 字符串")


class IssueRequest(BaseModel):
    """JWT 签发请求。"""

    user_id: str = Field(description="用户 ID")
    username: str = Field(description="用户名")
    email: str = Field(default="", description="用户邮箱")
    role: str = Field(default="user", description="用户角色")
    is_active: bool = Field(default=True, description="是否激活")
    is_superuser: bool = Field(default=False, description="是否超级用户")


class CheckPermissionRequest(BaseModel):
    """权限检查请求。"""

    user_id: str = Field(description="用户 ID")
    resource: str = Field(description="资源路径")
    action: str = Field(description="操作类型")


class LoginRequest(BaseModel):
    """用户登录请求。"""

    username: str = Field(description="用户名")
    password: str = Field(description="密码")


def _str_to_uuid(s: str) -> UUID:
    """将字符串转换为 UUID，非 UUID 格式时使用 uuid5 生成确定性 UUID。"""
    try:
        return UUID(s)
    except ValueError:
        return uuid5(NAMESPACE_DNS, s)


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _start_time
    _start_time = time.time()
    _get_jwt_secret()
    logger.info("Auth Service 启动")
    database_url = os.environ.get("DATABASE_URL", "sqlite+aiosqlite:///./reqradar_dev.db")
    engine = create_engine(database_url)
    session_factory = create_session_factory(engine)
    app.state.db_session_factory = session_factory
    app.state.db_engine = engine

    # 种子默认 admin 用户（首次启动时创建）
    async with session_factory() as session:
        existing = await session.get(User, uuid5(NAMESPACE_DNS, "admin"))
        if existing is None:
            admin_password = _get_default_admin_password(seeding=True)
            session.add(
                User(
                    id=uuid5(NAMESPACE_DNS, "admin"),
                    username="admin",
                    email=_default_admin_email(),
                    hashed_password=_hash_password(admin_password),
                    is_active=True,
                    is_superuser=True,
                )
            )
            await session.commit()
            logger.info("已创建默认管理员用户: admin（初始密码来自环境变量）")

    yield
    await engine.dispose()
    logger.info("Auth Service 关闭")


app = FastAPI(
    title="ReqRadar Auth Service",
    version="2.0.0",
    lifespan=lifespan,
)


@app.middleware("http")
async def verify_internal_api_key(request, call_next):
    """校验入站请求的 X-Internal-API-Key 头。"""
    # 公开端点：健康检查、API 文档、前端登录与 Token 验证
    public_paths = (
        "/health",
        "/docs",
        "/openapi.json",
        "/redoc",
        "/api/v2/auth/login",
        "/api/v2/auth/verify",
    )
    if request.url.path in public_paths:
        return await call_next(request)
    api_key = request.headers.get("X-Internal-API-Key", "")
    if api_key != INTERNAL_API_KEY:
        return JSONResponse(
            status_code=401,
            content={"error": {"code": "UNAUTHORIZED", "message": "Invalid Internal API Key"}},
        )
    return await call_next(request)


@app.get("/health")
async def health():
    return {"status": "ok", "service": "auth", "uptime_seconds": int(time.time() - _start_time)}


@app.post("/api/v2/auth/login")
async def login(req: LoginRequest, request: Request):
    """用户登录：校验用户名密码，签发 JWT Token。"""
    from reqradar.infrastructure.auth import create_jwt_token

    throttle_key = (_client_ip(request), req.username.strip().lower())
    _login_throttle.check(throttle_key)

    async with app.state.db_session_factory() as session:
        # 通过 username 查询用户（username 有唯一约束）
        result = await session.execute(User.__table__.select().where(User.username == req.username))
        row = result.first()

    password_ok = (
        row is not None and row.is_active and _verify_password(req.password, row.hashed_password)
    )
    if not password_ok:
        _login_throttle.record_failure(throttle_key)
        raise HTTPException(
            status_code=401,
            detail={"error": {"code": "AUTH_FAILED", "message": "用户名或密码错误"}},
        )

    _login_throttle.reset(throttle_key)
    token = create_jwt_token(
        user_id=str(row.id),
        username=row.username,
        secret=_get_jwt_secret(),
    )
    return {"access_token": token, "token_type": "bearer", "expires_in": 7200}


@app.get("/api/v2/auth/verify")
async def verify_token_public(request: Request):
    """前端 Token 验证：通过 Bearer header 验证 JWT，返回用户信息。"""
    from reqradar.infrastructure.auth import decode_jwt_token

    auth_header = request.headers.get("Authorization", "")
    if not auth_header.startswith("Bearer "):
        return {"valid": False, "user": None}

    token = auth_header[7:]
    try:
        payload = decode_jwt_token(token, _get_jwt_secret())
    except Exception:
        return {"valid": False, "user": None}

    user_id = payload.get("sub", "")
    async with app.state.db_session_factory() as session:
        uid = _str_to_uuid(user_id)
        user = await session.get(User, uid)

    if user is None or not user.is_active:
        return {"valid": False, "user": None}

    return {
        "valid": True,
        "user": {
            "user_id": str(user.id),
            "username": user.username,
            "email": user.email,
            "role": "admin" if user.is_superuser else "user",
            "is_active": user.is_active,
            "is_superuser": user.is_superuser,
        },
    }


@app.post("/internal/v2/auth/verify")
async def verify_token(req: VerifyRequest):
    """验证 JWT Token，返回用户信息。"""
    from datetime import UTC, datetime

    from reqradar.infrastructure.auth import decode_jwt_token

    try:
        payload = decode_jwt_token(req.token, _get_jwt_secret())

        user_id = payload.get("sub", "")
        async with app.state.db_session_factory() as session:
            uid = _str_to_uuid(user_id)
            user = await session.get(User, uid)

        if user is None or not user.is_active:
            return {"valid": False, "reason": "USER_INACTIVE_OR_NOT_FOUND"}

        exp_timestamp = payload.get("exp", 0)
        exp_datetime = (
            datetime.fromtimestamp(exp_timestamp, tz=UTC).isoformat() if exp_timestamp else None
        )
        return {
            "valid": True,
            "jti": payload.get("jti", ""),
            "expires_at": exp_datetime,
            "user": {
                "user_id": str(user.id),
                "username": user.username,
                "email": user.email,
                "role": "admin" if user.is_superuser else "user",
                "is_active": user.is_active,
                "is_superuser": user.is_superuser,
            },
        }
    except Exception as e:
        reason = "TOKEN_UNKNOWN"
        error_msg = str(e)
        if "expired" in error_msg.lower():
            reason = "TOKEN_EXPIRED"
        elif "invalid" in error_msg.lower():
            reason = "TOKEN_INVALID"
        elif "decode" in error_msg.lower() or "malformed" in error_msg.lower():
            reason = "TOKEN_MALFORMED"
        return {"valid": False, "reason": reason}


@app.post("/internal/v2/auth/issue")
async def issue_token(req: IssueRequest):
    """签发 JWT Token。"""
    from reqradar.infrastructure.auth import create_jwt_token

    token = create_jwt_token(
        user_id=req.user_id,
        username=req.username,
        secret=_get_jwt_secret(),
    )

    async with app.state.db_session_factory() as session:
        uid = _str_to_uuid(req.user_id)
        existing = await session.get(User, uid)
        if existing:
            existing.username = req.username
            existing.email = req.email or f"{uid}@placeholder.local"
            existing.is_active = req.is_active
            existing.is_superuser = req.is_superuser
        else:
            session.add(
                User(
                    id=uid,
                    username=req.username,
                    email=req.email or f"{uid}@placeholder.local",
                    hashed_password="!",
                    is_active=req.is_active,
                    is_superuser=req.is_superuser,
                )
            )
        await session.commit()

    return {"token": token, "token_type": "bearer"}


@app.get("/api/v2/users/me")
async def get_current_user(request: Request):
    """获取当前用户信息（需 JWT）。"""
    auth_header = request.headers.get("Authorization", "")
    if not auth_header.startswith("Bearer "):
        raise HTTPException(
            status_code=401,
            detail={"error": {"code": "UNAUTHORIZED", "message": "缺少 Authorization header"}},
        )

    token = auth_header[7:]
    try:
        from reqradar.infrastructure.auth import decode_jwt_token

        user_info = decode_jwt_token(token, _get_jwt_secret())
        if isinstance(user_info, dict) and not user_info.get("valid", True):
            raise HTTPException(
                status_code=401,
                detail={"error": {"code": "TOKEN_INVALID", "message": "Token 无效"}},
            )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=401, detail={"error": {"code": "TOKEN_INVALID", "message": str(e)}}
        ) from e

    user_id = user_info.get("user", {}).get("user_id", "") if isinstance(user_info, dict) else ""
    if user_id and hasattr(request.app.state, "db_session_factory"):
        try:
            from reqradar.kernel.models import User as UserModel

            async with request.app.state.db_session_factory() as session:
                user = await session.get(UserModel, user_id)
                if user:
                    return {
                        "user_id": str(user.id),
                        "username": user.username,
                        "email": user.email,
                        "is_active": user.is_active,
                    }
        except Exception:
            pass

    return (
        user_info.get("user", {"user_id": user_id})
        if isinstance(user_info, dict)
        else {"user_id": ""}
    )


@app.post("/internal/v2/auth/check-permission")
async def check_permission(req: CheckPermissionRequest):
    """检查用户权限 (I-01 §5.2)。"""
    async with app.state.db_session_factory() as session:
        uid = _str_to_uuid(req.user_id)
        user = await session.get(User, uid)

    if user is not None:
        allowed = user.is_superuser or req.action in ("read", "list")
        return {
            "user_id": req.user_id,
            "resource": req.resource,
            "action": req.action,
            "allowed": allowed,
            "reason": "superuser" if user.is_superuser else "role_check",
        }
    return {
        "user_id": req.user_id,
        "resource": req.resource,
        "action": req.action,
        "allowed": False,
        "reason": "user_not_found",
    }


@app.get("/internal/v2/users/{user_id}")
async def get_user(user_id: str):
    """查询用户信息 (I-01 §5.3)。"""
    from fastapi import HTTPException

    async with app.state.db_session_factory() as session:
        uid = _str_to_uuid(user_id)
        user = await session.get(User, uid)

    if user is None:
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "USER_NOT_FOUND", "message": f"用户不存在: {user_id}"}},
        )
    return {
        "user_id": str(user.id),
        "username": user.username,
        "email": user.email,
        "role": "admin" if user.is_superuser else "user",
        "is_active": user.is_active,
        "is_superuser": user.is_superuser,
    }
