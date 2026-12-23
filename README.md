<div align="center">

<img src="assets/reqradar_rectangle.svg" alt="ReqRadar Banner" width="100%">

# ReqRadar

**需求透镜 — AI 编程时代的项目需求中间层**

**业务即产品**：统一团队对需求的理解口径，为每位开发者的 AI 编码助手提供一致、准确的项目上下文

[![Version: 2.0.0-alpha](https://img.shields.io/badge/version-2.0.0--alpha-blue.svg)](https://github.com/easy12138s/reqradar/releases)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/python-3.12+-blue.svg)](https://www.python.org/downloads/)

</div>

---

## 为什么需要 ReqRadar

在 AI 编程时代（Cursor / Windsurf / Copilot），每个开发者都在用 AI 写代码。但问题在于：

- **需求理解不一致**：10 个开发者对同一需求有 10 种理解
- **上下文缺失**：AI 编码助手不知道项目的业务背景、术语定义、历史决策
- **重复劳动**：每个人都要花时间向 AI 解释"这个项目是做什么的"

ReqRadar 解决的核心问题：**统一需求口径，让 AI 编码助手获得一致的项目上下文**

---

## 核心能力

- **结构化需求分析** — AI Agent 自动提取术语、检索代码、识别风险，生成标准化需求文档
- **自定义报告模板** — 灵活配置报告结构和内容，适配不同团队的评审流程
- **项目记忆系统** — 统一 `knowledge-service`（knowledge schema + AGE 图谱 + pgvector + 审批治理），支持知识候选审批、冲突快照、freshness/verify 与检索融合
- **Runtime Wiki** — 单次分析会话的工作记忆（可读写/冻结/Checkpoint revision 对齐/显式提炼候选），与长期知识分表分生命周期
- **多格式文档支持** — PDF / DOCX / PPTX / XLSX / HTML / Markdown 等格式自动解析
- **隐私优先架构** — 本地部署，支持 OpenAI / Ollama / 自定义 LLM 接口；统一共享 embedding 服务（local/remote profile 契约）
- **MCP Server 内置** — 随 Web 服务自动启动，AI 编码工具一键接入；MCP Key 绑定 user/project/scope/role，工具按权限裁剪并审计 request_id
- **访问密钥管理** — 为每个开发者生成独立授权 Key，支持吊销和审计追踪
- **需求发布机制** — 将分析报告发布为稳定版本，MCP 只能查询已确认的需求

---

## 架构与服务（MemLake 融合 v1.1）

| 服务 | 端口 | 说明 |
|---|---|---|
| `api-service` | 8000 | BFF：JWT 鉴权、项目/会话/发布管理；知识域统一经 `knowledge_proxy` 代理 |
| `auth-service` | 8001 | 用户/JWT 鉴权 |
| `cognitive-rt` | 8002 | 分析运行时：Context Pipeline、Runtime Wiki、知识候选 Outbox worker |
| `index-service` | 8003 | Checkpoint 与向量检索（pgvector `vector_ip_ops`，过滤 project/is_stale） |
| `output-service` | 8004 | 报告生成 |
| `integration-service` | 8005 / MCP 9000 | 统一 MCP 入口：Key 绑定身份/项目/scope/role、限流、审计、工具裁剪 |
| `knowledge-service` | 8006（仅内部） | 长期知识域：`knowledge` schema + AGE 图谱 + pgvector + 审批/治理/审计/重嵌任务 |
| `embedding` | 8001（内部） | 共享 Embedding/Rerank 服务（`/embed`、`/rerank`、`/health`） |
| `ingestion-service` | 8007 | 文档/代码/Git 摄取，写入 chunks/code_modules 向量与 profile 元数据 |

关键约定：
- 共享 PostgreSQL 17（AGE + pgvector + zhparser）中，长期知识使用独立 `knowledge` schema；运行时角色 `knowledge_runtime` 仅 DML 权限；
- 双迁移域：主库 Alembic（`alembic/`）+ knowledge 独立 Alembic（`services/knowledge/alembic/`），统一入口 `python scripts/migrate.py`；
- 知识审批默认严格（`LAX_MODE_ENABLED=false`），`analysis` 来源候选强制人工审批；支持 `LAX_PROJECT_ALLOWLIST` 项目级策略；
- 旧 index-service L3/记忆写接口、`/internal/v2/memory/query` 与旧 entity-links BFF 接口返回 `410 Gone`（`LEGACY_KNOWLEDGE_API_REMOVED` / `LEGACY_LINKS_API_REMOVED`），旧 `l3_knowledge`/`entity_links` 表已由迁移删除；
- 所有服务支持 `OBS_LOG_FORMAT=json` 结构化日志与 `X-Request-Id`/`X-Trace-Id` 透传，并提供 `/metrics`（内网可达）。

## 本地全量运行（低冲突端口 / 全新数据）

```bash
# 1. 复制并填写 .env（至少填写 LLM_API_KEY；MiniMax 默认已配置为 MiniMax-M3.1-Flash + medium 思考）
copy .env.example .env

# 2. 首次构建业务服务镜像（embedding 复用本地已有 CPU 模型镜像 reqradar-embedding:latest，勿重建）
docker compose -f docker-compose.yml -f docker-compose.local.yml build ^
  auth-service api-service cognitive-rt index-service output-service integration-service ingestion-service knowledge-service frontend

# 3. 启动基础设施并执行主库 + knowledge 迁移（首次全新数据）
docker compose -f docker-compose.yml -f docker-compose.local.yml up -d postgres redis embedding
DATABASE_URL=postgresql+asyncpg://reqradar:reqradar_dev@127.0.0.1:25432/reqradar ^
KNOWLEDGE_DATABASE_URL=postgresql+psycopg_async://reqradar:reqradar_dev@127.0.0.1:25432/reqradar ^
python scripts/migrate.py

# 4. 启动全部服务
docker compose -f docker-compose.yml -f docker-compose.local.yml up -d --no-build
```

- 前端入口：<http://localhost:28080>（默认管理员 `admin` / `admin123`，首次启动由 auth-service 创建）
- API 直连：<http://localhost:28000>（仅本机回环）；MCP：<http://localhost:29000/mcp>（仅本机回环）
- PostgreSQL：`127.0.0.1:25432`（独立 volume `reqradar-local-pgdata`，不读取旧 `reqradar_pgdata`）
- 修改 `.env` 中 `LLM_API_KEY` 等变量后，重启 LLM 相关服务（同时重建 frontend，让 nginx 重新解析 api-service 上游地址）：
  `docker compose -f docker-compose.yml -f docker-compose.local.yml up -d --no-build --force-recreate api-service cognitive-rt output-service frontend`

## 开发与验证命令

```bash
# 启动基础设施（含 postgres-test 集成测试库）
docker compose up -d
docker compose --profile test up -d postgres-test

# 数据库迁移（主库 + knowledge schema）
python scripts/migrate.py

# 后端单元测试
python -m pytest tests/unit -q

# knowledge-service / 向量链路集成测试（真实 PG17 + AGE + pgvector）
python scripts/run_integration_tests.py --no-start --skip-migrate

# 前端
cd frontend && npm run lint && npm run test && npm run build

# 运维脚本
python scripts/check_knowledge_orphans.py --json
python scripts/backup_restore_drill.py --source-db reqradar_test --restore-db reqradar_test_restore_drill
python scripts/benchmark_knowledge_latency.py
```

---

## 使用示例：一次完整的需求开发流程

### 场景：产品经理提出"实现用户登录功能"

#### 第一步：提交需求到 ReqRadar

产品经理将需求描述（或 PRD 文档）提交给 ReqRadar：

```
输入: "用户需要能够通过邮箱和密码登录系统，
      登录后能查看个人信息，支持记住登录状态。
      安全要求：密码必须加密存储，连续失败5次锁定账户。"
```

#### 第二步：ReqRadar 自动分析需求

AI Agent 自动执行以下操作：

1. **术语提取与标准化**
   - "用户登录" → 映射到 `user_login` / `authentication` / `login_module`
   - "邮箱和密码" → 识别为 credential-based authentication
   - "记住登录状态" → 对应 session/token persistence (JWT/Redis Session)
   - "加密存储" → bcrypt hashing + salt
   - "锁定账户" → brute-force protection, rate limiting

2. **代码库匹配**
   - 发现已有 `src/auth/login.py`（部分实现）
   - 找到 `models/user.py` 已有 User model
   - 检测到缺少 password reset flow 和 2FA 相关代码

3. **风险识别**
   - **安全风险**: 未提及 CSRF protection for login form
   - **影响范围**: 需修改 auth module, 新增 rate limiter middleware, 更新 User schema
   - **依赖风险**: 当前使用 JWT v1，建议评估是否升级到 v2 (refresh token rotation)

4. **生成结构化报告**

   **决策摘要（给产品经理）**:
   ```
   需求清晰度: 85% ✅
   实现复杂度: 中等
   建议工期: 3-5 天
   主要风险: CSRF防护缺失、密码策略需确认
   待定问题: 是否支持第三方登录(GitHub/Google)？
   ```

   **技术细节（给开发者）**:
   ```
   涉及模块:
   - src/auth/ (新增 login handler, rate limiter)
   - models/user.py (新增 failed_login_count 字段)
   - middleware/security.py (新增 CSRF check)

   数据库变更:
   - ALTER TABLE users ADD COLUMN failed_attempts INTEGER DEFAULT 0
   - ALTER TABLE users ADD COLUMN locked_until TIMESTAMP

   API 端点:
   POST /api/auth/login (已存在，需增强)
   POST /api/auth/logout (已存在)
   POST /api/auth/password-reset (新增)
   ```

#### 第三步：发布需求版本并接入 MCP

管理员在 Web 端将分析报告发布为稳定版本：

```
Release Code: REQ-LOGIN-001
Version: v1.0
Title: 用户登录功能
Status: published ✅
```

此时，开发者打开 Trae 开始实现，MCP 工具自动提供完整上下文：

```text
// 开发者通过 MCP 调用获取需求上下文：
search_published_requirements(query="登录")
→ 找到 REQ-LOGIN-001 v1.0

get_requirement_context(release_code="REQ-LOGIN-001", version="v1.0")
→ 返回完整的：
// 1. 原始需求文档文本
// 2. 分析报告 Markdown（含风险评估、影响范围）
// 3. 项目术语表（JWT = JSON Web Token, bcrypt = 密码哈希算法）
// 4. 已有代码位置（auth/login.py 第45行）
// 5. 需要修改的文件清单和安全 checklist

get_project_memory(project_id=1, topics=["terminology"])
→ 返回项目积累的领域知识库
```

开发者直接开始写代码，AI 助手已经"理解"了这个需求的全部上下文。

#### 第四步：持续查询项目记忆

开发过程中遇到问题？

```text
get_project_memory(project_id=1, topics=["history"])
→ 回答: "当前认证机制使用 JWT (HS256)，
  token 存储在 localStorage，
  有效期24小时。
  2024年1月有过 v1.0 实现（见 analysis-042），
  后因安全审计发现 XSS 漏洞在3月重写。
  建议：参考 decision-015，避免重复踩坑。"
```

---

## 适用场景

- **新功能评审**：在写代码前，用 AI 分析需求的完整性和风险
- **需求澄清会议**：生成结构化报告，统一团队对需求的理解
- **技术方案评估**：自动匹配代码库和历史记录，评估影响范围
- **项目交接**：通过项目画像和记忆系统，快速传递业务上下文
- **AI 辅助编程**：通过 MCP 为 AI 编码工具提供标准化的需求接口，减少重复解释成本
- **团队知识沉淀**：持续积累项目术语表、模块关系和历史决策，形成团队共识

---

## 许可证与贡献

MIT License | [问题反馈](https://github.com/easy12138s/reqradar/issues)

<div align="center">

如果这个项目对你有帮助，欢迎 Star 支持！

</div>
