import type { ReactNode } from 'react';
import type { StatusTone } from '@/constants/statusMappings';

interface StatusBadgeProps {
  label: string;
  tone?: StatusTone;
  dot?: boolean;
  icon?: ReactNode;
  size?: 'small' | 'default';
  title?: string;
}

export default function StatusBadge({ label, tone = 'neutral', dot = false, icon, size = 'default', title }: StatusBadgeProps) {
  return (
    <span
      className={`rr-status-badge tone-${tone}`}
      title={title}
      style={size === 'small' ? { fontSize: 12, padding: '1px 7px' } : undefined}
    >
      {dot && <span className="rr-status-dot" aria-hidden />}
      {icon}
      <span>{label}</span>
    </span>
  );
}
