import { useState, useMemo, useRef, useEffect, useCallback } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Spin, Empty } from 'antd';
import type { ReactNode, CSSProperties } from 'react';
import {
  XCircle, FileText, Activity, ListOrdered, Clock,
  Cpu, FileCheck, AlertTriangle, Lightbulb, ChevronRight,
} from 'lucide-react';
import { getSession, getSessionEvents, cancelSession, getDimensions } from '@/api/sessions';
import { getSessionEvidence } from '@/api/evidence';
import { useSessionWebSocket } from '@/hooks/useSessionWebSocket';
import { useAuth } from '@/context/AuthContext';
import type { SessionResponse, EventRecord, WsEvent, DimensionState } from '@/types';
import type { EventType } from '@/types';
import { sessionStatusConfig, dimensionStatusConfig, dimensionDefs } from '@/constants/statusMappings';
import type { DimensionDef } from '@/constants/statusMappings';
import type { DimensionStatus } from '@/types/dimension';
import { formatDateTime, formatTimeAgo, truncateId, formatDuration, formatConfidence } from '@/utils/format';
import Button from '@/components/ui/Button';
import PulseDot from '@/components/ui/PulseDot';
import CodeBlock from '@/components/ui/CodeBlock';

/* ===================== 类型定义 ===================== */

type ChatMessageType = 'system' | 'tool_call' | 'reasoning' | 'evidence' | 'insight';

interface ChatMessage {
  id: string;
  type: ChatMessageType;
  timestamp: string;
  content: string;
  toolName?: string;
  toolArgs?: string;
  toolResult?: string;
  evidenceType?: string;
  evidenceSource?: string;
  confidence?: number;
  severity?: 'info' | 'warning' | 'error';
}

/* ===================== 事件 → 消息映射 ===================== */

/**
 * 将 REST 事件或 WS 事件映射为对话消息
 * EventRecord 含 id/created_at；WsEvent 含 timestamp，无 id
 */
function getEventTimestamp(event: EventRecord | WsEvent): string {
  const raw = event as Partial<EventRecord & WsEvent>;
  return String(raw.created_at ?? raw.timestamp ?? '');
}

/** 统一事件唯一键：优先后端事件 UUID，缺失时退回类型+序号+时间 */
function getEventId(event: EventRecord | WsEvent): string {
  const raw = event as Partial<EventRecord & WsEvent>;
  return (
    String(raw.event_id ?? raw.id ?? '') ||
    `${raw.event_type ?? 'event'}-${raw.sequence ?? ''}-${getEventTimestamp(event)}`
  );
}

function mapEventToMessage(event: EventRecord | WsEvent): ChatMessage | null {
  const eventType: EventType = event.event_type;
  const payload = (event.payload ?? {}) as Record<string, unknown>;
  const timestamp = getEventTimestamp(event);
  const id = getEventId(event);
  const toolName = String(payload.tool ?? payload.tool_name ?? 'unknown');
  const rawArgs = payload.arguments ?? payload.args;
  const toolArgs =
    rawArgs === undefined || rawArgs === null
      ? undefined
      : typeof rawArgs === 'string'
        ? rawArgs
        : JSON.stringify(rawArgs, null, 2);

  switch (eventType) {
    case 'SESSION_STARTED':
      return {
        id,
        type: 'system',
        timestamp,
        content: String(payload.message ?? payload.description ?? '会话已启动，开始分析'),
      };
    case 'STEP_STARTED':
      return {
        id,
        type: 'system',
        timestamp,
        content: String(
          payload.message ??
            payload.description ??
            (payload.step ? `开始第 ${payload.step} 步推理` : '开始推理步骤'),
        ),
      };
    case 'TOOL_INVOKED':
      return {
        id,
        type: 'tool_call',
        timestamp,
        content: `调用工具: ${toolName}`,
        toolName,
        toolArgs,
      };
    case 'TOOL_RETURNED': {
      const resultRaw = payload.result_preview ?? payload.result ?? payload.error;
      const toolResult =
        resultRaw === undefined || resultRaw === null
          ? payload.success === false
            ? '工具调用失败'
            : undefined
          : typeof resultRaw === 'string'
            ? resultRaw
            : JSON.stringify(resultRaw, null, 2);
      return {
        id,
        type: 'tool_call',
        timestamp,
        content: `工具返回: ${toolName}`,
        toolName,
        toolArgs,
        toolResult,
      };
    }
    case 'CONTEXT_COLLECTED':
    case 'CONTEXT_SCORED':
      return {
        id,
        type: 'reasoning',
        timestamp,
        content: String(payload.summary ?? payload.message ?? '收集上下文中...'),
      };
    case 'EVIDENCE_ADDED':
      return {
        id,
        type: 'evidence',
        timestamp,
        content: String(payload.content ?? payload.description ?? '新增证据'),
        evidenceType: String(payload.evidence_type ?? ''),
        evidenceSource: String(payload.source ?? ''),
        confidence: typeof payload.confidence === 'number' ? payload.confidence : undefined,
      };
    case 'SESSION_COMPLETED':
      return {
        id,
        type: 'insight',
        timestamp,
        content: String(payload.message ?? '分析完成'),
        severity: 'info',
      };
    case 'SESSION_FAILED':
      return {
        id,
        type: 'insight',
        timestamp,
        content: String(payload.error ?? payload.message ?? '分析失败'),
        severity: 'error',
      };
    case 'STEP_COMPLETED':
      return {
        id,
        type: 'reasoning',
        timestamp,
        content: String(
          payload.summary ??
            payload.message ??
            (payload.step ? `第 ${payload.step} 步完成` : '步骤完成'),
        ),
      };
    default:
      return null;
  }
}

const DIMENSION_IDS = new Set(dimensionDefs.map((d) => d.id));

/**
 * 解析维度状态载荷，同时兼容：
 * 1) 整张 map：{"understanding":"sufficient",...}（后端 DIMENSION_CHANGED 现状）
 * 2) 嵌套 map：{"dimension_status":{...}}
 * 3) 单条：{dimension_id,status,evidence_count,draft_content}
 */
function applyDimensionPayload(
  payload: Record<string, unknown>,
  prev: Record<string, DimensionState>,
): Record<string, DimensionState> {
  const next = { ...prev };
  const applyOne = (dimId: string, val: unknown) => {
    if (!DIMENSION_IDS.has(dimId)) return;
    if (typeof val === 'string') {
      next[dimId] = {
        dimension_id: dimId,
        status: val as DimensionState['status'],
        evidence_count: prev[dimId]?.evidence_count ?? 0,
        draft_content: prev[dimId]?.draft_content ?? null,
      };
      return;
    }
    if (val && typeof val === 'object') {
      const obj = val as Record<string, unknown>;
      const evIds = Array.isArray(obj.evidence_ids) ? obj.evidence_ids : undefined;
      next[dimId] = {
        dimension_id: dimId,
        status: String(obj.status ?? prev[dimId]?.status ?? 'pending') as DimensionState['status'],
        evidence_count: Number(
          obj.evidence_count ?? evIds?.length ?? prev[dimId]?.evidence_count ?? 0,
        ),
        draft_content:
          obj.draft_content !== undefined
            ? obj.draft_content === null
              ? null
              : String(obj.draft_content)
            : (prev[dimId]?.draft_content ?? null),
      };
    }
  };

  if (typeof payload.dimension_id === 'string' && payload.dimension_id) {
    applyOne(payload.dimension_id, payload);
    return next;
  }

  const nested = payload.dimension_status ?? payload.dimensions;
  if (nested && typeof nested === 'object' && !Array.isArray(nested)) {
    for (const [dimId, val] of Object.entries(nested as Record<string, unknown>)) {
      applyOne(dimId, val);
    }
    return next;
  }

  for (const [dimId, val] of Object.entries(payload)) {
    applyOne(dimId, val);
  }
  return next;
}

/* ===================== 消息辅助函数 ===================== */

/** 根据消息类型返回对应图标 */
function getMessageIcon(type: ChatMessageType): ReactNode {
  switch (type) {
    case 'system':
      return <Activity size={14} />;
    case 'tool_call':
      return <Cpu size={14} />;
    case 'reasoning':
      return <Lightbulb size={14} />;
    case 'evidence':
      return <FileCheck size={14} />;
    case 'insight':
      return <AlertTriangle size={14} />;
    default:
      return null;
  }
}

/** 根据消息类型返回中文标签 */
function getMessageTypeLabel(type: ChatMessageType): string {
  const labels: Record<ChatMessageType, string> = {
    system: '系统',
    tool_call: '工具',
    reasoning: '推理',
    evidence: '证据',
    insight: '洞察',
  };
  return labels[type];
}

/** 根据维度状态返回进度百分比 */
function getDimensionProgress(status: DimensionStatus): number {
  switch (status) {
    case 'sufficient':
      return 100;
    case 'in_progress':
      return 60;
    case 'insufficient':
      return 30;
    case 'pending':
      return 0;
    default:
      return 0;
  }
}

/* ===================== 主组件 ===================== */

/**
 * 会话详情页：AI 对话流 + 七维度面板双列布局
 * 左栏 65% 为 AI 对话时间线，右栏 35% 为维度分析面板（sticky）
 */
export default function SessionDetailPage() {
  const { sessionId } = useParams<{ sessionId: string }>();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { token } = useAuth();

  // 获取 session 数据（运行中时定时刷新）
  const { data: session, isLoading } = useQuery({
    queryKey: ['session', sessionId],
    queryFn: () => getSession(sessionId!),
    enabled: !!sessionId,
    refetchInterval: (query) => {
      const status = query.state.data?.status;
      return status === 'RUNNING' || status === 'CHECKPOINTING' ? 3000 : false;
    },
  });

  const runningStatus = session?.status === 'RUNNING' || session?.status === 'CHECKPOINTING';

  // 获取事件数据（运行中每 5 秒轮询，WS 断开时仍可兜底更新）
  const { data: eventsData } = useQuery({
    queryKey: ['session-events', sessionId],
    queryFn: () => getSessionEvents(sessionId!, 100),
    enabled: !!sessionId,
    refetchInterval: runningStatus ? 5000 : false,
  });

  // 获取证据数据（运行中轮询，完成后由下方状态变化统一刷新一次）
  const { data: evidenceData } = useQuery({
    queryKey: ['session-evidence', sessionId],
    queryFn: () => getSessionEvidence(sessionId!),
    enabled: !!sessionId,
    refetchInterval: runningStatus ? 5000 : false,
  });

  // REST 拉取维度状态（WS 不可用时的轮询兜底）
  const { data: dimensionsData } = useQuery({
    queryKey: ['session-dimensions', sessionId],
    queryFn: () => getDimensions(sessionId!),
    enabled: !!sessionId,
    refetchInterval: runningStatus ? 5000 : false,
  });

  // 会话状态发生变化（如 RUNNING → COMPLETED）时立即刷新全部关联数据，无需手动刷新
  const lastStatusRef = useRef<string | undefined>(undefined);
  useEffect(() => {
    const status = session?.status;
    if (!status) return;
    const prev = lastStatusRef.current;
    lastStatusRef.current = status;
    if (prev !== undefined && prev !== status) {
      void queryClient.invalidateQueries({ queryKey: ['session-events', sessionId] });
      void queryClient.invalidateQueries({ queryKey: ['session-dimensions', sessionId] });
      void queryClient.invalidateQueries({ queryKey: ['session-evidence', sessionId] });
    }
  }, [session?.status, queryClient, sessionId]);

  const [dimensions, setDimensions] = useState<Record<string, DimensionState>>({});

  // 从 REST 响应初始化/同步维度状态（兼容 map 字符串与对象格式）
  useEffect(() => {
    if (!dimensionsData?.dimensions) return;
    const dims = dimensionsData.dimensions as Record<string, unknown>;
    // 跳过 {"status": "no_data"} 等无维度数据的响应
    if (typeof dims.status === 'string') return;
    const evidenceCounts = dimensionsData.dimension_evidence ?? {};
    setDimensions((prev) => {
      const next = applyDimensionPayload(dims, prev);
      // 合并后端返回的各维度证据计数（WS 状态事件只带 status，不覆盖已有计数）
      for (const [dimId, count] of Object.entries(evidenceCounts)) {
        if (next[dimId] && typeof count === 'number') {
          next[dimId] = { ...next[dimId], evidence_count: count };
        }
      }
      return next;
    });
  }, [dimensionsData]);

  /** 处理 WS 实时事件：更新维度面板并触发相关查询刷新 */
  const handleWsEvent = useCallback((event: WsEvent) => {
    if (event.event_type === 'DIMENSION_CHANGED') {
      const dimData = (event.payload ?? {}) as Record<string, unknown>;
      setDimensions((prev) => applyDimensionPayload(dimData, prev));
    }
    void queryClient.invalidateQueries({ queryKey: ['session-events', sessionId] });
    // 会话终态/步骤事件到达时立即刷新会话本身，避免等待下一次轮询
    if (
      event.event_type === 'SESSION_COMPLETED' ||
      event.event_type === 'SESSION_FAILED' ||
      event.event_type === 'SESSION_CANCELLED' ||
      event.event_type === 'SESSION_ABORTED' ||
      event.event_type === 'SESSION_TIMEOUT' ||
      event.event_type === 'STEP_COMPLETED'
    ) {
      void queryClient.invalidateQueries({ queryKey: ['session', sessionId] });
      void queryClient.invalidateQueries({ queryKey: ['session-dimensions', sessionId] });
      void queryClient.invalidateQueries({ queryKey: ['session-evidence', sessionId] });
    }
  }, [queryClient, sessionId]);

  const wsEnabled = !!sessionId && runningStatus;
  const { events: wsEvents } = useSessionWebSocket({
    sessionId: sessionId ?? '',
    token: token ?? '',
    enabled: wsEnabled,
    onEvent: handleWsEvent,
  });

  // 合并 REST 事件和 WS 事件为消息列表（按后端事件 UUID 去重）
  const messages = useMemo<ChatMessage[]>(() => {
    const restEvents = eventsData?.events ?? [];
    const seen = new Set<string>();
    const allMessages: ChatMessage[] = [];

    for (const event of [...restEvents, ...wsEvents]) {
      const key = getEventId(event);
      if (seen.has(key)) continue;
      seen.add(key);

      const msg = mapEventToMessage(event);
      if (msg) allMessages.push(msg);
    }

    allMessages.sort((a, b) => {
      const ta = new Date(a.timestamp).getTime();
      const tb = new Date(b.timestamp).getTime();
      return (Number.isNaN(ta) ? 0 : ta) - (Number.isNaN(tb) ? 0 : tb);
    });
    return allMessages;
  }, [eventsData, wsEvents]);

  const isRunning = session?.status === 'RUNNING' || session?.status === 'CHECKPOINTING';

  if (isLoading) {
    return (
      <div style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', height: '400px' }}>
        <Spin size="large" />
      </div>
    );
  }
  if (!session) {
    return (
      <div style={{ padding: 24, textAlign: 'center', color: '#888' }}>
        <Empty description="Session 不存在" />
      </div>
    );
  }

  return (
    <div style={{ display: 'flex', gap: '20px', maxWidth: '1440px', margin: '0 auto' }}>
      {/* 左栏：AI 对话流 65% */}
      <div style={{ flex: '65', minWidth: 0 }}>
        <SessionHeader
          session={session}
          isRunning={isRunning}
          onCancel={() => { void cancelSession(sessionId!); }}
          onReport={() => navigate(`/sessions/${sessionId}/report`)}
        />
        <ChatStream messages={messages} isRunning={isRunning} />
        <SessionInfoCard session={session} />
      </div>

      {/* 右栏：七维度面板 35% */}
      <div style={{ flex: '35', minWidth: '260px', maxWidth: '420px' }}>
        <div style={{ position: 'sticky', top: '76px' }}>
          <DimensionPanel
            dimensions={dimensions}
            evidenceCount={evidenceData?.items?.length ?? 0}
          />
          <QuickActionsCard
            onEvents={() => navigate(`/sessions/${sessionId}/events`)}
            onCheckpoints={() => navigate(`/sessions/${sessionId}/checkpoints`)}
            onReport={() => navigate(`/sessions/${sessionId}/report`)}
          />
        </div>
      </div>
    </div>
  );
}

/* ===================== 子组件 ===================== */

/**
 * 顶部 sticky 会话头部条
 * 显示 Session ID、需求标题、状态徽章、操作按钮
 */
function SessionHeader({ session, isRunning, onCancel, onReport }: {
  session: SessionResponse;
  isRunning: boolean;
  onCancel: () => void;
  onReport: () => void;
}) {
  const statusCfg = sessionStatusConfig[session.status];
  const title = session.requirement_text
    ? (session.requirement_text.length > 50
      ? `${session.requirement_text.slice(0, 50)}...`
      : session.requirement_text)
    : '未命名会话';

  return (
    <div
      style={{
        position: 'sticky',
        top: 0,
        zIndex: 10,
        background: 'var(--color-surface)',
        border: '1px solid var(--color-border)',
        borderRadius: 'var(--radius-md)',
        padding: '16px 20px',
        marginBottom: '16px',
        display: 'flex',
        alignItems: 'center',
        gap: '12px',
        flexWrap: 'wrap',
      }}
    >
      <span
        style={{
          fontFamily: 'var(--font-mono)',
          fontSize: 'var(--text-xs)',
          color: 'var(--color-text-tertiary)',
        }}
      >
        {truncateId(session.session_id)}
      </span>
      <span
        style={{
          fontSize: 'var(--text-base)',
          fontWeight: 600,
          color: 'var(--color-text-primary)',
          flex: 1,
          minWidth: 0,
          overflow: 'hidden',
          textOverflow: 'ellipsis',
          whiteSpace: 'nowrap',
        }}
      >
        {title}
      </span>
      <div
        style={{
          display: 'inline-flex',
          alignItems: 'center',
          gap: '6px',
          padding: '4px 10px',
          borderRadius: '9999px',
          background: statusCfg.bg,
          color: statusCfg.color,
          fontSize: 'var(--text-sm)',
          fontWeight: 500,
        }}
      >
        {isRunning && <PulseDot color={statusCfg.color} size={6} />}
        {statusCfg.label}
      </div>
      <div style={{ display: 'flex', gap: '8px' }}>
        {isRunning && (
          <Button variant="danger" size="small" icon={<XCircle size={14} />} onClick={onCancel}>
            取消
          </Button>
        )}
        <Button variant="accent" size="small" icon={<FileText size={14} />} onClick={onReport}>
          导出报告
        </Button>
      </div>
    </div>
  );
}

/**
 * AI 对话流：渲染消息时间线，含左侧垂直连接线
 * 运行中时底部显示打字指示器
 */
function ChatStream({ messages, isRunning }: { messages: ChatMessage[]; isRunning: boolean }) {
  const scrollRef = useRef<HTMLDivElement>(null);

  // 新消息到达时自动滚动到底部
  useEffect(() => {
    if (scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }
  }, [messages.length, isRunning]);

  return (
    <div
      ref={scrollRef}
      style={{
        background: 'var(--color-surface)',
        border: '1px solid var(--color-border)',
        borderRadius: 'var(--radius-md)',
        padding: '20px',
        marginBottom: '16px',
        maxHeight: 'calc(100vh - 220px)',
        overflowY: 'auto',
      }}
    >
      {messages.length === 0 ? (
        <div
          style={{
            textAlign: 'center',
            color: 'var(--color-text-tertiary)',
            padding: '48px 0',
            fontSize: 'var(--text-sm)',
          }}
        >
          {isRunning ? '等待 AI 开始分析...' : '暂无消息'}
        </div>
      ) : (
        <div style={{ position: 'relative', paddingLeft: '32px' }}>
          {/* 左侧垂直连接线 */}
          <div
            style={{
              position: 'absolute',
              left: '15px',
              top: 0,
              bottom: 0,
              width: '1px',
              background: 'var(--color-border)',
            }}
          />
          {messages.map((msg) => (
            <ChatMessageItem key={msg.id} message={msg} />
          ))}
          {isRunning && <TypingIndicator />}
        </div>
      )}
    </div>
  );
}

/**
 * 单条对话消息：图标 + 类型标签 + 时间戳 + 消息体
 */
function ChatMessageItem({ message }: { message: ChatMessage }) {
  const iconColor = getMessageIconColor(message.type);
  const bodyStyle = getMessageBodyStyle(message.type, message.severity);

  return (
    <div style={{ marginBottom: '20px', position: 'relative', animation: 'fade-in var(--transition-normal)' }}>
      {/* 左侧图标圆点 */}
      <div
        style={{
          position: 'absolute',
          left: '-32px',
          top: '4px',
          width: '30px',
          height: '30px',
          borderRadius: '50%',
          background: 'var(--color-surface)',
          border: '1px solid var(--color-border)',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          color: iconColor,
        }}
      >
        {getMessageIcon(message.type)}
      </div>

      {/* 消息头部：类型标签 + 时间戳 */}
      <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginBottom: '6px' }}>
        <span style={{ fontSize: 'var(--text-xs)', fontWeight: 600, color: iconColor }}>
          {getMessageTypeLabel(message.type)}
        </span>
        <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-quaternary)' }}>
          {formatTimeAgo(message.timestamp)}
        </span>
      </div>

      {/* 消息体 */}
      <div style={bodyStyle}>
        <MessageBody message={message} />
      </div>
    </div>
  );
}

/** 渲染消息内容，根据类型展示不同结构 */
function MessageBody({ message }: { message: ChatMessage }) {
  switch (message.type) {
    case 'tool_call':
      return (
        <div>
          <div style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)', marginBottom: '8px' }}>
            {message.content}
          </div>
          {message.toolArgs && (
            <div style={{ marginTop: '8px' }}>
              <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)', marginBottom: '4px' }}>
                参数
              </div>
              <CodeBlock code={message.toolArgs} language="json" />
            </div>
          )}
          {message.toolResult && (
            <div style={{ marginTop: '8px' }}>
              <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)', marginBottom: '4px' }}>
                返回结果
              </div>
              <CodeBlock code={message.toolResult} language="json" />
            </div>
          )}
        </div>
      );
    case 'evidence':
      return (
        <div>
          <div style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-primary)', marginBottom: '8px' }}>
            {message.content}
          </div>
          <div
            style={{
              display: 'flex',
              gap: '12px',
              flexWrap: 'wrap',
              fontSize: 'var(--text-xs)',
              color: 'var(--color-text-tertiary)',
            }}
          >
            {message.evidenceType && (
              <span>类型: <code style={{ fontFamily: 'var(--font-mono)' }}>{message.evidenceType}</code></span>
            )}
            {message.evidenceSource && (
              <span>来源: <code style={{ fontFamily: 'var(--font-mono)' }}>{message.evidenceSource}</code></span>
            )}
            {typeof message.confidence === 'number' && (
              <span>置信度: <strong style={{ color: getConfidenceText(message.confidence) }}>{formatConfidence(message.confidence)}</strong></span>
            )}
          </div>
        </div>
      );
    case 'insight':
      return (
        <div style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-primary)', fontWeight: 500 }}>
          {message.content}
        </div>
      );
    case 'system':
    case 'reasoning':
    default:
      return (
        <div style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)' }}>
          {message.content}
        </div>
      );
  }
}

/** 打字指示器：三个圆点交替跳动 */
function TypingIndicator() {
  const dotStyle = (delay: number): CSSProperties => ({
    display: 'inline-block',
    width: '6px',
    height: '6px',
    borderRadius: '50%',
    background: 'var(--color-text-quaternary)',
    marginRight: '4px',
    animation: 'typing-bounce 1.4s infinite ease-in-out both',
    animationDelay: `${delay}s`,
  });

  return (
    <div style={{ position: 'relative', paddingLeft: '0', marginTop: '8px' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: '2px', color: 'var(--color-text-tertiary)' }}>
        <span style={dotStyle(0)} />
        <span style={dotStyle(0.2)} />
        <span style={dotStyle(0.4)} />
        <span style={{ fontSize: 'var(--text-xs)', marginLeft: '8px' }}>AI 正在思考...</span>
      </div>
    </div>
  );
}

/**
 * 七维度分析面板
 * 展示每个维度的状态、证据数、进度条，底部显示总体进度
 */
function DimensionPanel({ dimensions, evidenceCount }: {
  dimensions: Record<string, DimensionState>;
  evidenceCount: number;
}) {
  const hasData = Object.keys(dimensions).length > 0;
  const sufficientCount = Object.values(dimensions).filter((d) => d.status === 'sufficient').length;
  const overallProgress = Math.round((sufficientCount / dimensionDefs.length) * 100);

  return (
    <div
      style={{
        background: 'var(--color-surface)',
        border: '1px solid var(--color-border)',
        borderRadius: 'var(--radius-md)',
        padding: '20px',
        marginBottom: '16px',
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: '16px' }}>
        <span style={{ fontSize: 'var(--text-base)', fontWeight: 600, color: 'var(--color-text-primary)' }}>
          七维度分析
        </span>
        <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>
          共 {evidenceCount} 条证据
        </span>
      </div>

      {!hasData ? (
        <div
          style={{
            textAlign: 'center',
            color: 'var(--color-text-tertiary)',
            padding: '32px 0',
            fontSize: 'var(--text-sm)',
          }}
        >
          <div style={{ marginBottom: '8px', display: 'inline-flex' }}>
            <PulseDot color="var(--rr-accent)" size={8} />
          </div>
          <div>等待 AI 推理...</div>
        </div>
      ) : (
        <>
          {dimensionDefs.map((def) => (
            <DimensionRow key={def.id} def={def} state={dimensions[def.id]} />
          ))}
          {/* 总体进度 */}
          <div
            style={{
              marginTop: '16px',
              paddingTop: '16px',
              borderTop: '1px solid var(--color-divider)',
            }}
          >
            <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: '8px' }}>
              <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>
                总体进度
              </span>
              <span style={{ fontSize: 'var(--text-xs)', fontWeight: 600, color: 'var(--color-text-primary)' }}>
                {sufficientCount}/{dimensionDefs.length} 维度充分 · {overallProgress}%
              </span>
            </div>
            <div
              style={{
                height: '6px',
                background: 'var(--color-bg-tertiary)',
                borderRadius: '9999px',
                overflow: 'hidden',
              }}
            >
              <div
                style={{
                  height: '100%',
                  width: `${overallProgress}%`,
                  background: 'var(--rr-accent)',
                  borderRadius: '9999px',
                  transition: 'width var(--transition-normal)',
                }}
              />
            </div>
          </div>
        </>
      )}
    </div>
  );
}

/** 单行维度：名称 + 状态圆点 + 证据数 + 进度条 */
function DimensionRow({ def, state }: { def: DimensionDef; state?: DimensionState }) {
  const status: DimensionStatus = state?.status ?? 'pending';
  const cfg = dimensionStatusConfig[status];
  const progress = getDimensionProgress(status);
  const evidenceCount = state?.evidence_count ?? 0;

  return (
    <div style={{ marginBottom: '14px' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginBottom: '6px' }}>
        <span
          style={{
            display: 'inline-block',
            width: '8px',
            height: '8px',
            borderRadius: '50%',
            background: cfg.color,
            flexShrink: 0,
          }}
        />
        <span
          style={{
            fontSize: 'var(--text-sm)',
            color: 'var(--color-text-primary)',
            flex: 1,
            minWidth: 0,
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            whiteSpace: 'nowrap',
          }}
          title={def.description}
        >
          {def.name}
        </span>
        <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)', flexShrink: 0 }}>
          {evidenceCount} 证据
        </span>
      </div>
      <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
        <div
          style={{
            flex: 1,
            height: '4px',
            background: 'var(--color-bg-tertiary)',
            borderRadius: '9999px',
            overflow: 'hidden',
          }}
        >
          <div
            style={{
              height: '100%',
              width: `${progress}%`,
              background: cfg.color,
              borderRadius: '9999px',
              transition: 'width var(--transition-normal)',
            }}
          />
        </div>
        <span style={{ fontSize: 'var(--text-xs)', color: cfg.color, fontWeight: 500, minWidth: '48px', textAlign: 'right' }}>
          {cfg.label}
        </span>
      </div>
    </div>
  );
}

/** 快捷操作卡片：事件流 / 检查点 / 报告 */
function QuickActionsCard({ onEvents, onCheckpoints, onReport }: {
  onEvents: () => void;
  onCheckpoints: () => void;
  onReport: () => void;
}) {
  const actions = [
    { label: '查看事件流', icon: <ListOrdered size={16} />, onClick: onEvents },
    { label: '检查点历史', icon: <Clock size={16} />, onClick: onCheckpoints },
    { label: '导出报告', icon: <FileText size={16} />, onClick: onReport },
  ];

  return (
    <div
      style={{
        background: 'var(--color-surface)',
        border: '1px solid var(--color-border)',
        borderRadius: 'var(--radius-md)',
        padding: '8px 0',
      }}
    >
      {actions.map((action, idx) => (
        <QuickActionRow key={action.label} action={action} isLast={idx === actions.length - 1} />
      ))}
    </div>
  );
}

/** 单行快捷操作 */
function QuickActionRow({ action, isLast }: {
  action: { label: string; icon: ReactNode; onClick: () => void };
  isLast: boolean;
}) {
  const [hovered, setHovered] = useState(false);
  return (
    <div
      onMouseEnter={() => setHovered(true)}
      onMouseLeave={() => setHovered(false)}
      onClick={action.onClick}
      style={{
        display: 'flex',
        alignItems: 'center',
        gap: '10px',
        padding: '12px 20px',
        cursor: 'pointer',
        background: hovered ? 'var(--color-surface-hover)' : 'transparent',
        transition: 'background var(--transition-fast)',
        borderBottom: isLast ? 'none' : '1px solid var(--color-divider)',
      }}
    >
      <span style={{ color: 'var(--color-text-tertiary)', display: 'flex' }}>{action.icon}</span>
      <span style={{ flex: 1, fontSize: 'var(--text-sm)', color: 'var(--color-text-primary)' }}>
        {action.label}
      </span>
      <ChevronRight size={16} style={{ color: 'var(--color-text-quaternary)' }} />
    </div>
  );
}

/**
 * 会话信息卡片：项目 ID / 创建时间 / 持续时间 / 推理步骤 / 检查点版本
 */
function SessionInfoCard({ session }: { session: SessionResponse }) {
  // 使用惰性初始化避免在渲染期间调用不纯的 Date.now()
  const [now] = useState(() => Date.now());
  const startMs = session.started_at ? new Date(session.started_at).getTime() : null;
  const endMs = session.finished_at ? new Date(session.finished_at).getTime() : now;
  const durationSec = startMs ? Math.max(0, Math.floor((endMs - startMs) / 1000)) : 0;

  const infoItems = [
    { label: '项目 ID', value: truncateId(session.project_id) },
    { label: '创建时间', value: formatDateTime(session.created_at) },
    { label: '持续时间', value: startMs ? formatDuration(durationSec) : '-' },
    { label: '推理步骤', value: String(session.total_reasoning_steps) },
    { label: '检查点版本', value: String(session.last_checkpoint_version) },
  ];

  return (
    <div
      style={{
        background: 'var(--color-surface)',
        border: '1px solid var(--color-border)',
        borderRadius: 'var(--radius-md)',
        padding: '20px',
      }}
    >
      <div style={{ fontSize: 'var(--text-sm)', fontWeight: 600, color: 'var(--color-text-primary)', marginBottom: '16px' }}>
        会话信息
      </div>
      <div
        style={{
          display: 'grid',
          gridTemplateColumns: 'repeat(auto-fill, minmax(160px, 1fr))',
          gap: '16px',
        }}
      >
        {infoItems.map((item) => (
          <div key={item.label}>
            <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)', marginBottom: '4px' }}>
              {item.label}
            </div>
            <div style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-primary)', fontFamily: 'var(--font-mono)' }}>
              {item.value}
            </div>
          </div>
        ))}
      </div>
      {session.error_message && (
        <div
          style={{
            marginTop: '16px',
            padding: '10px 12px',
            background: 'var(--state-error-bg)',
            border: '1px solid var(--state-error-border)',
            borderRadius: 'var(--radius-sm)',
            fontSize: 'var(--text-sm)',
            color: 'var(--state-error)',
          }}
        >
          {session.error_message}
        </div>
      )}
    </div>
  );
}

/* ===================== 样式辅助函数 ===================== */

/** 根据消息类型返回图标颜色 */
function getMessageIconColor(type: ChatMessageType): string {
  switch (type) {
    case 'system':
      return 'var(--color-text-tertiary)';
    case 'tool_call':
      return 'var(--state-info)';
    case 'reasoning':
      return 'var(--rr-accent)';
    case 'evidence':
      return 'var(--state-success)';
    case 'insight':
      return 'var(--state-warning)';
    default:
      return 'var(--color-text-tertiary)';
  }
}

/** 根据消息类型返回消息体的容器样式 */
function getMessageBodyStyle(type: ChatMessageType, severity?: 'info' | 'warning' | 'error'): CSSProperties {
  const base: CSSProperties = {
    borderRadius: 'var(--radius-md)',
    padding: '10px 14px',
    fontSize: 'var(--text-sm)',
    lineHeight: 'var(--leading-relaxed)',
  };

  switch (type) {
    case 'system':
      return { ...base, background: 'var(--color-bg-secondary)', color: 'var(--color-text-secondary)' };
    case 'tool_call':
      return { ...base, background: 'var(--color-bg-secondary)' };
    case 'reasoning':
      return {
        ...base,
        background: 'var(--rr-accent-bg)',
        border: '1px solid var(--rr-accent-border)',
      };
    case 'evidence':
      return {
        ...base,
        background: 'var(--state-success-bg)',
        border: '1px solid var(--state-success-border)',
      };
    case 'insight':
      if (severity === 'error') {
        return {
          ...base,
          background: 'var(--state-error-bg)',
          border: '1px solid var(--state-error-border)',
        };
      }
      return {
        ...base,
        background: 'var(--state-warning-bg)',
        border: '1px solid var(--state-warning-border)',
      };
    default:
      return base;
  }
}

/** 根据置信度返回文本颜色 */
function getConfidenceText(confidence: number): string {
  if (confidence >= 0.8) return 'var(--state-success)';
  if (confidence >= 0.5) return 'var(--state-warning)';
  return 'var(--state-error)';
}
