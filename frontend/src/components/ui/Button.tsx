import type { ButtonHTMLAttributes, ReactNode } from 'react';
import { Loader2 } from 'lucide-react';

type ButtonVariant = 'primary' | 'secondary' | 'ghost' | 'accent' | 'danger' | 'text';
type ButtonSize = 'sm' | 'small' | 'md' | 'default' | 'lg';

interface ButtonProps extends Omit<ButtonHTMLAttributes<HTMLButtonElement>, 'type'> {
  variant?: ButtonVariant;
  size?: ButtonSize;
  icon?: ReactNode;
  children?: ReactNode;
  htmlType?: 'button' | 'submit' | 'reset';
  loading?: boolean;
}

const variants: Record<ButtonVariant, { className: string; style: React.CSSProperties }> = {
  primary: {
    className: 'rr-btn rr-btn-primary',
    style: { background: 'var(--color-primary)', color: 'var(--color-text-inverse)', border: '1px solid var(--color-primary)' },
  },
  accent: {
    className: 'rr-btn rr-btn-accent',
    style: { background: 'var(--rr-accent)', color: 'var(--color-text-inverse)', border: '1px solid var(--rr-accent)' },
  },
  secondary: {
    className: 'rr-btn rr-btn-secondary',
    style: { background: 'var(--color-surface)', color: 'var(--color-text-primary)', border: '1px solid var(--color-border)' },
  },
  ghost: {
    className: 'rr-btn rr-btn-ghost',
    style: { background: 'transparent', color: 'var(--color-text-secondary)', border: '1px solid var(--color-border)' },
  },
  danger: {
    className: 'rr-btn rr-btn-danger',
    style: { background: 'var(--color-surface)', color: 'var(--state-error)', border: '1px solid var(--state-error-border)' },
  },
  text: {
    className: 'rr-btn rr-btn-text',
    style: { background: 'transparent', color: 'var(--rr-accent)', border: '1px solid transparent' },
  },
};

export default function Button({
  variant = 'primary',
  size = 'default',
  icon,
  children,
  htmlType = 'button',
  disabled,
  loading = false,
  style,
  className,
  ...rest
}: ButtonProps) {
  const v = variants[variant];
  const height = size === 'sm' || size === 'small' ? 28 : size === 'lg' ? 36 : 32;
  const padding = size === 'lg' ? '0 14px' : size === 'sm' || size === 'small' ? '0 8px' : '0 12px';
  const isDisabled = disabled || loading;
  return (
    <button
      {...rest}
      type={htmlType}
      disabled={isDisabled}
      className={`${v.className}${className ? ` ${className}` : ''}`}
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        justifyContent: 'center',
        gap: 6,
        height,
        padding,
        borderRadius: 'var(--radius-sm)',
        fontSize: size === 'lg' ? 'var(--text-base)' : 'var(--text-sm)',
        fontWeight: 500,
        lineHeight: 1,
        cursor: isDisabled ? 'not-allowed' : 'pointer',
        opacity: isDisabled ? 0.5 : 1,
        whiteSpace: 'nowrap',
        fontFamily: 'inherit',
        textDecoration: 'none',
        transition: 'background 120ms ease, border-color 120ms ease, color 120ms ease',
        ...v.style,
        ...style,
      }}
    >
      {loading ? <Loader2 size={14} className="rr-spin" aria-hidden /> : icon}
      {children}
    </button>
  );
}
