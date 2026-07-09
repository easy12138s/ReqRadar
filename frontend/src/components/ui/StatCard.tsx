import type { ReactNode } from 'react';
import { useState } from 'react';

interface StatCardProps {
  label: string;
  value: string | number;
  /** 左边框颜色 */
  accentColor?: string;
  /** 可选的图标 */
  icon?: ReactNode;
  /** 可选的点击回调 */
  onClick?: () => void;
}

export default function StatCard({ label, value, accentColor = 'var(--color-border)', icon, onClick }: StatCardProps) {
  const [hovered, setHovered] = useState(false);

  return (
    <div
      onClick={onClick}
      onMouseEnter={() => setHovered(true)}
      onMouseLeave={() => setHovered(false)}
      style={{
        background: 'var(--color-surface)',
        border: '1px solid var(--color-border)',
        borderLeft: `3px solid ${accentColor}`,
        borderRadius: 'var(--radius-md)',
        padding: '16px 20px',
        cursor: onClick ? 'pointer' : 'default',
        transition: 'box-shadow var(--transition-fast)',
        boxShadow: onClick && hovered ? 'var(--shadow-sm)' : 'none',
      }}
    >
      <div style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-tertiary)', marginBottom: '8px', display: 'flex', alignItems: 'center', gap: '6px' }}>
        {icon}
        {label}
      </div>
      <div style={{ fontSize: 'var(--text-2xl)', fontWeight: 600, color: 'var(--color-text-primary)', fontFamily: 'var(--font-mono)' }}>
        {value}
      </div>
    </div>
  );
}
