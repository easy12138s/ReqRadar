import type { SessionStatus } from '@/types/session';
import type { FreshnessStatus, KnowledgeType } from '@/types/knowledge';

export type StatusTone = 'success' | 'warning' | 'error' | 'info' | 'neutral' | 'accent';

export interface StatusConfig {
  color: string;
  bg: string;
  label: string;
  tone?: StatusTone;
}

export type ToneConfig = { label: string; tone: StatusTone; color?: string };

const toneColor: Record<StatusTone, string> = {
  success: 'var(--state-success)',
  warning: 'var(--state-warning)',
  error: 'var(--state-error)',
  info: 'var(--state-info)',
  neutral: 'var(--color-text-secondary)',
  accent: 'var(--rr-accent)',
};

const toneBg: Record<StatusTone, string> = {
  success: 'var(--state-success-bg)',
  warning: 'var(--state-warning-bg)',
  error: 'var(--state-error-bg)',
  info: 'var(--state-info-bg)',
  neutral: 'var(--state-neutral-bg)',
  accent: 'var(--rr-accent-bg)',
};

export function toneStatus(label: string, tone: StatusTone): StatusConfig {
  return { label, tone, color: toneColor[tone], bg: toneBg[tone] };
}

/* ===================== 会话状态 ===================== */
export const sessionStatusConfig: Record<SessionStatus, StatusConfig> = {
  CREATED: toneStatus('已创建', 'neutral'),
  ACTIVE: toneStatus('开放中', 'accent'),
  REVIEWABLE: toneStatus('可审阅', 'info'),
  NEEDS_ATTENTION: toneStatus('需关注', 'warning'),
  FINALIZING: toneStatus('固化中', 'warning'),
  FINALIZATION_FAILED: toneStatus('固化失败', 'error'),
  READY: toneStatus('就绪', 'info'),
  RUNNING: toneStatus('进行中', 'accent'),
  CHECKPOINTING: toneStatus('检查点中', 'warning'),
  COMPLETED: toneStatus('已完成', 'success'),
  FAILED: toneStatus('失败', 'error'),
  CANCELLING: toneStatus('取消中', 'warning'),
  CANCELLED: toneStatus('已取消', 'neutral'),
  TIMEOUT: toneStatus('超时', 'error'),
  ABORTED: toneStatus('已终止', 'error'),
  WAITING_INPUT: toneStatus('等待输入', 'warning'),
};

export const freshnessConfig: Record<FreshnessStatus, StatusConfig> = {
  active: toneStatus('活跃', 'success'),
  superseded: toneStatus('已替代', 'neutral'),
  deprecated: toneStatus('已废弃', 'warning'),
  stale: toneStatus('过期', 'error'),
  conflicted: toneStatus('冲突', 'warning'),
};

export const knowledgeTypeConfig: Record<KnowledgeType, { color: string; label: string; tone?: StatusTone }> = {
  ProjectProfile: { color: 'var(--state-info)', label: '项目画像', tone: 'info' },
  Requirement: { color: 'var(--state-warning)', label: '需求', tone: 'warning' },
  ModuleProfile: { color: 'var(--state-success)', label: '模块', tone: 'success' },
  Constraint: { color: 'var(--state-error)', label: '约束', tone: 'error' },
  Glossary: { color: 'var(--state-info)', label: '术语', tone: 'info' },
  Risk: { color: 'var(--state-warning)', label: '风险', tone: 'warning' },
  Incident: { color: 'var(--state-info)', label: '事件', tone: 'info' },
  Decision: { color: 'var(--rr-accent)', label: '决策', tone: 'accent' },
  CodeSnippet: { color: 'var(--state-info)', label: '代码', tone: 'info' },
  Solution: { color: 'var(--state-success)', label: '方案', tone: 'success' },
  DesignIntent: { color: 'var(--rr-accent)', label: '设计意图', tone: 'accent' },
  Pitfall: { color: 'var(--state-warning)', label: '踩坑', tone: 'warning' },
};

export const edgeTypeConfig: Record<string, { color: string; label: string }> = {
  implements: { color: 'var(--state-info)', label: '实现' },
  depends_on: { color: 'var(--state-info)', label: '依赖' },
  realized_by: { color: 'var(--state-info)', label: '实现为' },
  embodies: { color: 'var(--rr-accent)', label: '体现' },
  traces_to: { color: 'var(--state-info)', label: '追溯到' },
  conflicts_with: { color: 'var(--state-error)', label: '冲突' },
  duplicates: { color: 'var(--state-warning)', label: '重复' },
  relates_to: { color: 'var(--color-text-secondary)', label: '关联' },
  supersedes: { color: 'var(--state-warning)', label: '替代' },
  version_of: { color: 'var(--state-warning)', label: '版本' },
  described_by: { color: 'var(--state-success)', label: '描述' },
  references: { color: 'var(--state-success)', label: '引用' },
  affected_by: { color: 'var(--state-warning)', label: '受影响' },
};

export const auditActionConfig: Record<string, { color: string; label: string }> = {
  submit: { color: 'var(--state-info)', label: '提交候选' },
  approve: { color: 'var(--state-success)', label: '审批通过' },
  reject: { color: 'var(--state-error)', label: '审批拒绝' },
  write: { color: 'var(--rr-accent)', label: '写入节点' },
  update: { color: 'var(--state-info)', label: '更新' },
  verify: { color: 'var(--state-success)', label: '人工验证' },
  archive: { color: 'var(--state-warning)', label: '归档/废弃' },
  supersede: { color: 'var(--state-warning)', label: '替代' },
  archive_project: { color: 'var(--state-error)', label: '归档项目' },
  reindex: { color: 'var(--color-text-secondary)', label: '向量重建' },
  restore: { color: 'var(--state-info)', label: '恢复版本' },
};

export const batchTypeConfig: Record<string, { color: string; label: string }> = {
  submit_knowledge: { color: 'var(--state-info)', label: '知识提交' },
  submit_dev_artifacts: { color: 'var(--state-success)', label: '研发资产' },
  sync_requirement: { color: 'var(--state-warning)', label: '需求同步' },
  publish_requirement: { color: 'var(--state-warning)', label: '需求发布' },
  update_requirement_relations: { color: 'var(--state-info)', label: '关系更新' },
  update_node: { color: 'var(--rr-accent)', label: '节点修订' },
  publish_dev_artifacts: { color: 'var(--state-success)', label: '研发产出' },
  bind_requirement: { color: 'var(--state-info)', label: '需求绑定' },
  generate_rule_edges: { color: 'var(--state-info)', label: '规则关系' },
  profile_rebuild: { color: 'var(--rr-accent)', label: '画像重建' },
};

export const dimensionDefs = [
  { id: 'understanding', name: '需求理解', description: '需求是否清晰、完整、无歧义' },
  { id: 'impact', name: '影响分析', description: '对现有代码和模块的影响范围' },
  { id: 'risk', name: '风险评估', description: '安全、性能、依赖等潜在风险' },
  { id: 'change', name: '变更管理', description: '数据库变更、API 变更、配置变更' },
  { id: 'decision', name: '决策支持', description: '技术选型、架构决策、方案对比' },
  { id: 'evidence', name: '证据充分性', description: '支撑结论的证据是否充分' },
  { id: 'verification', name: '验证覆盖', description: '测试覆盖和验证方案完整性' },
] as const;

/* ===================== 扩展枚举（B 方案统一映射） ===================== */
export const projectStatusConfig: Record<string, ToneConfig> = {
  ready: { label: '就绪', tone: 'success' },
  creating: { label: '创建中', tone: 'info' },
  indexing: { label: '索引中', tone: 'accent' },
  indexing_ready: { label: '就绪', tone: 'success' },
  archived: { label: '已归档', tone: 'neutral' },
  stale: { label: '已过期', tone: 'warning' },
  error: { label: '异常', tone: 'error' },
  failed: { label: '异常', tone: 'error' },
};

export const indexStatusConfig: Record<string, ToneConfig> = {
  ready: { label: '索引就绪', tone: 'success' },
  indexing: { label: '索引中', tone: 'accent' },
  partial: { label: '部分就绪', tone: 'warning' },
  stale: { label: '已过期', tone: 'warning' },
  failed: { label: '索引异常', tone: 'error' },
  missing: { label: '未建立', tone: 'neutral' },
  unknown: { label: '未知', tone: 'neutral' },
};

export const sourceTypeConfig: Record<string, ToneConfig> = {
  git: { label: 'Git 仓库', tone: 'info' },
  local: { label: '本地目录', tone: 'neutral' },
  upload: { label: '压缩包上传', tone: 'info' },
  document: { label: '文档资料', tone: 'neutral' },
  empty: { label: '暂不接入', tone: 'neutral' },
};

export const dimensionToneMap: Record<string, ToneConfig> = {
  ready: { label: '就绪', tone: 'success' },
  partial: { label: '部分就绪', tone: 'warning' },
  empty: { label: '空', tone: 'neutral' },
  stale: { label: '已过期', tone: 'warning' },
  conflict: { label: '冲突', tone: 'error' },
};

export const dimensionLabels: Record<string, string> = {
  identity: '身份与背景',
  domain: '业务领域',
  architecture: '架构',
  technology: '技术与代码',
  data_integration: '数据与集成',
  governance: '工程治理',
  runtime_evolution: '运行与演进',
};

export const knowledgeStatusLabels: Record<string, string> = {
  approved: '已生效',
  archived: '已归档',
  pending: '待审',
  draft: '草稿',
  rejected: '已拒绝',
  stale: '已过期',
  superseded: '已替代',
};

export const provenanceLabels: Record<string, string> = {
  code_fact: '代码事实',
  document_fact: '文档事实',
  human_confirmed: '人工确认',
  ai_inferred: 'AI 推断',
  manual_curation: '人工整理',
  benchmark_prep: '基准数据准备',
};

export const impactLabels: Record<string, string> = {
  normal: '普通',
  important: '重要',
  critical: '关键',
};

export const batchStatusConfig: Record<string, ToneConfig> = {
  pending_review: { label: '待审批', tone: 'warning' },
  approved: { label: '已通过', tone: 'success' },
  rejected: { label: '已拒绝', tone: 'error' },
  processed: { label: '已处理', tone: 'info' },
  pending: { label: '排队中', tone: 'neutral' },
  running: { label: '执行中', tone: 'accent' },
  succeeded: { label: '已完成', tone: 'success' },
  failed: { label: '失败', tone: 'error' },
  cancelled: { label: '已取消', tone: 'neutral' },
  skipped: { label: '跳过', tone: 'neutral' },
};

export const taskStepLabels: Record<string, string> = {
  index_code: '代码索引',
  ingest_git: 'Git 历史',
  build_requirement_code_links: '需求关联',
  recompute_governance: '治理重算',
  audit: '审计归档',
};

export const evaluationCategoryLabels: Record<string, string> = {
  requirement_change: '需求变更',
  bug_regression: '缺陷回归',
  cross_module: '跨模块影响',
  data_compat: '数据兼容',
  architecture: '架构决策',
};

export const evaluationSplitLabels: Record<string, string> = {
  dev: '开发集',
  holdout: '保留集',
};

export const evaluationArmLabels: Record<string, string> = {
  A: 'A 组（对照）',
  B: 'B 组（上下文增强）',
  C: 'C 组（完整能力）',
};

export const evaluationStatusLabels: Record<string, string> = {
  draft: '草稿',
  reviewed: '已复核',
  locked: '已锁定',
  pending: '等待中',
  running: '运行中',
  completed: '已完成',
  failed: '失败',
  graded: '已评分',
  success: '成功',
  error: '失败',
};

