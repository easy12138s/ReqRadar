import type { CSSProperties } from 'react';

interface StatusTagProps {
  color: string;
  bg: string;
  label: string;
  size?: 'small' | 'default';
  style?: CSSProperties;
}

export default function StatusTag({ color, bg, label, size = 'default', style }: StatusTagProps) {
  const fontSize = size === 'small' ? 'var(--text-xs)' : 'var(--text-sm)';
  const padding = size === 'small' ? '2px 8px' : '4px 10px';
  return (
    <span
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        gap: '4px',
        padding,
        borderRadius: '9999px',
        fontSize,
        fontWeight: 500,
        color,
        background: bg,
        whiteSpace: 'nowrap',
        ...style,
      }}
    >
      {label}
    </span>
  );
}
