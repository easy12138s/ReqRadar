import type { ReactNode } from 'react';
import PulseDot from '@/components/ui/PulseDot';
import { getTaskStatusPresentation, type TaskFamily } from '@/utils/taskFeedback';

export interface TaskStatusBadgeProps {
  family: TaskFamily;
  status: string | null | undefined;
  label?: string;
  size?: 'small' | 'default';
  showDot?: boolean;
}

/** 统一任务状态徽章：分析、索引、向量重建、Outbox 等共用同一套状态语义。 */
export default function TaskStatusBadge({
  family,
  status,
  label,
  size = 'small',
  showDot = false,
}: TaskStatusBadgeProps) {
  const presentation = getTaskStatusPresentation(family, status);
  const isRunning = presentation.status === 'running';

  return (
    <span
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        gap: 4,
        padding: size === 'small' ? '2px 7px' : '4px 10px',
        borderRadius: 9999,
        background: presentation.bg,
        color: presentation.color,
        fontSize: size === 'small' ? 11 : 'var(--text-sm)',
        fontWeight: 500,
        whiteSpace: 'nowrap',
      }}
    >
      {(showDot || isRunning) && <PulseDot color={presentation.color} size={6} />}
      {label ?? presentation.label}
    </span>
  );
}

export function TaskStatusInline({
  family,
  status,
  children,
}: {
  family: TaskFamily;
  status: string | null | undefined;
  children?: ReactNode;
}) {
  return (
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
      <TaskStatusBadge family={family} status={status} />
      {children}
    </span>
  );
}
