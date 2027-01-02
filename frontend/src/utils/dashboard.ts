import type { SessionResponse, SessionStatus } from '@/types';
import { sessionTitleText } from '@/constants/analysisLabels';
import { formatDuration, humanizeFailureMessage, sanitizeDisplayText } from '@/utils/format';

export type SessionFilterKey = 'all' | 'active' | 'pending' | 'completed' | 'error';

export const SESSION_FILTER_LABELS: Record<SessionFilterKey, string> = {
  all: '全部',
  active: '进行中',
  pending: '待处理',
  completed: '已完成',
  error: '失败 / 取消',
};

export const ACTIVE_SESSION_STATUSES = new Set<SessionStatus>([
  'ACTIVE',
  'RUNNING',
  'CHECKPOINTING',
  'CANCELLING',
]);

export const PENDING_SESSION_STATUSES = new Set<SessionStatus>([
  'CREATED',
  'REVIEWABLE',
  'READY',
  'WAITING_INPUT',
]);

export const ERROR_SESSION_STATUSES = new Set<SessionStatus>([
  'NEEDS_ATTENTION',
  'FINALIZATION_FAILED',
  'FAILED',
  'TIMEOUT',
  'ABORTED',
  'CANCELLED',
]);

export function matchesSessionFilter(
  session: SessionResponse,
  filter: SessionFilterKey,
): boolean {
  switch (filter) {
    case 'active':
      return ACTIVE_SESSION_STATUSES.has(session.status);
    case 'pending':
      return PENDING_SESSION_STATUSES.has(session.status);
    case 'completed':
      return session.status === 'COMPLETED';
    case 'error':
      return ERROR_SESSION_STATUSES.has(session.status);
    default:
      return true;
  }
}

function validTimestamp(value: string | null | undefined): number | null {
  if (!value) return null;
  const ts = new Date(value).getTime();
  return Number.isNaN(ts) ? null : ts;
}

/** 会话最近一次活动时间（真实字段最大值；API 未提供独立 updated_at） */
export function getSessionTimestamp(session: SessionResponse): {
  iso: string | null;
  ts: number;
} {
  const candidates = [session.finished_at, session.started_at, session.created_at]
    .map((value) => ({ value, ts: validTimestamp(value) }))
    .filter((item): item is { value: string; ts: number } => item.ts !== null);
  if (candidates.length === 0) return { iso: null, ts: 0 };
  const latest = candidates.reduce((max, current) => (current.ts > max.ts ? current : max));
  return { iso: latest.value, ts: latest.ts };
}

/** 需求名称：已完成报告优先使用分析后的标准标题，否则使用需求原文摘要 */
export function getSessionTitle(session: SessionResponse): string {
  const report = session.report_data;
  const reportTitle =
    report && typeof report === 'object' && typeof report.requirement_title === 'string'
      ? report.requirement_title.trim()
      : '';
  if (reportTitle) return reportTitle;
  const resolved = sessionTitleText({ title: session.title, requirement_text: session.requirement_text, config: session.config });
  return resolved === '未命名分析会话' ? '未命名分析任务' : resolved;
}

export function getSessionDurationSeconds(session: SessionResponse): number | null {
  const start = validTimestamp(session.started_at);
  const end = validTimestamp(session.finished_at);
  if (start === null || end === null || end < start) return null;
  return Math.floor((end - start) / 1000);
}

/** 真实进度/状态说明：不生成虚假百分比，只展示已有步骤、工具调用与耗时 */
export function getSessionProgressLabel(session: SessionResponse): string {
  const steps = session.total_reasoning_steps ?? 0;
  const tools = session.total_tool_calls ?? 0;
  const checkpoint = session.last_checkpoint_version ?? 0;
  switch (session.status) {
    case 'RUNNING':
    case 'CHECKPOINTING': {
      const parts: string[] = [];
      if (steps > 0) parts.push(`推理 ${steps} 步`);
      if (tools > 0) parts.push(`工具 ${tools} 次`);
      if (checkpoint > 0) parts.push(`检查点 v${checkpoint}`);
      return parts.length > 0 ? parts.join(' · ') : '分析进行中';
    }
    case 'CANCELLING':
      return steps > 0 ? `正在取消 · 已执行 ${steps} 步` : '正在取消';
    case 'READY':
    case 'CREATED':
      return steps > 0 ? `可继续分析 · 已执行 ${steps} 步` : '尚未开始';
    case 'WAITING_INPUT':
      return steps > 0 ? `等待输入 · 已执行 ${steps} 步` : '等待输入';
    case 'COMPLETED': {
      const duration = getSessionDurationSeconds(session);
      if (duration !== null) return `耗时 ${formatDuration(duration)}`;
      return steps > 0 ? `推理 ${steps} 步` : '已完成';
    }
    case 'FAILED':
    case 'TIMEOUT':
    case 'ABORTED':
      return humanizeFailureMessage(session.error_message);
    case 'CANCELLED':
      return '分析已取消';
    default:
      return '';
  }
}

/** 最近 7 天完成的分析数量（按 finished_at，缺失时回退 created_at） */
export function countCompletedInLastDays(sessions: SessionResponse[], days = 7): number {
  const cutoff = Date.now() - days * 24 * 60 * 60 * 1000;
  return sessions.filter((session) => {
    if (session.status !== 'COMPLETED') return false;
    const ts =
      validTimestamp(session.finished_at) ??
      validTimestamp(session.created_at) ??
      0;
    return ts >= cutoff;
  }).length;
}

export function getKnowledgeRecentTitle(item: {
  topic?: string;
  payload?: Record<string, unknown>;
}): string {
  const topic = item.topic?.trim();
  if (topic) return topic;
  const payload = item.payload ?? {};
  for (const key of ['title', 'name', 'term', 'summary', 'description', 'content']) {
    const value = payload[key];
    if (typeof value === 'string' && value.trim()) return value.trim();
  }
  return '未命名知识';
}

const LEGACY_TOPIC_LABELS: Record<string, string> = {
  requirement: '需求',
  constraint: '约束',
  risk: '风险',
  decision: '决策',
  glossary: '术语',
  module_profile: '模块',
  incident: '事件',
  pattern: '模式',
  solution: '方案',
  pitfall: '踩坑',
};

export function formatTopicLabel(topic: string): string {
  return LEGACY_TOPIC_LABELS[topic] ?? topic;
}
