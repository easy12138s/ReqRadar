import type { AnalysisSessionStatus, RunStatus, RunType } from '@/api/analysis';
import type { StatusTone } from '@/constants/statusMappings';

export const ANALYSIS_SESSION_LIFECYCLE_OPTIONS: Array<{ value: AnalysisSessionStatus | ''; label: string; tone: StatusTone }> = [
  { value: '', label: '全部状态', tone: 'neutral' },
  { value: 'ACTIVE', label: '开放中', tone: 'accent' },
  { value: 'REVIEWABLE', label: '可审阅', tone: 'info' },
  { value: 'NEEDS_ATTENTION', label: '需关注', tone: 'warning' },
  { value: 'FINALIZING', label: '固化中', tone: 'warning' },
  { value: 'COMPLETED', label: '已完成', tone: 'success' },
  { value: 'FINALIZATION_FAILED', label: '固化失败', tone: 'error' },
  { value: 'CREATED', label: '已创建', tone: 'neutral' },
  { value: 'CANCELLED', label: '已取消', tone: 'neutral' },
];

const SESSION_META: Record<string, { label: string; tone: StatusTone }> = Object.fromEntries(
  ANALYSIS_SESSION_LIFECYCLE_OPTIONS.filter((o) => o.value).map((o) => [o.value, { label: o.label, tone: o.tone }]),
);

export function sessionLifecycleMeta(status: string | undefined): { label: string; tone: StatusTone } {
  return SESSION_META[status ?? ''] ?? { label: status || '未知', tone: 'neutral' };
}

export const RUN_TYPE_LABELS: Record<RunType, string> = {
  FULL_ANALYSIS: '全量分析',
  INCREMENTAL_EXPLORATION: '增量探索',
  LOCAL_VALIDATION: '局部验证',
  PLAN_GENERATION: '生成 Plan',
};

export const RUN_TYPE_OPTIONS: Array<{ value: RunType; label: string }> = [
  { value: 'FULL_ANALYSIS', label: '全量分析' },
  { value: 'INCREMENTAL_EXPLORATION', label: '增量探索' },
  { value: 'LOCAL_VALIDATION', label: '局部验证' },
  { value: 'PLAN_GENERATION', label: '生成 Plan' },
];

const RUN_STATUS_META: Record<string, { label: string; tone: StatusTone }> = {
  PENDING: { label: '排队中', tone: 'neutral' },
  RUNNING: { label: '运行中', tone: 'accent' },
  WAITING_USER: { label: '等待补充', tone: 'warning' },
  SUCCESS: { label: '成功', tone: 'success' },
  PARTIAL: { label: '部分完成', tone: 'warning' },
  FAILED: { label: '失败', tone: 'error' },
  CANCELLED: { label: '已取消', tone: 'neutral' },
};

export function runStatusMeta(status: string | undefined): { label: string; tone: StatusTone } {
  return RUN_STATUS_META[status ?? ''] ?? { label: status || '—', tone: 'neutral' };
}

export function runTypeLabel(type: string | undefined): string {
  return RUN_TYPE_LABELS[type as RunType] ?? (type || '分析');
}

const TERMINATION_LABELS: Record<string, string> = {
  MAX_NO_PROGRESS_ROUNDS: '连续多轮无新增进展，已触发防死循环保护',
  MAX_ROUNDS_REACHED: '达到最大推理轮次预算',
  MAX_DURATION_REACHED: '达到最大运行时长预算',
  MAX_TOOL_CALLS_REACHED: '达到最大工具调用预算',
  MAX_CONSECUTIVE_FAILURES_REACHED: '连续失败次数达上限',
  QUALITY_GATE_NOT_PASSED: '报告质量门禁未通过',
  REPORT_GENERATION_FAILED: '报告生成失败',
  USER_CANCELLED: '用户主动取消',
  EXECUTION_ERROR: '执行异常中止',
};

export function terminationReasonLabel(reason?: string | null): string {
  if (!reason) return '';
  return TERMINATION_LABELS[reason] ?? reason;
}

export function qualityStatusMeta(status: string | undefined): { label: string; tone: StatusTone } {
  switch (status) {
    case 'PASS': return { label: '质量 PASS', tone: 'success' };
    case 'WARN': return { label: '质量 WARN', tone: 'warning' };
    case 'OVERRIDDEN': return { label: '已人工放行', tone: 'success' };
    case 'FAIL':
    case 'NEEDS_REVISION': return { label: '质量未通过', tone: 'error' };
    default: return { label: '待质检', tone: 'neutral' };
  }
}

export function isQualityPass(status: string | undefined): boolean {
  return ['PASS', 'WARN', 'OVERRIDDEN'].includes(status ?? '');
}

export const FINALIZATION_STAGE_LABELS: Record<string, string> = {
  REPORT_VALIDATION: '报告校验',
  ARTIFACT_FREEZE: '产物冻结',
  SESSION_WIKI_FREEZE: '会话记忆冻结',
  MEMORY_FREEZE: '记忆冻结',
  PROJECT_WIKI_PROCESSING: '项目记忆整理',
  KNOWLEDGE_CANDIDATE_DETECTION: '知识候选检测',
  CANDIDATE_DETECTION: '知识候选检测',
  USAGE_AGGREGATION: '用量汇总',
  SESSION_COMPLETION: '会话完成',
};

export function finalizationStageLabel(stage: string): string {
  return FINALIZATION_STAGE_LABELS[stage] ?? stage;
}

export function artifactStatusLabel(status: string | undefined): string {
  switch (status) {
    case 'FROZEN': return '已冻结';
    case 'ACTIVE': return '当前有效';
    default: return status || '草稿';
  }
}

export function nominationStatusMeta(status: string | undefined): { label: string; tone: StatusTone } {
  switch ((status || '').toLowerCase()) {
    case 'draft': return { label: '草稿', tone: 'neutral' };
    case 'submitted':
    case 'pending':
    case 'pending_review': return { label: '待审批', tone: 'warning' };
    case 'processing': return { label: '处理中', tone: 'accent' };
    case 'completed':
    case 'approved':
    case 'written': return { label: '已入库', tone: 'success' };
    case 'rejected': return { label: '已驳回', tone: 'error' };
    case 'failed': return { label: '失败', tone: 'error' };
    default: return { label: status || '—', tone: 'neutral' };
  }
}

export const DEPTH_LABELS: Record<string, string> = {
  quick: '快速扫描',
  standard: '标准分析',
  deep: '深度分析',
};

const GENERIC_TITLES = new Set(['', '未命名分析', '未命名会话', '未命名分析任务', '分析会话', '已完成分析']);

export function sessionTitleText(input: {
  title?: string | null;
  requirement_text?: string | null;
  input_snapshot?: Record<string, unknown> | null;
  config?: Record<string, unknown> | null;
}): string {
  const title = String(input.title ?? '').trim();
  if (!GENERIC_TITLES.has(title)) return title;
  const snapshot = (input.input_snapshot
    ?? ((input.config?.input_snapshot as Record<string, unknown> | undefined) ?? {})) as Record<string, unknown>;
  const candidates = [input.requirement_text, snapshot.requirement_text, snapshot.analysis_focus];
  for (const c of candidates) {
    const text = String(c ?? '').trim();
    if (!text) continue;
    const first = text.split('\n').map((s) => s.trim()).find(Boolean) || text;
    return first.slice(0, 48) + (first.length > 48 ? '…' : '');
  }
  const inputs = snapshot.requirement_inputs;
  if (Array.isArray(inputs) && inputs.length) {
    const first = inputs[0] as Record<string, unknown> | undefined;
    const label = String(first?.title || first?.name || '').trim();
    if (label) return `分析：${label.slice(0, 40)}`;
    return `基于 ${inputs.length} 项来源材料的分析`;
  }
  return '未命名分析会话';
}

export function evidenceTypeLabel(type?: string): string {
  const map: Record<string, string> = {
    code_evidence: '代码证据',
    code_snippet: '代码片段',
    wiki_evidence: '知识库证据',
    document_evidence: '文档证据',
    tool_output: '工具输出',
    search_result: '检索结果',
  };
  return map[type ?? ''] ?? (type || '证据');
}
