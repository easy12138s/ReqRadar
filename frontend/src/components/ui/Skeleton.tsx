interface SkeletonProps {
  rows?: number;
  variant?: 'text' | 'cards' | 'table' | 'page';
}

export default function Skeleton({ rows = 4, variant = 'text' }: SkeletonProps) {
  if (variant === 'cards') {
    return (
      <div className="rr-metric-grid" aria-label="加载中" aria-busy="true">
        {Array.from({ length: rows }).map((_, i) => (
          <div key={i} className="rr-skeleton" style={{ height: 108, borderRadius: 8 }} />
        ))}
      </div>
    );
  }
  return (
    <div aria-label="加载中" aria-busy="true" style={{ display: 'flex', flexDirection: 'column', gap: variant === 'table' ? 0 : 8 }}>
      {Array.from({ length: rows }).map((_, i) => (
        <span
          key={i}
          className="rr-skeleton rr-skeleton-text"
          style={{
            width: `${72 + ((i % 3) * 9)}%`,
            height: variant === 'table' ? 44 : 14,
            marginBottom: 0,
            borderRadius: variant === 'table' ? 0 : 4,
          }}
        />
      ))}
    </div>
  );
}
