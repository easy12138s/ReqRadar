# LLM 执行平台实施记录

本文件记录 `llm-execution-platform` 变更的实施核对、验证证据与遗留事项。

## 1. P0 信息架构收尾核对（任务 1.1）

已核对项：

- 四入口：`ProjectWorkspaceShell.tsx` 的 `PROJECT_NAV_ITEMS` 固定为总览、认知、变更分析、数据源；设置通过齿轮进入。
- 认知四视图：`App.tsx` 中项目认知仅保留全景（index）、结构与关系（structure）、知识（knowledge）、历史（history）。
- 单层横向顶栏：`AppLayout.tsx` 全局顶栏为单层五项导航，搜索通过弹窗触发；相关测试 `AppLayout.nav.test.tsx`、`AppLayout.search.test.tsx`、`GlobalSearchDialog.test.tsx` 通过。
- 唯一项目切换器：`ProjectSwitcher` 仅在 `ProjectWorkspaceShell` 渲染，测试断言 `combobox` 唯一。
- 质量检查拆分/运维页：`SettingsPage` 运维分区为 `/settings/ops`（`adminOnly`），`SystemOpsPage.test.tsx` 覆盖。
- 项目设置 general/danger：`ProjectSettingsPage.tsx` 与 `PROJECT_SETTINGS_SECTIONS` 仅保留 general、danger；`tab=evaluation` 重定向到 general（`App.test.tsx` 覆盖）。
- 评测入口：评测配置保留在 `EvaluationCenterPage`（`/projects/:projectId/evaluation`），项目变更分析工作台提供“评测与验证”入口；已修正评测页返回入口为变更分析，并清理“迁移自项目一级导航”的歧义文案。
- 项目总览与壳层指标去重：移除项目总览“认知维度”卡片与“认知覆盖”指标重复的“就绪 x/y”数字。

残留差异与处理：

- 分析详情缺少显式项目上下文条 → 新增共享 `AnalysisContextBar`，报告/过程/事件流/检查点统一展示。
- 旧书签 `/sessions/:sessionId*` 直接渲染业务页面 → 新增 `OldSessionRedirect`，有项目时保留 query/hash 重定向到项目空间，无项目保持全局渲染。
- 评测页返回标签/目标指向已删除的项目设置评测分区 → 改为返回变更分析。

## 2. P1 数据模型、共享执行包与 Provider/Model 管理

- 依赖与配置：`pyproject.toml` 增加 `cryptography`；`.env.example`/`docker-compose.yml` 透传 `LLM_CREDENTIAL_MASTER_KEY`（含 keyring 轮换说明）、`LLM_ALLOWED_PRIVATE_HOSTS`、`LLM_EXECUTION_MODE`；`docs/getting-started.md` 补充单实例限制与必需配置。
- 迁移 `V2_P21_llm_execution_platform.py`：删除 `llm_call_logs`，新建 `llm_provider`、`llm_model`、`llm_pricing_snapshot`、`agent`、`agent_profile`、`config_version`、`analysis_run_record`、`llm_call_record`、`execution_snapshot`，建索引与 PostgreSQL append-only 触发器，`downgrade` 可回滚重建旧表。已验证 SQLite 路径 `upgrade → downgrade → upgrade` 与迁移单测。
- 共享包 `reqradar/llm/`：契约 `contracts.py`、单次尝试 `adapters/`、AES-GCM `crypto.py`、SSRF `ssrf.py`（扩展 `reqradar/kernel/url_safety.py` 的 `allowed_private_hosts`、连接层固定 IP、手动重定向逐跳校验、响应体上限、敏感 Header 禁止覆盖与代理校验）、配置解析 `resolver.py`、多币种定价 `pricing.py`、Runtime `runtime.py`、记录仓储 `records.py`、`env_seed.py`。
- Provider/Model 管理与设置桥接：`services/api/llm_admin.py` 提供 CRUD、启停、凭据加密写入与脱敏返回、删除分级与引用保护、连接/能力测试（系统 run `connection_test`/`capability_test`，无项目/会话）、定价快照、主密钥轮换；`GET/PUT /api/v2/settings` 桥接默认 Provider/Model 且 API Key 不写 `system_configs`；api-service/cognitive-rt/output-service 启动执行 `env_seed` 幂等初始化，三个 `/internal/v2/runtime/llm-config` 刷新配置（新调用生效、旧快照不变）。
- 前端：系统设置新增 Provider 管理、Model 管理页面（凭据脱敏、启停、删除分级、定价快照、连接/能力测试），接入路由/导航/搜索与管理员权限；设置页保存 API Key 时加密写入默认 Provider。

## 3. P2 Agent、Profile 与版本

- 工具清单：内部 `ToolRegistry` 13 个工具元数据导出为 `reqradar/llm/tool_manifest.json`，`reqradar/llm/tool_manifest.py` 作为 Agent 白名单唯一校验来源；MCP `TOOL_SPECS` 仅作对外目录，映射表位于 `services/integration/tool_mapping.py`，不参与白名单校验。
- 仓储与服务：`reqradar/llm/agents.py` 实现 Agent/Profile 创建、更新、软删除、版本快照（`full_snapshot_json` + `diff_json`）、回滚生成新版本保留历史、`agent_key` 唯一不可变、未知工具拒绝、Profile 主备模型必须为启用 Model、连接字段/越权字段拒绝（`invalid_override`）。
- API/页面：`services/api/llm_admin.py` 增加 `/api/v2/llm/tools`、`/profiles`、`/agents` 分页过滤、版本历史、回滚、预览生效配置，仅全局 admin；前端新增 Agent 管理与 Profile 管理页面（工具白名单多选、主备模型、预算/超时/重试、版本历史回滚、预览生效配置），接入系统设置导航与搜索。
- 冻结语义：Run 创建时由 Runtime 解析并写入 run 快照，运行中每步调用从冻结配置派生 call 配置，只允许 Agent `allowed_override_fields` 白名单内的 Request 覆盖。

## 4. P3 现有分析迁移、恢复与追踪

- runner：`reqradar/cognitive_rt/cognition/runner.py` 在 unified 模式下通过 `RuntimeExecutionClient` + 共享 Runtime 发起步进/工具/结构化/报告调用，移除 `LiteLLMClient` 直接调用与 `supports_tool_calling()` 探测；工具或 prompt-JSON 路径由 Model `capabilities.supports_tool_calling` 决定；Run 开始冻结默认 Agent/Profile/Model 配置；调用挂 `run_id`/`step_index`；`STEP_COMPLETED.tokens` 过渡期继续写入。
- 报告：runner 内 `generate_report` 走 Runtime，`task_type=report_generation` 归属当前 analysis run，保留 16384 token 预算与 `build_fallback_report_data` 降级；`services/output/app.py` 删除 `_OutputLLMClient`，改用 `RuntimeReportLLMClient` 创建独立 `report_generation` run 关联同一 `session_id`，失败保留模板降级。
- legacy 开关：`LLM_EXECUTION_MODE=unified`（默认）/`legacy`（紧急回退，continue 使用旧客户端路径且不写新执行记录）；未配置 Agent/Profile 时 unified 使用 `LegacyExecutionContext` 按 `.env`/默认种子运行并写记录。
- **legacy 退出条件**：P3 完成后至少保留一个发布周期；仅当所有分析调用点（runner、report、output-service 及内部 LLM 调用）全部走统一执行层、回归测试持续通过、`LLM_API_KEY` 兜底已有替代方案并完成影响评估后，方可移除 `LLM_EXECUTION_MODE` 开关与旧客户端实现；移除前保留本说明与迁移说明。
- 崩溃恢复：api-service / cognitive-rt / output-service 启动扫描超过 `LLM_RUN_STALE_SECONDS`（默认 3600）的 `running` run 标记 `failed` + `failure_reason=process_crash_recovery`；cognitive-rt 在 `load_active_sessions()` 之前将关联非终态 session 统一标记 `FAILED`（`error_type=process_crash_recovery`）并写 `SESSION_FAILED` 事件，不自动续跑。
- 追踪视图：新增 `GET /api/v2/sessions/{session_id}/runs`（会话项目权限校验，只读、脱敏快照引用），前端分析详情与报告页展示 `ExecutionTracePanel`（run 汇总、token、多币种成本桶、耗时、失败原因、重试/主备关联链），不新增项目一级入口。
- 保留周期：`llm_call_record` / `execution_snapshot` 与关联 `cognitive_sessions` 同级保留；本期默认不自动清理，后续可提供保留配置项；本期不建 Prompt/Response 内容表。

## 5. P4 观测与验收

- 观测 API（仅全局 admin）：`GET /api/v2/llm/calls`（Agent/Model/项目/时间/task_type/状态筛选分页，附脱敏快照引用）、`GET /api/v2/llm/cost/summary`（多币种分桶、estimated/provider_reported 区分、未计价计数、按项目/Agent 聚合不相加）、`GET /api/v2/llm/runs/{run_id}`（run + calls + 关联链）、`GET /api/v2/llm/calls/export` 与 `/runs/export` CSV（仅元数据，排除密钥/Header/Prompt 正文，`= + - @` 开头单元格前缀 `'`），导出写审计日志；非法筛选返回 `INVALID_FILTER`。
- 前端观测页：系统设置新增「执行观测」（`/settings/observability`，adminOnly），支持调用记录筛选分页、成本按币种分桶展示、run 详情与关联链、按当前筛选导出 CSV；同步导航与全局搜索入口。
- 预算校验：Profile 预算按币种分桶比较累计成本，同币种预计超限记录 `error_code=budget_exceeded` 并拒绝请求，跨币种不直接比较，不发送告警通知。

## 5.1 分析 v1.3 模型角色与提示词配置（取代 v1.2 D12 四角色冻结稿）

- v1.2 D12 四角色冻结稿不再生效，以 `openspec/changes/analysis-refactor/specs/analysis-model-routing` 与 `analysis-prompt-configuration` 为唯一基线：五模型角色 `primary/auxiliary/report/conversation/review`。
- 任务 Agent 与模型角色分离：`agent.role` 为任务角色（`primary_analysis`、`report_generation`、`review_quality`、`conversation_intent`、`conversation_reply`、`auxiliary_retrieval`、`auxiliary_summary`、`auxiliary_wiki`），`agent.model_role` 绑定模型角色；旧 `requirement_analysis` 迁移/别名为 `primary_analysis` 并绑定 `primary`；`review_quality` 未配置 `review` 模型配置时回退 `primary` 模型配置但保留独立审查提示词（`reqradar/llm/roles.py::resolve_role_config`）。
- 模型能力仍以 `llm_model.capabilities` 为准（`supports_tool_calling`、`context_window` 等），不新增能力表；角色能力校验见 `roles.model_meets_requirements`。
- 任务类型扩展：`TaskType` 与迁移 `V2_P23_llm_task_types.py` 增加 `primary_analysis`、`conversation_intent`、`conversation_reply`、`report_review`、`review_quality`、`wiki_organize`、`knowledge_candidate_detection`、`auxiliary_retrieval/summary/wiki`，同步扩展 `analysis_run_record.task_type` CHECK。
- 预算优先级：服务端 `RUN_TYPE_BUDGET_DEFAULTS`（FULL 30 / INCREMENTAL 12 / LOCAL 8 / PLAN 12）→ `Agent.run_params.default` → `Agent.run_params.by_run_type[run_type]` → 服务端覆盖白名单（安全上限校验）；用户/LLM 覆盖被忽略或拒绝；预算随 Run 快照冻结（`harness/budgets.py`、`roles.build_run_snapshot`）。
- PromptAssembler（`reqradar/cognitive_rt/prompts/assembler.py`）纯确定性装配稳定 system 前缀（平台规则 → Agent.system_prompt → 白名单片段/语言 → 稳定排序工具说明 → 输出协议），动态数据与外部正文仅进 user/context；生效工具=Agent 白名单∩角色/run_type 允许集（空白名单=无工具，LOCAL_VALIDATION 移除 Mutation），ToolRegistry 执行前二次校验。
- TemplateRegistry（`artifacts/template_registry.py`）单一来源同时驱动 prompt 片段、Frontmatter Schema、确定性检查与渲染映射，`template_version` 随 Run 冻结；Run 多角色快照记录每任务 Agent key/version、model_role、Profile version、模板、`system_prompt_hash`、`assembler_version`、生效预算，Checkpoint 冻结；缺失冻结版本恢复显式失败。
- 预览：`GET /api/v2/llm/agents/{id}/preview` 保留 `mode=config` 配置解析预览，新增 `mode=assembled`（`source=sample|session|paste`），返回最终 system/user、Token 估算、prompt hash、生效预算与脱敏结果，无 LLM/工具/落库副作用；前端 `LlmAgentsPage` 增加“装配预览”与模型角色配置。
- 观测：`reqradar/llm/cost.py` 按模型角色/任务 Agent 聚合 Token/成本、Quality Gate 通过率、有效结论/证据成本；软预算提醒写 Notification 且不中断 Run、不自动切换模型。

## 6. 集成验证与浏览器实测（任务 9.1–9.3）

### 6.1 自动化测试与静态检查

- 后端相关测试：`.venv\Scripts\python.exe -m pytest tests/unit/kernel tests/unit/llm tests/unit/services tests/unit/cognitive_rt -o addopts= -q --tb=short` → **709 passed, 4 warnings**（360.52s；warning 为既有 JWT 测试密钥长度提示与既有 knowledge proxy mock 提示；修复后复跑已排除仓库根遗留 `pytest-of-*` 临时目录的误收集）。
- 后端静态检查：`ruff check` 覆盖 `reqradar/llm`、`reqradar/kernel/models.py`、`reqradar/kernel/url_safety.py`、`reqradar/cognitive_rt` 相关文件、`services/api`、`services/output`、`tests/unit/llm`、`tests/unit/services/test_llm_admin_api.py`、`tests/unit/kernel/test_models.py`、迁移文件 → All checks passed；kernel 相关文件 `mypy` 通过。
- 前端全量测试：`npm test -- --run` → **48 files / 150 tests passed**（229.91s；相对基线 43 文件/129 测试新增 5 文件/21 测试）。
- 前端静态与构建：`npx tsc --noEmit` 通过；`npx eslint src` 0 error（仅 1 个既有 warning）；`npm run build` 通过。

### 6.2 本地 compose 浏览器实测

使用临时 overlay 项目 `reqradar-e2e`（frontend `127.0.0.1:28180`、api `127.0.0.1:28100`、postgres `127.0.0.1:25452`、integration `127.0.0.1:29010`，内置 `mock-llm` 服务，`LLM_ALLOWED_PRIVATE_HOSTS=mock-llm`）。`migrate` 成功升级到最新 head，`api-service`/`cognitive-rt`/`output-service`/`frontend`/`mock-llm` 均健康启动；临时 overlay 与验证脚本已在验证后删除，不进入仓库。

已实测页面与结果（所有访问页面浏览器控制台 error 均为空）：

| 场景 | 页面/接口 | 实测结果 |
| --- | --- | --- |
| P0 旧书签与上下文 | `/app/v2/sessions/<sid>/events?highlight=3#top` | 重定向到 `/projects/<pid>/analysis/<sid>/events?highlight=3#top`，query/hash 保留；项目导航/上下文条正常显示 |
| P0 评测归属与设置 | `/projects/<pid>/settings?tab=evaluation`、`/evaluation`、`/analysis` | 旧评测分区重定向到 `/settings/general`；评测页可返回变更分析，评测入口保留在分析工作台 |
| P0 指标去重 | `/projects/<pid>` | 总览指标正常，无重复“就绪 x/y”卡片 |
| Provider/Model 管理 | `/settings/models`（模型 / 供应商连接） | 默认 Provider/Model 可见；连接测试成功、能力测试成功；新增定价快照成功且不可变；设置页保存新 Key 后 Provider 仅显示脱敏 `****9999` |
| Agent/Profile 管理 | `/settings/agents`（Agent / Profile 策略） | 默认 Agent/Profile v1 可见；生效配置预览正常；版本历史弹层正常 |
| 统一执行链分析 | 创建项目并启动 quick 分析会话 `2c7f01a5-eba9-4eee-9c42-ebe19c8652fd` | 会话 `COMPLETED`；`GET /sessions/<sid>/runs` 返回 1 个 `requirement_analysis` run（4 次 call、480 tokens、CNY 估算 0.0056）；分析详情“执行追踪与调用记录”展示 run 汇总、快照引用与调用链 |
| output-service 手动报告 | 会话 `a47f0496-a367-4afd-8a80-d1626e84c851` 手动生成报告 | 报告任务 `completed`（markdown，2456 bytes，正文 1636 字符）；独立 `report_generation` run 成功，1 次 call，`project_id=null`、关联同一 `session_id` |
| legacy 兜底 | 临时以 `LLM_EXECUTION_MODE=legacy` 启动 cognitive-rt，会话 `74fbf87a-251b-4d59-81a8-41c6cbc21a19` | 分析会话 `COMPLETED`；`GET /sessions/<sid>/runs` 返回 `total=0`，分析详情追踪面板显示“暂无执行记录”，不写新执行记录；随后已恢复 unified |
| 观测与导出 | `/settings/observability`、`/api/v2/llm/calls`、`/cost/summary`、`/calls/export`、`/runs/export` | 成本按币种分桶显示、未计价计数与项目/Agent 聚合并列；run 详情可打开；按项目筛选 calls 正确；调用与 run CSV 导出返回 200 且仅含元数据表头 |
| 旧会话只读 | legacy 会话分析详情/追踪页 | 页面只读展示，未触发模型调用或新增 run |

说明：浏览器实测覆盖单币种（CNY）展示与导出接口；多币种预算/聚合不相加、主备跨币种、SSRF、重定向阻断、append-only 触发器、快照失败 fail-closed 等由自动化测试覆盖。关键截图已保存至 `docs/assets/llm-e2e-provider.png`、`llm-e2e-model.png`、`llm-e2e-agent.png`、`llm-e2e-profile.png`、`llm-e2e-observability.png`、`llm-e2e-trace.png`。

## 7. 遗留风险与下一阶段依赖

- HTTPS 连接层固定 IP 时保留 SNI 依赖 `httpcore` 的 `sni_hostname` 扩展；若升级/替换传输库需回归验证。
- legacy 模式仅作紧急回退且不写新执行记录，退出条件见第 4 节；需至少保留一个发布周期并完成影响评估后移除。
- 本期为单实例设计，不包含多实例共享限流/预算强一致；`llm_call_record`/`execution_snapshot` 默认不自动清理，后续如需保留策略应增加配置与清理任务。
- 当前未自动保存完整 Prompt/Response 正文；若后续需要调试回放，需另行设计脱敏与存储策略。
- 浏览器实测未覆盖多币种 UI 与真实外部 Provider（使用 mock-llm）；生产接入需补充真实 Provider/模型能力声明与定价快照配置。

## 8. 验收复验修复（2026-12-30）

针对验收发现的 5 项必须修复问题及建议修复项完成以下变更，并补充回归测试：

1. **成本去重**：`pricing.py` 先拆分 `input_tokens - cached_input_tokens` 与 `output_tokens - reasoning_tokens` 再分别计费，避免供应商 `prompt_tokens`/`completion_tokens` 已包含 cached/reasoning 时重复计费。真实形状 `input=23, output=32, reasoning=32`、输入 0.001/输出 0.002 每 1K 现计算为 `0.000023 + 0.000064 = 0.000087`。
2. **环境 Key 边界**：`runtime._complete_provider` 仅在 Provider `base_url` 规范化后与 `LLM_BASE_URL`（未配置时默认端点）一致时注入 `LLM_API_KEY`；任意自定义空凭据 Provider 不再收到环境 Key。
3. **工具白名单语义**：`ResolvedConfig` 增加 `tools_configured`，显式空列表/交集为空/`replace` 空列表均代表零工具并阻止请求工具透传；未配置任何工具层（legacy 无 Agent 场景）才允许请求工具。默认种子 Agent 的 `tools` 改为内部工具清单全量（`list_tool_names()`）；前端 Agent 空列表文案修正为“无（禁止调用工具）”。
4. **思考能力兼容**：`thinking_kind=none` 抑制环境 `LLM_REASONING_EFFORT` 注入；`reasoning_effort` 支持 Model `provider_extensions.reasoning_effort_values`（兼容 `allowed_reasoning_effort` 等别名）校验与 `default_reasoning_effort`/`default_params.thinking` 默认值；Model/Profile 页面新增默认思考档位与允许档位配置；草稿测试与 Provider 测试不再硬编码 reasoning_effort。
5. **报告 run 关联**：`services/output/llm_client.py` 加载默认 Agent/Profile 并通过 `ExecutionContext` 写入 `project_id`、`triggered_by`、`agent_id/agent_key/agent_version`、`profile_id/profile_version`；API `generate_report` 传递当前用户为 `triggered_by`，output-service 将 session 的 `project_id` 与调用方传入 LLM 客户端。手动报告 LLM 路径测试断言 run/call 的项目、Agent、Profile 与触发人字段。

同时处理建议项：
- `auto_fallback` 策略下主模型 `capability_error` 在备用模型满足原能力时切换（不再被非重试错误提前终止）。
- Provider 连接测试复用该 Provider 首个/显式 Model 的真实能力与默认参数；无 Model 时返回 `400 PROVIDER_MODEL_REQUIRED`，前端在 `model_count=0` 时禁用按钮并提示先创建 Model。
- 观测页成本聚合新增 `scope=system_test` 分组，系统测试不再显示为 `Agent（legacy）`。
- `.gitignore` 放行 `docs/llm-execution-platform-implementation.md`，确保实施报告可随代码提交。
- 未将“能力测试逐项探测工具/结构化/多模态”改为真实探测，仍以基础模型调用+能力预检/计费记账为主，保留为后续质量增强项。

回归测试证据：
- `tests/unit/llm/test_resolver_pricing.py`：新增 cached/reasoning 去重、真实 usage 形状、空白名单/不相交白名单、`thinking_kind=none` 抑制环境 thinking、允许档位与默认档位测试。
- `tests/unit/llm/test_runtime.py`：新增空/不相交白名单阻止工具、环境 Key 仅匹配默认端点、thinking none/白名单校验、`auto_fallback` 能力错误切换测试。
- `tests/unit/llm/test_output_migration.py`：报告 run 写入并断言 `project_id`/`triggered_by`/默认 Agent 与 Profile 版本。
- `tests/unit/services/test_llm_admin_api.py`：新增模型 thinking 配置/能力测试（none 抑制 env、high 通过、非法 medium 拒绝）、Provider 无 Model 连接测试错误、报告生成 run 的项目/Agent 成本聚合断言。
- 前端：新增 Model/Profile 思考档位配置、Agent 空白名单文案与观测系统测试分组断言；重跑 `npm test -- --run` → **48 files / 150 tests passed**；`npx tsc --noEmit`、`npx eslint src`（0 error，仅 1 个既有 warning）、`npm run build` 均通过。

## 9. 设置页 LLM 菜单整合（验收补充）

按“参考主流 Agent 模型配置页、供应商与模型同一页面配置”的反馈收敛系统设置信息架构：

- 菜单收敛为「基础配置 / 模型配置 / Agent 配置 / 执行观测 / 平台与 Agent 集成 / 系统运维 / 审计与安全」；移除独立的“模型与 LLM”“Provider 管理”“Model 管理”“Agent 管理”“Profile 管理”入口。
- 新增 `LlmModelConfigPage`：同一页面内切换「模型 / 供应商连接」；新增/编辑模型时可在供应商下拉中选择“新建供应商（OpenAI 兼容）”，直接填写接口地址、API Key 并点击“测试连接”（调用 `/settings/llm/test` 草稿测试），保存时先创建 Provider 再创建 Model；Key 留空时自动生成稳定标识。
- 新增 `LlmAgentConfigPage`：同一页面内切换「Agent / Profile 策略」，保留 Agent 指令/工具白名单与 Profile 主备模型/预算/重试全部能力。
- 移除旧路由兼容：不再支持 `/settings/llm`、`/settings/providers`、`/settings/profiles` 与 `/settings?tab=*` 兼容映射；系统设置仅识别合并后的新分区路径（`/settings/models`、`/settings/agents`、`/settings/observability` 等），未知分区回落基础配置；同步删除旧兼容测试。
- 更新全局搜索入口、面包屑标签与前端测试（菜单数量、模型页内联新建供应商与测试连接、模型配置页切换供应商）。
