import type { ReactNode } from 'react';
import { AlertCircle, CheckCircle2, Clock3, Loader2 } from 'lucide-react';
import TaskStatusBadge from '@/components/ui/TaskStatusBadge';
import { getTaskFamilyLabel, getTaskStatusPresentation, type TaskFamily } from '@/utils/taskFeedback';

export interface TaskFeedbackProps {
  family: TaskFamily;
  status: string | null | undefined;
  title?: string;
  message?: string;
  startedAt?: string;
  finishedAt?: string;
  action?: ReactNode;
}

/**
 * 统一异步任务反馈卡：任务类型、所属项目（由页面标题提供）、状态、时间、
 * 结果/失败原因和处理入口。当前不提供统一取消/重试，因为还没有统一 Job 模型。
 */
export default function TaskFeedback({
  family,
  status,
  title,
  message,
  startedAt,
  finishedAt,
  action,
}: TaskFeedbackProps) {
  const presentation = getTaskStatusPresentation(family, status);
  const visual = presentation.status;
  const icon =
    visual === 'success' ? (
      <CheckCircle2 size={16} style={{ color: 'var(--state-success)' }} />
    ) : visual === 'error' ? (
      <AlertCircle size={16} style={{ color: 'var(--state-error)' }} />
    ) : visual === 'running' ? (
      <Loader2 size={16} style={{ color: presentation.color }} />
    ) : (
      <Clock3 size={16} style={{ color: presentation.color }} />
    );

  return (
    <div
      role="status"
      aria-live="polite"
      style={{
        display: 'flex',
        alignItems: 'flex-start',
        gap: 10,
        padding: '10px 12px',
        border: '1px solid var(--color-border)',
        borderRadius: 8,
        background: 'var(--color-surface)',
        fontSize: 'var(--text-sm)',
      }}
    >
      <span style={{ marginTop: 1, flexShrink: 0 }}>{icon}</span>
      <div style={{ minWidth: 0, flex: 1 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <span style={{ fontWeight: 600, color: 'var(--color-text-primary)' }}>
            {title || getTaskFamilyLabel(family)}
          </span>
          <TaskStatusBadge family={family} status={status} />
          {startedAt && (
            <span style={{ fontSize: 'var(--text-micro)', color: 'var(--color-text-tertiary)' }}>
              开始 {startedAt}{finishedAt ? ` · 完成 ${finishedAt}` : ''}
            </span>
          )}
        </div>
        {message && (
          <div style={{ marginTop: 4, color: visual === 'error' ? 'var(--state-error)' : 'var(--color-text-secondary)', lineHeight: 1.5 }}>
            {message}
          </div>
        )}
        {action && <div style={{ marginTop: 8 }}>{action}</div>}
      </div>
    </div>
  );
}
