import { useState } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Card, Table, Tag, Typography, Button, Space, Select, Badge } from 'antd';
import { ArrowLeftOutlined, ReloadOutlined, WifiOutlined } from '@ant-design/icons';
import { getSessionEvents } from '@/api/sessions';
import { useSessionWebSocket } from '@/hooks/useSessionWebSocket';
import { useAuth } from '@/context/AuthContext';
import type { EventType, EventLevel, EventRecord, WsEvent } from '@/types';

const eventTypeColors: Partial<Record<EventType, string>> = {
  SESSION_CREATED: 'blue',
  SESSION_STARTED: 'green',
  SESSION_CHECKPOINTED: 'gold',
  SESSION_COMPLETED: 'success',
  SESSION_FAILED: 'error',
  SESSION_CANCELLING: 'orange',
  SESSION_CANCELLED: 'default',
  SESSION_TIMEOUT: 'error',
  SESSION_ABORTED: 'error',
  SESSION_WAITING_INPUT: 'warning',
  SESSION_RESUMED: 'cyan',
  STEP_STARTED: 'processing',
  STEP_COMPLETED: 'cyan',
  TOOL_INVOKED: 'geekblue',
  TOOL_RETURNED: 'green',
  TOOL_RETRY: 'orange',
  TOOL_TIMEOUT: 'error',
  TOOL_PERMISSION_DENIED: 'red',
  TOOL_CHECKPOINT_FAILED: 'volcano',
  CONTEXT_COLLECTED: 'purple',
  CONTEXT_SCORED: 'lime',
  EVIDENCE_ADDED: 'magenta',
  DIMENSION_CHANGED: 'gold',
};

interface DisplayEvent {
  key: string;
  event_id: string;
  event_type: EventType;
  level: EventLevel;
  producer: string;
  payload: Record<string, unknown>;
  timestamp: string;
  sequence: number;
}

/** 将 REST/WS 事件归一化为同一展示结构，兼容新旧字段名与缺失字段 */
function normalizeEvent(event: EventRecord | WsEvent): DisplayEvent {
  const raw = event as Partial<EventRecord & WsEvent>;
  const eventId = String(raw.event_id ?? raw.id ?? '');
  const timestamp = String(raw.created_at ?? raw.timestamp ?? '');
  const level = (raw.level ?? raw.event_level ?? 'session') as EventLevel;
  const sequence = Number(raw.sequence ?? 0);
  return {
    key: eventId || `${raw.event_type ?? 'event'}-${sequence}-${timestamp}`,
    event_id: eventId,
    event_type: raw.event_type as EventType,
    level,
    producer: String(raw.producer ?? '-'),
    payload: (raw.payload && typeof raw.payload === 'object' ? raw.payload : {}) as Record<string, unknown>,
    timestamp,
    sequence,
  };
}

export default function SessionEventsPage() {
  const { sessionId } = useParams<{ sessionId: string }>();
  const navigate = useNavigate();
  const { token } = useAuth();
  const [typeFilter, setTypeFilter] = useState<string | undefined>();
  const [levelFilter, setLevelFilter] = useState<string | undefined>();

  const { data, isLoading, refetch } = useQuery({
    queryKey: ['session-events', sessionId, 'all'],
    queryFn: () => getSessionEvents(sessionId!, 200),
    enabled: !!sessionId,
  });

  const { state: wsState, events: wsEvents } = useSessionWebSocket({
    sessionId: sessionId!,
    token: token ?? '',
    enabled: !!sessionId && !!token,
  });

  // 合并 REST 与 WS 事件：按后端事件 UUID（event_id/id）去重；缺失时用类型+序号+时间兜底
  const allEvents: DisplayEvent[] = (() => {
    const seen = new Set<string>();
    const merged: DisplayEvent[] = [];
    for (const evt of [...(data?.events ?? []), ...wsEvents]) {
      const normalized = normalizeEvent(evt);
      if (!normalized.event_type) continue;
      const dedupeKey = normalized.event_id || normalized.key;
      if (seen.has(dedupeKey)) continue;
      seen.add(dedupeKey);
      merged.push(normalized);
    }
    merged.sort((a, b) => {
      if (a.sequence && b.sequence && a.sequence !== b.sequence) return a.sequence - b.sequence;
      const ta = new Date(a.timestamp).getTime();
      const tb = new Date(b.timestamp).getTime();
      return (Number.isNaN(ta) ? 0 : ta) - (Number.isNaN(tb) ? 0 : tb);
    });
    return merged;
  })();

  const filtered = allEvents.filter((e) => {
    if (typeFilter && e.event_type !== typeFilter) return false;
    if (levelFilter && e.level !== levelFilter) return false;
    return true;
  });

  const columns = [
    {
      title: '时间',
      key: 'time',
      width: 180,
      render: (_: unknown, r: DisplayEvent) => {
        const date = new Date(r.timestamp);
        return Number.isNaN(date.getTime()) ? r.timestamp || '-' : date.toLocaleString('zh-CN');
      },
    },
    {
      title: '类型',
      dataIndex: 'event_type',
      key: 'type',
      render: (t: EventType) => <Tag color={eventTypeColors[t]}>{t}</Tag>,
    },
    {
      title: '级别',
      dataIndex: 'level',
      key: 'level',
      width: 90,
      render: (l: EventLevel) => <Tag>{l}</Tag>,
    },
    {
      title: '来源',
      dataIndex: 'producer',
      key: 'producer',
      width: 140,
    },
    {
      title: '载荷',
      key: 'payload',
      ellipsis: true,
      render: (_: unknown, r: DisplayEvent) => (
        <Typography.Text code style={{ fontSize: 11 }}>
          {JSON.stringify(r.payload ?? {}).slice(0, 120)}
        </Typography.Text>
      ),
    },
  ];

  return (
    <div>
      <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 16 }}>
        <Space>
          <Button icon={<ArrowLeftOutlined />} onClick={() => navigate(`/sessions/${sessionId}`)}>返回</Button>
          <Typography.Title level={4} style={{ margin: 0 }}>事件流</Typography.Title>
          <Badge
            status={wsState.error ? 'error' : wsState.connected ? 'success' : 'default'}
            text={
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                <WifiOutlined /> {wsState.connected ? '实时' : wsState.reconnecting ? '重连中...' : '离线'}
                {wsState.error ? `（${wsState.error}）` : ''}
              </Typography.Text>
            }
          />
        </Space>
        <Button icon={<ReloadOutlined />} onClick={() => refetch()}>刷新</Button>
      </div>

      <Card>
        <Space style={{ marginBottom: 16 }}>
          <Select placeholder="事件类型" allowClear style={{ width: 200 }} value={typeFilter} onChange={setTypeFilter}
            options={[
              'SESSION_CREATED', 'SESSION_STARTED', 'SESSION_CHECKPOINTED', 'SESSION_COMPLETED',
              'SESSION_FAILED', 'SESSION_CANCELLING', 'SESSION_CANCELLED', 'SESSION_TIMEOUT',
              'SESSION_ABORTED', 'SESSION_WAITING_INPUT', 'SESSION_RESUMED',
              'STEP_STARTED', 'STEP_COMPLETED',
              'TOOL_INVOKED', 'TOOL_RETURNED', 'TOOL_RETRY', 'TOOL_TIMEOUT',
              'TOOL_PERMISSION_DENIED', 'TOOL_CHECKPOINT_FAILED',
              'CONTEXT_COLLECTED', 'CONTEXT_SCORED',
              'EVIDENCE_ADDED', 'DIMENSION_CHANGED',
            ].map((t) => ({ value: t, label: t }))}
          />
          <Select placeholder="事件级别" allowClear style={{ width: 120 }} value={levelFilter} onChange={setLevelFilter}
            options={['session', 'reasoning', 'cognitive'].map((l) => ({ value: l, label: l }))}
          />
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            共 {filtered.length} 条事件（总计 {allEvents.length} 条）
          </Typography.Text>
        </Space>
        <Table
          dataSource={filtered}
          columns={columns}
          rowKey="key"
          loading={isLoading}
          size="small"
          scroll={{ x: 960 }}
          pagination={{ pageSize: 50, showSizeChanger: false }}
        />
      </Card>
    </div>
  );
}
