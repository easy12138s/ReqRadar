interface CodeBlockProps {
  code: string;
  /** 代码语言，用于显示标签 */
  language?: string;
  /** 是否显示行号 */
  showLineNumbers?: boolean;
}

export default function CodeBlock({ code, language, showLineNumbers = false }: CodeBlockProps) {
  const lines = code.split('\n');

  return (
    <div
      style={{
        position: 'relative',
        background: '#1E1E1E',
        borderRadius: 'var(--radius-md)',
        padding: '12px 16px',
        overflow: 'hidden',
      }}
    >
      {language && (
        <span
          style={{
            position: 'absolute',
            top: '8px',
            right: '12px',
            fontSize: 'var(--text-xs)',
            color: '#888888',
            fontFamily: 'var(--font-mono)',
            textTransform: 'uppercase',
            pointerEvents: 'none',
          }}
        >
          {language}
        </span>
      )}
      <pre
        style={{
          margin: 0,
          padding: 0,
          overflowX: 'auto',
          fontFamily: 'var(--font-mono)',
          fontSize: '13px',
          lineHeight: 1.5,
          color: '#D4D4D4',
        }}
      >
        {showLineNumbers ? (
          <code style={{ display: 'block' }}>
            {lines.map((line, index) => (
              <div key={index} style={{ display: 'flex' }}>
                <span
                  style={{
                    display: 'inline-block',
                    width: '32px',
                    marginRight: '16px',
                    textAlign: 'right',
                    color: '#666666',
                    userSelect: 'none',
                    flexShrink: 0,
                  }}
                >
                  {index + 1}
                </span>
                <span style={{ whiteSpace: 'pre' }}>{line || ' '}</span>
              </div>
            ))}
          </code>
        ) : (
          <code>{code}</code>
        )}
      </pre>
    </div>
  );
}
