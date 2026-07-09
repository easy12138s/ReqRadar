import type { ButtonHTMLAttributes, ReactNode } from 'react';
import { useState } from 'react';

type ButtonVariant = 'primary' | 'ghost' | 'accent' | 'danger';

interface ButtonProps extends Omit<ButtonHTMLAttributes<HTMLButtonElement>, 'type'> {
  variant?: ButtonVariant;
  size?: 'small' | 'default';
  icon?: ReactNode;
  children?: ReactNode;
  /** 作为 submit 按钮使用 */
  htmlType?: 'button' | 'submit' | 'reset';
}

const variantStyles: Record<ButtonVariant, { background: string; color: string; border: string; hoverBackground: string }> = {
  primary: {
    background: '#0A0A0A',
    color: '#FFFFFF',
    border: '1px solid #0A0A0A',
    hoverBackground: '#333333',
  },
  ghost: {
    background: 'transparent',
    color: '#555555',
    border: '1px solid #E2E2E2',
    hoverBackground: '#F8F8F8',
  },
  accent: {
    background: '#7C3AED',
    color: '#FFFFFF',
    border: '1px solid #7C3AED',
    hoverBackground: '#6D28D9',
  },
  danger: {
    background: 'transparent',
    color: '#DC2626',
    border: '1px solid transparent',
    hoverBackground: '#FEF2F2',
  },
};

export default function Button({
  variant = 'primary',
  size = 'default',
  icon,
  children,
  htmlType = 'button',
  disabled,
  style,
  onMouseEnter,
  onMouseLeave,
  ...rest
}: ButtonProps) {
  const [hovered, setHovered] = useState(false);
  const vs = variantStyles[variant];
  const height = size === 'small' ? '28px' : '32px';

  return (
    <button
      {...rest}
      type={htmlType}
      disabled={disabled}
      onMouseEnter={(e) => {
        setHovered(true);
        onMouseEnter?.(e);
      }}
      onMouseLeave={(e) => {
        setHovered(false);
        onMouseLeave?.(e);
      }}
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        justifyContent: 'center',
        gap: '6px',
        height,
        padding: '0 12px',
        borderRadius: 'var(--radius-sm)',
        fontSize: 'var(--text-sm)',
        fontWeight: 500,
        cursor: disabled ? 'not-allowed' : 'pointer',
        opacity: disabled ? 0.5 : 1,
        transition: 'all var(--transition-fast)',
        background: hovered && !disabled ? vs.hoverBackground : vs.background,
        color: vs.color,
        border: vs.border,
        whiteSpace: 'nowrap',
        ...style,
      }}
    >
      {icon}
      {children}
    </button>
  );
}
