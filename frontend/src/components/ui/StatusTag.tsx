import type { CSSProperties } from 'react';

interface StatusTagProps {
  color?: string;
  bg?: string;
  label: string;
  size?: 'small' | 'default';
  style?: CSSProperties;
  tone?: 'success' | 'warning' | 'error' | 'info' | 'neutral' | 'accent';
}

/** 兼容旧调用的轻量标签；新页面优先使用 StatusBadge。 */
export default function StatusTag({ color, bg, label, size = 'default', style, tone }: StatusTagProps) {
  const fontSize = size === 'small' ? 'var(--text-xs)' : 'var(--text-sm)';
  const padding = size === 'small' ? '2px 8px' : '4px 10px';
  if (tone) {
    return (
      <span className={`rr-status-badge tone-${tone}`} style={style}>
        {label}
      </span>
    );
  }
  return (
    <span
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        gap: 4,
        padding,
        borderRadius: 9999,
        fontSize,
        fontWeight: 500,
        color: color ?? 'var(--color-text-secondary)',
        background: bg ?? 'var(--state-neutral-bg)',
        whiteSpace: 'nowrap',
        ...style,
      }}
    >
      {label}
    </span>
  );
}
