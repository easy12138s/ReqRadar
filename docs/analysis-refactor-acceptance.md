# 分析模块 v1.3 重构验收报告

> 状态：实施完成，**未 archive**，留待验收。日期：2026-12-31。
> 基准：`openspec/changes/analysis-refactor/`（proposal/design/tasks/specs）。

## 1. Tasks 完成情况

- [x] P0 设计冻结（1.1–1.13）：`docs/analysis-refactor-p0-design.md`、清理脚本 `scripts/cleanup_legacy_analysis.py`、路由重定向映射与 `workspace-context-continuity` 规范同步。
- [x] P1 领域模型与迁移（2.1–2.10）：`reqradar/cognitive_rt/domain/`、主库迁移 `V2_P22_analysis_refactor_domain.py`/`V2_P23_llm_task_types.py`/`V2_P24_drop_dimension_results.py`、knowledge 迁移 `m2a3b4c5d6e7_analysis_wiki_nomination.py`、BFF 拆分 `analysis_{proxy,sse,notifications}.py`、签名 principal、幂等/审计、Agent `model_role` 与角色别名迁移。
- [x] P2 Runtime（3.1–3.17，含 3.3/3.11/3.14）：Run 执行器/预算/租约/恢复/取消、四类 Run 产物映射、Checkpoint 冻结与恢复、Conversation/Message/SessionInput、Intent Dispatcher 两步调用、ToolExecution 与工具分层、PromptAssembler、run_result 契约、生效工具交集；旧 `cognition/runner.py` 已改为 `HarnessRunContext`/`run_harness` 入口并移除七维度硬逻辑、旧 `analysis_phase.py` 七维度标准与静态工具速查，`runner_factory.py` 接入 PromptAssembler/任务 Agent 配置/冻结模板/生效工具；`session_api.py` 与 runner 无 `DimensionResult` 读写。
- [x] P3 Artifact / Quality Gate / Finalization（4.1–4.14）：追加式 Revision + CAS、Markdown+Frontmatter 解析/统计重算/warning、evidence_id 契约、确定性 + 独立语义审查（review→primary 回退保留独立提示词）、每 Revision 2 次修复预算、用户覆盖审计、TemplateRegistry 单一来源（5 模板）、Finalization 7 阶段 + 租约恢复 + 非核心阶段失败不阻塞、output-service 无状态渲染（删除 LLM 兜底/final_report_data/模板伪造）。
- [x] P4 模型路由与成本（5.1–5.8）：五模型角色、任务 Agent 拆分与 review 回退、能力匹配、错误分类/fallback、预算优先级与安全上限、TaskType 扩展与 `V2_P23_llm_task_types.py`、成本聚合/质量通过率/每结论证据成本、软预算通知不中断、装配预览（config/assembled sample/session/paste，脱敏无副作用）+ 前端 LlmAgentsPage、多角色快照冻结、文档更新。
- [x] P5 记忆与知识治理（6.1–6.10）：Session Wiki 扩展字段/检索过滤/状态策略/projection 重建/30 天清理审计、Project Wiki 指纹去重+显式冲突+非向量检索、Nomination 三来源去重+完成封闭、审批后 `cognition_build/reconcile` → `project_cognition_version` 幂等递增 + 重试、轻量 Candidate Detector、知识消费观测、旧 KnowledgePrecipitator 复杂实现收敛为轻量兼容层并移除调用点。
- [x] P6 通信（7.1–7.5）：Message 持久化与 12 类版本化 Schema、内部 SSE 与 BFF SSE 代理（Last-Event-ID 补发、断线不影响 Run）、Notification + 通知读写 + 全局通知 WS、旧 Session WS 返回 4410 下线语义（无法再订阅 Redis/事件流）。
- [x] P7 前端（8.1–8.9）：`api/analysis.ts`、三栏工作空间、三栏可收起/收缩、已完成只读页、Markdown+Frontmatter/Revision Diff/evidence_id 证据引用/质量覆盖 UI、消息卡片与 ACTION_REQUEST operation_id 卡片、旧路由重定向、创建页历史 Session 来源引用与“不修改原结果”提示、外部消费者 API/面包屑/搜索更新、构建通过；旧分析页面/组件/WS hook/旧 API 文件 `SessionDetailPage/SessionEventsPage/CheckpointsPage/ReportPage/SessionViewTabs/AnalysisContextBar/ReportPage.test/AnalysisContext.test/useSessionWebSocket/WsContext/api/{reports,checkpoints}.ts` 已物理删除。
- [x] P8 集成与清理（9.1–9.6）：纵向集成测试、安全/并发/工具权限测试、质量/修复/覆盖/Finalization 恢复/Wiki/审批链测试、旧数据清理脚本副本与开发库实测、BFF 旧路由物理清理、MCP 分析工具迁移 v1.3 领域 API + 签名 principal、`dimension_results` 迁移下线、文档与验收报告、严格校验通过。

## 2. 提交列表

- `f6dfc98` docs(analysis): freeze P0 design, contracts and legacy cleanup plan
- `27246ca` feat(analysis): add v1.3 domain model, migrations, principal and BFF split
- `9f03b09` feat(analysis): implement harness runtime, PromptAssembler and conversation dispatcher
- `6a37a0c` feat(analysis): add artifact quality gate, template registry and finalization
- `e7cbf62` feat(analysis): add model roles, run snapshot, cost observability and assembled preview
- `c9f8043` feat(analysis): add wiki memory, knowledge nomination and cognition version chain
- `8949741` feat(analysis): add POST+SSE messaging, message schema and notification WS
- `3b408d7` feat(analysis): rebuild workspace UI, read-only view, SSE client and routes
- `b453ddc` test(analysis): add P8 vertical integration, model matrix script and acceptance report
- 本轮补充提交：`refactor(analysis): finish legacy cleanup, MCP v1.3 migration and prompt harness wiring`（详见 `git log`）

## 3. 阶段验证命令与结果

| 验证项 | 命令 | 结果 |
|---|---|---|
| OpenSpec 严格校验 | `openspec validate analysis-refactor --strict` | `Change 'analysis-refactor' is valid` |
| 后端 v1.3 单测/集成/旧回归 | `.venv\Scripts\python.exe -m pytest tests/unit tests/integration -q` | 全量首轮仅 4 failed + 4 errors，均为测试夹具/旧期望问题（SQLite 不支持 TSVECTOR、TaskType 新枚举、工具清单 14 项、共享 metadata 表数）；已修复并复跑相关用例 `32 passed`；关键套件（`test_api_service`/MCP/BFF/模型/迁移/领域/Harness/运行时）全部通过 |
| BFF/MCP/模型核心回归 | `.venv\Scripts\python.exe -m pytest tests/unit/services/test_api_service.py tests/unit/services/test_mcp_identity.py tests/unit/services/test_mcp_optimizations.py tests/unit/services/test_mcp_contracts.py tests/unit/services/test_llm_admin_api.py tests/unit/kernel/test_models.py tests/unit/llm/test_migration_p22.py tests/unit/cognitive_rt/domain/test_service_boundaries.py -q` | 本轮执行通过（含旧路由 404、WS 4410、v1.3 代理、MCP 签名 principal、P24 迁移、清理脚本保留 v1.3 会话） |
| 纵向 E2E 集成 | `.venv\Scripts\python.exe -m pytest tests/integration/test_analysis_v13_vertical.py tests/unit/cognitive_rt/domain/test_communication_v13.py -q` | 通过（含并发单活跃 Run、无 principal 401、跨项目 403、完成后只读、恢复/幂等、SSE） |
| 前端 v1.3 测试 | `cd frontend && npx vitest run --reporter=dot` | 48 files / 151 tests 全通过（202.25s，含 `AnalysisV13Pages`、`GlobalSearchDialog` 与全部旧页面回归；无失败） |
| 前端生产构建 | `cd frontend && npm run build` | `✓ built`（Vite 8，3595 modules） |
| 迁移测试 | `tests/unit/llm/test_migration_p22.py`；`.venv\Scripts\python.exe -m alembic heads` | P22/P24 主库 upgrade/downgrade（领域表/列、Agent 角色迁移、`dimension_results` 物理 drop/recreate）、knowledge 迁移 revision/表检查通过；alembic head = `c4d5e6f7a8b9` |
| 旧数据清理（副本） | `scripts/cleanup_legacy_analysis.py` 在 DB 副本连续 dry-run → execute → execute | dry-run 1370 条 `output_tasks` 不变；首次删除 1370；第二次全 0 幂等；备份 JSON 生成；新表/受保护表不动；新测试覆盖 v1.3 `conversation` 关联会话及其证据/Wiki/导出任务不被删除 |
| 旧数据清理（开发库） | 同上对 `reqradar_dev.db` 执行 | 删除旧 `output_tasks` 1370；其余旧表 0；备份已生成（临时备份目录），未触碰新表/需求/知识数据 |
| 真实模型验证 | `.venv\Scripts\python.exe scripts/verify_analysis_models.py` | 见第 5 节矩阵（真实 MiniMax-M3.1-Flash 全部 PASS） |

## 4. 安全、恢复与一致性测试证据

- 无 principal 内部写请求 → 401；跨项目访问 → 403；viewer 写操作拒绝；完成后写消息/建 Run → 409（`test_analysis_v13_vertical.py`、`test_principal_protocol.py`、`test_domain_models.py`）。
- BFF 旧分析路由（sessions/start/checkpoint/events/dimensions/checkpoints/wiki/trace/reports/evidence 详情）已删除并返回 404；旧 Session WS 仅返回 4410 下线语义，不再订阅 Redis；新 BFF 代理覆盖 `/api/v2/sessions` 与 `/api/v2/analysis/sessions` 的创建/列表/详情/取消/等待 Finalization、消息、Run、Artifact/Revision/Quality、Evidence、Nominations，并注入签名 principal。
- MCP 分析读取工具（`list_sessions/get_session_detail/get_evidence/read_report`）改为调用 cognitive-rt v1.3 `/internal/v2/analysis/*`，携带由 MCP Key 用户/项目/角色签名的 principal；`read_report` 读取 REPORT Artifact 当前 Revision，不再调用 output-service 旧 `/internal/v2/reports/*` 任务契约。
- 幂等：Message/会话输入/Run/Revision/Finalization/提名/审批消费均按幂等键返回首次结果；重复 Finalization 同键返回同一 `operation_id`。
- 并发：单 Session 单活跃 Run 由部分唯一索引 + 事务校验保证（并发测试仅 1 成功 1 冲突）。
- 恢复：Run Checkpoint 冻结版本，缺失冻结版本 `FrozenVersionUnavailableError` 显式失败；Finalization 重启跳过已完成阶段、核心失败进 `FINALIZATION_FAILED` 可恢复、非核心 `PROJECT_WIKI_PROCESSING` 失败仍 `COMPLETED`。
- 质量门禁：确定性硬失败不可覆盖；语义审查独立提示词 + review→primary 模型配置回退保留任务 Agent 版本；每 Revision 最多 2 次修复后停止并置 `NEEDS_ATTENTION`；覆盖保留原始 FAIL + 审计。
- SSE：Last-Event-ID 续读补发从 seq 11 起并同步 RUN_STATE，无重复消息；BFF 代理断线不影响 Session/Run 状态。
- 工具安全：生效工具交集、空白名单无工具、LOCAL_VALIDATION 移除 Mutation、ToolRegistry 二次校验拒绝越权工具；PromptAssembler 稳定 system 前缀，动态/外部正文仅进入 user/context。
- 迁移/模型：LLMRuntime 既有鉴权失败不重试、限流重试、备用能力不足拒绝降级测试通过。

## 5. 模型组合矩阵（真实调用，不含密钥）

环境检查：`.env` 仅配置默认 Provider/Model = **MiniMax-M3.1-Flash**（`https://api.minimax.cn/v1`），未检测到阿里云百炼（DashScope）配置，因此无法发起百炼模型真实调用；下表列出实际执行结果与未配置模型，不伪造未执行结果。

| 角色 | 任务 Agent | 模型 | 场景 | 结果 | 说明 |
|---|---|---|---|---|---|
| primary | primary_analysis | MiniMax-M3.1-Flash | FULL_ANALYSIS 结构化结论 → run_result + REPORT Revision | PASS | 真实调用；RunExecutor 全链路 SUCCESS |
| report | report_generation | MiniMax-M3.1-Flash | Markdown+Frontmatter 报告生成 | PASS | 真实调用；frontmatter/章节通过归一化解析 |
| review | review_quality | MiniMax-M3.1-Flash | 独立审查提示词 + review 未配置回退 primary 模型配置 | PASS | 真实调用返回 JSON 审查状态；fallback_model_role=primary、独立提示词保留 |
| conversation | conversation_intent | MiniMax-M3.1-Flash | 两步意图严格 JSON | PASS | 真实调用解析 intent+confidence |
| conversation | conversation_reply | MiniMax-M3.1-Flash | 自然语言回复 | PASS | 真实调用非空回复 |
| auxiliary | auxiliary_retrieval | MiniMax-M3.1-Flash | 辅助检索 Query | PASS | 真实调用非空输出 |
| primary/fallback | primary_analysis | MiniMax-M3.1-Flash | 能力不足备用模型拒绝降级 | PASS | `supports_tool_calling=false` 拒绝 |
| 组合模型检查 | - | qwen4-max / decision-model / glm-5.4 / deepseek-v4.1-flash-1214 / deepseek-v4.1-flash-1017 / kimi-k3.1-pro / qwen4-35b-a3b | 请求的组合模型可用性 | NOT_CONFIGURED | 当前环境仅单一默认模型，未配置上述百炼模型，未发起调用 |

> **需用户配置（阻塞项）**：验收环境如要满足“至少一轮阿里云百炼真实调用”，请在 LLM 管理配置/`.env` 中提供 DashScope 百炼 Provider + API Key + 模型配置（不要提交密钥），配置后重新运行 `scripts/verify_analysis_models.py` 即可补齐对应真实矩阵证据。

## 6. 迁移与旧数据清理结果

- 主库迁移 head：`c4d5e6f7a8b9`（P22 领域表/列 + P23 任务类型 CHECK + P24 物理删除废弃 `dimension_results` 表及旧索引）；knowledge 迁移 head：`m2a3b4c5d6e7`（Project Wiki/Nomination/Consumption）。
- 清理脚本 `scripts/cleanup_legacy_analysis.py` 支持 `--dry-run`（默认）、`--execute`、`--backup-dir`、`--vacuum-sqlite`；清理前盘点、备份 JSON、检查 `knowledge_outbox` 引用与受保护新表计数；通过 `conversation` 关联识别 v1.3 Session，仅删除旧会话及其附属旧表行，不触碰新表/需求/项目/文档/审批/新分析数据；重复执行幂等。
- 实测：副本连续执行两次结果一致（第二次全 0 删除）；开发库 `reqradar_dev.db` 清理旧 `output_tasks` 1370 条，其余旧表 0；备份文件已写入临时备份目录（未提交到仓库）。旧 `dimension_results` 表由 P24 迁移物理删除。

## 7. 已知风险与回滚方法

- 旧 `cognition/runner.py` / `runtime/session_api.py` 仍保留旧内部运行时实现供既有单测/内部兼容调用（已移除七维度硬逻辑与 DimensionResult 读写并接入 PromptAssembler/Harness 入口）；对外 BFF 旧路径与旧前端页面已删除。后续可在确认无内部调用后整体移除旧 `session_api` 及其测试。
- 旧 `checkpoints`/`events` 表（旧内部运行时保留）与 `output_tasks` 表仍存在于 schema；新 v1.3 使用 `run_checkpoint`/`message` 与 ArtifactRevision，旧表数据按清理脚本处理。`final_report_data` 仅旧 `session_api` 兼容路径仍在内存/JSON state 写入，新 v1.3 路径不读写。
- 旧知识提名与 Project Wiki 内部路由已实现并有服务层测试，但 BFF 的 knowledge nomination 列表页数据源依赖 `knowledge_proxy` 签名内部调用，需在真实多服务 compose 环境联调确认。
- 真实模型验证仅覆盖当前环境配置的 MiniMax-M3.1-Flash；阿里云百炼及附加组合模型未配置，未执行（见第 5 节阻塞项）。
- 旧数据不兼容：新 API 不承诺读取旧 Session 数据；生产切换前需备份并执行清理脚本。
- 回滚：每个阶段独立提交（见第 2 节）；数据库迁移 P22/P23/P24 均提供 downgrade；旧数据清理前必须保留备份 JSON；由于旧数据不保证兼容，生产切换前需备份并在窗口内切换。

## 8. 遗留事项（未完成/未核实）

- 阿里云百炼真实调用：当前环境无百炼 Provider/API Key/模型配置，`verify_analysis_models.py` 明确输出 `NOT_CONFIGURED`；需用户提供配置后补跑。
- 真实多服务 compose / 浏览器人工 E2E（本次以集成测试 + 前端组件测试 + `npm run build` 作为验证；无可用 Docker/百炼环境）。
- 旧内部运行时兼容层与旧表（见第 7 节）未在当前轮次整体删除，仅完成对外旧路由/旧页面/旧 MCP 契约/废弃 `dimension_results` 表的清理。
