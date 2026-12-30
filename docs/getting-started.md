# Getting Started

## 环境要求

- Docker、Docker Compose
- 可用的 OpenAI 兼容 LLM API（默认 `LLM_BASE_URL=https://api.minimax.cn/v1`，模型 `MiniMax-M3.1-Flash`）
- 首次构建需要网络下载本地 embedding / rerank 模型（默认 CPU：`Qwen3-Embedding-0.6B` + `bge-reranker-base`）

## 配置

```bash
git clone https://github.com/easy12138s/ReqRadar.git
cd ReqRadar
cp .env.example .env
```

至少修改 `.env` 中的以下配置：

| 配置项 | 说明 |
| --- | --- |
| `LLM_API_KEY` | LLM API Key |
| `LLM_BASE_URL` / `LLM_MODEL` | 使用的 OpenAI 兼容接口与模型 |
| `JWT_SECRET` | JWT 签名密钥，生产环境必填 |
| `INTERNAL_API_KEY` | 服务间内部调用密钥 |
| `REQRADAR_DEFAULT_ADMIN_EMAIL` | 默认管理员邮箱，默认 `admin@reqradar.local`（登录用户名为 `admin`） |
| `REQRADAR_DEFAULT_ADMIN_PASSWORD` | 默认管理员登录密码，生产环境必填 |
| `REQRADAR_ENV` | 运行环境：`production` 或 `development` |

可按需调整的配置：

- 模型与推理：`LLM_REASONING_EFFORT`、`LLM_MAX_TOKENS`
- Embedding / Rerank：`EMBEDDING_PROVIDER`、`EMBEDDING_DEVICE`、`DOWNLOAD_MODEL`、`DOWNLOAD_RERANK_MODEL`
- 需求文档：`DOCUMENT_UPLOAD_MAX_BYTES`、`REQUIREMENT_DOCUMENT_MAX_BYTES`、`REQUIREMENT_IMAGE_OCR_ENABLED`
- 数据源目录：`PROJECT_SOURCE_ROOTS`

## 启动

本地低冲突端口（推荐；不启用 Traefik，PostgreSQL 绑定 `127.0.0.1:25432`）：

```bash
docker compose -f docker-compose.yml -f docker-compose.local.yml up -d
```

访问入口：

- Web：`http://localhost:28080/app/v2/`
- API：`http://localhost:28000`
- MCP：`http://localhost:29000/mcp`

也可以使用默认 compose（Web `http://localhost:3000/app/v2/`，Traefik 占用 80/443/8080 端口）：

```bash
docker compose up -d
```

查看启动状态与日志：

```bash
docker compose -f docker-compose.yml -f docker-compose.local.yml ps
docker compose -f docker-compose.yml -f docker-compose.local.yml logs -f api-service cognitive-rt knowledge-service
```

停止服务：

```bash
docker compose -f docker-compose.yml -f docker-compose.local.yml down
```

## 首次使用

1. 打开 Web 界面，使用用户名 `admin` 和 `REQRADAR_DEFAULT_ADMIN_PASSWORD` 登录。
2. 在「系统设置 → 模型与 LLM」确认或配置 LLM 服务。
3. 创建项目并配置数据源（Git 仓库、本地目录、压缩包或文档资料）。
4. 在项目「数据源」中启动认知构建，等待索引与认知构建完成。
5. 在项目「认知」查看项目画像、结构与关系、知识资产。
6. 在项目「变更分析」新建分析，选择需求版本与范围，查看分析报告和证据。
7. 在「系统设置 → 平台与 Agent 集成」创建绑定项目的 MCP Key，供 AI Agent 使用。
