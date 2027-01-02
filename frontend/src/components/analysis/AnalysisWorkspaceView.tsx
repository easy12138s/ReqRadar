import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useSearchParams } from 'react-router-dom';
import { message as antdMessage, Modal } from 'antd';
import {
  Activity,
  ArrowLeft,
  BookOpen,
  Database,
  FileText,
  Lightbulb,
  MoreHorizontal,
  PanelLeftClose,
  PanelLeftOpen,
  PanelRightClose,
  PanelRightOpen,
  Play,
  Send,
} from 'lucide-react';
import {
  cancelAnalysisRun,
  cancelAnalysisSession,
  createAnalysisRun,
  createArtifactRevision,
  createNomination,
  finalizeAnalysisSession,
  getSessionEvidence,
  getSessionExecutionSummary,
  listAnalysisMessages,
  listAnalysisRuns,
  listArtifactRevisions,
  listNominations,
  sendAnalysisMessage,
  type AnalysisSession,
  type Artifact,
  type Message,
  type RunType,
} from '@/api/analysis';
import { listProjects } from '@/api/projects';
import { useAnalysisStream } from '@/hooks/useAnalysisStream';
import { useAuth } from '@/context/AuthContext';
import { getProjectCapabilities } from '@/utils/projectCapabilities';
import {
  DEPTH_LABELS,
  FINALIZATION_STAGE_LABELS,
  RUN_TYPE_OPTIONS,
  artifactStatusLabel,
  isQualityPass,
  nominationStatusMeta,
  qualityStatusMeta,
  runStatusMeta,
  runTypeLabel,
  terminationReasonLabel,
  sessionLifecycleMeta,
  sessionTitleText,
} from '@/constants/analysisLabels';
import AnalysisMessageStream from '@/components/analysis/AnalysisMessageCards';
import ArtifactWorkspace, { type ArtifactSection } from '@/components/analysis/ArtifactWorkspace';
import ExecutionDetailPanel from '@/components/analysis/ExecutionDetailPanel';
import Button from '@/components/ui/Button';
import StatusBadge from '@/components/ui/StatusBadge';
import ConfirmDialog from '@/components/ui/ConfirmDialog';

const QUICK_INTENTS = [
  { label: '＋ 增量探索', template: '请基于当前报告做一次增量探索，重点补充：' },
  { label: '局部验证', template: '请对当前报告的结论做一次局部验证，重点核对：' },
  { label: '生成 Plan', template: '请基于当前分析结果生成实施 Plan，重点关注：' },
];

type CenterTab = ArtifactSection | 'execution';

export default function AnalysisWorkspaceView({ session, initialView = 'artifact' }: { session: AnalysisSession; initialView?: string }) {
  const queryClient = useQueryClient();
  const { user } = useAuth();
  const [searchParams, setSearchParams] = useSearchParams();
  const perm = getProjectCapabilities(user, session.project_id);

  const [leftCollapsed, setLeftCollapsed] = useState(() => typeof window !== 'undefined' && window.innerWidth < 1000);
  const [rightCollapsed, setRightCollapsed] = useState(() => typeof window !== 'undefined' && window.innerWidth < 920);
  const initialArtifacts = session.artifacts ?? [];
  const defaultArtifactId = initialArtifacts.find((a) => a.artifact_type === 'REPORT')?.id ?? initialArtifacts[0]?.id ?? null;
  const [selectedArtifactId, setSelectedArtifactId] = useState<string | null>(defaultArtifactId);
  const [selectedRevisionId, setSelectedRevisionId] = useState<string | null>(null);
  const [centerTab, setCenterTabState] = useState<CenterTab>(initialView === 'execution' ? 'execution' : 'report');
  const [input, setInput] = useState('');
  const [sending, setSending] = useState(false);
  const [error, setError] = useState('');
  const [finalizing, setFinalizing] = useState(false);
  const [startingRun, setStartingRun] = useState(false);
  const [runType, setRunType] = useState<RunType>('FULL_ANALYSIS');
  const [cancelSessionOpen, setCancelSessionOpen] = useState(false);
  const [cancelingSession, setCancelingSession] = useState(false);
  const [moreOpen, setMoreOpen] = useState(false);
  const moreMenuRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!moreOpen) return;
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setMoreOpen(false);
    };
    const handlePointerDown = (event: PointerEvent) => {
      if (moreMenuRef.current && !moreMenuRef.current.contains(event.target as Node)) {
        setMoreOpen(false);
      }
    };
    const handleHide = () => setMoreOpen(false);
    document.addEventListener('keydown', handleKeyDown);
    document.addEventListener('pointerdown', handlePointerDown);
    window.addEventListener('blur', handleHide);
    document.addEventListener('visibilitychange', handleHide);
    return () => {
      document.removeEventListener('keydown', handleKeyDown);
      document.removeEventListener('pointerdown', handlePointerDown);
      window.removeEventListener('blur', handleHide);
      document.removeEventListener('visibilitychange', handleHide);
    };
  }, [moreOpen]);
  const [expandedNomId, setExpandedNomId] = useState<string | null>(null);

  const [actionModal, setActionModal] = useState<{
    kind: string;
    message: Message;
    title: string;
    content: string;
  } | null>(null);
  const [actionBusy, setActionBusy] = useState(false);
  const [finalizeCardOpen, setFinalizeCardOpen] = useState(false);

  const idemKeyRef = useRef('');
  const chatScrollRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  const readonly = session.status === 'FINALIZING';
  const sessionId = session.session_id;

  const messagesQuery = useQuery({ queryKey: ['analysis-messages', sessionId], queryFn: () => listAnalysisMessages(sessionId), retry: false });
  const stream = useAnalysisStream(sessionId, { enabled: !readonly, initialMessages: messagesQuery.data?.messages });
  const runsQuery = useQuery({
    queryKey: ['analysis-runs', sessionId],
    queryFn: () => listAnalysisRuns(sessionId),
    retry: false,
    refetchInterval: (q) => {
      const runs = q.state.data?.runs ?? [];
      return runs.some((r) => r.status === 'PENDING' || r.status === 'RUNNING' || r.status === 'WAITING_USER') ? 1500 : false;
    },
  });
  const runs = useMemo(() => runsQuery.data?.runs ?? session.runs ?? [], [runsQuery.data, session.runs]);
  const hasActiveRun = runs.some((r) => r.status === 'PENDING' || r.status === 'RUNNING' || r.status === 'WAITING_USER');
  const prevHasActiveRef = useRef(hasActiveRun);
  useEffect(() => {
    // Run 刚结束（active → inactive）时补一次执行摘要刷新，避免执行详情停留在最后一帧 RUNNING 状态
    if (prevHasActiveRef.current && !hasActiveRun) {
      void queryClient.invalidateQueries({ queryKey: ['analysis-execution-summary', sessionId] });
    }
    prevHasActiveRef.current = hasActiveRun;
  }, [hasActiveRun, queryClient, sessionId]);

  const evidenceQuery = useQuery({ queryKey: ['analysis-evidence', sessionId], queryFn: () => getSessionEvidence(sessionId), retry: false });
  const evidence = useMemo(() => evidenceQuery.data?.items ?? [], [evidenceQuery.data]);

  const execSummaryQuery = useQuery({
    queryKey: ['analysis-execution-summary', sessionId],
    queryFn: () => getSessionExecutionSummary(sessionId),
    retry: false,
    refetchInterval: hasActiveRun ? 3000 : false,
  });

  const nominationsQuery = useQuery({
    queryKey: ['analysis-nominations', session.project_id],
    queryFn: () => listNominations(session.project_id),
    retry: false,
  });

  const projectsQuery = useQuery({ queryKey: ['projects'], queryFn: () => listProjects({ limit: 100 }), staleTime: 60_000, retry: false });
  const projectName = projectsQuery.data?.items?.find((p) => p.id === session.project_id)?.name ?? `项目 ${session.project_id.slice(0, 8)}`;

  const artifacts = session.artifacts ?? [];
  const selectedArtifact: Artifact | null = artifacts.find((a) => a.id === selectedArtifactId) ?? artifacts.find((a) => a.artifact_type === 'REPORT') ?? artifacts[0] ?? null;
  const reportArtifact = artifacts.find((a) => a.artifact_type === 'REPORT') ?? null;

  const revisionsQuery = useQuery({
    queryKey: ['artifact-revisions', selectedArtifact?.id],
    queryFn: () => listArtifactRevisions(selectedArtifact!.id),
    enabled: !!selectedArtifact?.id,
    retry: false,
  });
  const revisions = useMemo(() => {
    const items = revisionsQuery.data?.revisions ?? [];
    if (items.length) return items;
    return selectedArtifact?.current_revision ? [selectedArtifact.current_revision] : [];
  }, [revisionsQuery.data, selectedArtifact]);

  // 各产物各自的当前版本缓存（供左栏版本树展开）
  const allArtifactIdsKey = artifacts.map((a) => a.id).join(',');
  const allRevisionsQuery = useQuery({
    queryKey: ['artifact-revisions-map', allArtifactIdsKey],
    queryFn: async () => {
      const entries = await Promise.all(artifacts.map(async (a) => {
        try {
          const res = await listArtifactRevisions(a.id);
          return [a.id, res.revisions ?? []] as const;
        } catch {
          return [a.id, a.current_revision ? [a.current_revision] : []] as const;
        }
      }));
      return Object.fromEntries(entries) as Record<string, typeof revisions>;
    },
    enabled: artifacts.length > 0,
    retry: false,
  });

  useEffect(() => {
    if (artifacts.length && !selectedArtifactId) setSelectedArtifactId(defaultArtifactId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [artifacts.length, selectedArtifactId]);

  useEffect(() => {
    if (centerTab === 'execution') {
      if (searchParams.get('view') !== 'execution') {
        const next = new URLSearchParams(searchParams);
        next.set('view', 'execution');
        setSearchParams(next, { replace: true });
      }
    } else if (searchParams.get('view') === 'execution') {
      const next = new URLSearchParams(searchParams);
      next.delete('view');
      setSearchParams(next, { replace: true });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [centerTab]);

  const setCenterTab = (tab: CenterTab) => {
    setCenterTabState(tab);
    if (tab !== 'report') setError('');
  };

  useEffect(() => {
    const el = chatScrollRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [stream.messages.length]);

  const refreshAll = useCallback(() => {
    void queryClient.invalidateQueries({ queryKey: ['analysis-session', sessionId] });
    void queryClient.invalidateQueries({ queryKey: ['analysis-messages', sessionId] });
    void queryClient.invalidateQueries({ queryKey: ['analysis-runs', sessionId] });
    void queryClient.invalidateQueries({ queryKey: ['analysis-evidence', sessionId] });
    void queryClient.invalidateQueries({ queryKey: ['analysis-execution-summary', sessionId] });
    void queryClient.invalidateQueries({ queryKey: ['artifact-revisions'] });
    void queryClient.invalidateQueries({ queryKey: ['revision-quality'] });
    void queryClient.invalidateQueries({ queryKey: ['analysis-nominations', session.project_id] });
  }, [queryClient, sessionId, session.project_id]);

  const submitMessage = async () => {
    if (!input.trim() || sending || readonly) return;
    setSending(true);
    setError('');
    try {
      if (!idemKeyRef.current) idemKeyRef.current = `${sessionId}-${crypto.randomUUID()}`;
      const res = await sendAnalysisMessage(sessionId, input.trim(), idemKeyRef.current);
      const newMsgs = [res.message, res.assistant_message].filter(Boolean) as typeof stream.messages;
      if (newMsgs.length) {
        stream.setMessages((prev) => {
          const map = new Map(prev.map((m) => [m.sequence, m]));
          for (const m of newMsgs) map.set(m.sequence, m);
          return Array.from(map.values()).sort((a, b) => a.sequence - b.sequence);
        });
      }
      idemKeyRef.current = '';
      setInput('');
      refreshAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : '发送失败，请稍后重试');
    } finally {
      setSending(false);
    }
  };

  const doFinalize = async () => {
    if (finalizing) return;
    setFinalizing(true);
    setError('');
    try {
      await finalizeAnalysisSession(sessionId, `finalize-${sessionId}-${Date.now()}`);
      setFinalizeCardOpen(false);
      refreshAll();
      antdMessage.success('已触发完成流程');
    } catch (err) {
      setError(err instanceof Error ? err.message : '触发完成失败');
    } finally {
      setFinalizing(false);
    }
  };

  const reportQuality = reportArtifact?.current_revision?.quality_status ?? 'PENDING';
  const finalizeBlockReason = (() => {
    if (readonly || session.status === 'FINALIZING') return '会话正在固化中';
    if (hasActiveRun) return '存在正在运行的分析，请等待完成或停止后再完成';
    if (!reportArtifact) return '缺少核心 Report 产物，无法完成';
    if (!isQualityPass(reportQuality)) return `报告质量门禁未通过（当前 ${qualityStatusMeta(reportQuality).label}），请先完成质检或处理警告`;
    return '';
  })();

  const handleStartRun = async (type: RunType = runType) => {
    if (startingRun || hasActiveRun || readonly) return;
    setStartingRun(true);
    setError('');
    try {
      await createAnalysisRun(sessionId, type, `run-${sessionId}-${crypto.randomUUID()}`);
      refreshAll();
      antdMessage.success(`已发起${runTypeLabel(type)}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : '发起分析失败');
    } finally {
      setStartingRun(false);
    }
  };

  const handleCancelRun = async (runId: string) => {
    try {
      await cancelAnalysisRun(sessionId, runId);
      refreshAll();
      antdMessage.success('已停止该次运行');
    } catch (err) {
      antdMessage.error(err instanceof Error ? err.message : '停止运行失败');
    }
  };

  const handleConfirmCancelSession = async () => {
    setCancelingSession(true);
    setError('');
    try {
      await cancelAnalysisSession(sessionId);
      setCancelSessionOpen(false);
      refreshAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : '取消会话失败');
    } finally {
      setCancelingSession(false);
    }
  };

  const handleEdit = async (content: string) => {
    if (!selectedArtifact) return;
    const targetRev = revisions.find((r) => r.id === selectedRevisionId) ?? revisions[revisions.length - 1];
    const res = await createArtifactRevision(selectedArtifact.id, {
      content,
      expected_parent_revision_id: targetRev?.id,
      template_key: targetRev?.template_key ?? selectedArtifact.current_revision?.template_key ?? undefined,
      template_version: targetRev?.template_version ?? undefined,
    });
    setSelectedRevisionId(res.revision?.id ?? null);
    refreshAll();
    antdMessage.success('已保存为新 Revision');
  };

  const handleCardAction = (actionId: string, action: string) => {
    const msg = stream.messages.find((m) => (m.operation_id === actionId || m.id === actionId)) ?? null;
    const effectiveAction = ACTION_NORMALIZE[action] ?? action;
    if (effectiveAction === 'FINALIZE_SESSION') {
      setFinalizeCardOpen(true);
      return;
    }
    const prevUserMsg = msg
      ? [...stream.messages].reverse().find((m) => m.role === 'user' && m.sequence < msg.sequence)
      : undefined;
    const payload = (msg?.payload ?? {}) as Record<string, unknown>;
    const data = (payload.data ?? {}) as Record<string, unknown>;
    if (effectiveAction === 'KNOWLEDGE_NOMINATION') {
      const defaultTitle = String(data.title || '').trim() || String(prevUserMsg?.content || '知识经验沉淀').slice(0, 40);
      const defaultContent = String(data.content || '').trim() || String(prevUserMsg?.content || msg?.content || '').trim();
      setActionModal({ kind: 'KNOWLEDGE_NOMINATION', message: msg as Message, title: defaultTitle, content: defaultContent });
      return;
    }
    if (effectiveAction === 'ARTIFACT_EDIT') {
      const reportBody = reportArtifact?.current_revision?.content?.split('\n---\n').slice(1).join('\n---\n') ?? '';
      const defaultContent = String(prevUserMsg?.content || reportBody || '').trim();
      setActionModal({ kind: 'ARTIFACT_EDIT', message: msg as Message, title: '修改报告', content: defaultContent });
      return;
    }
    setActionModal({ kind: effectiveAction, message: msg as Message, title: effectiveAction, content: msg?.content || '' });
  };

  const submitActionModal = async () => {
    if (!actionModal || actionBusy) return;
    setActionBusy(true);
    try {
      if (actionModal.kind === 'KNOWLEDGE_NOMINATION') {
        await createNomination(session.project_id, {
          title: actionModal.title.trim(),
          content: actionModal.content.trim(),
          session_id: sessionId,
        });
        antdMessage.success('知识提名已提交');
        void queryClient.invalidateQueries({ queryKey: ['analysis-nominations', session.project_id] });
      } else if (actionModal.kind === 'ARTIFACT_EDIT' && reportArtifact) {
        const targetRev = reportArtifact.current_revision;
        const fmMatch = /^---\n([\s\S]*?)\n---\n/.exec(targetRev?.content ?? '');
        const fullContent = fmMatch ? `---\n${fmMatch[1]}\n---\n\n${actionModal.content}` : actionModal.content;
        await createArtifactRevision(reportArtifact.id, {
          content: fullContent,
          expected_parent_revision_id: targetRev?.id,
          template_key: targetRev?.template_key ?? undefined,
          template_version: targetRev?.template_version ?? undefined,
        });
        antdMessage.success('已根据确认创建新的报告 Revision');
        refreshAll();
        setCenterTab('report');
      } else {
        antdMessage.info('请使用上方「运行分析」或「完成分析」按钮执行对应操作');
      }
      setActionModal(null);
    } catch (err) {
      antdMessage.error(err instanceof Error ? err.message : '操作执行失败');
    } finally {
      setActionBusy(false);
    }
  };

  const snapshot = session.input_snapshot ?? ((session.config as Record<string, unknown> | undefined)?.input_snapshot as Record<string, unknown> | undefined) ?? {};
  const lifecycle = sessionLifecycleMeta(session.status);
  const title = sessionTitleText(session);
  const leftWidth = leftCollapsed ? 44 : 248;
  const rightWidth = rightCollapsed ? 44 : 340;
  const nominations = nominationsQuery.data?.items ?? [];
  const activeRunStatus = runs.find((r) => r.status === 'RUNNING')?.status;

  const startRunCta = !readonly && perm.canWrite ? (
    <Button variant="primary" icon={<Play size={14} />} loading={startingRun} disabled={hasActiveRun} onClick={() => void handleStartRun('FULL_ANALYSIS')}>
      {hasActiveRun ? '分析正在运行中…' : '立即发起全量分析'}
    </Button>
  ) : undefined;

  return (
    <div className="ws-shell" data-testid="analysis-workspace">
      {/* 单一吸顶 TopBar：替代原三重页头 */}
      <header className="ws-topbar">
        <Link to={`/analysis?projectId=${session.project_id}`} className="ws-icon-btn ws-icon-btn--bordered" aria-label="返回分析中心" title="返回分析中心">
          <ArrowLeft size={16} />
        </Link>
        <h1 className="ws-topbar-title" title={title}>{title}</h1>
        <StatusBadge label={lifecycle.label} tone={lifecycle.tone} dot={session.status === 'ACTIVE'} />
        <Link to={`/projects/${session.project_id}`} className="ws-tag" style={{ textDecoration: 'none' }} title={`项目：${projectName}`}>{projectName}</Link>
        <div style={{ marginLeft: 'auto', display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'nowrap' }}>
          {!readonly && perm.canWrite && (
            <>
              <select aria-label="运行类型" className="rr-select" style={{ width: 112, height: 30 }} value={runType} onChange={(e) => setRunType(e.target.value as RunType)}>
                {RUN_TYPE_OPTIONS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
              </select>
              <Button size="sm" variant="secondary" icon={<Play size={13} />} disabled={startingRun || hasActiveRun} loading={startingRun} title={hasActiveRun ? '已有正在运行的 Run' : undefined} onClick={() => void handleStartRun(runType)}>
                运行分析
              </Button>
            </>
          )}
          {!readonly && perm.canWrite && (
            <span title={finalizeBlockReason || '质量门禁通过，固化全部产物并完成会话'}>
              <Button size="sm" variant="primary" disabled={!!finalizeBlockReason || finalizing} loading={finalizing} onClick={() => void doFinalize()}>
                {finalizing ? '固化中…' : '完成分析'}
              </Button>
            </span>
          )}
          {!readonly && (
            <div ref={moreMenuRef} style={{ position: 'relative' }}>
              <button type="button" className="ws-icon-btn ws-icon-btn--bordered" aria-label="更多会话操作" title="更多操作" aria-expanded={moreOpen} onClick={() => setMoreOpen((v) => !v)}>
                <MoreHorizontal size={16} />
              </button>
              {moreOpen && (
                <div style={{ position: 'absolute', right: 0, top: 36, width: 168, background: '#fff', border: '1px solid var(--color-border)', borderRadius: 8, boxShadow: '0 8px 24px rgba(0,0,0,0.10)', padding: 4, zIndex: 50 }}>
                  <button type="button" className="ws-item" style={{ fontSize: 13 }} onClick={() => { setMoreOpen(false); navigator.clipboard?.writeText(window.location.href); antdMessage.success('链接已复制'); }}>复制会话链接</button>
                  <button type="button" className="ws-item" style={{ fontSize: 13, color: 'var(--state-error)' }} onClick={() => { setMoreOpen(false); setCancelSessionOpen(true); }}>取消整个会话</button>
                </div>
              )}
            </div>
          )}
        </div>
      </header>

      {finalizeBlockReason && !readonly && perm.canWrite && (
        <div style={{ background: '#FFFBEB', borderBottom: '1px solid #FDE68A', padding: '4px 16px', fontSize: 12, color: '#92400E', flexShrink: 0 }}>
          提示：{finalizeBlockReason}。
        </div>
      )}
      {error && (
        <div className="rr-banner error" role="alert" style={{ margin: '6px 12px 0', flexShrink: 0 }}>
          {error}
          <button type="button" className="ws-icon-btn" style={{ marginLeft: 'auto', width: 22, height: 22 }} aria-label="关闭错误提示" onClick={() => setError('')}>×</button>
        </div>
      )}
      {session.finalization?.stages?.length ? (
        <div data-testid="finalization-progress" style={{ background: '#fff', borderBottom: '1px solid var(--color-border)', padding: '5px 16px', display: 'flex', gap: 10, flexWrap: 'wrap', alignItems: 'center', flexShrink: 0 }}>
          <strong style={{ fontSize: 12 }}>完成流程（{session.finalization.status === 'SUCCEEDED' ? '已完成' : session.finalization.status}）</strong>
          {session.finalization.stages.map((st) => (
            <StatusBadge
              key={st.stage}
              label={`${st.status === 'SUCCEEDED' ? '✓ ' : st.status === 'FAILED' ? '✕ ' : ''}${FINALIZATION_STAGE_LABELS[st.stage] ?? st.stage}`}
              tone={st.status === 'SUCCEEDED' ? 'success' : st.status === 'FAILED' ? 'error' : 'neutral'}
              size="small"
            />
          ))}
        </div>
      ) : null}

      <div className="ws-grid" style={{ gridTemplateColumns: `${leftWidth}px minmax(0, 1fr) ${rightWidth}px` }}>
        {/* 左栏：产物版本树 + 证据 + 运行记录 + 知识提名 */}
        <aside className="ws-pane ws-pane-left" aria-label="左侧导航">
          {leftCollapsed ? (
            <div className="ws-collapsed-rail">
              <button type="button" className="ws-icon-btn" aria-label="展开左栏" title="展开导航" onClick={() => setLeftCollapsed(false)}><PanelLeftOpen size={16} /></button>
              <button type="button" className="ws-icon-btn" title="查看产物" onClick={() => { setLeftCollapsed(false); setCenterTab('report'); }}><FileText size={16} /></button>
              <button type="button" className="ws-icon-btn" title="查看证据" onClick={() => { setLeftCollapsed(false); setCenterTab('evidence'); }}><Database size={16} /></button>
              <button type="button" className="ws-icon-btn" title="查看运行记录" onClick={() => setCenterTab('execution')}><Activity size={16} /></button>
            </div>
          ) : (
            <>
              <div className="ws-pane-head">
                <span>工作台导航</span>
                <button type="button" className="ws-icon-btn" aria-label="收起左栏" title="收起导航" onClick={() => setLeftCollapsed(true)}><PanelLeftClose size={16} /></button>
              </div>
              <div className="ws-pane-scroll">
                <div className="ws-section-label" style={{ paddingTop: 0 }}>
                  <span>产物与版本</span>
                  <span className="rr-muted" style={{ fontWeight: 400 }}>{artifacts.length}</span>
                </div>
                {artifacts.length === 0 && <div className="rr-muted" style={{ fontSize: 12, padding: '0 4px' }}>暂无产物</div>}
                {artifacts.map((a) => {
                  const isSel = selectedArtifact?.id === a.id;
                  const revs = isSel ? revisions : (allRevisionsQuery.data?.[a.id] ?? (a.current_revision ? [a.current_revision] : []));
                  const artMeta = qualityStatusMeta(a.current_revision?.quality_status);
                  return (
                    <div key={a.id} style={{ marginBottom: 4 }}>
                      <button
                        type="button"
                        className={`ws-item${isSel ? ' active' : ''}`}
                        onClick={() => { setSelectedArtifactId(a.id); setSelectedRevisionId(null); setCenterTab('report'); }}
                      >
                        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 4 }}>
                          <span style={{ fontWeight: 600, display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                            <FileText size={13} /> {a.artifact_type === 'PLAN' ? 'Plan 方案' : 'Report 报告'}
                          </span>
                          <StatusBadge label={artMeta.label.replace('质量 ', '')} tone={artMeta.tone} size="small" />
                        </div>
                        <div style={{ fontSize: 11, color: '#71717A', marginTop: 2, paddingLeft: 19 }}>
                          当前 v{a.current_revision?.revision_no ?? '—'} · {artifactStatusLabel(a.status)}
                        </div>
                      </button>
                      {isSel && revs.length > 0 && (
                        <div style={{ marginTop: 2, marginBottom: 4 }}>
                          {[...revs].reverse().map((r) => {
                            const rActive = (selectedRevisionId ? r.id === selectedRevisionId : r.id === (revisions[revisions.length - 1]?.id)) && centerTab !== 'execution';
                            const q = qualityStatusMeta(r.quality_status);
                            return (
                              <button
                                key={r.id}
                                type="button"
                                className={`ws-sub-item${rActive ? ' active' : ''}`}
                                onClick={() => { setSelectedRevisionId(r.id); setCenterTab('report'); }}
                              >
                                <span>v{r.revision_no}{r.id === a.current_revision_id ? '（当前）' : ''}</span>
                                <span style={{ fontSize: 11 }}>{q.label.replace('质量 ', '')}</span>
                              </button>
                            );
                          })}
                        </div>
                      )}
                    </div>
                  );
                })}

                <div className="ws-section-label">
                  <span>证据库</span>
                  <span className="rr-muted" style={{ fontWeight: 400 }}>{evidence.length}</span>
                </div>
                <button type="button" className={`ws-item${centerTab === 'evidence' ? ' active' : ''}`} onClick={() => setCenterTab('evidence')}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                    <BookOpen size={13} /> <span>查看全部证据</span>
                    <span style={{ marginLeft: 'auto', fontSize: 11, color: '#71717A' }}>{evidence.length} 条</span>
                  </div>
                </button>

                <details style={{ marginTop: 4 }} className="ws-item" open={false}>
                  <summary style={{ cursor: 'pointer', fontSize: 12, color: '#52525B', padding: '2px 0' }}>输入来源与深度</summary>
                  <div style={{ fontSize: 12, color: '#71717A', lineHeight: 1.65, paddingTop: 4 }}>
                    <div>深度：{DEPTH_LABELS[String(snapshot.depth || 'standard')] || String(snapshot.depth)}</div>
                    <div>来源输入：{Array.isArray(snapshot.requirement_inputs) ? snapshot.requirement_inputs.length : 0} 项</div>
                    {snapshot.analysis_focus ? <div style={{ wordBreak: 'break-all' }}>重点：{String(snapshot.analysis_focus).slice(0, 80)}</div> : null}
                  </div>
                </details>

                <div className="ws-section-label">
                  <span>运行记录</span>
                  <span className="rr-muted" style={{ fontWeight: 400 }}>{runs.length}</span>
                </div>
                {runs.length === 0 && <div className="rr-muted" style={{ fontSize: 12, padding: '0 4px' }}>尚未运行</div>}
                <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                  {runs.slice(0, 6).map((r) => {
                    const meta = runStatusMeta(r.status);
                    return (
                      <button
                        key={r.id}
                        type="button"
                        onClick={() => setCenterTab('execution')}
                        style={{
                          textAlign: 'left', width: '100%', border: `1px solid ${centerTab === 'execution' ? 'var(--rr-accent-border)' : 'var(--color-border)'}`,
                          borderRadius: 8, background: '#fff', padding: '7px 9px', cursor: 'pointer', fontFamily: 'inherit',
                        }}
                      >
                        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 4 }}>
                          <strong style={{ fontSize: 12 }}>{runTypeLabel(r.run_type)}</strong>
                          <StatusBadge label={meta.label} tone={meta.tone} size="small" />
                        </div>
                        <div style={{ fontSize: 11, color: '#71717A', marginTop: 3 }}>
                          轮数 {r.rounds_used ?? 0} · 工具 {r.tool_calls_used ?? 0}
                        </div>
                        {r.termination_reason && (r.status === 'PARTIAL' || r.status === 'FAILED' || r.status === 'CANCELLED') && (
                          <div style={{ fontSize: 11, color: '#92400E', marginTop: 2, lineHeight: 1.4 }}>{terminationReasonLabel(r.termination_reason)}</div>
                        )}
                      </button>
                    );
                  })}
                </div>
                {runs.length > 6 && (
                  <button type="button" className="ws-item" style={{ textAlign: 'center', color: 'var(--rr-accent)', fontSize: 12 }} onClick={() => setCenterTab('execution')}>
                    查看全部 {runs.length} 次运行 →
                  </button>
                )}

                <div className="ws-section-label">
                  <span>知识提名</span>
                  <span className="rr-muted" style={{ fontWeight: 400 }}>{nominations.length}</span>
                </div>
                {nominationsQuery.isError ? (
                  <div className="rr-muted" style={{ fontSize: 12, color: 'var(--state-warning)' }}>知识提名加载失败，稍后自动重试。</div>
                ) : nominations.length === 0 ? (
                  <div className="rr-muted" style={{ fontSize: 12, padding: '0 4px' }}>暂无知识提名</div>
                ) : (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
                    {nominations.slice(0, 5).map((n) => {
                      const nm = nominationStatusMeta(n.status);
                      const open = expandedNomId === n.id;
                      return (
                        <div key={n.id} style={{ background: '#fff', border: '1px solid var(--color-divider)', borderRadius: 7, padding: '6px 8px' }}>
                          <button type="button" style={{ border: 0, background: 'transparent', padding: 0, width: '100%', textAlign: 'left', cursor: 'pointer', fontFamily: 'inherit' }} onClick={() => setExpandedNomId(open ? null : n.id)}>
                            <div style={{ fontSize: 12, fontWeight: 500, lineHeight: 1.4, wordBreak: 'break-all' }}>{n.title}</div>
                            <div style={{ marginTop: 4 }}><StatusBadge label={nm.label} tone={nm.tone} size="small" /></div>
                          </button>
                          {open && <div style={{ fontSize: 12, color: '#52525B', marginTop: 5, lineHeight: 1.55, whiteSpace: 'pre-wrap' }}>{n.content}</div>}
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
            </>
          )}
        </aside>

        {/* 中栏：报告 / 版本对比 / 证据 / 执行详情 四 Tab */}
        <main className="ws-pane ws-pane-center" style={{ minWidth: 0 }}>
          <div className="ws-tabs" role="tablist" aria-label="中栏视图">
            <button type="button" role="tab" aria-selected={centerTab === 'report'} className={`ws-tab${centerTab === 'report' ? ' active' : ''}`} onClick={() => setCenterTab('report')}>报告</button>
            <button type="button" role="tab" aria-selected={centerTab === 'diff'} className={`ws-tab${centerTab === 'diff' ? ' active' : ''}`} onClick={() => setCenterTab('diff')}>版本对比</button>
            <button type="button" role="tab" aria-selected={centerTab === 'evidence'} className={`ws-tab${centerTab === 'evidence' ? ' active' : ''}`} onClick={() => setCenterTab('evidence')}>证据 ({evidence.length})</button>
            <button type="button" role="tab" aria-selected={centerTab === 'execution'} className={`ws-tab${centerTab === 'execution' ? ' active' : ''}`} onClick={() => setCenterTab('execution')}>
              执行详情
              {activeRunStatus && <span style={{ width: 6, height: 6, borderRadius: 99, background: 'var(--rr-accent)', display: 'inline-block' }} />}
            </button>
          </div>

          {centerTab === 'execution' ? (
            <ExecutionDetailPanel
              summary={execSummaryQuery.data}
              fallbackRuns={runs}
              loading={execSummaryQuery.isLoading}
              canWrite={perm.canWrite && !readonly}
              onCancelRun={handleCancelRun}
            />
          ) : (
            <div style={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column' }}>
              <ArtifactWorkspace
                artifact={selectedArtifact}
                revisions={revisions}
                selectedRevisionId={selectedRevisionId}
                onSelectRevision={setSelectedRevisionId}
                evidence={evidence}
                canWrite={perm.canWrite && !readonly}
                canOverride={perm.canReview && !readonly}
                onEdit={handleEdit}
                section={centerTab}
                onSectionChange={(s) => setCenterTab(s)}
                hideTabs
                emptyAction={startRunCta}
              />
            </div>
          )}
        </main>

        {/* 右栏：协作对话 */}
        <aside className="ws-pane ws-pane-right" aria-label="对话区">
          {rightCollapsed ? (
            <div className="ws-collapsed-rail" style={{ background: '#fff' }}>
              <button type="button" className="ws-icon-btn" aria-label="展开对话" title="展开协作对话" onClick={() => setRightCollapsed(false)}><PanelRightOpen size={16} /></button>
              <span style={{ writingMode: 'vertical-rl', fontSize: 12, color: '#71717A', letterSpacing: 2, marginTop: 8 }}>协作对话</span>
            </div>
          ) : (
            <>
              <div className="ws-pane-head">
                <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                  <span>协作对话</span>
                  <span style={{ fontSize: 11, fontWeight: 400, color: stream.connected ? 'var(--state-success)' : '#71717A' }}>
                    {stream.connected ? '● 实时已连接' : stream.reconnecting ? '● 重连中…' : '○ 按需同步'}
                  </span>
                </div>
                <button type="button" className="ws-icon-btn" aria-label="收缩对话" title="收起对话栏" onClick={() => setRightCollapsed(true)}><PanelRightClose size={16} /></button>
              </div>

              <div ref={chatScrollRef} className="ws-chat-scroll">
                <AnalysisMessageStream
                  messages={stream.messages}
                  onAction={readonly ? undefined : handleCardAction}
                  onOpenArtifact={() => setCenterTab('report')}
                />
              </div>

              {!readonly ? (
                <div className="ws-chat-composer">
                  {perm.canWrite && (
                    <div style={{ display: 'flex', gap: 5, flexWrap: 'wrap' }}>
                      {QUICK_INTENTS.map((q) => (
                        <button
                          key={q.label}
                          type="button"
                          className="ws-pill-btn"
                          disabled={sending || hasActiveRun}
                          title={hasActiveRun ? '当前有运行中的 Run，可发送普通对话' : '点击填入指令模板，补充重点后发送'}
                          onClick={() => {
                            setInput((prev) => (prev.trim() ? prev : q.template));
                            idemKeyRef.current = '';
                            inputRef.current?.focus();
                          }}
                        >
                          {q.label}
                        </button>
                      ))}
                    </div>
                  )}
                  <textarea
                    ref={inputRef}
                    aria-label="发送消息"
                    className="rr-textarea"
                    rows={2}
                    style={{ minHeight: 64, maxHeight: 180 }}
                    placeholder="输入问题、补充说明或操作请求…（Enter 发送，Shift+Enter 换行）"
                    value={input}
                    onChange={(e) => { idemKeyRef.current = ''; setInput(e.target.value); }}
                    onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); void submitMessage(); } }}
                  />
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                    <span className="rr-muted" style={{ fontSize: 11 }}>意图自动识别 · 结果实时沉淀到报告</span>
                    <Button size="sm" variant="primary" icon={<Send size={12} />} loading={sending} disabled={!input.trim()} onClick={() => void submitMessage()}>发送</Button>
                  </div>
                </div>
              ) : (
                <div style={{ padding: 12, borderTop: '1px solid var(--color-border)' }}>
                  <div className="rr-banner">Session 正在固化，写入入口已关闭。</div>
                </div>
              )}
            </>
          )}
        </aside>
      </div>

      <ConfirmDialog
        open={cancelSessionOpen}
        title="确认取消整个分析会话？"
        description="取消后该会话将关闭并进入只读状态，正在进行的后台 Run 也会被停止，此操作不可撤销。"
        impact="如只想中止某一次正在执行的分析，请改用「执行详情」里的「停止本次运行」。"
        confirmText="确认取消会话"
        danger
        loading={cancelingSession}
        onConfirm={() => void handleConfirmCancelSession()}
        onCancel={() => setCancelSessionOpen(false)}
      />

      <ConfirmDialog
        open={finalizeCardOpen}
        title="确认完成当前分析？"
        description="对话请求完成当前会话。系统将冻结报告与记忆、整理 Project Wiki 并生成知识提名。"
        confirmText="确认完成分析"
        onConfirm={() => void doFinalize()}
        onCancel={() => setFinalizeCardOpen(false)}
      />

      <Modal
        open={!!actionModal}
        title={actionModal?.kind === 'KNOWLEDGE_NOMINATION' ? '确认提交知识提名' : actionModal?.kind === 'ARTIFACT_EDIT' ? '确认修改报告' : '处理操作请求'}
        onCancel={() => setActionModal(null)}
        onOk={() => void submitActionModal()}
        okText="确认执行"
        cancelText="取消"
        confirmLoading={actionBusy}
        width={560}
      >
        {actionModal?.kind === 'KNOWLEDGE_NOMINATION' && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 12, paddingTop: 8 }}>
            <div>
              <label style={{ display: 'block', fontSize: 13, fontWeight: 600, marginBottom: 4 }}>提名标题</label>
              <input className="knowledge-input" style={{ width: '100%' }} value={actionModal.title} onChange={(e) => setActionModal({ ...actionModal, title: e.target.value })} />
            </div>
            <div>
              <label style={{ display: 'block', fontSize: 13, fontWeight: 600, marginBottom: 4 }}>知识内容</label>
              <textarea className="rr-textarea" rows={6} value={actionModal.content} onChange={(e) => setActionModal({ ...actionModal, content: e.target.value })} />
            </div>
            <div className="rr-muted" style={{ fontSize: 12 }}>提交后将进入项目知识审批队列，审批通过后入库为正式知识。</div>
          </div>
        )}
        {actionModal?.kind === 'ARTIFACT_EDIT' && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8, paddingTop: 8 }}>
            <div className="rr-muted" style={{ fontSize: 12 }}>确认后将以以下正文创建 Report 新 Revision（Frontmatter 自动保留并执行质检）：</div>
            <textarea className="rr-textarea mono" rows={12} aria-label="确认报告正文" value={actionModal.content} onChange={(e) => setActionModal({ ...actionModal, content: e.target.value })} />
          </div>
        )}
      </Modal>
    </div>
  );
}

const ACTION_NORMALIZE: Record<string, string> = {
  FINALIZE_SESSION: 'FINALIZE_SESSION',
  ARTIFACT_EDIT: 'ARTIFACT_EDIT',
  KNOWLEDGE_NOMINATION: 'KNOWLEDGE_NOMINATION',
};
