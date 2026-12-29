import CodeBlock from './CodeBlock';

interface JsonViewerProps {
  value: unknown;
  summary?: string;
  defaultOpen?: boolean;
  maxLines?: number;
}

export default function JsonViewer({ value, summary = '查看技术详情', defaultOpen = false, maxLines = 8 }: JsonViewerProps) {
  const text = typeof value === 'string' ? value : JSON.stringify(value, null, 2) ?? '';
  return (
    <details className="rr-json-details" open={defaultOpen}>
      <summary>{summary}</summary>
      <div style={{ marginTop: 8 }}>
        <CodeBlock code={text} language="json" collapsible maxLines={maxLines} />
      </div>
    </details>
  );
}
