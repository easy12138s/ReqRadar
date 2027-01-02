import { useState } from 'react';
import { AlertTriangle, ChevronDown, ChevronRight, FileText, Lightbulb, Wrench } from 'lucide-react';
import { validateMessagePayload, type Message } from '@/api/analysis';
import StatusBadge from '@/components/ui/StatusBadge';
import Button from '@/components/ui/Button';
import MarkdownContent from '@/components/ui/MarkdownContent';
import { runStatusMeta, sessionLifecycleMeta, terminationReasonLabel } from '@/constants/analysisLabels';

const ACTION_LABELS: Record<string, string> = {
  FINALIZE_SESSION: '完成分析（固化会话）',
  ARTIFACT_EDIT: '修改报告',
  KNOWLEDGE_NOMINATION: '创建知识提名',
};

function actionLabel(action: string): string {
  return ACTION_LABELS[action] ?? action;
}

function formatClock(iso?: string): string {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  return d.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' });
}

export interface MessageCardProps {
  message: Message;
  /** actionId 优先为真实 operation_id，缺省为消息 ID（action_required 卡片由后端以 message.id 标识） */
  onAction?: (actionId: string, action: string) => void;
  onOpenArtifact?: () => void;
}

export function MessageCard({ message, onAction, onOpenArtifact }: MessageCardProps) {
  const payload = (message.payload ?? {}) as Record<string, unknown>;
  const check = validateMessagePayload(message.message_type, payload);
  const [openDetail, setOpenDetail] = useState(false);

  if (!check.valid) {
    return (
      <article className="ws-card-panel" data-testid={`message-card-degraded-${message.message_type}`} style={{ padding: 10 }}>
        <div className="rr-banner error" role="alert" style={{ marginBottom: 4 }}>
          <AlertTriangle size={14} /> 消息卡片降级：payload 缺少必需字段（{check.missing.join(', ')}）
        </div>
        <div className="rr-muted" style={{ fontSize: 12 }}>{message.content}</div>
      </article>
    );
  }

  const type = message.message_type;
  if (type === 'TEXT') {
    if (message.role === 'user') {
      return (
        <div style={{ alignSelf: 'flex-end', maxWidth: '88%', display: 'flex', flexDirection: 'column', alignItems: 'flex-end' }}>
          <div style={{ fontSize: 11, color: '#A1A1AA', marginBottom: 3 }}>你 {formatClock(message.created_at)}</div>
          <article data-testid="message-card-TEXT" className="ws-bubble-user">{message.content}</article>
        </div>
      );
    }
    return (
      <div style={{ alignSelf: 'stretch' }}>
        <div style={{ fontSize: 11, color: '#71717A', marginBottom: 3 }}>分析助手 {formatClock(message.created_at)}</div>
        <article data-testid="message-card-TEXT" className="ws-bubble-ai">
          <MarkdownContent content={message.content} />
        </article>
      </div>
    );
  }

  if (type === 'TOOL_CALL' || type === 'TOOL_RESULT') {
    const isCall = type === 'TOOL_CALL';
    const bodyData = isCall ? payload.input : payload.result;
    const brief = JSON.stringify(bodyData ?? {});
    return (
      <div className="ws-tool-card" data-testid={`message-card-${type}`}>
        <button type="button" className="ws-tool-head" onClick={() => setOpenDetail((v) => !v)} aria-expanded={openDetail}>
          {openDetail ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
          <Wrench size={12} style={{ color: '#71717A' }} />
          <strong className="mono" style={{ fontSize: 12 }}>{String(payload.tool_name)}</strong>
          <StatusBadge label={isCall ? '工具调用' : '结果返回'} tone={isCall ? 'info' : 'success'} size="small" />
          <span className="rr-truncate" style={{ flex: 1, color: '#71717A', fontSize: 11 }}>{brief.length > 48 ? `${brief.slice(0, 48)}…` : brief}</span>
        </button>
        {openDetail && (
          <pre className="rr-code-block" style={{ maxHeight: 220, overflow: 'auto', margin: 0, borderRadius: 0, fontSize: 11, whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>
            {JSON.stringify(bodyData, null, 2)}
          </pre>
        )}
      </div>
    );
  }

  if (type === 'RUN_STATUS' || type === 'SESSION_STATUS') {
    const st = String(payload.status ?? '');
    const label = type === 'RUN_STATUS' ? runStatusMeta(st).label : sessionLifecycleMeta(st).label;
    const rawReason = payload.reason ? String(payload.reason) : '';
    const reasonText = rawReason ? (terminationReasonLabel(rawReason) || rawReason) : (message.content && !/^Run\s/.test(message.content) ? message.content : '');
    const reason = reasonText ? ` · ${reasonText.slice(0, 42)}` : '';
    return (
      <div data-testid={`message-card-${type}`} className="ws-timeline-divider">
        <span>● {label}{reason && reason.length < 60 ? reason : ''}</span>
      </div>
    );
  }

  if (type === 'ARTIFACT_CREATED' || type === 'ARTIFACT_DIFF') {
    return (
      <article className="ws-card-panel" data-testid={`message-card-${type}`} style={{ background: '#FAF8FF', borderColor: 'var(--rr-accent-border)', padding: 10 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          <FileText size={14} style={{ color: 'var(--rr-accent)' }} />
          <strong style={{ fontSize: 13 }}>{type === 'ARTIFACT_CREATED' ? '报告已生成新版本' : '报告已更新'}</strong>
        </div>
        {message.content && <div style={{ fontSize: 12, color: '#3F3F46', marginTop: 4 }}>{message.content.slice(0, 140)}</div>}
        {onOpenArtifact && (
          <div style={{ display: 'flex', gap: 6, marginTop: 8 }}>
            <Button size="sm" variant="secondary" onClick={onOpenArtifact}>查看报告</Button>
          </div>
        )}
      </article>
    );
  }

  if (type === 'ACTION_REQUEST') {
    const rawAction = String(payload.action ?? '');
    const innerData = (payload.data ?? {}) as Record<string, unknown>;
    // 后端 runtime 中 payload.action 存的是 intent（或 status），内部 data.action 才是具体动作；统一解析出语义动作
    const effectiveAction = String(
      (ACTION_LABELS[rawAction] ? rawAction : null)
      ?? (innerData.action && ACTION_LABELS[String(innerData.action)] ? innerData.action : null)
      ?? (payload.intent && ACTION_LABELS[String(payload.intent)] ? payload.intent : null)
      ?? rawAction,
    );
    const actionId = message.operation_id || String(payload.operation_id || '') || message.id;
    const titleText = String(innerData.title || payload.title || '');
    return (
      <article className="ws-card-panel" data-testid={`message-card-${type}`} style={{ borderColor: '#FDE68A', background: '#FFFBEB', padding: 11 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 13, fontWeight: 600, color: '#92400E' }}>
          <AlertTriangle size={14} /> 需要你的确认 · {actionLabel(effectiveAction)}
        </div>
        {message.content && <div style={{ fontSize: 13, color: '#3F3F46', marginTop: 5, lineHeight: 1.55 }}>{message.content}</div>}
        {titleText && <div style={{ fontSize: 12, color: '#52525B', marginTop: 4 }}>内容：{titleText}</div>}
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 9 }}>
          {onAction ? (
            <Button size="sm" variant="primary" onClick={() => onAction(actionId, effectiveAction)}>确认处理</Button>
          ) : (
            <span className="rr-muted" style={{ fontSize: 12 }}>只读模式下不可执行写操作</span>
          )}
          <span className="rr-muted" style={{ fontSize: 11 }} title={`操作标识：${actionId}`}>卡片 #{message.sequence}</span>
        </div>
      </article>
    );
  }

  if (type === 'KNOWLEDGE_SUGGESTION' || type === 'KNOWLEDGE_NOMINATION') {
    return (
      <article className="ws-card-panel" data-testid={`message-card-${type}`} style={{ padding: 10 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 13, fontWeight: 600 }}>
          <Lightbulb size={14} style={{ color: 'var(--state-warning)' }} /> 知识{type === 'KNOWLEDGE_NOMINATION' ? '提名' : '建议'}
        </div>
        <strong style={{ display: 'block', fontSize: 13, marginTop: 5 }}>{String(payload.title)}</strong>
        <div style={{ fontSize: 12, color: '#3F3F46', marginTop: 3 }}>{String(payload.content)}</div>
        {type === 'KNOWLEDGE_SUGGESTION' && onAction && (
          <div style={{ marginTop: 8 }}>
            <Button size="sm" variant="secondary" onClick={() => onAction(message.operation_id || message.id, 'KNOWLEDGE_NOMINATION')}>提交为知识提名</Button>
          </div>
        )}
      </article>
    );
  }

  if (type === 'USAGE_SUMMARY' || type === 'VALIDATION_RESULT') {
    return (
      <article className="ws-card-panel" data-testid={`message-card-${type}`} style={{ padding: 10 }}>
        <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 4 }}>{type === 'USAGE_SUMMARY' ? '用量统计' : '验证结果'}</div>
        <details>
          <summary style={{ fontSize: 11, color: '#71717A', cursor: 'pointer' }}>展开查看结构化明细</summary>
          <pre className="rr-code-block" style={{ margin: '6px 0 0', fontSize: 11, maxHeight: 180, overflow: 'auto' }}>
            {JSON.stringify(type === 'USAGE_SUMMARY' ? payload.usage : payload.run_result, null, 2)}
          </pre>
        </details>
      </article>
    );
  }

  return <article data-testid="message-card-generic" className="ws-bubble-ai">{message.content}</article>;
}

export default function AnalysisMessageStream({
  messages,
  onAction,
  onOpenArtifact,
}: {
  messages: Message[];
  onAction?: (operationId: string, action: string) => void;
  onOpenArtifact?: () => void;
}) {
  if (!messages.length) {
    return (
      <div style={{ textAlign: 'center', padding: '28px 12px', color: '#71717A', fontSize: 13 }}>
        <div style={{ fontWeight: 600, color: '#3F3F46', marginBottom: 6 }}>开始与分析师对话</div>
        <div style={{ fontSize: 12, lineHeight: 1.6 }}>可以直接提问、补充业务约束，<br />或使用下方快捷操作触发增量探索、局部验证与生成 Plan。</div>
      </div>
    );
  }
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }} data-testid="analysis-message-stream">
      {messages.map((m) => <MessageCard key={m.id || m.sequence} message={m} onAction={onAction} onOpenArtifact={onOpenArtifact} />)}
    </div>
  );
}
