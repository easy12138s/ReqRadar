import { useState } from 'react';
import { Check, Copy } from 'lucide-react';

interface CodeBlockProps {
  code: string;
  language?: string;
  showLineNumbers?: boolean;
  collapsible?: boolean;
  maxLines?: number;
  copyable?: boolean;
}

/** 浅色正文语境代码块（默认折叠 8 行、右上复制）。 */
export default function CodeBlock({
  code,
  language,
  showLineNumbers = false,
  collapsible = false,
  maxLines = 8,
  copyable = true,
}: CodeBlockProps) {
  const [expanded, setExpanded] = useState(!collapsible);
  const [copied, setCopied] = useState(false);
  const lines = code.split('\n');
  const visibleLines = expanded ? lines : lines.slice(0, maxLines);
  const canCollapse = collapsible && lines.length > maxLines;

  return (
    <div style={{ position: 'relative' }}>
      <pre className="rr-code-block" style={{ paddingRight: copyable || language ? 48 : 12 }}>
        {showLineNumbers ? (
          <code style={{ display: 'block' }}>
            {visibleLines.map((line, index) => (
              <div key={index} style={{ display: 'flex' }}>
                <span style={{ width: 28, textAlign: 'right', marginRight: 12, color: 'var(--color-text-disabled)', userSelect: 'none', flexShrink: 0 }}>{index + 1}</span>
                <span style={{ whiteSpace: 'pre' }}>{line || ' '}</span>
              </div>
            ))}
          </code>
        ) : (
          <code>{visibleLines.join('\n')}</code>
        )}
      </pre>
      <div style={{ position: 'absolute', top: 6, right: 6, display: 'flex', gap: 4 }}>
        {copyable && (
          <button
            type="button"
            aria-label="复制代码"
            title="复制"
            style={{ border: '1px solid var(--color-border)', background: 'var(--color-surface)', borderRadius: 4, width: 24, height: 24, display: 'inline-flex', alignItems: 'center', justifyContent: 'center', cursor: 'pointer', color: 'var(--color-text-tertiary)' }}
            onClick={() => {
              void navigator.clipboard?.writeText(code);
              setCopied(true);
              window.setTimeout(() => setCopied(false), 1200);
            }}
          >
            {copied ? <Check size={12} /> : <Copy size={12} />}
          </button>
        )}
      </div>
      {(language || canCollapse) && (
        <div style={{ marginTop: 4, display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
          <span style={{ fontSize: 12, color: 'var(--color-text-tertiary)', fontFamily: 'var(--font-mono)' }}>{language ?? ''}</span>
          {canCollapse && (
            <button type="button" className="rr-code-toggle" onClick={() => setExpanded((v) => !v)}>
              {expanded ? '收起' : `展开全部（${lines.length} 行）`}
            </button>
          )}
        </div>
      )}
    </div>
  );
}
