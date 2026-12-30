# MCP 集成指南

ReqRadar 通过 `integration-service` 提供统一的 MCP 入口，Agent 可使用绑定项目的 Access Key 访问项目知识、关系与分析能力。

## 服务端点

本地 compose 覆盖配置（`docker-compose.local.yml`）会暴露 MCP 端口：

```text
http://localhost:29000/mcp
```

使用默认 `docker-compose.yml` 时，`integration-service` 的 `9000` 端口仅在容器网络内暴露；需要宿主机访问时请补充端口映射或使用本地覆盖配置。

## 创建访问密钥

1. 使用全局管理员登录 Web 界面。
2. 打开「系统设置 → 平台与 Agent 集成 → 访问密钥」。
3. 创建绑定目标项目的 MCP Key，选择角色（如 `dev` / `pm` / `admin`）与所需 scopes。
4. 创建后立即保存返回的密钥明文；服务端只保留哈希，无法再次查看。

工具目录与调用日志可在同一页面的「工具目录」「调用日志」查看。

## 客户端配置

在支持远程 MCP 的客户端中添加 MCP 服务器：

- URL：`http://localhost:29000/mcp`
- Header：`Authorization: Bearer <MCP Key>`

MCP 请求必须携带有效 Key，且 Key 必须绑定项目；工具可见范围由 Key 绑定的角色与 scopes 决定。

支持 MCP 协议的客户端包括：

- OpenCode
- Claude Code
- Codex
- Trae
- 其他支持远程 MCP 的客户端
