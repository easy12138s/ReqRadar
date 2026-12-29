import type { ReactNode } from 'react';
import { ChevronRight } from 'lucide-react';

type StatTone = 'accent' | 'success' | 'warning' | 'info' | 'neutral';

interface StatCardProps {
  label: string;
  value: string | number;
  hint?: string;
  icon?: ReactNode;
  tone?: StatTone;
  loading?: boolean;
  onClick?: () => void;
}

const toneMap: Record<StatTone, string> = {
  accent: 'var(--rr-accent)',
  success: 'var(--state-success)',
  warning: 'var(--state-warning)',
  info: 'var(--state-info)',
  neutral: 'var(--color-text-secondary)',
};

export default function StatCard({ label, value, hint, icon, tone = 'accent', loading = false, onClick }: StatCardProps) {
  const content = (
    <>
      <div className="rr-metric-label" style={{ justifyContent: 'space-between' }}>
        <span>{label}</span>
        {icon && <span style={{ color: toneMap[tone], display: 'inline-flex' }}>{icon}</span>}
      </div>
      {loading ? (
        <span className="rr-skeleton" style={{ width: 64, height: 28, margin: '4px 0' }} />
      ) : (
        <div className="rr-metric-value">{value}</div>
      )}
      <div className="rr-metric-hint" style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
        {loading ? <span className="rr-skeleton" style={{ width: 96, height: 11 }} /> : <span>{hint}</span>}
        {onClick && !loading && <ChevronRight size={13} aria-hidden />}
      </div>
    </>
  );
  if (onClick) {
    return (
      <button type="button" className="rr-metric-card" onClick={onClick}>
        {content}
      </button>
    );
  }
  return <div className="rr-panel rr-metric">{content}</div>;
}
