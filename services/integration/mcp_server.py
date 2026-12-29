"""MCP Server 生命周期管理 — FastMCP 实例创建 / 启动 / 停止。"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import uuid

from services.integration.mcp_identity import (
    AuthFailureLimiter,
    TokenBucketLimiter,
    reset_mcp_context,
    set_mcp_context,
)

logger = logging.getLogger(__name__)

_MCP_HOST = os.environ.get("MCP_HOST", "0.0.0.0")
_MCP_PORT = int(os.environ.get("MCP_PORT", "9000"))
_MCP_PATH = os.environ.get("MCP_PATH", "/mcp")


class MCPAuthMiddleware:
    """ASGI 中间件：校验 MCP 请求的 Bearer Access Key。

    纯 ASGI 实现，不依赖 Starlette，兼容 FastMCP 各版本。
    验证通过后将 AccessKey 与 request_id 写入 ContextVar（供工具权限校验、
    下游 Principal 构造与审计使用），并写入 scope["state"] 兼容旧读取方。
    同时提供每 Key 令牌桶限流与认证失败限流。
    """

    def __init__(
        self,
        app,
        key_manager,
        *,
        rate_limiter: TokenBucketLimiter | None = None,
        auth_failure_limiter: AuthFailureLimiter | None = None,
    ) -> None:
        self.app = app
        self.key_manager = key_manager
        self.rate_limiter = rate_limiter or TokenBucketLimiter(
            capacity=int(os.environ.get("MCP_RATE_LIMIT_CAPACITY", "120")),
            refill_per_second=float(os.environ.get("MCP_RATE_LIMIT_REFILL", "2.0")),
        )
        self.auth_failure_limiter = auth_failure_limiter or AuthFailureLimiter(
            max_failures=int(os.environ.get("MCP_AUTH_FAILURE_LIMIT", "10")),
            window_seconds=float(os.environ.get("MCP_AUTH_FAILURE_WINDOW", "60")),
        )

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            return await self.app(scope, receive, send)

        # 健康检查路径跳过鉴权
        path = scope.get("path", "")
        if path.endswith("/health") or path == "/":
            return await self.app(scope, receive, send)

        client_host = ""
        client = scope.get("client")
        if isinstance(client, (list, tuple)) and client:
            client_host = str(client[0] or "")
        if client_host and self.auth_failure_limiter.is_blocked(client_host):
            return await self._send_error(send, 429, "RATE_LIMITED", "认证失败次数过多，请稍后重试")

        # 提取 Authorization: Bearer <key>
        headers = dict(scope.get("headers", []))
        auth = headers.get(b"authorization", b"").decode("utf-8", errors="ignore")
        request_id = (
            headers.get(b"x-request-id", b"").decode("utf-8", errors="ignore").strip()
            or uuid.uuid4().hex
        )
        trace_id = (
            headers.get(b"x-trace-id", b"").decode("utf-8", errors="ignore").strip() or request_id
        )

        if not auth.startswith("Bearer "):
            if client_host:
                self.auth_failure_limiter.record_failure(client_host)
            return await self._send_error(send, 401, "UNAUTHORIZED", "缺少 Bearer token")

        raw_key = auth[7:]
        access_key = None
        if self.key_manager is not None:
            access_key = await asyncio.to_thread(self.key_manager.verify_key, raw_key)

        if access_key is None:
            if client_host:
                self.auth_failure_limiter.record_failure(client_host)
            return await self._send_error(send, 401, "UNAUTHORIZED", "Access Key 无效或已撤销")

        allowed, retry_after = self.rate_limiter.allow(access_key.key_id)
        if not allowed:
            body = json.dumps(
                {
                    "error": {
                        "code": "RATE_LIMITED",
                        "message": "MCP Key 请求过于频繁，请稍后重试",
                        "retry_after_seconds": round(retry_after, 2),
                    }
                }
            ).encode("utf-8")
            await send(
                {
                    "type": "http.response.start",
                    "status": 429,
                    "headers": [
                        [b"content-type", b"application/json"],
                        [b"content-length", str(len(body)).encode("ascii")],
                        [b"retry-after", str(max(1, int(retry_after + 0.999))).encode("ascii")],
                    ],
                }
            )
            await send({"type": "http.response.body", "body": body})
            return

        # 将 AccessKey 写入 ContextVar 与 scope state，供工具/审计使用
        if "state" not in scope:
            scope["state"] = {}
        scope["state"]["access_key"] = access_key
        scope["state"]["request_id"] = request_id
        scope["state"]["trace_id"] = trace_id
        from reqradar.kernel.observability import reset_request_context, set_request_context

        obs_tokens = set_request_context(request_id, trace_id, service="integration-service")
        tokens = set_mcp_context(access_key, request_id, trace_id)
        try:
            return await self.app(scope, receive, send)
        finally:
            reset_mcp_context(tokens)
            reset_request_context(obs_tokens)

    @staticmethod
    async def _send_error(send, status: int, code: str, message: str) -> None:
        body = json.dumps({"error": {"code": code, "message": message}}).encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": status,
                "headers": [
                    [b"content-type", b"application/json"],
                    [b"content-length", str(len(body)).encode("ascii")],
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})

    @staticmethod
    async def _send_unauthorized(send, message: str) -> None:
        """返回 401 JSON 响应（兼容旧调用）。"""
        await MCPAuthMiddleware._send_error(send, 401, "UNAUTHORIZED", message)


class MCPServerManager:
    """MCP Server 生命周期管理器。"""

    def __init__(self) -> None:
        self._mcp = None
        self._task: asyncio.Task | None = None
        self._started = False
        self._key_manager = None
        self._server = None

    def create_server(self, instructions: str = "", key_manager=None) -> object:
        """创建 FastMCP 实例。

        Args:
            key_manager: MCP 密钥管理器，传入后启用 Bearer token 鉴权中间件。
        """
        self._key_manager = key_manager
        try:
            from fastmcp import FastMCP

            self._mcp = FastMCP(
                "reqradar-v2",
                instructions=instructions
                or (
                    "ReqRadar V2 MCP Server — 查询需求分析 Session、证据、知识库和报告。"
                    "工具权限按 MCP Key 绑定项目/scope/role 裁剪。"
                ),
            )
            try:
                from services.integration.mcp_policy import MCPToolPolicyMiddleware

                self._mcp.add_middleware(MCPToolPolicyMiddleware())
            except Exception as exc:  # noqa: BLE001 - 中间件 API 版本差异不阻断启动
                logger.warning("MCP 工具权限裁剪中间件注册失败: %s", exc)
            logger.info(
                "FastMCP 实例创建成功, auth=%s",
                "enabled" if key_manager else "disabled",
            )
            return self._mcp
        except ImportError:
            logger.warning("FastMCP 未安装，MCP Server 不可用")
            return None

    async def start(self, host: str | None = None, port: int | None = None) -> bool:
        """启动 MCP Server（后台任务）。

        若 key_manager 已注入，则用 MCPAuthMiddleware 包裹 ASGI app，
        通过 uvicorn 直接运行；否则回退到 FastMCP 原生 run_http_async。
        """
        if self._mcp is None:
            logger.warning("FastMCP 实例未创建，无法启动")
            return False

        if self._started:
            logger.warning("MCP Server 已在运行")
            return True

        _host = host or _MCP_HOST
        _port = port or _MCP_PORT

        async def _run():
            try:
                if self._key_manager is not None:
                    await self._run_with_auth(_host, _port)
                else:
                    await self._mcp.run_http_async(
                        host=_host,
                        port=_port,
                        path=_MCP_PATH,
                        show_banner=False,
                    )
            except asyncio.CancelledError:
                raise
            except SystemExit as e:
                # uvicorn 启动失败会抛 SystemExit，在后台任务中不能让它终止整个进程
                logger.error("MCP Server 启动失败(SystemExit): %s", e)
            except OSError as e:
                if "Address already in use" in str(e) or "EADDRINUSE" in str(e):
                    logger.error("MCP Server 端口 %d 已被占用", _port)
                else:
                    logger.error("MCP Server 启动失败: %s", e)
            except Exception as e:
                logger.error("MCP Server 异常: %s", e)

        self._task = asyncio.create_task(_run())
        self._started = True
        # 等待片刻确认启动成功（避免端口占用等异步失败仍报告运行中）
        await asyncio.sleep(0.4)
        if self._task.done():
            self._started = False
            logger.error("MCP Server 启动后立即退出，端口可能被占用: %d", _port)
            return False
        logger.info("MCP Server 启动: host=%s, port=%d, path=%s", _host, _port, _MCP_PATH)
        return True

    async def _run_with_auth(self, host: str, port: int) -> None:
        """用 MCPAuthMiddleware 包裹 FastMCP ASGI app，通过 uvicorn 运行。

        尝试多种方法名获取 ASGI app，兼容不同 FastMCP 版本。
        """
        import uvicorn

        # 尝试获取 FastMCP 的 ASGI app（方法名因版本而异）
        mcp_app = None
        for method_name in ("streamable_http_app", "http_app", "sse_app"):
            method = getattr(self._mcp, method_name, None)
            if not callable(method):
                continue
            try:
                mcp_app = method(path=_MCP_PATH)
                logger.debug("通过 %s() 获取 ASGI app", method_name)
                break
            except TypeError:
                # 某些方法不接受 path 参数
                try:
                    mcp_app = method()
                    logger.debug("通过 %s() 获取 ASGI app (无 path)", method_name)
                    break
                except Exception:
                    continue
            except Exception as e:
                logger.debug("%s() 调用失败: %s", method_name, e)
                continue

        if mcp_app is None:
            # fail-closed：无法获取可包裹鉴权中间件的 ASGI app 时拒绝启动，禁止回退无鉴权模式
            message = (
                "无法获取 FastMCP ASGI app（streamable_http_app/http_app/sse_app），"
                "拒绝以无鉴权模式启动。请检查 FastMCP 版本兼容性。"
            )
            logger.error(message)
            raise RuntimeError(message)

        # 用鉴权中间件包裹
        wrapped_app = MCPAuthMiddleware(mcp_app, self._key_manager)
        config = uvicorn.Config(wrapped_app, host=host, port=port, log_level="info")
        server = uvicorn.Server(config)
        self._server = server
        try:
            await server.serve()
        finally:
            if self._server is server:
                self._server = None

    async def stop(self) -> None:
        """停止 MCP Server（优雅关闭并等待端口释放）。"""
        if self._server is not None:
            self._server.should_exit = True
        if self._task and not self._task.done():
            try:
                await asyncio.wait_for(asyncio.shield(self._task), timeout=5.0)
            except (TimeoutError, asyncio.CancelledError):
                self._task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await self._task
        self._task = None
        self._server = None
        self._started = False
        # 给操作系统释放监听端口留出时间
        await asyncio.sleep(0.2)
        logger.info("MCP Server 已停止")

    @property
    def is_running(self) -> bool:
        return self._started and self._task is not None and not self._task.done()

    @property
    def auth_enabled(self) -> bool:
        """MCP Server 是否运行且强制启用 Key 鉴权中间件（fail-closed）。"""
        return self._key_manager is not None and self.is_running
