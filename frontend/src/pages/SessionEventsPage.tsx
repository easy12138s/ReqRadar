import { useMemo, useState } from 'react';
import { useParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Table } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { RefreshCw, Wifi, WifiOff } from 'lucide-react';
import { getSession, getSessionEvents } from '@/api/sessions';
import { useSessionWebSocket } from '@/hooks/useSessionWebSocket';
import { useAuth } from '@/context/AuthContext';
import type { EventRecord, WsEvent } from '@/types';
import { eventLevelLabels, eventSourceLabels, eventTypeConfig } from '@/constants/statusMappings';
import { formatDateTime, sanitizeDisplayText } from '@/utils/format';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';
import StatusBadge from '@/components/ui/StatusBadge';
import EmptyState from '@/components/ui/EmptyState';
import ErrorState from '@/components/ui/ErrorState';
import Skeleton from '@/components/ui/Skeleton';
import JsonViewer from '@/components/ui/JsonViewer';
import SessionViewTabs from '@/components/analysis/SessionViewTabs';
import AnalysisContextBar from '@/components/analysis/AnalysisContextBar';
import { useAnalysisScope } from '@/context/AnalysisContext';
import { analysisPaths } from '@/utils/analysisContext';

interface DisplayEvent {
  key: string;
  event_id: string;
  event_type: string;
  level: string;
  producer: string;
  payload: Record<string, unknown>;
  timestamp: string;
  sequence: number;
}

const payloadFieldLabels: Record<string, string> = {
  message: '消息',
  summary: '摘要',
  error: '错误',
  reason: '原因',
  tool: '工具',
  tool_name: '工具',
  title: '标题',
  content: '内容',
  status: '状态',
  step: '步骤',
  dimension_id: '维度',
  checkpoint_id: '检查点',
};

/** 主表格只显示中文可读摘要；完整 JSON 放在折叠的 JsonViewer 中。 */
function summarizeEventPayload(payload: Record<string, unknown>): string {
  const keys = Object.keys(payload);
  if (keys.length === 0) return '无载荷';
  const parts: string[] = [];
  for (const key of ['message', 'summary', 'error', 'reason', 'tool', 'tool_name', 'title', 'content', 'status', 'step', 'dimension_id', 'checkpoint_id']) {
    const value = payload[key];
    if (typeof value === 'string' || typeof value === 'number') {
      const text = String(value).replace(/\s+/g, ' ').trim();
      if (text) parts.push(`${payloadFieldLabels[key] ?? key}：${text.length > 48 ? `${text.slice(0, 48)}…` : text}`);
    }
  }
  if (parts.length > 0) return parts.slice(0, 2).join(' · ');
  return `包含 ${keys.length} 个字段，展开查看`;
}

function normalizeEvent(event: EventRecord | WsEvent): DisplayEvent {
  const raw = event as Partial<EventRecord & WsEvent>;
  const eventId = String(raw.event_id ?? raw.id ?? '');
  const timestamp = String(raw.created_at ?? raw.timestamp ?? '');
  const level = String(raw.level ?? raw.event_level ?? 'session');
  const sequence = Number(raw.sequence ?? 0);
  return {
    key: eventId || `${raw.event_type ?? 'event'}-${sequence}-${timestamp}`,
    event_id: eventId,
    event_type: String(raw.event_type ?? ''),
    level,
    producer: String(raw.producer ?? '—'),
    payload: (raw.payload && typeof raw.payload === 'object' ? raw.payload : {}) as Record<string, unknown>,
    timestamp,
    sequence,
  };
}

export default function SessionEventsPage() {
  const { sessionId = '' } = useParams<{ sessionId: string }>();
  const scope = useAnalysisScope();
  const paths = analysisPaths(scope);
  const { token } = useAuth();
  const [typeFilter, setTypeFilter] = useState('');
  const [levelFilter, setLevelFilter] = useState('');

  const sessionQuery = useQuery({ queryKey: ['session', sessionId], queryFn: () => getSession(sessionId), enabled: !!sessionId, staleTime: 30_000 });
  const session = sessionQuery.data;
  const running = session?.status === 'RUNNING' || session?.status === 'CHECKPOINTING';

  const eventsQuery = useQuery({
    queryKey: ['session-events', sessionId, 'all'],
    queryFn: () => getSessionEvents(sessionId, 200),
    enabled: !!sessionId,
  });
  const { state: wsState, events: wsEvents } = useSessionWebSocket({
    sessionId,
    token: token ?? '',
    enabled: !!sessionId && !!token && !!running,
  });

  const allEvents = useMemo(() => {
    const seen = new Set<string>();
    const merged: DisplayEvent[] = [];
    const source = running ? [...(eventsQuery.data?.events ?? []), ...wsEvents] : (eventsQuery.data?.events ?? []);
    for (const evt of source) {
      const normalized = normalizeEvent(evt);
      if (!normalized.event_type) continue;
      const dedupeKey = normalized.event_id || normalized.key;
      if (seen.has(dedupeKey)) continue;
      seen.add(dedupeKey);
      merged.push(normalized);
    }
    merged.sort((a, b) => {
      if (a.sequence && b.sequence && a.sequence !== b.sequence) return a.sequence - b.sequence;
      return new Date(a.timestamp).getTime() - new Date(b.timestamp).getTime();
    });
    return merged;
  }, [eventsQuery.data, wsEvents, running]);

  const filtered = allEvents.filter((e) => (!typeFilter || e.event_type === typeFilter) && (!levelFilter || e.level === levelFilter));
  const eventTypes = Array.from(new Set(['SESSION_CREATED', 'SESSION_STARTED', 'SESSION_COMPLETED', 'SESSION_FAILED', 'SESSION_CANCELLED', 'STEP_STARTED', 'STEP_COMPLETED', 'TOOL_INVOKED', 'TOOL_RETURNED', 'EVIDENCE_ADDED', 'CONTEXT_COLLECTED', 'DIMENSION_CHANGED', ...allEvents.map((e) => e.event_type)])).filter(Boolean);

  const columns: ColumnsType<DisplayEvent> = [
    {
      title: '时间',
      key: 'time',
      width: 148,
      render: (_: unknown, r) => <span style={{ whiteSpace: 'nowrap', fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)' }}>{formatDateTime(r.timestamp)}</span>,
    },
    {
      title: '事件类型',
      dataIndex: 'event_type',
      key: 'type',
      width: 132,
      render: (t: string) => <StatusBadge label={eventTypeConfig[t]?.label ?? t} tone={t.includes('FAILED') || t.includes('TIMEOUT') || t.includes('ABORTED') ? 'error' : t.includes('COMPLETED') ? 'success' : t.includes('STARTED') || t.includes('INVOKED') ? 'info' : 'neutral'} size="small" />,
    },
    {
      title: '级别',
      dataIndex: 'level',
      key: 'level',
      width: 86,
      render: (l: string) => <span style={{ fontSize: 'var(--text-xs)' }}>{eventLevelLabels[l] ?? l}</span>,
    },
    {
      title: '来源',
      dataIndex: 'producer',
      key: 'producer',
      width: 130,
      render: (p: string) => <span title={p} style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)' }}>{eventSourceLabels[p] ?? p}</span>,
    },
    {
      title: '载荷摘要',
      key: 'payload',
      width: 320,
      render: (_: unknown, r) => {
        const summary = summarizeEventPayload(r.payload);
        return (
          <div style={{ minWidth: 0 }}>
            <div className="rr-muted" style={{ marginBottom: 4, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }} title={summary}>
              {summary}
            </div>
            {Object.keys(r.payload).length > 0 && <JsonViewer value={r.payload} summary="展开载荷 JSON" maxLines={6} />}
          </div>
        );
      },
    },
  ];

  const liveLabel = running ? (wsState.connected ? '实时更新' : wsState.reconnecting ? '重连中…' : '实时连接离线') : '历史快照';

  return (
    <div className="rr-page rr-page--workspace">
      <PageHeader
        title="事件流"
        subtitle={session?.requirement_text ? `会话：${sanitizeDisplayText(session.requirement_text, 60)}` : undefined}
        back
        backTo={paths.detail(sessionId)}
        backLabel="返回分析详情"
        actions={
          <>
            <StatusBadge label={liveLabel} tone={running ? (wsState.connected ? 'success' : wsState.reconnecting ? 'warning' : 'neutral') : 'neutral'} dot />
            <Button variant="secondary" size="sm" icon={<RefreshCw size={13} />} onClick={() => void eventsQuery.refetch()} loading={eventsQuery.isFetching}>刷新</Button>
          </>
        }
      />

      <AnalysisContextBar />
      <SessionViewTabs sessionId={sessionId} active="events" />

      <div className="rr-filter-bar">
        <div className="rr-toolbar">
          <label className="rr-field-label" htmlFor="event-type-filter">事件类型</label>
          <select id="event-type-filter" className="knowledge-select" value={typeFilter} onChange={(e) => setTypeFilter(e.target.value)}>
            <option value="">全部类型</option>
            {eventTypes.map((t) => <option key={t} value={t}>{eventTypeConfig[t]?.label ?? t}</option>)}
          </select>
          <label className="rr-field-label" htmlFor="event-level-filter">事件级别</label>
          <select id="event-level-filter" className="knowledge-select" value={levelFilter} onChange={(e) => setLevelFilter(e.target.value)}>
            <option value="">全部级别</option>
            {Array.from(new Set([...Object.keys(eventLevelLabels), ...allEvents.map((e) => e.level)])).map((l) => <option key={l} value={l}>{eventLevelLabels[l] ?? l}</option>)}
          </select>
          {(typeFilter || levelFilter) && <Button variant="secondary" size="sm" onClick={() => { setTypeFilter(''); setLevelFilter(''); }}>清除筛选</Button>}
          <span className="rr-muted" style={{ marginLeft: 'auto' }}>共 {filtered.length} 条 / 总计 {allEvents.length} 条</span>
        </div>
      </div>

      <div className="rr-panel rr-panel--flush">
        {eventsQuery.isLoading ? (
          <div style={{ padding: 16 }}><Skeleton variant="table" rows={8} /></div>
        ) : eventsQuery.isError ? (
          <ErrorState title="事件流加载失败" description="暂时无法获取会话事件，请稍后重试。" onRetry={() => void eventsQuery.refetch()} />
        ) : filtered.length === 0 ? (
          <EmptyState
            icon={running ? <Wifi size={22} /> : <WifiOff size={22} />}
            title={allEvents.length === 0 ? '暂无事件记录' : '没有符合筛选条件的事件'}
            description={allEvents.length === 0 ? (running ? '事件产生后会实时显示；也可以刷新页面获取最新快照。' : '该历史会话没有保存事件快照。') : '可清除筛选查看全部事件。'}
          />
        ) : (
          <Table<DisplayEvent>
            dataSource={filtered}
            columns={columns}
            rowKey="key"
            size="small"
            scroll={{ x: 980 }}
            pagination={{ pageSize: 50, showSizeChanger: false, showTotal: (t) => `共 ${t} 条` }}
          />
        )}
      </div>
    </div>
  );
}
