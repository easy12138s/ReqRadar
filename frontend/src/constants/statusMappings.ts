import type { SessionStatus } from '@/types/session';
import type { DimensionStatus } from '@/types/dimension';
import type { FreshnessStatus, KnowledgeType } from '@/types/knowledge';
import type { CheckpointType } from '@/types/checkpoint';
import type { EventType } from '@/types/event';

/**
 * 状态展示配置：统一管理颜色、背景色与文案
 */
export interface StatusConfig {
  color: string;
  bg: string;
  label: string;
}

/* ===================== 会话状态 ===================== */

export const sessionStatusConfig: Record<SessionStatus, StatusConfig> = {
  CREATED: { color: '#94A3B8', bg: 'rgba(148,163,184,0.1)', label: '已创建' },
  READY: { color: '#3B82F6', bg: 'rgba(59,130,246,0.1)', label: '就绪' },
  RUNNING: { color: '#7C3AED', bg: 'rgba(124,58,237,0.1)', label: '进行中' },
  CHECKPOINTING: { color: '#F59E0B', bg: 'rgba(245,158,11,0.1)', label: '检查点中' },
  COMPLETED: { color: '#16A34A', bg: 'rgba(22,163,74,0.1)', label: '已完成' },
  FAILED: { color: '#DC2626', bg: 'rgba(220,38,38,0.1)', label: '失败' },
  CANCELLING: { color: '#F97316', bg: 'rgba(249,115,22,0.1)', label: '取消中' },
  CANCELLED: { color: '#94A3B8', bg: 'rgba(148,163,184,0.1)', label: '已取消' },
  TIMEOUT: { color: '#DC2626', bg: 'rgba(220,38,38,0.1)', label: '超时' },
  ABORTED: { color: '#DC2626', bg: 'rgba(220,38,38,0.1)', label: '已终止' },
  WAITING_INPUT: { color: '#CA8A04', bg: 'rgba(202,138,4,0.1)', label: '等待输入' },
};

/* ===================== 维度评估状态 ===================== */

export const dimensionStatusConfig: Record<DimensionStatus, StatusConfig> = {
  pending: { color: '#D1D5DB', bg: 'rgba(209,213,219,0.1)', label: '待评估' },
  in_progress: { color: '#7C3AED', bg: 'rgba(124,58,237,0.1)', label: '评估中' },
  sufficient: { color: '#16A34A', bg: 'rgba(22,163,74,0.1)', label: '充分' },
  insufficient: { color: '#DC2626', bg: 'rgba(220,38,38,0.1)', label: '不足' },
};

/* ===================== 知识新鲜度状态 ===================== */

export const freshnessConfig: Record<FreshnessStatus, StatusConfig> = {
  active: { color: '#16A34A', bg: 'rgba(22,163,74,0.1)', label: '活跃' },
  superseded: { color: '#6B7280', bg: 'rgba(107,114,128,0.1)', label: '已替代' },
  deprecated: { color: '#F97316', bg: 'rgba(249,115,22,0.1)', label: '已废弃' },
  stale: { color: '#DC2626', bg: 'rgba(220,38,38,0.1)', label: '过期' },
  conflicted: { color: '#CA8A04', bg: 'rgba(202,138,4,0.1)', label: '冲突' },
};

/* ===================== 知识类型（仅需 color 与 label） ===================== */

export const knowledgeTypeConfig: Record<KnowledgeType, { color: string; label: string }> = {
  ProjectProfile: { color: '#0EA5E9', label: '项目画像' },
  Requirement: { color: '#CA8A04', label: '需求' },
  ModuleProfile: { color: '#16A34A', label: '模块' },
  Constraint: { color: '#DC2626', label: '约束' },
  Glossary: { color: '#3B82F6', label: '术语' },
  Risk: { color: '#DC2626', label: '风险' },
  Incident: { color: '#06B6D4', label: '事件' },
  Decision: { color: '#7C3AED', label: '决策' },
  CodeSnippet: { color: '#2563EB', label: '代码' },
  Solution: { color: '#059669', label: '方案' },
  DesignIntent: { color: '#9333EA', label: '设计意图' },
  Pitfall: { color: '#EA580C', label: '踩坑' },
};

/* ===================== 检查点类型（仅需 color 与 label） ===================== */

export const checkpointTypeConfig: Record<CheckpointType, { color: string; label: string }> = {
  STEP_COMPLETE: { color: '#16A34A', label: '步骤完成' },
  TOOL_PRE: { color: '#3B82F6', label: '工具调用前' },
  TOOL_POST: { color: '#3B82F6', label: '工具调用后' },
  MANUAL: { color: '#6B7280', label: '手动' },
  PERIODIC: { color: '#F97316', label: '定期' },
  CHATBACK_SNAPSHOT: { color: '#7C3AED', label: '对话快照' },
};

/* ===================== 发布状态（后端字符串，不强制类型约束） ===================== */

export const releaseStatusConfig: Record<string, StatusConfig> = {
  published: { color: '#16A34A', bg: 'rgba(22,163,74,0.1)', label: '已发布' },
  draft: { color: '#6B7280', bg: 'rgba(107,114,128,0.1)', label: '草稿' },
  archived: { color: '#3B82F6', bg: 'rgba(59,130,246,0.1)', label: '已归档' },
  superseded: { color: '#CA8A04', bg: 'rgba(202,138,4,0.1)', label: '已替代' },
};

/* ===================== 事件类型（仅映射关键事件） ===================== */

export const eventTypeConfig: Partial<Record<EventType, { color: string; label: string }>> = {
  SESSION_CREATED: { color: '#94A3B8', label: '会话创建' },
  SESSION_STARTED: { color: '#3B82F6', label: '会话启动' },
  SESSION_COMPLETED: { color: '#16A34A', label: '会话完成' },
  SESSION_FAILED: { color: '#DC2626', label: '会话失败' },
  SESSION_CANCELLED: { color: '#94A3B8', label: '会话取消' },
  STEP_STARTED: { color: '#7C3AED', label: '步骤开始' },
  STEP_COMPLETED: { color: '#16A34A', label: '步骤完成' },
  TOOL_INVOKED: { color: '#3B82F6', label: '工具调用' },
  TOOL_RETURNED: { color: '#16A34A', label: '工具返回' },
  TOOL_RETRY: { color: '#F59E0B', label: '工具重试' },
  TOOL_TIMEOUT: { color: '#DC2626', label: '工具超时' },
  EVIDENCE_ADDED: { color: '#06B6D4', label: '证据添加' },
  DIMENSION_CHANGED: { color: '#7C3AED', label: '维度变更' },
  CONTEXT_COLLECTED: { color: '#6B7280', label: '上下文收集' },
};

/* ===================== 七维度定义 ===================== */

export interface DimensionDef {
  id: string;
  name: string;
  description: string;
}

export const dimensionDefs: DimensionDef[] = [
  { id: 'understanding', name: '需求理解', description: '需求是否清晰、完整、无歧义' },
  { id: 'impact', name: '影响分析', description: '对现有代码和模块的影响范围' },
  { id: 'risk', name: '风险评估', description: '安全、性能、依赖等潜在风险' },
  { id: 'change', name: '变更管理', description: '数据库变更、API 变更、配置变更' },
  { id: 'decision', name: '决策支持', description: '技术选型、架构决策、方案对比' },
  { id: 'evidence', name: '证据充分性', description: '支撑结论的证据是否充分' },
  { id: 'verification', name: '验证覆盖', description: '测试覆盖和验证方案完整性' },
];
