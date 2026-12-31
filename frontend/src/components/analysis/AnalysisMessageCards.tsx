import { AlertTriangle, CheckCircle2, FileText, Wrench } from 'lucide-react';
import { validateMessagePayload, type Message } from '@/api/analysis';
import StatusBadge from '@/components/ui/StatusBadge';

export function MessageCard({ message, onAction }: { message: Message; onAction?: (operationId: string, action: string) => void }) {
  const payload = (message.payload ?? {}) as Record<string, unknown>;
  const check = validateMessagePayload(message.message_type, payload);
  if (!check.valid) {
    return (
      <article className="rr-panel" data-testid={`message-card-degraded-${message.message_type}`} style={{ padding: 10 }}>
        <div className="rr-banner error" role="alert">
          <AlertTriangle size={14} /> 消息卡片降级：payload 缺少必需字段（{check.missing.join(', ')}）
        </div>
        <div className="rr-muted" style={{ fontSize: 'var(--text-xs)' }}>{message.content}</div>
      </article>
    );
  }
  const type = message.message_type;
  const wrap = (title: React.ReactNode, body: React.ReactNode) => (
    <article className="rr-panel" data-testid={`message-card-${type}`} style={{ padding: 10, display: 'flex', flexDirection: 'column', gap: 6 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 'var(--text-xs)' }}>{title}</div>
      {body}
    </article>
  );
  if (type === 'TEXT') {
    return (
      <article data-testid="message-card-TEXT" style={{ padding: '8px 10px', borderRadius: 8, background: message.role === 'user' ? 'var(--color-bg-subtle)' : 'transparent' }}>
        <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)', marginBottom: 2 }}>{message.role === 'user' ? '用户' : '分析助手'}</div>
        <div style={{ whiteSpace: 'pre-wrap' }}>{message.content}</div>
      </article>
    );
  }
  if (type === 'TOOL_CALL' || type === 'TOOL_RESULT') {
    return wrap(
      <><Wrench size={13} /> <span className="mono">{String(payload.tool_name)}</span> <StatusBadge label={type === 'TOOL_CALL' ? '工具调用' : '工具结果'} tone="info" size="small" /></>,
      <pre className="rr-code-block" style={{ maxHeight: 140, overflow: 'auto', margin: 0 }}>{JSON.stringify(type === 'TOOL_CALL' ? payload.input : payload.result, null, 2)}</pre>,
    );
  }
  if (type === 'RUN_STATUS' || type === 'SESSION_STATUS') {
    return wrap(
      <><CheckCircle2 size={13} /> 状态更新</>,
      <div>{String(payload.status)}{payload.reason ? ` · ${String(payload.reason)}` : ''}{message.operation_id ? ` · ${message.operation_id}` : ''}</div>,
    );
  }
  if (type === 'ARTIFACT_CREATED' || type === 'ARTIFACT_DIFF') {
    return wrap(
      <><FileText size={13} /> {type === 'ARTIFACT_CREATED' ? '报告已生成' : '报告已更新'}</>,
      <div className="rr-muted" style={{ fontSize: 'var(--text-xs)' }}>
        Artifact：{String(payload.artifact_id)} · Revision：{String(payload.revision_id ?? payload.to_revision_id ?? '')}
      </div>,
    );
  }
  if (type === 'ACTION_REQUEST') {
    const opId = message.operation_id ?? (payload.operation_id as string | undefined);
    return wrap(
      <><AlertTriangle size={13} /> 需要确认 · {String(payload.action)}</>,
      <>
        <div style={{ fontSize: 'var(--text-sm)' }}>{message.content}</div>
        <div className="rr-muted mono" style={{ fontSize: 'var(--text-xs)' }}>operation_id: {opId ?? '—'}</div>
        {opId && onAction ? (
          <button type="button" className="rr-btn rr-btn--primary" onClick={() => onAction(opId, String(payload.action))}>查看操作</button>
        ) : (
          <div className="rr-muted" style={{ fontSize: 'var(--text-xs)' }}>缺少后端操作标识，卡片不可执行写操作</div>
        )}
      </>,
    );
  }
  if (type === 'KNOWLEDGE_SUGGESTION' || type === 'KNOWLEDGE_NOMINATION') {
    return wrap(
      <><FileText size={13} /> 知识{type === 'KNOWLEDGE_NOMINATION' ? '提名' : '建议'}</>,
      <>
        <strong>{String(payload.title)}</strong>
        <div style={{ fontSize: 'var(--text-sm)' }}>{String(payload.content)}</div>
      </>,
    );
  }
  if (type === 'USAGE_SUMMARY') {
    return wrap(<>用量统计</>, <pre className="rr-code-block" style={{ margin: 0 }}>{JSON.stringify(payload.usage, null, 2)}</pre>);
  }
  if (type === 'VALIDATION_RESULT') {
    return wrap(<>验证结果</>, <pre className="rr-code-block" style={{ maxHeight: 120, overflow: 'auto', margin: 0 }}>{JSON.stringify(payload.run_result, null, 2)}</pre>);
  }
  return <article data-testid="message-card-generic" className="rr-panel" style={{ padding: 10 }}>{message.content}</article>;
}

export default function AnalysisMessageStream({ messages, onAction }: { messages: Message[]; onAction?: (operationId: string, action: string) => void }) {
  if (!messages.length) return <div className="rr-muted" style={{ padding: 12 }}>暂无对话消息，发送消息开始交互。</div>;
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }} data-testid="analysis-message-stream">
      {messages.map((m) => <MessageCard key={m.id || m.sequence} message={m} onAction={onAction} />)}
    </div>
  );
}
