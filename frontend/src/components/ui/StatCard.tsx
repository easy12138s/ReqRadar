import type { ReactNode } from 'react';
import { ChevronRight } from 'lucide-react';

type StatTone = 'accent' | 'success' | 'warning' | 'info' | 'neutral';

interface StatCardProps {
  label: string;
  value: string | number;
  /** 说明文字（指标口径 / 状态提示） */
  hint?: string;
  /** 可选图标 */
  icon?: ReactNode;
  /** 图标与语义色调 */
  tone?: StatTone;
  /** 加载中显示骨架占位 */
  loading?: boolean;
  /** 点击回调 */
  onClick?: () => void;
}

export default function StatCard({
  label,
  value,
  hint,
  icon,
  tone = 'accent',
  loading = false,
  onClick,
}: StatCardProps) {
  const content = (
    <>
      <div className="dash-stat-head">
        <span className="dash-stat-label">{label}</span>
        {icon && <span className={`dash-stat-icon tone-${tone}`}>{icon}</span>}
      </div>
      {loading ? (
        <span className="dash-skeleton" style={{ width: 58, height: 30, marginBottom: 5 }} />
      ) : (
        <div className="dash-stat-value">{value}</div>
      )}
      <div className="dash-stat-hint">
        {loading ? (
          <span className="dash-skeleton" style={{ width: 96, height: 11 }} />
        ) : (
          <>
            <span style={{ minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis' }}>
              {hint}
            </span>
            {onClick && (
              <span className="dash-stat-arrow">
                <ChevronRight size={13} />
              </span>
            )}
          </>
        )}
      </div>
    </>
  );

  if (onClick) {
    return (
      <button type="button" className="dash-stat-card" onClick={onClick}>
        {content}
      </button>
    );
  }
  return <div className="dash-stat-card">{content}</div>;
}
