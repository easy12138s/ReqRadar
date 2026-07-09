import type { CSSProperties, ReactNode } from 'react';

interface CardProps {
  children: ReactNode;
  /** 卡片标题 */
  title?: string;
  /** 标题右侧操作区 */
  extra?: ReactNode;
  /** 左边框颜色（用于 AI 洞察卡等特殊卡片） */
  accentBorder?: string;
  /** 内边距，默认 20px */
  padding?: string;
  /** 自定义样式 */
  style?: CSSProperties;
}

export default function Card({ children, title, extra, accentBorder, padding = '20px', style }: CardProps) {
  return (
    <div
      style={{
        background: 'var(--color-surface)',
        border: '1px solid var(--color-border)',
        ...(accentBorder ? { borderLeft: `3px solid ${accentBorder}` } : {}),
        borderRadius: 'var(--radius-md)',
        padding,
        ...style,
      }}
    >
      {(title || extra) && (
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: title || extra ? '16px' : 0 }}>
          {title && (
            <h3 style={{ fontSize: 'var(--text-base)', fontWeight: 600, color: 'var(--color-text-primary)', margin: 0 }}>
              {title}
            </h3>
          )}
          {extra}
        </div>
      )}
      {children}
    </div>
  );
}
