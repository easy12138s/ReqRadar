import { useMemo, useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { message } from 'antd';
import {
  Activity,
  AlertCircle,
  ArrowRight,
  BookOpen,
  CheckCircle2,
  FileCheck,
  FileText,
  FolderKanban,
  Plus,
  Rocket,
  ShieldCheck,
} from 'lucide-react';
import { listSessions, startSession } from '@/api/sessions';
import { listProjects } from '@/api/projects';
import { getPortfolio } from '@/api/cognition';
import { getRecentKnowledge, type RecentKnowledgeItem } from '@/api/knowledge';
import type { SessionResponse, SessionStatus } from '@/types';
import { sessionStatusConfig } from '@/constants/statusMappings';
import { formatDateTime, formatNumber, formatTimeAgo } from '@/utils/format';
import { getKnowledgeTypeLabel } from '@/utils/knowledgeFormat';
import { extractErrorMessage } from '@/utils/errors';
import { hasAnyProjectWrite, getProjectCapabilities } from '@/utils/projectCapabilities';
import {
  SESSION_FILTER_LABELS,
  countCompletedInLastDays,
  getKnowledgeRecentTitle,
  getSessionProgressLabel,
  getSessionTimestamp,
  getSessionTitle,
  matchesSessionFilter,
  type SessionFilterKey,
} from '@/utils/dashboard';
import { useAuth } from '@/context/AuthContext';
import { usePermission } from '@/hooks/usePermission';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';
import StatusBadge from '@/components/ui/StatusBadge';
import StatCard from '@/components/ui/StatCard';
import Card from '@/components/ui/Card';
import EmptyState from '@/components/ui/EmptyState';
import ErrorState from '@/components/ui/ErrorState';
import Skeleton from '@/components/ui/Skeleton';
import Segmented from '@/components/ui/Segmented';

const FILTER_ORDER: SessionFilterKey[] = ['all', 'active', 'pending', 'completed', 'error'];
const SESSION_PAGE_SIZE = 6;

export default function DashboardPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { user } = useAuth();
  const canCreate = usePermission().isGlobalAdmin || hasAnyProjectWrite(user);
  const [searchParams, setSearchParams] = useSearchParams();
  const rawFilter = searchParams.get('filter') as SessionFilterKey | null;
  const filter: SessionFilterKey = rawFilter && FILTER_ORDER.includes(rawFilter) ? rawFilter : 'all';
  const [startingId, setStartingId] = useState<string | null>(null);

  const sessionsQuery = useQuery({ queryKey: ['sessions', 'dashboard'], queryFn: () => listSessions({ limit: 100 }), refetchInterval: 15_000 });
  const projectsQuery = useQuery({ queryKey: ['projects'], queryFn: () => listProjects({ limit: 100 }), staleTime: 60_000 });
  const portfolioQuery = useQuery({ queryKey: ['projects-portfolio', 'dashboard'], queryFn: () => getPortfolio({ limit: 100, offset: 0 }), staleTime: 60_000 });
  const recentKnowledgeQuery = useQuery({ queryKey: ['knowledge', 'recent', 12], queryFn: () => getRecentKnowledge(12), staleTime: 30_000 });

  const sessions = useMemo(() => sessionsQuery.data?.sessions ?? [], [sessionsQuery.data]);
  const projects = useMemo(() => projectsQuery.data?.items ?? [], [projectsQuery.data]);
  const projectMap = useMemo(() => new Map(projects.map((p) => [p.id, p.name])), [projects]);
  const sessionsSorted = useMemo(
    () => [...sessions].sort((a, b) => getSessionTimestamp(b).ts - getSessionTimestamp(a).ts),
    [sessions],
  );
  const filterCounts = useMemo(() => {
    const counts: Record<SessionFilterKey, number> = { all: sessions.length, active: 0, pending: 0, completed: 0, error: 0 };
    for (const s of sessions) for (const key of FILTER_ORDER) if (key !== 'all' && matchesSessionFilter(s, key)) counts[key] += 1;
    return counts;
  }, [sessions]);
  const filteredSessions = useMemo(() => sessionsSorted.filter((s) => matchesSessionFilter(s, filter)), [sessionsSorted, filter]);
  const visibleSessions = filteredSessions.slice(0, SESSION_PAGE_SIZE);
  const completed7d = useMemo(() => countCompletedInLastDays(sessions, 7), [sessions]);
  const recentKnowledge = recentKnowledgeQuery.data ?? [];
  const portfolioItems = portfolioQuery.data?.items ?? [];
  const pendingReviewTotal = portfolioItems.reduce((sum, item) => sum + (item.pending_reviews ?? 0), 0);
  const attentionAll = portfolioItems.flatMap((item) => (item.attention ?? []).map((attention) => ({ item, attention })));
  const pendingProjects = portfolioItems.filter((item) => (item.pending_reviews ?? 0) > 0);
  const waitingSessions = sessions.filter((s) => s.status === 'WAITING_INPUT');
  const totalKnowledge = projects.reduce((sum, p) => sum + Number(projectsQuery.data?.stats?.[p.id]?.knowledge_count ?? 0), 0);

  const startMutation = useMutation({
    mutationFn: (id: string) => startSession(id),
    onSuccess: (_res, id) => {
      void queryClient.invalidateQueries({ queryKey: ['sessions'] });
      navigate(`/sessions/${id}/process`);
    },
    onError: (err) => message.error(extractErrorMessage(err, '启动分析失败，请稍后重试')),
  });

  const setFilter = (next: SessionFilterKey) => {
    const params = new URLSearchParams(searchParams);
    if (next === 'all') params.delete('filter');
    else params.set('filter', next);
    setSearchParams(params, { replace: true });
  };

  const handleStart = (id: string) => {
    if (startingId) return;
    setStartingId(id);
    startMutation.mutate(id, { onSettled: () => setStartingId(null) });
  };

  const sessionAction = (session: SessionResponse) => {
    const caps = getProjectCapabilities(user, session.project_id);
    if (session.status === 'COMPLETED') {
      return <Link to={`/sessions/${session.session_id}/report`} onClick={(e) => e.stopPropagation()}><Button variant="ghost" size="sm" icon={<FileText size={12} />}>查看报告</Button></Link>;
    }
    if ((session.status === 'READY' || session.status === 'CREATED') && caps.canWrite) {
      return <Button variant="secondary" size="sm" icon={<Rocket size={12} />} loading={startingId === session.session_id} onClick={(e) => { e.stopPropagation(); handleStart(session.session_id); }}>开始分析</Button>;
    }
    if (session.status === 'WAITING_INPUT') return <Button variant="ghost" size="sm" icon={<AlertCircle size={12} />} onClick={(e) => { e.stopPropagation(); navigate(`/sessions/${session.session_id}/process`); }}>继续处理</Button>;
    return <Button variant="ghost" size="sm" onClick={(e) => { e.stopPropagation(); navigate(`/sessions/${session.session_id}`); }}>查看详情</Button>;
  };

  const hasAnyError = sessionsQuery.isError && projectsQuery.isError && portfolioQuery.isError && recentKnowledgeQuery.isError;

  return (
    <div className="rr-page rr-page--workspace">
      <PageHeader
        title="工作台"
        subtitle="先处理跨项目待办，再继续最近的分析与知识沉淀。"
      />

      {hasAnyError && (
        <ErrorState
          compact
          title="工作台数据加载失败"
          description="暂时无法获取项目、会话与待办数据，请稍后重试。"
          onRetry={() => {
            void sessionsQuery.refetch();
            void projectsQuery.refetch();
            void portfolioQuery.refetch();
            void recentKnowledgeQuery.refetch();
          }}
        />
      )}

      {!hasAnyError && (
        <>
          <div className="rr-metric-grid">
            <StatCard
              label="进行中分析"
              value={sessionsQuery.isError ? '—' : filterCounts.active}
              hint={sessionsQuery.isError ? '会话数据加载失败' : '正在执行的需求分析'}
              icon={<Activity size={15} />}
              tone="accent"
              loading={sessionsQuery.isLoading}
              onClick={() => navigate('/analysis?filter=active')}
            />
            <StatCard
              label="待审批知识"
              value={portfolioQuery.isError ? '—' : pendingReviewTotal}
              hint={portfolioQuery.isError ? '审批数据加载失败' : `${pendingProjects.length} 个项目有待审批`}
              icon={<FileCheck size={15} />}
              tone="warning"
              loading={portfolioQuery.isLoading}
              onClick={() => navigate(pendingProjects[0] ? `/projects/${pendingProjects[0].id}/cognition/knowledge?section=pending` : '/projects')}
            />
            <StatCard
              label="近 7 天完成"
              value={sessionsQuery.isError ? '—' : completed7d}
              hint={sessionsQuery.isError ? '会话数据加载失败' : '按完成时间统计'}
              icon={<CheckCircle2 size={15} />}
              tone="success"
              loading={sessionsQuery.isLoading}
              onClick={() => navigate('/analysis?filter=completed')}
            />
            <StatCard
              label="需要关注的认知"
              value={portfolioQuery.isError ? '—' : attentionAll.length}
              hint={portfolioQuery.isError ? '认知数据加载失败' : `覆盖 ${projects.length || 0} 个项目 · 知识 ${formatNumber(totalKnowledge)}`}
              icon={<ShieldCheck size={15} />}
              tone={attentionAll.length > 0 ? 'warning' : 'neutral'}
              loading={portfolioQuery.isLoading}
              onClick={() => navigate('/projects?attention=1')}
            />
          </div>

          <div className="rr-two-col">
            <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
              <Card title="先处理这些" extra={<span className="rr-muted">跨项目待办聚合</span>}>
                {portfolioQuery.isLoading || sessionsQuery.isLoading ? (
                  <Skeleton rows={4} />
                ) : waitingSessions.length === 0 && pendingProjects.length === 0 && attentionAll.length === 0 ? (
                  <EmptyState icon={<CheckCircle2 size={20} />} title="当前没有需要处理的事项" description="可以继续查看最近分析，或进入项目补充数据源与认知。" compact />
                ) : (
                  <div style={{ display: 'flex', flexDirection: 'column' }}>
                    <div style={{ marginBottom: 12 }}>
                      <div className="rr-card-title" style={{ marginBottom: 6 }}>等待输入会话 · {waitingSessions.length}</div>
                      {waitingSessions.length === 0 ? <div className="rr-muted">暂无等待输入的会话</div> : waitingSessions.slice(0, 3).map((s) => (
                        <div key={s.session_id} className="rr-list-row">
                          <div className="rr-list-row-main">
                            <Link to={`/sessions/${s.session_id}`} className="rr-truncate" style={{ display: 'block', color: 'var(--color-text-primary)', fontWeight: 500 }}>{getSessionTitle(s)}</Link>
                            <div className="rr-muted">{projectMap.get(s.project_id) ?? '未知项目'} · {formatTimeAgo(getSessionTimestamp(s).iso ?? s.created_at)}</div>
                          </div>
                          <Link to={`/sessions/${s.session_id}/process`}><Button variant="ghost" size="sm">继续处理 <ArrowRight size={12} /></Button></Link>
                        </div>
                      ))}
                    </div>
                    <div style={{ marginBottom: 12 }}>
                      <div className="rr-card-title" style={{ marginBottom: 6 }}>待审批知识 · {pendingReviewTotal} 批次</div>
                      {pendingProjects.length === 0 ? <div className="rr-muted">暂无待审批知识</div> : pendingProjects.slice(0, 4).map((item) => (
                        <div key={item.id} className="rr-list-row">
                          <div className="rr-list-row-main">
                            <Link to={`/projects/${item.id}/cognition/knowledge?section=pending`} style={{ display: 'block', color: 'var(--color-text-primary)', fontWeight: 500 }}>{item.name}</Link>
                            <div className="rr-muted">{item.pending_reviews} 个待审批批次</div>
                          </div>
                          <Link to={`/projects/${item.id}/cognition/knowledge?section=pending`}><Button variant="ghost" size="sm">去审批 <ArrowRight size={12} /></Button></Link>
                        </div>
                      ))}
                    </div>
                    <div>
                      <div className="rr-card-title" style={{ marginBottom: 6 }}>需要关注的认知 · {attentionAll.length}</div>
                      {attentionAll.length === 0 ? <div className="rr-muted">暂无需要关注的问题</div> : attentionAll.slice(0, 4).map(({ item, attention }) => (
                        <div key={`${item.id}-${attention.kind}`} className="rr-list-row">
                          <div className="rr-list-row-main">
                            <div style={{ color: 'var(--color-text-primary)', fontWeight: 500 }}>{item.name}</div>
                            <div className="rr-muted">{attention.message}</div>
                          </div>
                          <Link to={attention.action?.route ?? `/projects/${item.id}/cognition`}>
                            <Button variant="ghost" size="sm">{attention.action?.label ?? '查看详情'} <ArrowRight size={12} /></Button>
                          </Link>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </Card>

              <Card
                title="最近分析"
                extra={<Link to="/analysis" style={{ fontSize: 'var(--text-sm)' }}>查看全部分析 <ArrowRight size={12} /></Link>}
              >
                <div style={{ marginBottom: 10 }}>
                  <Segmented
                    ariaLabel="分析状态筛选"
                    value={filter}
                    onChange={setFilter}
                    options={FILTER_ORDER.map((key) => ({ value: key, label: SESSION_FILTER_LABELS[key], count: filterCounts[key] }))}
                  />
                </div>
                {sessionsQuery.isLoading ? <Skeleton rows={4} /> : sessionsQuery.isError ? (
                  <ErrorState compact title="分析列表加载失败" onRetry={() => void sessionsQuery.refetch()} />
                ) : filteredSessions.length === 0 ? (
                  <EmptyState compact icon={<Activity size={20} />} title={sessions.length === 0 ? '还没有分析任务' : `暂无「${SESSION_FILTER_LABELS[filter]}」的分析`} description={canCreate ? '可以切换其他状态查看，或前往分析中心发起新的分析。' : '可以切换其他状态查看。'} actions={canCreate ? <Button variant="secondary" size="sm" icon={<Plus size={13} />} onClick={() => navigate('/analysis')}>前往分析中心</Button> : undefined} />
                ) : (
                  <div>
                    {visibleSessions.map((session) => {
                      const cfg = sessionStatusConfig[session.status as SessionStatus];
                      const ts = getSessionTimestamp(session);
                      return (
                        <div key={session.session_id} className="rr-list-row" style={{ alignItems: 'flex-start' }}>
                          <div className="rr-list-row-main">
                            <Link to={`/sessions/${session.session_id}`} className="rr-clamp-2" style={{ color: 'var(--color-text-primary)', fontWeight: 500, lineHeight: 1.5 }} title={session.requirement_text ?? ''}>
                              {getSessionTitle(session)}
                            </Link>
                            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginTop: 4, fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>
                              <span>{projectMap.get(session.project_id) ?? '未知项目'}</span>
                              <StatusBadge label={cfg?.label ?? session.status} tone={cfg?.tone ?? 'neutral'} size="small" />
                              <span>{getSessionProgressLabel(session) || '—'}</span>
                              <span title={formatDateTime(ts.iso ?? session.created_at)}>{formatTimeAgo(ts.iso ?? session.created_at)}</span>
                            </div>
                          </div>
                          <div style={{ flexShrink: 0 }}>{sessionAction(session)}</div>
                        </div>
                      );
                    })}
                    {filteredSessions.length > visibleSessions.length && (
                      <div style={{ textAlign: 'center', marginTop: 10 }}>
                        <Link to={`/analysis?filter=${filter}`} style={{ fontSize: 'var(--text-sm)' }}>查看全部 {filteredSessions.length} 条 <ArrowRight size={12} /></Link>
                      </div>
                    )}
                  </div>
                )}
              </Card>
            </div>

            <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
              <Card title="最近项目" extra={<Link to="/projects" style={{ fontSize: 'var(--text-sm)' }}>全部项目 <ArrowRight size={12} /></Link>}>
                {projectsQuery.isLoading ? <Skeleton rows={4} /> : projectsQuery.isError ? (
                  <ErrorState compact title="项目加载失败" onRetry={() => void projectsQuery.refetch()} />
                ) : projects.length === 0 ? (
                  <EmptyState compact icon={<FolderKanban size={20} />} title="暂无项目" description="创建项目后开始建立认知。" actions={canCreate ? <Link to="/projects/new"><Button variant="secondary" size="sm">新建项目</Button></Link> : undefined} />
                ) : (
                  <div style={{ display: 'flex', flexDirection: 'column' }}>
                    {[...projects].sort((a, b) => new Date(b.updated_at).getTime() - new Date(a.updated_at).getTime()).slice(0, 5).map((p) => (
                      <Link key={p.id} to={`/projects/${p.id}`} className="rr-list-row" style={{ textDecoration: 'none', color: 'inherit' }}>
                        <div className="rr-list-row-main">
                          <div className="rr-truncate" style={{ fontWeight: 500, color: 'var(--color-text-primary)' }}>{p.name}</div>
                          <div className="rr-muted">{p.description || '进入项目工作空间'}</div>
                        </div>
                        <ArrowRight size={14} style={{ color: 'var(--color-text-tertiary)', flexShrink: 0 }} />
                      </Link>
                    ))}
                  </div>
                )}
              </Card>

              <Card title="最近知识更新" extra={<Link to="/projects" style={{ fontSize: 'var(--text-sm)' }}>进入项目知识 <ArrowRight size={12} /></Link>}>
                {recentKnowledgeQuery.isLoading ? <Skeleton rows={4} /> : recentKnowledgeQuery.isError ? (
                  <ErrorState compact title="知识更新加载失败" onRetry={() => void recentKnowledgeQuery.refetch()} />
                ) : recentKnowledge.length === 0 ? (
                  <EmptyState compact icon={<BookOpen size={20} />} title="暂无知识沉淀" description="完成分析并审批知识后，这里会显示最近更新。" />
                ) : (
                  <div>
                    {recentKnowledge.slice(0, 6).map((item: RecentKnowledgeItem) => {
                      const title = getKnowledgeRecentTitle(item);
                      const projectName = item.project_id ? projectMap.get(item.project_id) ?? '未知项目' : '未归属项目';
                      const to = item.project_id ? `/projects/${item.project_id}/cognition/nodes/${item.id}` : '/projects';
                      return (
                        <Link key={item.id} to={to} className="rr-list-row" style={{ textDecoration: 'none', color: 'inherit' }}>
                          <div className="rr-list-row-main">
                            <div className="rr-truncate" style={{ fontWeight: 500, color: 'var(--color-text-primary)' }} title={title}>{title}</div>
                            <div style={{ display: 'flex', gap: 6, alignItems: 'center', marginTop: 3, fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>
                              <span>{getKnowledgeTypeLabel(item.knowledge_type)}</span><span>·</span><span>{projectName}</span><span>·</span><span title={formatDateTime(item.updated_at)}>{formatTimeAgo(item.updated_at)}</span>
                            </div>
                          </div>
                          <ArrowRight size={14} style={{ color: 'var(--color-text-tertiary)', flexShrink: 0 }} />
                        </Link>
                      );
                    })}
                  </div>
                )}
              </Card>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
