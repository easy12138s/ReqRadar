# Analysis Refactor v1.3 — P0 设计冻结

> 状态：已冻结（P0.1–P0.9、P0.11–P0.13）。基线：`openspec/changes/analysis-refactor/`。
> GitNexus 索引：10486 符号 / 42184 关系 / 540 社区 / 300 流程；核心待改符号影响分析均为 LOW（见 tasks 1.10）。

## 1. 领域 ER 图与 DDL 草案

```mermaid
erDiagram
  COGNITIVE_SESSION ||--|| CONVERSATION : has
  COGNITIVE_SESSION ||--o{ MESSAGE : via_conversation
  COGNITIVE_SESSION ||--o{ SESSION_INPUT : collects
  COGNITIVE_SESSION ||--o{ RUN : executes
  COGNITIVE_SESSION ||--o{ ARTIFACT : owns
  COGNITIVE_SESSION ||--o{ FINALIZATION : finalizes
  COGNITIVE_SESSION ||--|| RUNTIME_WIKIS : session_wiki
  COGNITIVE_SESSION ||--o{ RUN_INPUT_SNAPSHOT : snapshots
  CONVERSATION ||--o{ MESSAGE : contains
  RUN ||--o{ RUN_CHECKPOINT : checkpoints
  RUN ||--|| RUN_RESULT : produces
  RUN ||--o{ RUN_INPUT_SNAPSHOT : uses
  RUN ||--o{ TOOL_EXECUTION : calls
  RUN ||--o{ ARTIFACT_REVISION : sources
  ARTIFACT ||--o{ ARTIFACT_REVISION : revisions
  ARTIFACT_REVISION ||--o{ QUALITY_CHECK : checked_by
  QUALITY_CHECK ||--o{ QUALITY_OVERRIDE : overridden_by
  FINALIZATION ||--o{ FINALIZATION_STAGE : stages
  COGNITIVE_SESSION ||--o{ SESSION_WIKI_ENTRY : entries
  RUN ||--o{ NOTIFICATION : notifies
  PROJECT ||--o{ PROJECT_COGNITION_VERSION : versioned_by
```

### 主库新增/改造（public schema）

| 表 | 关键列 | 约束/索引 |
|---|---|---|
| `cognitive_sessions`（改造） | `session_id, project_id, user_id, status, title, source_session_id, source_artifact_revision_id, initial_cognition_version, schema_version, config, state, reviewable_at, finalization_started_at, completed_at, cancelled_at` | status CHECK 8 状态；`ix_sessions_project_created`；`source_session_id` 仅逻辑引用 |
| `conversation` | `id, session_id, status(OPEN/CLOSING/CLOSED), created_at, closed_at` | `uq_conversation_session` UNIQUE(session_id) |
| `message` | `id, conversation_id, session_id, sequence, role, message_type, content, payload, payload_schema_version, operation_id, run_id, artifact_refs, status, created_at` | `uq_message_conversation_sequence` UNIQUE(conversation_id, sequence)；`ix_message_operation_id` |
| `session_input` | `id, session_id, message_id, run_id, input_type, content, structured_data, created_by, created_at` | `ix_session_input_session` |
| `run` | `id, session_id, conversation_id, run_type, status, triggered_by_message_id, input_snapshot_id, profile_snapshot_id, result_artifact_ids, error_code, error_message, termination_reason, budget, rounds_used, tool_calls_used, lease_owner, lease_expires_at, schema_version, created_at, started_at, finished_at` | 部分唯一索引 `uq_run_active_session ON run(session_id) WHERE status IN ('PENDING','RUNNING','WAITING_USER')` |
| `run_input_snapshot` | `id, run_id, cognition_version, project_wiki_snapshot, session_wiki_snapshot, evidence_refs, artifact_revision_refs, created_at` | `run_id` UNIQUE；不可变 |
| `run_checkpoint` | `id, run_id, version, stage, state, frozen_versions, wiki_revision, created_at` | `uq_run_checkpoint_version` UNIQUE(run_id, version) |
| `run_result` | `id, run_id, schema_version, content, content_hash, created_at` | `run_id` UNIQUE；不可变触发器/仓储拒绝更新 |
| `tool_execution` | `id, run_id, session_id, tool_name, tool_tier, arguments, output_ref, output_hash, summary, summary_meta, status, error, duration_ms, created_at` | `ix_tool_execution_run` |
| `artifact` | `id, session_id, artifact_type(REPORT/PLAN), current_revision_id, status, created_at, updated_at` | `ix_artifact_session` |
| `artifact_revision` | `id, artifact_id, revision_no, parent_revision_id, content, metadata, source_run_id, source_type, validation_status, quality_status, created_by, created_at, schema_version, template_key, template_version, run_result_id` | `uq_artifact_revision_no` UNIQUE(artifact_id, revision_no)；追加式不可变 |
| `quality_check` | `id, revision_id, layer(DETERMINISTIC/SEMANTIC), status(PASS/WARN/FAIL), findings, input_snapshot, output_snapshot, model_meta, created_at` | `ix_quality_check_revision` |
| `quality_override` | `id, revision_id, quality_check_id, actor, reason, original_status, overridden_status, created_at` | 原始检查记录不改写 |
| `finalization` | `id, session_id, status, idempotency_key, operation_id, started_at, finished_at, created_at` | `uq_finalization_idem` UNIQUE(idempotency_key)；活跃唯一 |
| `finalization_stage` | `id, finalization_id, stage, status, attempt, started_at, finished_at, error, idempotency_key` | `uq_finalization_stage` UNIQUE(finalization_id, stage) |
| `runtime_wiki_entries`（改造） | 增加 `memory_type, expires_at, supersedes, conflicts_with, schema_version, source_session_id, source_run_id, created_by` | `content` 仅为 `runtime_wiki_entries` 的可重建投影 |
| `notification` | `notification_id, recipient_user_id, project_id, session_id, run_id, notification_type, payload, created_at, read_at, action_required` | `ix_notification_recipient` |
| `idempotency_key` | `id, scope, key, request_hash, response_ref, status, created_at` | UNIQUE(scope, key) |
| `analysis_audit_log` | `id, project_id, session_id, actor, action, target_type, target_id, result, reason, idempotency_key, context, created_at` | 追加式 |
| `project_cognition_version` | `id, project_id, version_no, source_nomination_id, approval_batch_id, build_task_id, status, idempotency_key, created_at` | UNIQUE(project_id, version_no)；UNIQUE(idempotency_key) |
| `agent.model_role`（改造） | `model_role` nullable + 任务角色迁移别名 `requirement_analysis→primary_analysis` | 既有 `config_version` 版本快照保留 |

### knowledge schema（knowledge-service 归属）

| 表 | 关键列 | 约束 |
|---|---|---|
| `project_wiki_entry` | `id, project_id, section, key, content, content_fingerprint, memory_type, status, confidence, source_refs, supersedes, conflicts_with, schema_version, created_by, created_at, updated_at` | UNIQUE(project_id, content_fingerprint) 去重；显式冲突关系；无 embedding 列 |
| `project_wiki_revision` | `id, entry_id, revision, snapshot, created_at` | UNIQUE(entry_id, revision) |
| `knowledge_nomination` | `id, project_id, content_fingerprint, knowledge_type, title, content, payload, status, approval_batch_id, submitted_by, submitted_at, processing_status` | UNIQUE(project_id, content_fingerprint) 主提名去重；处理状态字段分别记录审批/写入/索引/构建/reconcile |
| `knowledge_nomination_source` | `id, nomination_id, source_type(AGENT/USER/FINALIZATION), session_id, run_id, actor, source_refs, created_at` | 多来源记录，不合并丢失 |
| `knowledge_nomination_duplicate` | `id, nomination_id, duplicate_nomination_id, reason, created_at` | 保留重复提名关系 |
| `knowledge_consumption` | `id, knowledge_id, project_id, session_id, run_id, consumer_type, referenced_at, reference_count` | 仅统计，不改 knowledge confidence |

## 2. 状态机与 API 契约

### Session 8 状态（`reqradar/cognitive_rt/domain/session.py`）

合法转换：`CREATED→ACTIVE`；`ACTIVE↔REVIEWABLE`；`ACTIVE↔NEEDS_ATTENTION`；`REVIEWABLE→NEEDS_ATTENTION`；`ACTIVE/REVIEWABLE/NEEDS_ATTENTION→FINALIZING`（Finalization 校验）；`FINALIZING→COMPLETED | FINALIZATION_FAILED`；`FINALIZATION_FAILED→FINALIZING`（重试）；`CREATED/ACTIVE/REVIEWABLE/NEEDS_ATTENTION→CANCELLED`。`COMPLETED` 为只读终态，禁止任何回退；`REVIEWABLE` 可继续建 Run 回 `ACTIVE`。

### Conversation / Run / Artifact / Finalization

- Conversation：`OPEN→CLOSING→CLOSED`；Session 1:1（唯一约束）；`FINALIZING/COMPLETED` 拒绝写入。
- Run：`PENDING→RUNNING→SUCCESS|PARTIAL|FAILED|CANCELLED|WAITING_USER`；`WAITING_USER→RUNNING|CANCELLED`；单 Session 仅一个活跃 Run（PENDING/RUNNING/WAITING_USER）。
- Artifact：`ACTIVE→FROZEN`；Revision 追加式 `revision_no+1`，`expected_parent_revision_id` CAS 冲突返回 409。
- Finalization：`PENDING→RUNNING→SUCCEEDED|FAILED`；7 阶段顺序 `REPORT_VALIDATION → ARTIFACT_FREEZE → SESSION_WIKI_FREEZE → PROJECT_WIKI_PROCESSING → KNOWLEDGE_CANDIDATE_DETECTION → USAGE_AGGREGATION → SESSION_COMPLETION`；核心阶段失败→`FINALIZATION_FAILED`，非核心失败可重试但不阻塞 `COMPLETED`。

### BFF↔内部 API 契约（BFF 前缀 `/api/v2`，cognitive-rt 前缀 `/internal/v2/analysis`）

| 方法/路径 | 请求/响应要点 | 幂等 |
|---|---|---|
| `POST /api/v2/sessions` | 多来源输入快照 → `{session_id, conversation_id, status, input_snapshot}` | `Idempotency-Key` |
| `GET /api/v2/sessions` / `GET /api/v2/sessions/{id}` | 列表/详情（含 artifacts/revisions/runs/finalization） | 只读 |
| `POST /api/v2/sessions/{id}/finalize` | 触发 Finalization → `{operation_id, finalization_id, status}` | `Idempotency-Key`，重复返回首次 operation_id |
| `POST /api/v2/sessions/{id}/cancel` | 取消 Session/Run | 幂等 |
| `POST /api/v2/sessions/{id}/conversation/messages` | `{content, message_type?, payload?}` → Message + operation_id | `Idempotency-Key` |
| `GET /api/v2/sessions/{id}/conversation/stream` | SSE；支持 `Last-Event-ID` 头/`last_event_id` 查询 | 只读 |
| `GET/POST /api/v2/sessions/{id}/artifacts...` | Artifact/Revision/Quality/Override/Evidence | Revision 用 CAS + 幂等键 |
| `GET /api/v2/sessions/{id}/runs` / `.../checkpoints` | Run/checkpoint 查询与恢复/取消 | 恢复幂等 |
| `GET/PUT /api/v2/sessions/{id}/wiki` | Session Wiki 条目与检索 | 写入幂等 |
| `GET /api/v2/notifications` / `POST /api/v2/notifications/{id}/read` | 通知读/已读 | 只读/幂等 |
| `WS /api/v2/ws/notifications` | 全局通知推送 | - |
| `GET /api/v2/projects/{id}/nominations` / `POST .../nominations` | Knowledge Nomination 查询/创建/审批 | `Idempotency-Key` |
| `GET /api/v2/projects/{id}/wiki` / 检索 | Project Wiki 查询 | 只读 |
| `GET /api/v2/sessions/{id}/revisions/{rev}/evidence` | evidence_id 解析 | 只读 |

错误语义：`400 VALIDATION_ERROR`、`401 UNAUTHORIZED`、`403 FORBIDDEN/READ_ONLY`、`404 NOT_FOUND`、`409 STATE_CONFLICT/REVISION_CONFLICT/IDEMPOTENCY_CONFLICT`、`422 SCHEMA_ERROR`、`503 DEPENDENCY_UNAVAILABLE`。

## 3. 内部权限 principal 传递协议

BFF 验证 JWT 后向内部请求注入签名头：

```
X-Principal-User-Id: <user uuid>
X-Principal-Project-Id: <project uuid>
X-Principal-Roles: project_admin,developer
X-Principal-Request-Id: <request uuid>
Idempotency-Key: <key>
X-Principal-Timestamp: <unix seconds>
X-Principal-Signature: hex(HMAC-SHA256(PRINCIPAL_SIGNING_KEY, canonical(user|project|roles|request|ts|method|path)))
```

- `PRINCIPAL_SIGNING_KEY` 默认回落 `INTERNAL_API_KEY`；签名错误/过期（±300s）/缺失 → 401。
- 内部服务写接口（cognitive-rt `/internal/v2/analysis/*`、knowledge-service `/internal/v2/wiki|nominations|consumption`）强制校验 principal；无 principal 写请求拒绝（`PRINCIPAL_REQUIRED`）。
- 跨项目校验：principal.project_id 必须等于目标 Session/Artifact/Nomination 所属项目，否则 403 且不泄露数据。
- 只读/写权限：`viewer` 仅只读；`developer/member` 可写 Session 内容；`project_admin` 可覆盖语义质量警告；服务内部主体需显式 `service` role。
- MCP 委托：integration-service 经 BFF `/api/v2/...` 附带调用者 MCP Key 解析后的 principal，不直连内部接口。
- 改造点：`services/api/authz.py`（注入）、`services/api/analysis_proxy.py`（转发）、`reqradar/cognitive_rt/domain/principal.py`（校验依赖）、`services/knowledge` 内部写路由（复用签名校验）。

## 4. Project Wiki × 知识库 × Project Cognition 边界

- `cognition_view.py` / `cognition_audit.py` 为只读聚合读模型，无版本字段、不落库、不触发构建（已核对）。全仓无 `project_cognition_version` 实现 → 新建表归 ingestion-service 独占写入，暴露 `GET /internal/v2/projects/{project_id}/cognition/version`；BFF/cognitive-rt 只读该接口。
- Session Wiki：`reqradar/cognitive_rt/runtime/wiki.py` + `runtime_wiki_entries` 唯一事实源，`runtime_wikis.content` 投影；活跃期可写、Finalization 冻结、完成后 30 天清理（保留审计/引用元数据）。
- Project Wiki：归 knowledge-service，存 knowledge schema；内容指纹 = `sha256(normalize(title + content))`（NFC、去空白、小写）；同指纹合并来源引用；不同指纹即使语义相近也保留独立；冲突仅显式 `conflicts_with/supersedes`；检索仅 SQL 过滤（section/key/keyword/memory_type/status/confidence/time），禁止 embedding/向量依赖。
- 正式知识：Project Wiki 自动整理不直接写 knowledge_node；Knowledge Nomination（三来源：Agent、用户、Finalization 检测器）经指纹去重 → 映射 ApprovalBatch → 审批通过 outbox → knowledge 写入/索引/图谱 → ingestion `CognitionBuildTask(task_type=cognition_reconcile)` → `project_cognition_version` 递增。
- 知识消费：工具返回/上下文注入写 `knowledge_consumption`，不改 confidence。

## 5. Artifact 证据引用契约

- 持久化契约使用稳定不可变 `evidence_id`（`evidence_records.id` / `run_evidence.evidence_id`），禁止以 `[ev-001]`/`S#` 作为持久化引用。
- Revision 正文与 Frontmatter 中引用格式：`{{evidence:ev-<id>}}` 或 frontmatter `evidence_ids: ["..."]`；解析器提取所有引用并在同 Project 校验存在性。
- 前端展示编号（S1..Sn）仅由 `EvidenceList` 按顺序生成，与持久化 ID 解耦。
- 示例 Revision Frontmatter：

```yaml
template_key: REQUIREMENT_ANALYSIS
template_version: v1
title: 登录改造影响分析
status: draft
evidence_ids:
  - ev-0001
risks: 2
```

服务端忽略 `risks` 等统计声明并按正文重算，同时写 warning。

## 6. 旧模块断链清单

| 类别 | 位置 | 处置 | 阶段 |
|---|---|---|---|
| 前端页面/组件 | `SessionDetailPage/SessionEventsPage/CheckpointsPage/ReportPage/AnalysisCreatePage/SessionListPage/components/analysis/SessionViewTabs|AnalysisContextBar` | 删除或并入新工作空间/只读页 | P7 |
| 前端外部消费者 | `DashboardPage/ProjectOverviewPage/AppLayout/AppBreadcrumb/GlobalSearchDialog` | 改新 API/路由 | P7 |
| 前端 hooks/api | `useSessionWebSocket`、`api/{sessions,reports,evidence,checkpoints,execution}.ts` | 替换为 SSE/通知 hook 与 `api/analysis.ts`（保留兼容导出直到 P7 完成） | P7 |
| BFF 分析路由 | `services/api/app.py` L588–1068（sessions/ws/evidence/dimensions/checkpoints/wiki） | 抽出到 `analysis_proxy.py/analysis_sse.py/analysis_notifications.py`；旧 WS 返回 410 | P1/P6 |
| BFF 报告/Trace 路由 | `services/api/app.py` L2091–2190（trace/reports） | Trace 迁至 run 查询；旧 reports 生成下线 | P1/P3 |
| MCP 工具 | `services/integration/mcp_tools.py` 21 工具中分析读取类（报告/会话/证据） | 改为经 BFF/领域 API + principal；需求/知识工具保留 | P3/P8 |
| 后端旧模块 | `DimensionResult/dimension.py`、`final_report_data`、`cognition/prompts/analysis_phase.py` | 新路径不读写；P8 清理/归档，旧表保留到清理脚本执行 | P2/P8 |
| output-service | `services/output/*`、`reqradar/output_svc/report.py` | 收敛为无状态渲染/导出；删除 LLM 兜底与 `_INLINE_FALLBACK_TEMPLATE` | P3 |
| 数据表/索引 | `dimension_results`、`final_report_data`、旧 `checkpoints`、旧 session 数据 | 清理/归档脚本 dry-run → backup → 清理 | P1/P8 |

## 7. 旧数据清理/归档方案与脚本规格

脚本 `scripts/cleanup_legacy_analysis.py`：
- 参数：`--database-url` / `--dry-run`（默认）/`--backup-dir` /`--execute` /`--include-dimensions` /`--vacuum-sqlite`。
- 步骤：盘点 `cognitive_sessions`、`events`、`checkpoints`、`dimension_results`、`evidence_records`、`runtime_wikis*`、`output_tasks`、`knowledge_outbox` 计数 → 检查 `knowledge_outbox.ref/session` 与 `requirement_code_links`/评测引用 → 备份 JSON → 仅删除旧分析域行（不触碰需求/项目/文档/发布/审批/新分析表）→ 重复执行结果一致。
- 幂等：按表存在性与 row 计数执行，无数据时 no-op；不回滚新表 `run/artifact*/finalization/notification/idempotency_key`。

## 8. 运行时部署假设与恢复载体

- 第一期允许单实例 cognitive-rt 进程（内存事件/SSE 缓存仅作加速），但 Run/Finalization 状态以 DB 为准。
- Run 执行器：DB 原子领取（`UPDATE ... WHERE status='PENDING'` 或条件更新）+ `lease_owner/lease_expires_at` 心跳；崩溃扫描超时租约 → 恢复或标记失败。
- Finalization：`finalization_stage` 记录每阶段状态；启动扫描 `PENDING/RUNNING` 且过期租约，从首个未完成阶段继续；复用 `CognitionBuildTask` 租约/步骤模式。
- `_sessions/_active_agents` 内存字典收敛为只读缓存，重启后从 DB 重建；新 API 不依赖内存状态。
- 受影响文件：`reqradar/cognitive_rt/harness/{run_executor,recovery}.py`、`finalization/*`、`runtime/server.py`。

## 9. 创建输入能力保留清单与 Session 输入快照

对照 `AnalysisCreatePage` / `requirement_inputs.py` / `project_documents.py`，快照字段：
- `requirement_inputs[]`：`kind=published`（`release_id, release_code, version, title, selected_chunks[{chunk_id, section_path, position, content}]`）、`kind=draft`（`title, content`）；
- `requirement_text` 草稿全文、`attachments[]`（`document_id/asset_id/name/url`）、`raw_context_ids[]`、`analysis_focus`、`depth`、`source_session_id`、`source_artifact_revision_id`、`initial_cognition_version`、`schema_version`。
- 创建时深拷贝冻结到 `cognitive_sessions.config` + `session_input`（初始输入）；后续需求版本/chunk 变化不影响快照（测试覆盖）。

## 10. 水位 Diff 遗留风险（P0.11）

| 结论 | 依据 |
|---|---|
| 是否仍生成 | 是；`reqradar/knowledge_svc/application/watermarks.py::create_watermark_row` 由 `approval/executor.py` 在 Profile 审批通过时写入 `cognition_watermark`；`services/api/app.py` L3010–3049 暴露 watermark/diff 查询 |
| 资源消耗 | 低；仅审批通过时插入一行 + 查询时计算节点 diff（`diff_watermarks`） |
| 潜在消费者 | 前端认知历史/watermark 页面（`/api/v2/projects/{id}/cognition/watermarks|changes`），当前无自动化消费 |
| 可否安全关闭 | 可停止生成，但需保留历史查询兼容；本期不关闭，仅登记遗留风险 |
| 后续归属 | knowledge-service（Project Cognition 版本/审计）在后续版本统一收编；本项目不删表不改行为 |

## 11. `workspace-context-continuity` 冲突与路由重定向映射

| 旧路由/书签 | 新路由 | 说明 |
|---|---|---|
| `/sessions/:id/events` | `/analysis/sessions/:id?view=execution` | 活跃工作空间执行记录视图；已完成只读页执行记录 |
| `/sessions/:id/checkpoints` | `/analysis/sessions/:id?view=execution&tab=checkpoints` | 合并到执行记录/检查点视图 |
| `/sessions/:id` | `/analysis/sessions/:id` | 活跃三栏工作空间或只读页（按 status） |
| `/sessions` | `/analysis/sessions` | 列表页 |
| `/analysis/create` | `/analysis/new` | 创建页（历史来源引用） |
| `/projects/:projectId/sessions/:id/...` | `/projects/:projectId/analysis/sessions/:id` | 项目上下文路由保持项目作用域 |

P7 同步更新主规范 `openspec/specs/workspace-context-continuity/spec.md` 中旧 `/sessions/:id/events` 与 `/checkpoints` 书签描述。

## 12. 提示词与模型角色架构决策（P0.13）

- 五模型角色：`primary/auxiliary/report/conversation/review`（v1.3 显式取代 v1.2 D12 四角色冻结稿）。
- 任务 Agent：`primary_analysis`（旧 `requirement_analysis` 迁移别名）、`report_generation`、`review_quality`、`conversation_intent`、`conversation_reply`、`auxiliary_retrieval`、`auxiliary_summary`、`auxiliary_wiki`；每个任务 Agent 有唯一 `system_prompt`、`tools` 白名单、`run_params`、`model_role`。
- 方案 A：primary 只输出结构化结论 JSON 落不可变 `run_result`；report 渲染 Markdown+Frontmatter `ArtifactRevision`；review 独立审查（`review_quality` 独立提示词；未配置 `review` 角色时回退 `primary` 模型配置）。
- `PromptAssembler` 纯确定性顺序：平台不可覆盖规则 → Agent.system_prompt → context_config 白名单片段/语言 → 生效工具说明（ToolRegistry manifest 稳定排序）→ 输出协议；动态数据/外部正文只进 user/context；记录 `assembler_version` 与 prompt hash。生效工具 = Agent 白名单 ∩ 平台角色/run_type 允许集；空白名单=无工具；LOCAL_VALIDATION 去掉 Mutation。
- 模板 `TemplateRegistry` 单一来源（REQUIREMENT_ANALYSIS/CHANGE_IMPACT/TECHNICAL_INVESTIGATION/PLAN/VALIDATION_RECORD），同时产出 prompt 片段、Frontmatter Schema、确定性质检规则、渲染映射；`run_type→template_type` 由服务端映射并冻结版本。
- 预算优先级：服务端 `RUN_TYPE_BUDGET_DEFAULTS`（FULL 30 / INCREMENTAL 12 / LOCAL 8 / PLAN 12）→ `Agent.run_params.default` → `by_run_type[run_type]` → 服务端覆盖白名单（用户/LLM 不得放大）。
- 对话两步：`conversation_intent` 严格 JSON（intent/params/confidence）→ Dispatcher Schema/业务/权限/幂等校验 → `conversation_reply` 生成回复/卡片；低置信度/Schema 失败/超时不写不建 Run。
- 预览：保留配置解析预览，新增 `mode=assembled`（脱敏样例/已有 Session-Run 快照/粘贴沙盒；无 LLM/工具/落库副作用）。
- 冻结恢复：Run 多角色快照记录任务 Agent key/version、model_role、Profile version、模板 key/version、`system_prompt_hash`、`assembler_version`、生效预算；Checkpoint 冻结；缺失冻结版本显式失败，不静默升级。
- 规范映射：以上逐条对应 `specs/analysis-prompt-configuration` 与 `specs/analysis-model-routing` 场景。
