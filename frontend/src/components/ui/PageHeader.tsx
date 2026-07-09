import type { ReactNode } from 'react';
import { ArrowLeft } from 'lucide-react';
import { useNavigate } from 'react-router-dom';

interface PageHeaderProps {
  title: string;
  subtitle?: string;
  /** 是否显示返回按钮，默认 false */
  back?: boolean;
  /** 自定义返回路径 */
  backTo?: string;
  /** 右侧操作区 */
  actions?: ReactNode;
}

export default function PageHeader({ title, subtitle, back = false, backTo, actions }: PageHeaderProps) {
  const navigate = useNavigate();
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: '12px', marginBottom: '20px' }}>
      {back && (
        <button
          onClick={() => (backTo ? navigate(backTo) : navigate(-1))}
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            width: '32px',
            height: '32px',
            border: '1px solid var(--color-border)',
            borderRadius: 'var(--radius-sm)',
            background: 'var(--color-surface)',
            cursor: 'pointer',
            color: 'var(--color-text-secondary)',
            transition: 'all var(--transition-fast)',
          }}
        >
          <ArrowLeft size={16} />
        </button>
      )}
      <div style={{ flex: 1, minWidth: 0 }}>
        <h1 style={{ fontSize: 'var(--text-xl)', fontWeight: 600, color: 'var(--color-text-primary)', margin: 0 }}>
          {title}
        </h1>
        {subtitle && (
          <p style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-tertiary)', margin: '4px 0 0 0' }}>
            {subtitle}
          </p>
        )}
      </div>
      {actions && <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexShrink: 0 }}>{actions}</div>}
    </div>
  );
}
