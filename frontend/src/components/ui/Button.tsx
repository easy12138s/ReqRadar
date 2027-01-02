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

const variantClass: Record<ButtonVariant, string> = {
  primary: 'rr-btn-primary',
  accent: 'rr-btn-primary',
  secondary: 'rr-btn-secondary',
  ghost: 'rr-btn-ghost',
  danger: 'rr-btn-danger',
  text: 'rr-btn-text',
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
  const height = size === 'sm' || size === 'small' ? 28 : size === 'lg' ? 36 : 32;
  const padding = size === 'lg' ? '0 14px' : size === 'sm' || size === 'small' ? '0 10px' : '0 12px';
  const isDisabled = disabled || loading;
  return (
    <button
      {...rest}
      type={htmlType}
      disabled={isDisabled}
      className={`rr-btn ${variantClass[variant]}${className ? ` ${className}` : ''}`}
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        justifyContent: 'center',
        gap: 6,
        height,
        padding,
        borderRadius: 'var(--radius-sm)',
        fontSize: size === 'lg' ? 14 : 13,
        fontWeight: 500,
        lineHeight: 1,
        cursor: isDisabled ? 'not-allowed' : 'pointer',
        whiteSpace: 'nowrap',
        fontFamily: 'inherit',
        textDecoration: 'none',
        transition: 'background-color 120ms ease, border-color 120ms ease, color 120ms ease',
        ...style,
      }}
    >
      {loading ? <Loader2 size={14} className="rr-spin" aria-hidden /> : icon}
      {children}
    </button>
  );
}
