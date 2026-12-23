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
- **项目记忆系统** — 积累领域知识库（术语表、模块关系、历史经验），越用越懂你的项目
- **多格式文档支持** — PDF / DOCX / PPTX / XLSX / HTML / Markdown 等格式自动解析
- **隐私优先架构** — 本地部署，支持 OpenAI / Ollama / 自定义 LLM 接口
- **MCP Server 内置** — 随 Web 服务自动启动，AI 编码工具一键接入
- **访问密钥管理** — 为每个开发者生成独立授权 Key，支持吊销和审计追踪
- **需求发布机制** — 将分析报告发布为稳定版本，MCP 只能查询已确认的需求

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
// 开发者通过 MCP 调用检索项目知识/需求：
search_requirements(query="登录")
→ 找到 REQ-LOGIN-001 v1.0

search_project_knowledge(query="用户登录")
→ 返回相关知识条目（术语表、架构约束、历史决策、风险与代码位置）

get_project_knowledge(project_id="<项目 ID>", node_type="Glossary")
→ 返回项目术语表（JWT = JSON Web Token, bcrypt = 密码哈希算法）

get_knowledge_context(node_id="<知识节点 ID>")
→ 返回单条知识的完整上下文、来源与关联关系
```

开发者直接开始写代码，AI 助手已经"理解"了这个需求的全部上下文。

#### 第四步：持续沉淀项目记忆

开发过程中发现新的术语、约束或风险时，可以通过 MCP 提交候选知识：

```text
propose_knowledge(
  operation_id="login-flow-001",
  entity_type="Decision",
  title="登录令牌有效期",
  content="Access Token 有效期 24 小时，Refresh Token 绑定设备指纹",
  properties={...}
)
→ 进入待审队列，审批通过后成为项目长期知识
```

后续分析任务会自动检索这些知识，避免重复踩坑、保持团队口径一致。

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
