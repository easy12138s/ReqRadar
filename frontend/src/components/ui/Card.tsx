import type { CSSProperties, ReactNode } from 'react';

interface CardProps {
  children: ReactNode;
  title?: string;
  extra?: ReactNode;
  accent?: boolean;
  interactive?: boolean;
  padding?: string | number;
  style?: CSSProperties;
  className?: string;
  id?: string;
}

/** 统一 Panel/Card 容器：1px 边框、radius 8、无装饰阴影；accent 仅用于 AI/认知语境。 */
export default function Card({ children, title, extra, accent = false, interactive = false, padding, style, className, id }: CardProps) {
  return (
    <section
      id={id}
      className={`rr-panel${interactive ? ' rr-card--interactive' : ''}${className ? ` ${className}` : ''}`}
      style={{
        ...(accent ? { borderLeft: '3px solid var(--rr-accent)' } : {}),
        ...(padding != null ? { padding } : {}),
        ...style,
      }}
    >
      {(title || extra) && (
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, marginBottom: 12 }}>
          {title && <h2 className="rr-card-title">{title}</h2>}
          {extra}
        </div>
      )}
      {children}
    </section>
  );
}
