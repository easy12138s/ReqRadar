import type { ButtonHTMLAttributes, ReactNode } from 'react';

interface IconButtonProps extends Omit<ButtonHTMLAttributes<HTMLButtonElement>, 'type'> {
  label: string;
  children: ReactNode;
  size?: 28 | 32 | 36;
  variant?: 'ghost' | 'secondary' | 'danger';
}

export default function IconButton({ label, children, size = 32, variant = 'ghost', style, ...rest }: IconButtonProps) {
  const bg = variant === 'secondary' ? 'var(--color-surface)' : 'transparent';
  const border = variant === 'secondary' ? '1px solid var(--color-border)' : '1px solid transparent';
  const color = variant === 'danger' ? 'var(--state-error)' : 'var(--color-text-secondary)';
  return (
    <button
      {...rest}
      type="button"
      aria-label={label}
      title={label}
      style={{
        width: size,
        height: size,
        display: 'inline-flex',
        alignItems: 'center',
        justifyContent: 'center',
        padding: 0,
        borderRadius: 'var(--radius-sm)',
        background: bg,
        border,
        color,
        cursor: rest.disabled ? 'not-allowed' : 'pointer',
        opacity: rest.disabled ? 0.5 : 1,
        flexShrink: 0,
        ...style,
      }}
    >
      {children}
    </button>
  );
}
