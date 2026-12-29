import type { ReactNode } from 'react';
import { AlertCircle, RefreshCw } from 'lucide-react';
import Button from './Button';

interface ErrorStateProps {
  title?: string;
  description?: ReactNode;
  onRetry?: () => void;
  retryLabel?: string;
  extra?: ReactNode;
  detail?: string;
  compact?: boolean;
}

export default function ErrorState({
  title = '加载失败',
  description = '内容暂时无法获取，请稍后重试。',
  onRetry,
  retryLabel = '重试',
  extra,
  detail,
  compact = false,
}: ErrorStateProps) {
  return (
    <div className="rr-error" role="alert" style={compact ? { padding: '24px 16px' } : undefined}>
      <span className="rr-error-icon"><AlertCircle size={20} /></span>
      <div className="rr-error-title">{title}</div>
      {description && <div className="rr-error-desc">{description}</div>}
      <div className="rr-empty-actions">
        {onRetry && (
          <Button variant="secondary" size="sm" icon={<RefreshCw size={13} />} onClick={onRetry}>
            {retryLabel}
          </Button>
        )}
        {extra}
      </div>
      {detail && (
        <details className="rr-json-details" style={{ marginTop: 8, maxWidth: 560, textAlign: 'left' }}>
          <summary>技术详情</summary>
          <pre style={{ margin: '6px 0 0', fontSize: 12, whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>{detail}</pre>
        </details>
      )}
    </div>
  );
}
