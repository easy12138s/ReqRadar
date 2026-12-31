import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { NavLink, useNavigate, useParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Dropdown, message } from 'antd';
import {
  Activity,
  AlertTriangle,
  ArrowDown,
  Clock3,
  Cpu,
  FileCheck,
  FileText,
  Lightbulb,
  ListOrdered,
  MoreHorizontal,
  XCircle,
} from 'lucide-react';
import { cancelSession, getDimensions, getSession, getSessionEvents } from '@/api/sessions';
import { getProject } from '@/api/projects';
import { getAllSessionEvidence } from '@/api/evidence';
import { useSessionWebSocket } from '@/hooks/useSessionWebSocket';
import { useAuth } from '@/context/AuthContext';
import { useAnalysisScope } from '@/context/AnalysisContext';
import { analysisPaths } from '@/utils/analysisContext';
import { usePermission } from '@/hooks/usePermission';
import SessionViewTabs from '@/components/analysis/SessionViewTabs';
import AnalysisContextBar from '@/components/analysis/AnalysisContextBar';
import ExecutionTracePanel from '@/components/analysis/ExecutionTracePanel';
import type { DimensionState, EventRecord, WsEvent } from '@/types';
import { dimensionDefs, dimensionStatusConfig } from '@/constants/statusMappings';
import type { DimensionStatus } from '@/types/dimension';
import { formatDateTime, formatDuration, formatTimeAgo, humanizeFailureMessage, sanitizeDisplayText, summarizeValue } from '@/utils/format';
import { extractErrorMessage } from '@/utils/errors';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';
import StatusBadge from '@/components/ui/StatusBadge';
import StatusTag from '@/components/ui/StatusTag';
import IconButton from '@/components/ui/IconButton';
import ConfirmDialog from '@/components/ui/ConfirmDialog';
import EmptyState from '@/components/ui/EmptyState';
import ErrorState from '@/components/ui/ErrorState';
import Skeleton from '@/components/ui/Skeleton';
import CodeBlock from '@/components/ui/CodeBlock';
import DefinitionList from '@/components/ui/DefinitionList';
import EvidenceList from '@/components/evidence/EvidenceList';
import { sessionStatusConfig } from '@/constants/statusMappings';
import type { SessionStatus } from '@/types/session';

interface TimelineItem {
  id: string;
  kind: 'system' | 'tool' | 'reasoning' | 'evidence' | 'insight';
  timestamp: string;
  content: string;
  step?: number;
  toolName?: string;
  detail?: Record<string, unknown>;
  heartbeatCount?: number;
}

function eventTimestamp(event: EventRecord | WsEvent): string {
  const raw = event as Partial<EventRecord & WsEvent>;
  return String(raw.created_at ?? raw.timestamp ?? '');
}

function eventId(event: EventRecord | WsEvent): string {
  const raw = event as Partial<EventRecord & WsEvent>;
  return String(raw.event_id ?? raw.id ?? '') || `${raw.event_type ?? 'event'}-${raw.sequence ?? ''}-${eventTimestamp(event)}`;
}

function mapEvent(event: EventRecord | WsEvent): TimelineItem | null {
  const type = event.event_type as string;
  const payload = (event.payload ?? {}) as Record<string, unknown>;
  const timestamp = eventTimestamp(event);
  const id = eventId(event);
  const step = typeof payload.step === 'number' ? payload.step : undefined;
  switch (type) {
    case 'SESSION_STARTED':
      return { id, kind: 'system', timestamp, content: String(payload.message ?? '会话已启动，开始分析') };
    case 'STEP_STARTED':
      return { id, kind: 'reasoning', timestamp, step, content: String(payload.message ?? (step ? `开始第 ${step} 步推理` : '开始推理步骤')) };
    case 'TOOL_INVOKED':
      return { id, kind: 'tool', timestamp, step, toolName: String(payload.tool ?? payload.tool_name ?? '工具'), content: `调用工具：${String(payload.tool ?? payload.tool_name ?? '工具')}`, detail: payload };
    case 'TOOL_RETURNED':
      return { id, kind: 'tool', timestamp, step, toolName: String(payload.tool ?? payload.tool_name ?? '工具'), content: `工具返回：${String(payload.tool ?? payload.tool_name ?? '工具')}`, detail: payload };
    case 'CONTEXT_COLLECTED':
    case 'CONTEXT_SCORED':
      return { id, kind: 'reasoning', timestamp, step, content: `收集上下文${step ? `（第 ${step} 步）` : ''}`, heartbeatCount: 1 };
    case 'EVIDENCE_ADDED':
      return { id, kind: 'evidence', timestamp, step, content: String(payload.content ?? payload.description ?? '新增证据') };
    case 'DIMENSION_CHANGED':
      return { id, kind: 'reasoning', timestamp, step, content: '维度评估更新' };
    case 'STEP_COMPLETED':
      return { id, kind: 'reasoning', timestamp, step, content: String(payload.summary ?? (step ? `第 ${step} 步完成` : '步骤完成')) };
    case 'SESSION_COMPLETED':
      return { id, kind: 'insight', timestamp, content: String(payload.message ?? '分析完成') };
    case 'SESSION_FAILED':
    case 'SESSION_TIMEOUT':
    case 'SESSION_ABORTED':
      return { id, kind: 'insight', timestamp, content: String(payload.error ?? payload.message ?? '分析失败') };
    case 'SESSION_CANCELLED':
      return { id, kind: 'system', timestamp, content: '会话已取消' };
    default:
      return null;
  }
}

function applyDimensionPayload(payload: Record<string, unknown>, prev: Record<string, DimensionState>): Record<string, DimensionState> {
  const next = { ...prev };
  const known = new Set<string>(dimensionDefs.map((d) => d.id));
  const applyOne = (dimId: string, val: unknown) => {
    if (!known.has(dimId)) return;
    if (typeof val === 'string') {
      next[dimId] = { dimension_id: dimId, status: val as DimensionStatus, evidence_count: prev[dimId]?.evidence_count ?? 0, draft_content: prev[dimId]?.draft_content ?? null };
      return;
    }
    if (val && typeof val === 'object') {
      const obj = val as Record<string, unknown>;
      const evIds = Array.isArray(obj.evidence_ids) ? obj.evidence_ids : undefined;
      next[dimId] = {
        dimension_id: dimId,
        status: String(obj.status ?? prev[dimId]?.status ?? 'pending') as DimensionStatus,
        evidence_count: Number(obj.evidence_count ?? evIds?.length ?? prev[dimId]?.evidence_count ?? 0),
        draft_content: obj.draft_content != null ? String(obj.draft_content) : prev[dimId]?.draft_content ?? null,
      };
    }
  };
  if (typeof payload.dimension_id === 'string' && payload.dimension_id) applyOne(payload.dimension_id, payload);
  else {
    const nested = payload.dimension_status ?? payload.dimensions;
    if (nested && typeof nested === 'object' && !Array.isArray(nested)) {
      for (const [k, v] of Object.entries(nested as Record<string, unknown>)) applyOne(k, v);
    } else {
      for (const [k, v] of Object.entries(payload)) applyOne(k, v);
    }
  }
  return next;
}

export default function SessionDetailPage() {
  const { sessionId = '' } = useParams<{ sessionId: string }>();
  const navigate = useNavigate();
  const scope = useAnalysisScope();
  const paths = analysisPaths(scope);
  const isProjectScope = scope.kind === 'project';
  const backToList = paths.list;
  const queryClient = useQueryClient();
  const { token } = useAuth();
  const [cancelOpen, setCancelOpen] = useState(false);
  const [dimensions, setDimensions] = useState<Record<string, DimensionState>>({});
  const [now] = useState(() => Date.now());

  const sessionQuery = useQuery({
    queryKey: ['session', sessionId],
    queryFn: () => getSession(sessionId),
    enabled: !!sessionId,
    refetchInterval: (q) => {
      const st = q.state.data?.status;
      return st === 'RUNNING' || st === 'CHECKPOINTING' ? 3000 : false;
    },
  });
  const session = sessionQuery.data;
  const running = session?.status === 'RUNNING' || session?.status === 'CHECKPOINTING';
  const perm = usePermission(session?.project_id);

  const eventsQuery = useQuery({
    queryKey: ['session-events', sessionId, 'timeline'],
    queryFn: () => getSessionEvents(sessionId, 120),
    enabled: !!sessionId,
    refetchInterval: running ? 5000 : false,
  });
  const evidenceQuery = useQuery({
    queryKey: ['session-evidence', sessionId],
    queryFn: () => getAllSessionEvidence(sessionId),
    enabled: !!sessionId,
    refetchInterval: running ? 5000 : false,
  });
  const dimensionsQuery = useQuery({
    queryKey: ['session-dimensions', sessionId],
    queryFn: () => getDimensions(sessionId),
    enabled: !!sessionId,
    refetchInterval: running ? 5000 : false,
  });
  const projectQuery = useQuery({
    queryKey: ['project', session?.project_id],
    queryFn: () => getProject(session!.project_id),
    enabled: !!session?.project_id,
    staleTime: 60_000,
  });

  useEffect(() => {
    const dims = dimensionsQuery.data?.dimensions as Record<string, unknown> | undefined;
    if (!dims || typeof dims.status === 'string') return;
    const counts = dimensionsQuery.data?.dimension_evidence ?? {};
    setDimensions((prev) => {
      const next = applyDimensionPayload(dims, prev);
      for (const [k, v] of Object.entries(counts)) if (next[k] && typeof v === 'number') next[k] = { ...next[k], evidence_count: v };
      return next;
    });
  }, [dimensionsQuery.data]);

  const handleWsEvent = useCallback((event: WsEvent) => {
    if (event.event_type === 'DIMENSION_CHANGED') {
      setDimensions((prev) => applyDimensionPayload((event.payload ?? {}) as Record<string, unknown>, prev));
    }
    void queryClient.invalidateQueries({ queryKey: ['session-events', sessionId, 'timeline'] });
    if (['SESSION_COMPLETED', 'SESSION_FAILED', 'SESSION_CANCELLED', 'SESSION_ABORTED', 'SESSION_TIMEOUT', 'STEP_COMPLETED'].includes(String(event.event_type))) {
      void queryClient.invalidateQueries({ queryKey: ['session', sessionId] });
      void queryClient.invalidateQueries({ queryKey: ['session-dimensions', sessionId] });
      void queryClient.invalidateQueries({ queryKey: ['session-evidence', sessionId] });
    }
  }, [queryClient, sessionId]);
  const { events: wsEvents } = useSessionWebSocket({ sessionId, token: token ?? '', enabled: running && !!sessionId, onEvent: handleWsEvent });

  const items = useMemo<TimelineItem[]>(() => {
    const seen = new Set<string>();
    const merged: TimelineItem[] = [];
    for (const evt of [...(eventsQuery.data?.events ?? []), ...wsEvents]) {
      const key = eventId(evt);
      if (seen.has(key)) continue;
      seen.add(key);
      const item = mapEvent(evt);
      if (item) merged.push(item);
    }
    merged.sort((a, b) => new Date(a.timestamp).getTime() - new Date(b.timestamp).getTime());
    // 合并同一步骤重复的上下文 heartbeat 消息，避免时间线噪声
    const collapsed: TimelineItem[] = [];
    for (const item of merged) {
      const prev = collapsed[collapsed.length - 1];
      if (item.heartbeatCount && prev?.heartbeatCount && item.step === prev.step) {
        prev.heartbeatCount += item.heartbeatCount;
        prev.timestamp = item.timestamp;
      } else {
        collapsed.push({ ...item });
      }
    }
    return collapsed;
  }, [eventsQuery.data, wsEvents]);

  const cancelMutation = useMutation({
    mutationFn: () => cancelSession(sessionId),
    onSuccess: () => {
      message.success('已提交取消会话');
      setCancelOpen(false);
      void queryClient.invalidateQueries({ queryKey: ['session', sessionId] });
      void queryClient.invalidateQueries({ queryKey: ['sessions'] });
    },
    onError: (err) => message.error(extractErrorMessage(err, '取消会话失败，请稍后重试')),
  });

  if (sessionQuery.isLoading) {
    return (
      <div className="rr-page rr-page--workspace">
        <Skeleton rows={2} />
        <div className="rr-two-col"><Skeleton rows={8} /><Skeleton rows={5} /></div>
      </div>
    );
  }
  if (sessionQuery.isError) {
    return (
      <div className="rr-page rr-page--workspace">
        <PageHeader title="分析详情" back backTo={backToList} backLabel={isProjectScope ? '返回变更分析' : '返回分析中心'} />
        <div className="rr-panel"><ErrorState title="会话加载失败" description="暂时无法获取该会话，请稍后重试。" onRetry={() => void sessionQuery.refetch()} /></div>
      </div>
    );
  }
  if (isProjectScope && session && session.project_id && session.project_id !== scope.projectId) {
    return (
      <div className="rr-page rr-page--workspace">
        <PageHeader title="分析详情" back backTo={backToList} backLabel="返回变更分析" />
        <div className="rr-panel"><EmptyState icon={<FileText size={22} />} title="会话不属于当前项目" description="请返回当前项目的变更分析列表重新选择。" actions={<Button variant="secondary" onClick={() => navigate(backToList)}>返回变更分析</Button>} /></div>
      </div>
    );
  }
  if (!session) {
    return (
      <div className="rr-page rr-page--workspace">
        <PageHeader title="分析详情" back backTo={backToList} backLabel={isProjectScope ? '返回变更分析' : '返回分析中心'} />
        <div className="rr-panel"><EmptyState icon={<FileText size={22} />} title="会话不存在或已删除" description="请检查链接，或返回分析列表重新选择。" actions={<Button variant="secondary" onClick={() => navigate(backToList)}>返回分析列表</Button>} /></div>
      </div>
    );
  }

  const statusCfg = sessionStatusConfig[session.status as SessionStatus];
  const projectId = session.project_id;
  const backTo = backToList;
  const evidenceItems = evidenceQuery.data?.items ?? [];
  const sessionMeta = [
    { label: '所属项目', value: projectQuery.data?.name || '—' },
    { label: '创建时间', value: formatDateTime(session.created_at) },
    { label: '开始时间', value: formatDateTime(session.started_at) },
    { label: '推理步骤', value: String(session.total_reasoning_steps ?? 0) },
    { label: '检查点版本', value: `v${session.last_checkpoint_version ?? 0}` },
    { label: '持续时间', value: formatDuration(session.started_at ? Math.max(0, Math.floor(((session.finished_at ? new Date(session.finished_at).getTime() : now) - new Date(session.started_at).getTime()) / 1000)) : 0) },
  ];

  const moreItems = [
    ...(perm.canWrite && running ? [{ key: 'cancel', danger: true, icon: <XCircle size={14} />, label: '取消会话', onClick: () => setCancelOpen(true) }] : []),
    { key: 'events', icon: <ListOrdered size={14} />, label: '事件流', onClick: () => navigate(paths.events(sessionId)) },
    { key: 'checkpoints', icon: <Clock3 size={14} />, label: '检查点历史', onClick: () => navigate(paths.checkpoints(sessionId)) },
  ];

  return (
    <div className="rr-page rr-page--workspace">
      <PageHeader
        title={sanitizeDisplayText(session.requirement_text, 48) || '未命名会话'}
        titleTooltip={sanitizeDisplayText(session.requirement_text) || '未命名会话'}
        subtitle={projectQuery.data?.name ? `所属项目：${projectQuery.data.name}` : undefined}
        back
        backTo={backTo}
        backLabel={isProjectScope ? '返回变更分析' : '返回分析中心'}
        actions={
          <>
            <StatusBadge label={statusCfg?.label ?? session.status} tone={statusCfg?.tone ?? 'neutral'} dot />
            <Button variant="primary" icon={<FileText size={14} />} onClick={() => navigate(paths.report(sessionId))}>查看报告</Button>
            <Dropdown menu={{ items: moreItems }} trigger={['click']} placement="bottomRight">
              <span><IconButton label="更多会话操作" variant="secondary"><MoreHorizontal size={16} /></IconButton></span>
            </Dropdown>
          </>
        }
      />

      <AnalysisContextBar />
      <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
        <SessionViewTabs sessionId={sessionId} active="process" />
        <a href="#evidence-section" className="rr-tab" style={{ marginLeft: 'auto' }}>证据清单 {evidenceItems.length}</a>
      </div>

      <div className="rr-two-col rr-two-col--wide-left">
        <div style={{ display: 'flex', flexDirection: 'column', gap: 16, minWidth: 0 }}>
          {session.error_message && (
            <div className="rr-banner error" role="alert" style={{ flexDirection: 'column', alignItems: 'stretch', gap: 6 }}>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
                <AlertTriangle size={15} /> {humanizeFailureMessage(session.error_message)}
              </span>
              <details className="rr-json-details">
                <summary>查看技术详情</summary>
                <pre className="rr-code-block" style={{ marginTop: 6, whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>{session.error_message}</pre>
              </details>
            </div>
          )}
          {items.length === 0 ? (
            <div className="rr-panel">
              <EmptyState
                compact
                icon={<Activity size={22} />}
                title={running ? '等待 AI 开始分析…' : '暂无过程事件'}
                description={running ? '推理开始后，步骤、工具调用与证据更新会按时间线显示。' : '该会话没有可展示的过程事件。'}
              />
            </div>
          ) : (
            <TimelinePanel items={items} running={running} />
          )}
          <div className="rr-panel">
            <h2 className="rr-card-title" style={{ marginBottom: 12 }}>会话信息</h2>
            <DefinitionList items={sessionMeta} />
          </div>
        </div>

        <div style={{ display: 'flex', flexDirection: 'column', gap: 16, minWidth: 0 }}>
          <div style={{ position: 'sticky', top: 0, display: 'flex', flexDirection: 'column', gap: 16 }}>
            <DimensionPanel dimensions={dimensions} evidenceCount={evidenceItems.length} sessionStatus={session.status} />
            <div className="rr-panel" id="evidence-section">
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 10 }}>
                <h2 className="rr-card-title">证据清单</h2>
                <span className="rr-muted">共 {evidenceItems.length} 条</span>
              </div>
              <EvidenceList
                items={evidenceItems}
                loading={evidenceQuery.isLoading && !evidenceQuery.data}
                error={evidenceQuery.isError && !evidenceQuery.data}
                onRetry={() => void evidenceQuery.refetch()}
                sessionStatus={session.status}
                compact
              />
            </div>
          </div>
        </div>
      </div>

      <div style={{ marginTop: 16 }}>
        <ExecutionTracePanel sessionId={sessionId} title="Run 汇总与调用追踪" />
      </div>

      <ConfirmDialog
        open={cancelOpen}
        title="取消当前分析会话？"
        description="取消后将停止正在执行的推理步骤；已生成的报告与知识不会被删除，但需要重新发起分析才能继续。"
        confirmText="确认取消会话"
        danger
        loading={cancelMutation.isPending}
        onCancel={() => setCancelOpen(false)}
        onConfirm={() => cancelMutation.mutate()}
      />
    </div>
  );
}

function TimelinePanel({ items, running }: { items: TimelineItem[]; running: boolean }) {
  const scrollRef = useRef<HTMLDivElement>(null);
  const [atBottom, setAtBottom] = useState(true);
  const initialScrolled = useRef(false);

  useEffect(() => {
    if (!initialScrolled.current && scrollRef.current) {
      initialScrolled.current = true;
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }
  }, [items.length]);

  useEffect(() => {
    if (running && atBottom && scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }
  }, [items.length, running, atBottom]);

  const jumpToLatest = () => {
    if (!scrollRef.current) return;
    scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    setAtBottom(true);
  };

  const groups = useMemo(() => {
    const map = new Map<string, TimelineItem[]>();
    for (const item of items) {
      const key = item.step ? `step-${item.step}` : 'session';
      const list = map.get(key) ?? [];
      list.push(item);
      map.set(key, list);
    }
    return Array.from(map.entries());
  }, [items]);

  const latestKey = groups[groups.length - 1]?.[0];

  return (
    <div className="rr-panel rr-panel--flush" style={{ position: 'relative' }}>
      <div style={{ padding: '12px 16px', borderBottom: '1px solid var(--color-border)', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <h2 className="rr-card-title">分析过程</h2>
        <span className="rr-muted">{items.length} 条记录{running ? ' · 实时更新中' : ''}</span>
      </div>
      <div
        ref={scrollRef}
        onScroll={(e) => {
          const el = e.currentTarget;
          setAtBottom(el.scrollHeight - el.scrollTop - el.clientHeight < 48);
        }}
        style={{ maxHeight: 'calc(100vh - 320px)', minHeight: 320, overflowY: 'auto', padding: 16, display: 'flex', flexDirection: 'column', gap: 10 }}
      >
        {groups.map(([key, groupItems]) => {
          const stepNum = key.startsWith('step-') ? key.slice(5) : null;
          return (
            <details key={key} open={key === latestKey || (!running && groups.length <= 2)} className="rr-json-details" style={{ background: 'var(--color-surface)' }}>
              <summary style={{ fontWeight: 500, color: 'var(--color-text-primary)' }}>
                {stepNum ? `第 ${stepNum} 步` : '会话事件'} · {groupItems.length} 条
              </summary>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 8, marginTop: 10 }}>
                {groupItems.map((item) => (
                  <TimelineRow key={item.id} item={item} />
                ))}
              </div>
            </details>
          );
        })}
      </div>
      {(!atBottom || running) && (
        <button
          type="button"
          onClick={jumpToLatest}
          style={{ position: 'absolute', right: 16, bottom: 12, display: 'inline-flex', alignItems: 'center', gap: 4, padding: '5px 10px', borderRadius: 999, border: '1px solid var(--color-border)', background: 'var(--color-surface)', boxShadow: 'var(--shadow-md)', fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)', cursor: 'pointer' }}
        >
          <ArrowDown size={12} /> 跳到最新
        </button>
      )}
    </div>
  );
}

function TimelineRow({ item }: { item: TimelineItem }) {
  const icon = item.kind === 'tool' ? <Cpu size={13} /> : item.kind === 'evidence' ? <FileCheck size={13} /> : item.kind === 'insight' ? <AlertTriangle size={13} /> : item.kind === 'reasoning' ? <Lightbulb size={13} /> : <Activity size={13} />;
  const color = item.kind === 'tool' ? 'var(--state-info)' : item.kind === 'evidence' ? 'var(--state-success)' : item.kind === 'insight' ? 'var(--state-warning)' : item.kind === 'reasoning' ? 'var(--rr-accent)' : 'var(--color-text-tertiary)';
  const labels: Record<TimelineItem['kind'], string> = { system: '系统', tool: '工具', reasoning: '推理', evidence: '证据', insight: '洞察' };
  return (
    <div style={{ borderLeft: `2px solid ${color}`, paddingLeft: 10 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>
        <span style={{ color, display: 'inline-flex' }}>{icon}</span>
        <strong style={{ color }}>{labels[item.kind]}</strong>
        <span title={formatDateTime(item.timestamp)}>{formatTimeAgo(item.timestamp)}</span>
        {item.heartbeatCount && item.heartbeatCount > 1 && <span>· 已合并 {item.heartbeatCount} 次心跳</span>}
      </div>
      <div style={{ marginTop: 4, fontSize: 'var(--text-sm)', color: 'var(--color-text-primary)', lineHeight: 1.6, whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>{summarizeValue(item.content, 500)}</div>
      {item.detail && Object.keys(item.detail).length > 0 && (
        <details style={{ marginTop: 6 }}>
          <summary style={{ cursor: 'pointer', fontSize: 'var(--text-xs)', color: 'var(--rr-accent)' }}>查看参数 / 返回</summary>
          <div style={{ marginTop: 6 }}>
            <CodeBlock code={JSON.stringify(item.detail, null, 2)} language="json" collapsible maxLines={8} />
          </div>
        </details>
      )}
    </div>
  );
}

function DimensionPanel({ dimensions, evidenceCount, sessionStatus }: { dimensions: Record<string, DimensionState>; evidenceCount: number; sessionStatus: string }) {
  const hasData = Object.keys(dimensions).length > 0;
  const sufficient = Object.values(dimensions).filter((d) => d.status === 'sufficient').length;
  const progress = Math.round((sufficient / dimensionDefs.length) * 100);
  const running = ['RUNNING', 'CHECKPOINTING', 'READY', 'CREATED', 'WAITING_INPUT'].includes(sessionStatus);
  const emptyDimensionText = (() => {
    if (running) return '等待 AI 推理评估各维度…';
    if (sessionStatus === 'FAILED' || sessionStatus === 'TIMEOUT' || sessionStatus === 'ABORTED') return '分析未成功完成，未产出七维度评估结果。';
    if (sessionStatus === 'CANCELLED' || sessionStatus === 'CANCELLING') return '分析已取消，未产出七维度评估结果。';
    if (sessionStatus === 'COMPLETED') return '本次分析已完成，未产出七维度评估结果。';
    return '暂无七维度评估结果。';
  })();
  return (
    <div className="rr-panel">
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 12 }}>
        <h2 className="rr-card-title">七维度分析</h2>
        <span className="rr-muted">共 {evidenceCount} 条证据</span>
      </div>
      {!hasData ? (
        <div style={{ padding: '16px 0', fontSize: 'var(--text-sm)', color: 'var(--color-text-tertiary)' }}>
          {emptyDimensionText}
        </div>
      ) : (
        <>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            {dimensionDefs.map((def) => {
              const state = dimensions[def.id];
              const status: DimensionStatus = state?.status ?? 'pending';
              const cfg = dimensionStatusConfig[status];
              return (
                <div key={def.id}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 4 }}>
                    <span style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-primary)', flex: 1 }} title={def.description}>{def.name}</span>
                    <span className="rr-muted">{state?.evidence_count ?? 0} 证据</span>
                    <StatusTag color={cfg.color} bg={cfg.bg} label={cfg.label} size="small" />
                  </div>
                  <div style={{ height: 4, background: 'var(--color-bg-tertiary)', borderRadius: 999, overflow: 'hidden' }}>
                    <div style={{ width: `${status === 'sufficient' ? 100 : status === 'in_progress' ? 60 : status === 'insufficient' ? 30 : 0}%`, height: '100%', background: cfg.color, borderRadius: 999 }} />
                  </div>
                </div>
              );
            })}
          </div>
          <div style={{ marginTop: 14, paddingTop: 12, borderTop: '1px solid var(--color-divider)' }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 6, fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>
              <span>总体进度</span>
              <strong style={{ color: 'var(--color-text-primary)' }}>{sufficient}/{dimensionDefs.length} 维度充分 · {progress}%</strong>
            </div>
            <div style={{ height: 6, background: 'var(--color-bg-tertiary)', borderRadius: 999, overflow: 'hidden' }}>
              <div style={{ width: `${progress}%`, height: '100%', background: 'var(--rr-accent)', borderRadius: 999 }} />
            </div>
          </div>
        </>
      )}
    </div>
  );
}
