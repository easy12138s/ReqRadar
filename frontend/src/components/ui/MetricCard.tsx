import type { ReactNode } from 'react';
import { Link } from 'react-router-dom';

interface MetricCardProps {
  label: string;
  value: ReactNode;
  hint?: ReactNode;
  icon?: ReactNode;
  to?: string;
  onClick?: () => void;
  tone?: 'default' | 'warning' | 'success' | 'accent';
}

export default function MetricCard({ label, value, hint, icon, to, onClick, tone = 'default' }: MetricCardProps) {
  const color = tone === 'warning' ? 'var(--state-warning)' : tone === 'success' ? 'var(--state-success)' : tone === 'accent' ? 'var(--rr-accent)' : 'var(--color-text-primary)';
  const body = (
    <>
      <div className="rr-metric-label" style={{ justifyContent: 'space-between' }}>
        <span>{label}</span>
        {icon && <span style={{ display: 'inline-flex', color }}>{icon}</span>}
      </div>
      <div className="rr-metric-value" style={{ color }}>{value}</div>
      {hint && <div className="rr-metric-hint">{hint}</div>}
    </>
  );
  if (to) {
    return <Link to={to} className="rr-metric-card" style={{ textDecoration: 'none' }}>{body}</Link>;
  }
  if (onClick) {
    return <button type="button" className="rr-metric-card" onClick={onClick}>{body}</button>;
  }
  return <div className="rr-panel rr-metric">{body}</div>;
}
