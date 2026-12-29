import type { ReactNode } from 'react';

interface EmptyStateProps {
  icon?: ReactNode;
  title: string;
  description?: ReactNode;
  actions?: ReactNode;
  compact?: boolean;
}

export default function EmptyState({ icon, title, description, actions, compact = false }: EmptyStateProps) {
  return (
    <div className="rr-empty" style={compact ? { padding: '24px 16px' } : undefined}>
      {icon && <span className="rr-empty-icon">{icon}</span>}
      <div className="rr-empty-title">{title}</div>
      {description && <div className="rr-empty-desc">{description}</div>}
      {actions && <div className="rr-empty-actions">{actions}</div>}
    </div>
  );
}
