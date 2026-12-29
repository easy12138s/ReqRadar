/**
 * 统一任务反馈规范（阶段 6D 降级方案）
 *
 * 当前系统没有统一 Job / Event 模型：分析是 Session 状态，索引/画像是同步响应，
 * 向量重建是 knowledge-service 任务，Outbox 是消息队列记录。前端先统一这些
 * 异构状态的展示语义、颜色和反馈格式；真正的跨业务任务中心（统一取消/重试/
 * 调度/历史）仍需后端 Job 模型支撑。
 */

export type TaskFamily =
  | 'analysis'
  | 'index'
  | 'profile_scan'
  | 'reindex'
  | 'outbox'
  | 'report'
  | 'operation';

export type TaskVisualStatus =
  | 'idle'
  | 'pending'
  | 'running'
  | 'success'
  | 'warning'
  | 'error'
  | 'cancelled'
  | 'unknown';

export interface TaskStatusPresentation {
  status: TaskVisualStatus;
  label: string;
  color: string;
  bg: string;
}

const PRESENTATION: Record<TaskVisualStatus, TaskStatusPresentation> = {
  idle: { status: 'idle', label: '未开始', color: '#94A3B8', bg: 'rgba(148,163,184,0.1)' },
  pending: { status: 'pending', label: '等待中', color: '#CA8A04', bg: 'rgba(202,138,4,0.1)' },
  running: { status: 'running', label: '进行中', color: '#2563EB', bg: 'rgba(37,99,235,0.1)' },
  success: { status: 'success', label: '已完成', color: '#16A34A', bg: 'rgba(22,163,74,0.1)' },
  warning: { status: 'warning', label: '需关注', color: '#D97706', bg: 'rgba(217,119,6,0.1)' },
  error: { status: 'error', label: '失败', color: '#DC2626', bg: 'rgba(220,38,38,0.1)' },
  cancelled: { status: 'cancelled', label: '已取消', color: '#94A3B8', bg: 'rgba(148,163,184,0.1)' },
  unknown: { status: 'unknown', label: '未知', color: '#6B7280', bg: 'rgba(107,114,128,0.1)' },
};

const FAMILY_LABELS: Record<TaskFamily, string> = {
  analysis: '分析任务',
  index: '代码索引',
  profile_scan: '画像扫描',
  reindex: '向量重建',
  outbox: '知识投递',
  report: '分析报告',
  operation: '操作任务',
};

function normalizeRaw(raw: string): string {
  return String(raw || '').trim().toLowerCase();
}

function normalizeAnalysis(raw: string): TaskVisualStatus {
  switch (normalizeRaw(raw).toUpperCase()) {
    case 'CREATED':
    case 'READY':
      return 'pending';
    case 'RUNNING':
    case 'CHECKPOINTING':
    case 'CANCELLING':
      return 'running';
    case 'COMPLETED':
      return 'success';
    case 'WAITING_INPUT':
      return 'warning';
    case 'FAILED':
    case 'TIMEOUT':
    case 'ABORTED':
      return 'error';
    case 'CANCELLED':
      return 'cancelled';
    default:
      return 'unknown';
  }
}

function normalizeIndex(raw: string): TaskVisualStatus {
  switch (normalizeRaw(raw)) {
    case 'queued':
    case 'pending':
    case 'created':
      return 'pending';
    case 'running':
    case 'indexing':
    case 'scanning':
      return 'running';
    case 'warning':
    case 'warnings':
      return 'warning';
    case 'ready':
    case 'done':
    case 'completed':
    case 'success':
    case 'indexed':
      return 'success';
    case 'failed':
    case 'error':
      return 'error';
    case 'cancelled':
    case 'canceled':
      return 'cancelled';
    default:
      return 'unknown';
  }
}

function normalizeReindex(raw: string): TaskVisualStatus {
  switch (normalizeRaw(raw)) {
    case 'pending':
      return 'pending';
    case 'running':
    case 'processing':
      return 'running';
    case 'done':
    case 'completed':
    case 'success':
      return 'success';
    case 'failed':
    case 'error':
      return 'error';
    default:
      return 'unknown';
  }
}

function normalizeOutbox(raw: string): TaskVisualStatus {
  switch (normalizeRaw(raw)) {
    case 'pending':
      return 'pending';
    case 'processing':
      return 'running';
    case 'delivered':
    case 'done':
    case 'completed':
      return 'success';
    case 'dead_letter':
    case 'failed':
    case 'error':
      return 'error';
    default:
      return 'unknown';
  }
}

function normalizeReport(raw: string): TaskVisualStatus {
  switch (normalizeRaw(raw)) {
    case 'pending':
      return 'pending';
    case 'running':
      return 'running';
    case 'completed':
      return 'success';
    case 'failed':
      return 'error';
    default:
      return 'unknown';
  }
}

/** 把各业务状态归一化为统一展示状态。 */
export function normalizeTaskStatus(family: TaskFamily, status: string | null | undefined): TaskVisualStatus {
  if (!status) return 'idle';
  switch (family) {
    case 'analysis':
      return normalizeAnalysis(status);
    case 'index':
    case 'profile_scan':
      return normalizeIndex(status);
    case 'reindex':
      return normalizeReindex(status);
    case 'outbox':
      return normalizeOutbox(status);
    case 'report':
      return normalizeReport(status);
    case 'operation':
      return normalizeIndex(status);
    default:
      return 'unknown';
  }
}

/** 分析 / Outbox 保留原领域文案，避免统一组件吞掉关键业务状态差异。 */
const ANALYSIS_STATUS_OVERRIDES: Record<string, TaskStatusPresentation> = {
  CREATED: { status: 'pending', label: '已创建', color: '#94A3B8', bg: 'rgba(148,163,184,0.1)' },
  READY: { status: 'pending', label: '就绪', color: '#3B82F6', bg: 'rgba(59,130,246,0.1)' },
  RUNNING: { status: 'running', label: '进行中', color: '#7C3AED', bg: 'rgba(124,58,237,0.1)' },
  CHECKPOINTING: { status: 'warning', label: '检查点中', color: '#F59E0B', bg: 'rgba(245,158,11,0.1)' },
  COMPLETED: { status: 'success', label: '已完成', color: '#16A34A', bg: 'rgba(22,163,74,0.1)' },
  FAILED: { status: 'error', label: '失败', color: '#DC2626', bg: 'rgba(220,38,38,0.1)' },
  CANCELLING: { status: 'warning', label: '取消中', color: '#F97316', bg: 'rgba(249,115,22,0.1)' },
  CANCELLED: { status: 'cancelled', label: '已取消', color: '#94A3B8', bg: 'rgba(148,163,184,0.1)' },
  TIMEOUT: { status: 'error', label: '超时', color: '#DC2626', bg: 'rgba(220,38,38,0.1)' },
  ABORTED: { status: 'error', label: '已终止', color: '#DC2626', bg: 'rgba(220,38,38,0.1)' },
  WAITING_INPUT: { status: 'warning', label: '等待输入', color: '#CA8A04', bg: 'rgba(202,138,4,0.1)' },
};

const OUTBOX_STATUS_OVERRIDES: Record<string, TaskStatusPresentation> = {
  pending: { status: 'pending', label: '待投递', color: '#CA8A04', bg: 'rgba(202,138,4,0.1)' },
  processing: { status: 'running', label: '投递中', color: '#2563EB', bg: 'rgba(37,99,235,0.1)' },
  delivered: { status: 'success', label: '已送达', color: '#16A34A', bg: 'rgba(22,163,74,0.1)' },
  dead_letter: { status: 'error', label: '死信', color: '#DC2626', bg: 'rgba(220,38,38,0.1)' },
};

/** 统一任务状态展示对象（label / color / bg）。 */
export function getTaskStatusPresentation(
  family: TaskFamily,
  status: string | null | undefined,
): TaskStatusPresentation {
  const raw = normalizeRaw(String(status ?? ''));
  if (family === 'analysis') {
    const override = ANALYSIS_STATUS_OVERRIDES[raw.toUpperCase()];
    if (override) return override;
  }
  if (family === 'outbox') {
    const override = OUTBOX_STATUS_OVERRIDES[raw];
    if (override) return override;
  }
  return PRESENTATION[normalizeTaskStatus(family, status)];
}

export function getTaskFamilyLabel(family: TaskFamily): string {
  return FAMILY_LABELS[family];
}
