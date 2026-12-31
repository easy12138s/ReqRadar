# ReqRadar

**在改代码之前，先让 AI 理解你的项目。**

你让 AI 修改一个支付模块，它知道如何阅读代码，却未必知道为什么这个模块必须先查缓存再回源，也不知道三年前为什么放弃了另一个技术方案。

这些信息散落在需求文档、业务规则、架构决策、代码结构和开发历史中，很少被真正组织起来。

ReqRadar 将这些分散的信息构建成持续演进、可追溯的项目认知体系。在代码变更之前，帮助开发者和 AI Agent 理解项目背景、识别潜在影响、发现风险，并提供有来源依据的分析结论和验证建议。

它不仅关注代码之间的关系，更关注代码背后的业务、规则、决策和历史。

> 当前版本：`2.0.0-alpha` · 支持本地部署 · MCP 集成 · MIT License

![变更影响分析报告](docs/assets/readme-impact-report.png)

---

## 为什么需要 ReqRadar？

AI 编程工具已经能够阅读代码、搜索文件、分析调用关系，甚至自主完成复杂的代码修改。

但代码并不能完整表达一个项目。

- **上下文割裂**：需求、业务规则、架构设计和技术决策分散在不同工具中。
- **知识流失**：设计意图、历史决策和开发经验依赖人员记忆，难以持续沉淀。
- **变更风险**：代码层面的修改可能影响业务流程、关联模块和既有规则，但这些关系往往不够直观。
- **AI 理解不足**：Agent 每次接手新任务，都需要重新探索项目，缺少持续、可靠的项目上下文。

ReqRadar 补充的是代码本身无法完整表达的项目认知。

它将需求、业务规则、技术决策、历史经验、风险和验证依据，与项目结构及代码关联起来，让开发者和 AI Agent 不只是知道代码在哪里，还能理解代码为什么这样实现。

## 核心能力

### 项目认知（Project Cognition）

从多种项目数据源中提取、组织和关联项目知识，逐步构建完整的项目认知体系。

- 业务领域与核心概念
- 需求与业务规则
- 系统架构与技术决策
- 业务模块与代码结构
- 模块依赖与实体关系
- 风险、故障与开发经验

### 变更影响分析（Change Impact Analysis）

在实施变更之前，结合需求上下文和项目认知，分析变更可能带来的影响。

- 理解需求和变更的业务背景
- 识别潜在受影响的模块与代码
- 关联相关需求、规则和技术决策
- 评估风险、依赖与潜在冲突
- 提供分析证据、来源和验证建议

### 知识治理（Knowledge Governance）

项目知识不是一次性生成的文档，而是随着项目演进持续维护的资产。

- 结构化组织知识及其关联关系
- 追踪知识来源与版本
- 支持知识审核与审批
- 区分事实、推断与人工确认
- 识别过期、冲突和需要更新的知识

### AI Agent 集成（Agent Integration）

通过 MCP 向外部 AI Agent 提供项目认知和变更分析能力。

Agent 可以检索项目知识、探索实体关系、分析变更影响，并在开发过程中获取项目专属上下文。

---

## 产品展示

![项目认知全景](docs/assets/readme-cognition-overview.png)

**项目认知**

从需求、代码、架构和历史资料中构建项目画像，了解项目的业务领域、系统结构和关键知识。

![结构与关系图谱](docs/assets/readme-cognition-structure.png)

**结构与关系**

探索业务模块、代码模块及其依赖关系，理解项目内部的结构和关联。

![变更影响分析报告](docs/assets/readme-impact-report.png)

**变更影响分析**

围绕具体需求开展分析，查看受影响模块、相关知识、风险判断和验证建议，并追溯结论依据。

![知识管理](docs/assets/readme-knowledge.png)

**知识管理**

持续维护项目知识，追踪来源和版本，通过审核机制保证认知质量。

---

## 工作方式

ReqRadar 围绕项目建立持续演进的认知体系，将项目资料、结构化知识、分析结果和开发过程中的新知识连接起来。

```text
项目数据
需求 · 文档 · 代码 · Git · 技术资料
          │
          ▼
     数据接入与构建
          │
          ▼
       项目认知
业务知识 · 架构 · 代码结构 · 关系图谱
          │
          ▼
      变更影响分析
背景理解 · 影响识别 · 风险评估 · 验证建议
          │
          ▼
      开发者 / AI Agent
          │
          ▼
       知识持续沉淀
决策 · 经验 · 关联 · 审核 · 认知演进
          │
          └─────────── 回到项目认知
```

核心原则：

- **项目是上下文主体**：所有知识、分析和关联都围绕具体项目组织。
- **认知持续演进**：项目知识随着需求、代码和开发过程不断更新。
- **结论有据可查**：分析结果尽可能关联来源、证据和判断属性。
- **人和 Agent 协同**：Agent 负责探索与分析，人负责审核、确认和决策。

## 快速开始

### 环境要求

- Docker
- Docker Compose
- 可用的 LLM API（OpenAI 兼容接口，默认配置为 MiniMax）
- 首次构建需下载本地 embedding / rerank 模型（可在 `.env` 中调整模型下载与服务配置）

### 安装与启动

```bash
git clone https://github.com/easy12138s/ReqRadar.git
cd ReqRadar
cp .env.example .env
```

修改 `.env` 中的 `LLM_API_KEY`，并替换 `JWT_SECRET`、`INTERNAL_API_KEY`、`REQRADAR_DEFAULT_ADMIN_PASSWORD` 等部署密钥与管理员密码。

使用低冲突本地端口启动（Web `:28080`、API `:28000`、MCP `:29000`）：

```bash
docker compose -f docker-compose.yml -f docker-compose.local.yml up -d
```

### 开始使用

1. 打开 `http://localhost:28080/app/v2/`。
2. 使用用户名 `admin` 和 `.env` 中设置的 `REQRADAR_DEFAULT_ADMIN_PASSWORD` 登录。
3. 在系统设置或 `.env` 中配置 LLM 服务。
4. 创建项目。
5. 接入项目需求、代码及其他资料。
6. 等待项目认知构建完成。
7. 创建变更分析，查看分析报告。

详细部署步骤和配置说明：

[Getting Started](docs/getting-started.md)

---

## AI Agent 接入

ReqRadar 提供 MCP 接口，可以接入支持 MCP 协议的 AI Agent。

通过 MCP，Agent 能够在执行开发任务时访问项目认知，而不必每次从零开始探索整个项目。

支持的 Agent 和具体配置方式：

- OpenCode
- Claude Code
- Codex
- Trae
- 其他支持 MCP 的客户端

[查看 MCP 集成指南](docs/mcp.md)

---

## 技术与架构

ReqRadar 采用模块化架构，围绕数据接入、项目认知、变更分析、知识治理和 Agent 集成组织核心能力。

主要设计方向：

- 多源项目数据接入（Git 仓库、本地目录、压缩包与文档资料）
- 四层认知资产模型（L0 原始上下文、L1 结构化事实、L2 分析记录、L3 持久化知识）
- 混合检索与关系图谱（向量检索、全文检索与实体关系图谱）
- 可追溯分析运行时 v1.3（Session 8 状态、Conversation/Run/ArtifactRevision/Quality Gate/Finalization、POST+SSE 会话流与全局通知 WS、Session/Project Wiki、五模型角色与 PromptAssembler）
- 项目级 MCP 访问（绑定项目的 Access Key、工具权限、审批与调用审计）

技术栈：React 19 + Ant Design 6 + Vite 8、FastAPI、PostgreSQL 17 + Redis、Docker Compose。

## License

MIT License，详见 [LICENSE](LICENSE)。
