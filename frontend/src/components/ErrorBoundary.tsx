import { Component, type ErrorInfo, type ReactNode } from 'react';

interface Props {
  children: ReactNode;
}

interface State {
  error: Error | null;
  info: string;
}

/**
 * 全局错误边界：避免渲染期异常导致整页空白（Suspense 永远停在加载态假象），
 * 同时把真实错误信息暴露出来便于排查。
 */
export default class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null, info: '' };

  static getDerivedStateFromError(error: Error): Partial<State> {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    // 保留控制台错误便于排查
    console.error('页面渲染异常:', error, info.componentStack);
    this.setState({ info: info.componentStack ?? '' });
  }

  private handleReset = () => {
    this.setState({ error: null, info: '' });
  };

  render() {
    const { error, info } = this.state;
    if (!error) return this.props.children;

    return (
      <div
        style={{
          minHeight: '60vh',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          padding: '24px',
          background: '#F8F8F8',
        }}
      >
        <div
          style={{
            maxWidth: '720px',
            width: '100%',
            background: '#FFFFFF',
            border: '1px solid #E2E2E2',
            borderRadius: '8px',
            padding: '24px',
          }}
        >
          <h2 style={{ margin: '0 0 8px', fontSize: '18px', color: '#111111' }}>页面渲染出错</h2>
          <p style={{ margin: '0 0 16px', fontSize: '13px', color: '#555555' }}>
            页面组件在渲染时发生异常，已阻止整页白屏。请查看下方错误信息或刷新重试。
          </p>
          <pre
            style={{
              margin: '0 0 16px',
              padding: '12px',
              background: '#F8F8F8',
              border: '1px solid #E2E2E2',
              borderRadius: '6px',
              fontSize: '12px',
              color: '#B91C1C',
              whiteSpace: 'pre-wrap',
              wordBreak: 'break-word',
              maxHeight: '240px',
              overflow: 'auto',
            }}
          >
            {String(error.message || error)}
            {info ? `\n${info.slice(0, 1000)}` : ''}
          </pre>
          <div style={{ display: 'flex', gap: '8px' }}>
            <button
              type="button"
              onClick={this.handleReset}
              style={{
                padding: '6px 14px',
                borderRadius: '5px',
                border: '1px solid #111111',
                background: '#111111',
                color: '#FFFFFF',
                cursor: 'pointer',
                fontSize: '13px',
              }}
            >
              重试渲染
            </button>
            <button
              type="button"
              onClick={() => window.location.reload()}
              style={{
                padding: '6px 14px',
                borderRadius: '5px',
                border: '1px solid #E2E2E2',
                background: '#FFFFFF',
                color: '#111111',
                cursor: 'pointer',
                fontSize: '13px',
              }}
            >
              刷新页面
            </button>
          </div>
        </div>
      </div>
    );
  }
}
