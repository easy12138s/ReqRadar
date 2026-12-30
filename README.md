# ReqRadar

**在修改项目之前，先理解你的项目。**

ReqRadar 是一个面向复杂软件项目的项目认知与变更影响分析平台。

它将分散在需求、业务规则、架构设计、源代码、技术决策和开发历史中的信息，组织成持续演进、可追溯的项目认知体系。

在实施变更之前，开发者和 AI Agent 可以借助 ReqRadar 理解项目背景、识别潜在影响、追溯决策依据，并发现需要关注的约束与风险。

> 当前版本：`2.0.0-alpha` · 核心能力持续迭代中

## 为什么需要 ReqRadar？

复杂软件项目的理解往往依赖分散的文档、代码探索，以及少数核心开发者的经验。

这带来了几个问题：

- **上下文割裂**：需求、代码、架构和技术决策分散在不同工具中。
- **知识流失**：业务规则、设计意图和技术决策难以持续沉淀。
- **变更风险**：难以准确判断一项需求或代码变更会影响哪些模块和业务。
- **AI 理解不足**：AI 编程 Agent 缺乏持续、可靠的项目上下文，难以真正理解项目。

ReqRadar 通过建立统一、可追溯、持续演进的项目认知，帮助开发者和 AI Agent 更准确地理解项目。

## 核心能力

### 项目认知

从多种项目数据源中构建结构化的项目认知：

- 业务领域与核心概念
- 需求与业务规则
- 系统架构与技术决策
- 业务模块与代码结构
- 风险、故障与开发经验

### 变更影响分析

在实施变更之前，分析变更可能带来的影响：

- 理解需求和变更的业务背景。
- 识别可能受影响的模块与代码。
- 关联相关需求、业务规则和技术决策。
- 评估潜在风险与依赖关系。
- 提供可追溯的分析依据和验证建议。

### 知识管理

随着项目持续演进，维护和治理项目知识：

- 组织结构化知识及其关联关系。
- 追踪知识来源与版本。
- 支持知识审核与审批。
- 区分事实、推断与人工确认。
- 识别过期、冲突和需要更新的知识。

### AI Agent 集成

通过 MCP 向 AI Agent 提供项目认知与分析能力。

Agent 可以检索项目知识、探索实体关系、分析变更影响，并在开发过程中使用项目专属上下文。

## 界面结构

- **全局顶栏**：单层横向顶栏，左侧 Logo 与横向全局导航（工作台 / 项目 / 需求库 / 分析中心 / 系统设置），右侧为搜索图标、通知与用户菜单；不再使用左侧常驻导航栏，也不常驻全局搜索输入框。
- **全局搜索**：点击顶栏搜索图标或按 `Ctrl/⌘ + K` 打开居中的独立搜索命令面板，支持全部 / 项目 / 需求 / 知识 / 页面范围切换、最近访问与常用入口、上下键选择与回车跳转、Esc 关闭；各页面原有的局部搜索/筛选保持不变。
- **项目上下文栏**：仅在项目空间路由显示于顶栏下方的一行，包含项目名、全站唯一的项目切换器、项目一级导航（总览 / 认知 / 变更分析 / 数据源）与项目设置齿轮；非项目页面不显示该栏。
- **认知局部导航**：项目认知内部使用侧边局部导航（全景 / 结构与关系 / 知识 / 历史），窄屏自动转为横向可滚动导航。
- **面包屑**：置于内容区域顶部，只表达对象层级（如 `项目 / 云 HIS / 认知 / 结构与关系`、`需求库 / 需求详情`）。

## 需求分析与发布流程

- **核心入口**：PM 在「分析 → 新建分析」录入原始需求（上传一个主需求文档，或直接填写原始需求正文，二选一）。分析重点/变更说明只作为分析指令，补充附件只作为分析证据，均不进入 Requirement 正文。
- **文档解析**：支持 `.md/.markdown/.txt/.pdf/.docx/.pptx/.xlsx/.html/.htm` 及图片资产；docx/pptx/xlsx 内嵌图片与独立图片保存到 L0，Markdown 中使用 `asset://<asset_id>` 引用并通过鉴权接口访问。图片 OCR/VLM 默认关闭，配置 `REQUIREMENT_IMAGE_OCR_ENABLED=true` 与 `REQUIREMENT_VISION_*` 后启用；纯图片/扫描件无可用文字时会提示启用 OCR 或手动填写正文。
- **草稿与版本**：`RequirementDocument` 保存需求稳定身份与工作草稿，`RequirementRelease` 保存不可变发布版本。再次分析已有需求时加载最新发布版本为基线，可仅分析当前版本或更新内容后分析；分析完成后由 PM 选择「发布为新版本」或「仅保存分析（不发布）」，未发布草稿不占版本号。
- **需求发布**：发布内容以原始需求标题/正文为准，分析报告与发布说明单独保存；`release_code` 稳定代表需求，版本按需求递增并生成 `supersedes` 版本边；PM 可人工确认本次分析引用的历史证据/历史知识节点，发布阶段不会自动挂靠研发资产、ModuleProfile 或代码模块。
- **Dev 开发后挂靠**：Dev 通过 MCP `propose_knowledge` 提交研发资产候选，传入 `requirement_id` 时会校验当前项目 Requirement 节点并生成真实关系边候选（默认 `relates_to`，可用 `relation_type` 指定注册表合法边），审批通过后写入 AGE；代码关联在开发完成后通过 ModuleProfile 关联及 `build_requirement_code_links` 建立。
- **分析上下文**：会话按 `raw_context_ids` 只注入本次绑定需求文档，主需求超长时按向量+关键词混合检索选段，补充附件仅在命中时按需检索（`analysis_focus` 作为查询指令）；旧会话可通过 `ANALYSIS_FULL_PROJECT_DOCUMENTS_ENABLED=true` 回退全项目文档注入，`ANALYSIS_QUERY_EMBEDDING_ENABLED=false` 可关闭查询向量降级纯关键词。
- **初始化/历史迁移**：数据源页「需求归档导入」仍用于新项目初始化批量导入，zip 内支持旧 Markdown 归档及 PDF/DOCX/PPTX/XLSX/HTML/TXT（复用 ingestion markitdown 转换与图片资产链路）；MemLake 迁移脚本仅用于历史数据迁移。
- **配置**：需求文档默认单文件上限 20MB（`DOCUMENT_UPLOAD_MAX_BYTES` / `REQUIREMENT_DOCUMENT_MAX_BYTES`），`REQUIREMENT_PUBLISH_V2_ENABLED` 可关闭新发布入口回退旧流程；ingestion-service 后台按 `CHUNK_VECTOR_REINDEX_ENABLED` / `CHUNK_VECTOR_REINDEX_INTERVAL_SECONDS` / `CHUNK_VECTOR_REINDEX_BATCH_LIMIT` 周期补建缺失或签名过期的 chunk 向量（也可调用 `POST /internal/v2/reindex/chunks`）；需安装 `markitdown[pdf,docx,pptx,xlsx,html]`（见 `services/ingestion/requirements.txt` 与 `pyproject.toml` 的 `documents` extra）。

## License

MIT License，详见 [LICENSE](LICENSE)。
