# ReqRadar knowledge_svc — Upstream 记录

## 基线

- 上游项目：MemLake（`D:\EasyFiles\private\project\MemLake`）
- 基线 commit：`c22b50d`
- 导出日期：2026-12-22
- 导出方式：受控 snapshot（vendor）——只迁入核心领域模块，不复制 `gateway/auth/visual/cli/deploy/tests`（测试按 ReqRadar 适配重写）。

## 迁入模块

| 上游路径 | ReqRadar 路径 | 处理 |
|---|---|---|
| `src/mem_lake/knowledge/{age_store,embed,graph_stats,graph_store,models,repository,schema}.py` | `reqradar/knowledge_svc/knowledge/` | 适配：schema=`knowledge`；移除 System/SystemProject/RequirementCounter；project_id 必填；新增治理列 freshness/confidence_score/quality；注册表 registry.py + FTS 生成 fts.py；移除显式 `LOAD 'age'`，`SET LOCAL search_path = ag_catalog, public, knowledge`；AGE PREPARE 参数显式 `::ag_catalog.agtype` 并修复首连预加载依赖（运行时角色 `session_preload_libraries='age'`）；新增 shortest_paths |
| `src/mem_lake/search/*.py` | `reqradar/knowledge_svc/search/` | 适配：session_factory 注入（hybrid_search）；rerank 能力统一由 embedding `/health.has_rerank` 判定；FilterSpec 移除 system_id，新增 freshness/confidence_min；FTS 配置固定 `public.chinese`；registry 派生 embed/rerank/conflict identity |
| `src/mem_lake/approval/*.py` | `reqradar/knowledge_svc/approval/` | 适配：去掉 System/AccessKey 查询（pending 用 project enrichment + 上层 PrincipalDirectory）；actor 来自 PrincipalContext；batch_type 增加 submit_knowledge/sync_requirement；lax 模式只允许高可信来源（user/import/approved-pipeline/mcp），analysis 强制待审；边端点类型校验；node+update 禁止改 project_id |
| `src/mem_lake/audit/{models,service}.py` | `reqradar/knowledge_svc/audit/` | 轻改：schema=`knowledge`、timestamptz、actor 语义 |
| `src/mem_lake/embedding/{client,consistency}.py` | `reqradar/knowledge_svc/embedding/` | 复用；配置走 ReqRadar Settings / 共享 embedding 服务 |
| `src/mem_lake/observability/*.py` | `reqradar/knowledge_svc/observability/` | 复用（日志/指标/检索耗时） |
| `src/mem_lake/gateway/{models,background_tasks}.py` | `reqradar/knowledge_svc/indexing/` | 重写：去掉 FastMCP/gateway.dependencies，session factory/embedding client 注入；保留 DB CAS 抢占、孤儿对账、节点级补向量 |

未迁入：`gateway/*`（MCP 壳/工具编排由 `reqradar/knowledge_svc/application` + `services/knowledge/api` 重写）、`auth/*`（由 ReqRadar PrincipalContext + 服务级签名替代）、`visual/*`、`skills/*`、`cli/*`、`deploy/*`。

## 新增（ReqRadar 自有）

- `config.py`：ReqRadar Settings（knowledge 连接、embedding profile、内部鉴权、治理阈值、LAX 默认 false）。
- `db/{base,session}.py`：knowledge schema Base + psycopg3 async 连接池。
- `knowledge/registry.py`：单一声明式 NodeTypeDef/EdgeTypeDef 注册表（含 ReqRadar 新类型 ModuleProfile/Constraint/Glossary/Risk/Incident 与边端点约束）。
- `knowledge/fts.py`：FTS 触发器 SQL 由注册表 fts_fields 生成。
- `application/`：`principal.py`、`internal_auth.py`、`search.py`、`nodes.py`、`submit.py`、`graph.py`、`audit.py`、`reindex.py`、`profile.py`、`requirements.py`、`serializers.py`。
- `health.py`：扩展/FTS/AGE 图/label 覆盖/迁移版本/触发器/embedding profile 维度检查。
- `services/knowledge/`：FastAPI 内部服务（`/internal/v2/knowledge/*`）、独立 Alembic 迁移域（`knowledge` schema 版本表 + 初始 schema + AGE label 迁移）。

## 上游同步策略

1. `git log <last_baseline>..<new_upstream> -- src/mem_lake` 查看变更；
2. 仅 cherry-pick/手工适配核心变更（必过 `tests/unit/knowledge_svc` + `tests/integration/knowledge_svc`）；
3. 更新本文件基线 commit 与差异登记；禁止直接覆盖 `reqradar/knowledge_svc`。
