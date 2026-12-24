import { useMemo, useState, type ReactNode } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { message } from 'antd';
import {
  Activity,
  AlertCircle,
  AlertTriangle,
  ArrowRight,
  BookMarked,
  BookOpen,
  CheckCircle2,
  ChevronRight,
  Clock3,
  FileCheck,
  FileText,
  FolderKanban,
  GitBranch,
  Layers,
  Lightbulb,
  Plus,
  RefreshCw,
  Rocket,
  ShieldCheck,
  Sparkles,
  XCircle,
} from 'lucide-react';
import { listSessions, startSession } from '@/api/sessions';
import { listProjects } from '@/api/projects';
import { getPortfolio, type PortfolioItem } from '@/api/cognition';
import {
  getHotTopics,
  getRecentKnowledge,
  type HotTopic,
  type RecentKnowledgeItem,
} from '@/api/knowledge';
import type { SessionResponse, SessionStatus } from '@/types';
import { sessionStatusConfig } from '@/constants/statusMappings';
import { formatDateTime, formatNumber, formatTimeAgo } from '@/utils/format';
import { getKnowledgeTypeColor, getKnowledgeTypeLabel } from '@/utils/knowledgeFormat';
import {
  SESSION_FILTER_LABELS,
  countCompletedInLastDays,
  formatTopicLabel,
  getKnowledgeRecentTitle,
  getSessionProgressLabel,
  getSessionTimestamp,
  getSessionTitle,
  matchesSessionFilter,
  type SessionFilterKey,
} from '@/utils/dashboard';
import StatCard from '@/components/ui/StatCard';
import StatusTag from '@/components/ui/StatusTag';
import Button from '@/components/ui/Button';

const SESSION_PAGE_SIZE = 8;
const KNOWLEDGE_DISPLAY_LIMIT = 6;
const TOPIC_DISPLAY_LIMIT = 8;
const ACTIVITY_DISPLAY_LIMIT = 6;

const KNOWLEDGE_ICONS: Record<string, ReactNode> = {
  ProjectProfile: <FolderKanban size={14} />,
  Requirement: <FileCheck size={14} />,
  ModuleProfile: <Layers size={14} />,
  Constraint: <ShieldCheck size={14} />,
  Glossary: <BookMarked size={14} />,
  Risk: <AlertTriangle size={14} />,
  Incident: <AlertTriangle size={14} />,
  Decision: <GitBranch size={14} />,
  CodeSnippet: <FileText size={14} />,
  Solution: <Lightbulb size={14} />,
  DesignIntent: <Sparkles size={14} />,
  Pitfall: <AlertTriangle size={14} />,
};

type ActivityTone = 'success' | 'danger' | 'warning' | 'accent' | 'info' | 'neutral';

interface ActivityEvent {
  key: string;
  kind: 'session' | 'knowledge';
  tone: ActivityTone;
  icon: ReactNode;
  label: string;
  title: string;
  projectName?: string;
  typeLabel?: string;
  timestamp: string;
  ts: number;
  to: string;
}

const FILTER_ORDER: SessionFilterKey[] = ['all', 'active', 'pending', 'completed', 'error'];

function extractErrorMessage(err: unknown, fallback: string): string {
  const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  if (typeof detail === 'string') return detail;
  if (detail && typeof detail === 'object' && 'error' in detail) {
    const inner = (detail as { error?: { message?: string } }).error;
    if (inner?.message) return inner.message;
  }
  return fallback;
}

function getSessionStatusCfg(status: SessionStatus) {
  return sessionStatusConfig[status] ?? {
    color: '#6B7280',
    bg: 'rgba(107,114,128,0.1)',
    label: status,
  };
}

function SkeletonRows({ rows = 4 }: { rows?: number }) {
  return (
    <div>
      {Array.from({ length: rows }).map((_, idx) => (
        <div key={idx} className="dash-skeleton-row">
          <span className="dash-skeleton" style={{ width: 28, height: 28, borderRadius: 7, flexShrink: 0 }} />
          <div style={{ flex: 1, minWidth: 0 }}>
            <span className="dash-skeleton" style={{ width: `${58 + (idx % 3) * 11}%`, height: 12, marginBottom: 7 }} />
            <span className="dash-skeleton" style={{ width: `${32 + (idx % 2) * 14}%`, height: 9 }} />
          </div>
        </div>
      ))}
    </div>
  );
}

function DynamicsSkeleton({ rows = 5 }: { rows?: number }) {
  return (
    <div>
      {Array.from({ length: rows }).map((_, idx) => (
        <div key={idx} className="dash-skeleton-dynamic">
          <span className="dash-skeleton" style={{ width: 26, height: 26, borderRadius: 7, flexShrink: 0 }} />
          <div style={{ flex: 1, minWidth: 0 }}>
            <span className="dash-skeleton" style={{ width: `${36 + (idx % 3) * 9}%`, height: 11, marginBottom: 7 }} />
            <span className="dash-skeleton" style={{ width: `${66 + (idx % 2) * 12}%`, height: 10, marginBottom: 6 }} />
            <span className="dash-skeleton" style={{ width: 92, height: 8 }} />
          </div>
        </div>
      ))}
    </div>
  );
}

function TopicsSkeleton() {
  return (
    <div className="dash-topic-list">
      {Array.from({ length: 5 }).map((_, idx) => (
        <div key={idx} className="dash-topic-item" style={{ cursor: 'default' }}>
          <div className="dash-topic-head">
            <span className="dash-skeleton" style={{ width: 84 + (idx % 3) * 18, height: 11 }} />
            <span className="dash-skeleton" style={{ width: 26, height: 10 }} />
          </div>
          <span className="dash-skeleton" style={{ width: '100%', height: 4, marginTop: 7 }} />
        </div>
      ))}
    </div>
  );
}

function EmptyBlock({
  icon,
  title,
  description,
  actions,
  tone = 'neutral',
}: {
  icon: ReactNode;
  title: string;
  description?: string;
  actions?: ReactNode;
  tone?: 'neutral' | 'error';
}) {
  return (
    <div className={tone === 'error' ? 'dash-error' : 'dash-empty'}>
      <span className={tone === 'error' ? 'dash-error-icon' : 'dash-empty-icon'}>{icon}</span>
      <span className={tone === 'error' ? 'dash-error-title' : 'dash-empty-title'}>{title}</span>
      {description && (
        <span className={tone === 'error' ? 'dash-error-desc' : 'dash-empty-desc'}>{description}</span>
      )}
      {actions && <div className="dash-empty-actions">{actions}</div>}
    </div>
  );
}

export default function DashboardPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [filter, setFilter] = useState<SessionFilterKey>('all');
  const [startingId, setStartingId] = useState<string | null>(null);

  const sessionsQuery = useQuery({
    queryKey: ['sessions', 'dashboard'],
    queryFn: () => listSessions({ limit: 100 }),
    refetchInterval: 10_000,
  });
  const projectsQuery = useQuery({
    queryKey: ['projects'],
    queryFn: () => listProjects({ limit: 100 }),
    staleTime: 60_000,
  });
  const portfolioQuery = useQuery({
    queryKey: ['projects-portfolio', 'dashboard'],
    queryFn: () => getPortfolio({ limit: 100, offset: 0 }),
    staleTime: 60_000,
    refetchInterval: 60_000,
  });
  const recentKnowledgeQuery = useQuery({
    queryKey: ['knowledge', 'recent', 12],
    queryFn: () => getRecentKnowledge(12),
    refetchInterval: 60_000,
    staleTime: 30_000,
  });
  const hotTopicsQuery = useQuery({
    queryKey: ['knowledge', 'topics', 10],
    queryFn: () => getHotTopics(10),
    refetchInterval: 60_000,
    staleTime: 30_000,
  });

  const sessions = useMemo(
    () => sessionsQuery.data?.sessions ?? [],
    [sessionsQuery.data],
  );
  const projects = useMemo(
    () => projectsQuery.data?.items ?? [],
    [projectsQuery.data],
  );
  const projectMap = useMemo(
    () => new Map(projects.map((project) => [project.id, project.name])),
    [projects],
  );
  const recentProjects = useMemo(
    () =>
      [...projects].sort(
        (a, b) => new Date(b.updated_at).getTime() - new Date(a.updated_at).getTime(),
      ),
    [projects],
  );

  const sessionsSorted = useMemo(
    () =>
      [...sessions].sort(
        (a, b) => getSessionTimestamp(b).ts - getSessionTimestamp(a).ts,
      ),
    [sessions],
  );

  const filterCounts = useMemo(() => {
    const counts: Record<SessionFilterKey, number> = {
      all: sessions.length,
      active: 0,
      pending: 0,
      completed: 0,
      error: 0,
    };
    for (const session of sessions) {
      for (const key of FILTER_ORDER) {
        if (key === 'all') continue;
        if (matchesSessionFilter(session, key)) counts[key] += 1;
      }
    }
    return counts;
  }, [sessions]);

  const filteredSessions = useMemo(
    () => sessionsSorted.filter((session) => matchesSessionFilter(session, filter)),
    [sessionsSorted, filter],
  );
  const visibleSessions = filteredSessions.slice(0, SESSION_PAGE_SIZE);

  const activeCount = filterCounts.active;
  const pendingCount = filterCounts.pending;
  const completed7d = useMemo(() => countCompletedInLastDays(sessions, 7), [sessions]);
  const totalKnowledge = useMemo(() => {
    const stats = projectsQuery.data?.stats ?? {};
    return projects.reduce(
      (sum, project) => sum + Number(stats[project.id]?.knowledge_count ?? 0),
      0,
    );
  }, [projects, projectsQuery.data?.stats]);

  const recentKnowledge = useMemo(
    () => recentKnowledgeQuery.data ?? [],
    [recentKnowledgeQuery.data],
  );
  const hotTopics = useMemo(() => hotTopicsQuery.data ?? [], [hotTopicsQuery.data]);
  const portfolioItems = useMemo<PortfolioItem[]>(
    () => portfolioQuery.data?.items ?? [],
    [portfolioQuery.data],
  );
  const pendingReviewTotal = useMemo(
    () => portfolioItems.reduce((sum, item) => sum + (item.pending_reviews ?? 0), 0),
    [portfolioItems],
  );
  const attentionAll = useMemo(
    () => portfolioItems.flatMap((item) => (item.attention ?? []).map((attention) => ({ item, attention }))),
    [portfolioItems],
  );
  const attentionItems = useMemo(() => attentionAll.slice(0, 6), [attentionAll]);
  const pendingReviewProjects = useMemo(
    () => portfolioItems.filter((item) => (item.pending_reviews ?? 0) > 0).slice(0, 6),
    [portfolioItems],
  );
  const waitingSessions = useMemo(
    () => sessions.filter((session) => session.status === 'WAITING_INPUT'),
    [sessions],
  );

  const activityEvents = useMemo<ActivityEvent[]>(() => {
    const sessionEvents: ActivityEvent[] = [];
    for (const session of sessionsSorted.slice(0, 20)) {
      const ts = getSessionTimestamp(session);
      const timestamp = ts.iso ?? session.created_at;
      const projectName = projectMap.get(session.project_id) ?? '未知项目';
      const title = getSessionTitle(session);
      const base = {
        key: `session:${session.session_id}:${session.status}`,
        kind: 'session' as const,
        title,
        projectName,
        timestamp,
        ts: ts.ts,
      };
      switch (session.status) {
        case 'COMPLETED':
          sessionEvents.push({
            ...base,
            tone: 'success',
            icon: <CheckCircle2 size={13} />,
            label: '分析完成',
            to: `/sessions/${session.session_id}/report`,
          });
          break;
        case 'FAILED':
        case 'TIMEOUT':
        case 'ABORTED':
          sessionEvents.push({
            ...base,
            tone: 'danger',
            icon: <AlertTriangle size={13} />,
            label:
              session.status === 'TIMEOUT'
                ? '分析超时'
                : session.status === 'ABORTED'
                  ? '分析已终止'
                  : '分析失败',
            to: `/sessions/${session.session_id}`,
          });
          break;
        case 'RUNNING':
        case 'CHECKPOINTING':
          sessionEvents.push({
            ...base,
            tone: 'accent',
            icon: <Activity size={13} />,
            label: '分析进行中',
            to: `/sessions/${session.session_id}`,
          });
          break;
        case 'CANCELLING':
          sessionEvents.push({
            ...base,
            tone: 'warning',
            icon: <AlertCircle size={13} />,
            label: '正在取消分析',
            to: `/sessions/${session.session_id}`,
          });
          break;
        case 'WAITING_INPUT':
          sessionEvents.push({
            ...base,
            tone: 'warning',
            icon: <AlertCircle size={13} />,
            label: '等待输入',
            to: `/sessions/${session.session_id}`,
          });
          break;
        case 'CANCELLED':
          sessionEvents.push({
            ...base,
            tone: 'neutral',
            icon: <XCircle size={13} />,
            label: '分析已取消',
            to: `/sessions/${session.session_id}`,
          });
          break;
        case 'READY':
        case 'CREATED':
          sessionEvents.push({
            ...base,
            tone: 'info',
            icon: <Sparkles size={13} />,
            label: '新建分析任务',
            to: `/sessions/${session.session_id}`,
          });
          break;
        default:
          break;
      }
    }
    const knowledgeEvents: ActivityEvent[] = [];
    for (const item of recentKnowledge.slice(0, 12)) {
      const ts = new Date(item.updated_at).getTime();
      knowledgeEvents.push({
        key: `knowledge:${item.id}`,
        kind: 'knowledge',
        tone: 'info',
        icon: <BookOpen size={13} />,
        label: '知识入库',
        title: getKnowledgeRecentTitle(item),
        projectName: item.project_id
          ? projectMap.get(item.project_id) ?? '未知项目'
          : undefined,
        typeLabel: getKnowledgeTypeLabel(item.knowledge_type),
        timestamp: item.updated_at,
        ts: Number.isNaN(ts) ? 0 : ts,
        to: item.project_id
          ? `/projects/${item.project_id}/knowledge/assets?node=${item.id}`
          : '/knowledge',
      });
    }
    const pickedSessions = sessionEvents.slice(0, 3);
    const pickedKnowledge = knowledgeEvents.slice(0, ACTIVITY_DISPLAY_LIMIT - pickedSessions.length);
    return [...pickedSessions, ...pickedKnowledge]
      .sort((a, b) => b.ts - a.ts)
      .slice(0, ACTIVITY_DISPLAY_LIMIT);
  }, [sessionsSorted, recentKnowledge, projectMap]);

  const handleStartSession = async (sessionId: string) => {
    if (startingId) return;
    setStartingId(sessionId);
    try {
      await startSession(sessionId);
      void queryClient.invalidateQueries({ queryKey: ['sessions'] });
      navigate(`/sessions/${sessionId}`);
    } catch (err) {
      message.error(extractErrorMessage(err, '启动分析失败，请稍后重试'));
    } finally {
      setStartingId(null);
    }
  };

  const openSession = (session: SessionResponse) => {
    navigate(`/sessions/${session.session_id}`);
  };

  const renderSessionAction = (session: SessionResponse) => {
    const id = session.session_id;
    if (session.status === 'COMPLETED') {
      return (
        <Button
          variant="ghost"
          size="small"
          icon={<FileText size={12} />}
          onClick={(e) => {
            e.stopPropagation();
            navigate(`/sessions/${id}/report`);
          }}
        >
          查看报告
        </Button>
      );
    }
    if (session.status === 'READY' || session.status === 'CREATED') {
      return (
        <Button
          variant="accent"
          size="small"
          icon={<Rocket size={12} />}
          disabled={startingId === id}
          onClick={(e) => {
            e.stopPropagation();
            void handleStartSession(id);
          }}
        >
          {startingId === id ? '启动中...' : '开始分析'}
        </Button>
      );
    }
    if (session.status === 'RUNNING' || session.status === 'CHECKPOINTING') {
      return (
        <Button
          variant="ghost"
          size="small"
          icon={<Activity size={12} />}
          onClick={(e) => {
            e.stopPropagation();
            navigate(`/sessions/${id}`);
          }}
        >
          继续查看
        </Button>
      );
    }
    if (session.status === 'WAITING_INPUT') {
      return (
        <Button
          variant="ghost"
          size="small"
          icon={<AlertCircle size={12} />}
          onClick={(e) => {
            e.stopPropagation();
            navigate(`/sessions/${id}`);
          }}
        >
          继续处理
        </Button>
      );
    }
    return (
      <Button
        variant="ghost"
        size="small"
        icon={<ChevronRight size={12} />}
        onClick={(e) => {
          e.stopPropagation();
          navigate(`/sessions/${id}`);
        }}
      >
        查看详情
      </Button>
    );
  };

  const sessionsError = sessionsQuery.isError;
  const maxTopicCount = Math.max(1, ...hotTopics.map((topic) => topic.count));
  const knowledgeError = recentKnowledgeQuery.isError;
  const activityKnowledgeError = recentKnowledgeQuery.isError;

  return (
    <div className="dash-page">
      <div className="dash-header">
        <div style={{ minWidth: 0 }}>
          <h1 className="dash-title">工作台</h1>
          <p className="dash-subtitle">
            追踪需求分析进度，查看分析结果，沉淀项目知识资产
          </p>
        </div>
        <Button
          variant="accent"
          className="dash-new-btn"
          icon={<Plus size={16} />}
          onClick={() => navigate('/analysis/new')}
        >
          新建分析
        </Button>
      </div>

      <div className="dash-stats-grid">
        <StatCard
          label="进行中分析"
          value={sessionsError ? '—' : activeCount}
          hint={sessionsError ? '会话数据加载失败' : '当前正在执行的分析任务'}
          icon={<Activity size={15} />}
          tone="accent"
          loading={sessionsQuery.isLoading}
          onClick={() => navigate('/sessions')}
        />
        <StatCard
          label="待处理分析"
          value={sessionsError ? '—' : pendingCount}
          hint={sessionsError ? '会话数据加载失败' : '等待启动或等待输入'}
          icon={<Clock3 size={15} />}
          tone="warning"
          loading={sessionsQuery.isLoading}
          onClick={() => navigate('/sessions')}
        />
        <StatCard
          label="近 7 天完成"
          value={sessionsError ? '—' : completed7d}
          hint={sessionsError ? '会话数据加载失败' : '按完成时间统计'}
          icon={<CheckCircle2 size={15} />}
          tone="success"
          loading={sessionsQuery.isLoading}
          onClick={() => navigate('/sessions')}
        />
        <StatCard
          label="知识资产"
          value={projectsQuery.isError ? '—' : formatNumber(totalKnowledge)}
          hint={
            projectsQuery.isError
              ? '项目统计加载失败'
              : projects.length > 0
                ? `覆盖 ${projects.length} 个活跃项目`
                : '暂无项目'
          }
          icon={<BookOpen size={15} />}
          tone="info"
          loading={projectsQuery.isLoading}
          onClick={() => navigate('/knowledge')}
        />
        <StatCard
          label="待审批知识"
          value={portfolioQuery.isError ? '—' : pendingReviewTotal}
          hint={portfolioQuery.isError ? '审批数据加载失败' : '跨项目待审批知识批次'}
          icon={<FileCheck size={15} />}
          tone="warning"
          loading={portfolioQuery.isLoading}
          onClick={() => navigate('/knowledge')}
        />
        <StatCard
          label="需要关注的认知"
          value={portfolioQuery.isError ? '—' : attentionAll.length}
          hint={portfolioQuery.isError ? '认知数据加载失败' : '认知缺口、冲突或数据源异常'}
          icon={<ShieldCheck size={15} />}
          tone={attentionAll.length > 0 ? 'warning' : 'neutral'}
          loading={portfolioQuery.isLoading}
          onClick={() => navigate('/projects')}
        />
      </div>

      <section className="dash-card" aria-label="待处理事项" style={{ marginBottom: 16 }}>
        <div className="dash-card-header">
          <div className="dash-card-title-wrap">
            <h2 className="dash-card-title">待处理事项</h2>
            <p className="dash-card-subtitle">把需要你采取行动的会话、审批和认知问题聚合在一起</p>
          </div>
        </div>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(240px, 1fr))', gap: 12, padding: '0 16px 16px' }}>
          <div>
            <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 6 }}>等待输入的会话 · {waitingSessions.length}</div>
            {waitingSessions.length === 0 ? (
              <div style={{ fontSize: 12, color: 'var(--color-text-tertiary)' }}>暂无等待输入的会话</div>
            ) : (
              waitingSessions.slice(0, 4).map((session) => (
                <button
                  key={session.session_id}
                  type="button"
                  onClick={() => navigate(`/sessions/${session.session_id}`)}
                  style={taskButtonStyle}
                >
                  {getSessionTitle(session)}
                </button>
              ))
            )}
          </div>
          <div>
            <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 6 }}>待审批知识 · {pendingReviewTotal}</div>
            {pendingReviewProjects.length === 0 ? (
              <div style={{ fontSize: 12, color: 'var(--color-text-tertiary)' }}>暂无待审批知识</div>
            ) : (
              pendingReviewProjects.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => navigate(`/projects/${item.id}/knowledge/pending`)}
                  style={taskButtonStyle}
                >
                  {item.name} · {item.pending_reviews} 个批次
                </button>
              ))
            )}
          </div>
          <div>
            <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 6 }}>需要关注的认知 · {attentionAll.length}</div>
            {attentionAll.length === 0 ? (
              <div style={{ fontSize: 12, color: 'var(--color-text-tertiary)' }}>暂无需要关注的问题</div>
            ) : (
              attentionItems.map(({ item, attention }) => (
                <button
                  key={`${item.id}-${attention.kind}`}
                  type="button"
                  onClick={() => navigate(attention.action?.route ?? `/projects/${item.id}/cognition`)}
                  style={taskButtonStyle}
                >
                  {item.name} · {attention.message}
                </button>
              ))
            )}
          </div>
        </div>
      </section>

      {projects.length > 0 && (
        <section className="dash-card" aria-label="最近项目" style={{ marginBottom: 16 }}>
          <div className="dash-card-header">
            <div className="dash-card-title-wrap">
              <h2 className="dash-card-title">最近项目</h2>
              <p className="dash-card-subtitle">快速进入常用项目工作空间</p>
            </div>
            <div className="dash-card-actions">
              <button type="button" className="dash-link-btn" onClick={() => navigate('/projects')}>
                查看全部 <ChevronRight size={13} />
              </button>
            </div>
          </div>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', padding: '0 16px 16px' }}>
            {recentProjects.slice(0, 6).map((project) => (
              <button
                key={project.id}
                type="button"
                onClick={() => navigate(`/projects/${project.id}`)}
                style={{
                  display: 'inline-flex',
                  flexDirection: 'column',
                  alignItems: 'flex-start',
                  gap: 2,
                  minWidth: 170,
                  padding: '9px 12px',
                  border: '1px solid var(--color-border)',
                  borderRadius: 6,
                  background: 'var(--color-surface)',
                  cursor: 'pointer',
                  textAlign: 'left',
                }}
              >
                <span style={{ fontSize: 13, fontWeight: 600, color: 'var(--color-text-primary)' }}>{project.name}</span>
                <span style={{ fontSize: 11, color: 'var(--color-text-tertiary)', maxWidth: 220, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {project.description || '进入项目工作空间'}
                </span>
              </button>
            ))}
          </div>
        </section>
      )}

      <div className="dash-main-grid">
        {/* 核心区域：最近分析 */}
        <section className="dash-card" aria-label="最近分析">
          <div className="dash-card-header">
            <div className="dash-card-title-wrap">
              <h2 className="dash-card-title">最近分析</h2>
              <p className="dash-card-subtitle">
                继续处理进行中的任务，或查看已完成的分析报告与结果
              </p>
            </div>
            <div className="dash-card-actions">
              <button type="button" className="dash-link-btn" onClick={() => navigate('/sessions')}>
                查看全部 <ChevronRight size={13} />
              </button>
            </div>
          </div>
          <div className="dash-card-body">
            <div className="dash-filter-tabs" role="tablist" aria-label="分析状态筛选" style={{ marginBottom: 8 }}>
              {FILTER_ORDER.map((key) => (
                <button
                  key={key}
                  type="button"
                  role="tab"
                  aria-selected={filter === key}
                  className={`dash-filter-tab${filter === key ? ' active' : ''}`}
                  onClick={() => setFilter(key)}
                >
                  {SESSION_FILTER_LABELS[key]}
                  <span className="dash-filter-tab-count">{filterCounts[key]}</span>
                </button>
              ))}
            </div>

            {sessionsQuery.isLoading ? (
              <div>
                {Array.from({ length: 5 }).map((_, idx) => (
                  <div key={idx} className="dash-skeleton-row">
                    <div style={{ flex: 1, minWidth: 0 }}>
                      <span className="dash-skeleton" style={{ width: `${48 + (idx % 3) * 12}%`, height: 12, marginBottom: 7 }} />
                      <span className="dash-skeleton" style={{ width: `${24 + (idx % 2) * 8}%`, height: 9 }} />
                    </div>
                    <span className="dash-skeleton" style={{ width: 58, height: 20, borderRadius: 999 }} />
                    <span className="dash-skeleton" style={{ width: 80, height: 10 }} />
                    <span className="dash-skeleton" style={{ width: 64, height: 10 }} />
                    <span className="dash-skeleton" style={{ width: 72, height: 26, borderRadius: 6 }} />
                  </div>
                ))}
              </div>
            ) : sessionsError ? (
              <EmptyBlock
                tone="error"
                icon={<AlertCircle size={18} />}
                title="分析列表加载失败"
                description="暂时无法获取分析任务，请检查网络后重试。"
                actions={
                  <Button variant="ghost" size="small" icon={<RefreshCw size={13} />} onClick={() => void sessionsQuery.refetch()}>
                    重新加载
                  </Button>
                }
              />
            ) : sessions.length === 0 ? (
              <EmptyBlock
                icon={<Sparkles size={18} />}
                title="还没有分析任务"
                description="提交一条需求，AI 会自动完成需求理解、影响分析与风险识别，并生成结构化报告。"
                actions={
                  <Button variant="accent" size="small" icon={<Plus size={13} />} onClick={() => navigate('/analysis/new')}>
                    新建分析
                  </Button>
                }
              />
            ) : filteredSessions.length === 0 ? (
              <EmptyBlock
                icon={<Activity size={18} />}
                title={`暂无「${SESSION_FILTER_LABELS[filter]}」的分析`}
                description="可以切换其他状态查看，或新建一次需求分析。"
                actions={
                  <>
                    <Button variant="ghost" size="small" onClick={() => setFilter('all')}>
                      查看全部
                    </Button>
                    <Button variant="accent" size="small" icon={<Plus size={13} />} onClick={() => navigate('/analysis/new')}>
                      新建分析
                    </Button>
                  </>
                }
              />
            ) : (
              <>
                <div className="dash-session-table">
                  <div className="dash-session-head" aria-hidden="true">
                    <span>需求名称 / 项目</span>
                    <span>状态</span>
                    <span>进度 / 结果</span>
                    <span>更新时间</span>
                    <span style={{ textAlign: 'right' }}>操作</span>
                  </div>
                  {visibleSessions.map((session) => {
                    const cfg = getSessionStatusCfg(session.status);
                    const ts = getSessionTimestamp(session);
                    const title = getSessionTitle(session);
                    const projectName = projectMap.get(session.project_id) ?? '未知项目';
                    const progress = getSessionProgressLabel(session);
                    const timeIso = ts.iso ?? session.created_at;
                    return (
                      <div
                        key={session.session_id}
                        className="dash-session-row"
                        role="button"
                        tabIndex={0}
                        onClick={() => openSession(session)}
                        onKeyDown={(e) => {
                          if (e.target === e.currentTarget && (e.key === 'Enter' || e.key === ' ')) {
                            e.preventDefault();
                            openSession(session);
                          }
                        }}
                        title="查看会话详情"
                      >
                        <div className="dash-session-main">
                          <div className="dash-session-title" title={session.requirement_text ?? title}>
                            {title}
                          </div>
                          <div className="dash-session-project" title={projectName}>
                            <FolderKanban size={11} style={{ flexShrink: 0 }} />
                            <span>{projectName}</span>
                          </div>
                        </div>
                        <div className="dash-session-status">
                          <StatusTag color={cfg.color} bg={cfg.bg} label={cfg.label} size="small" />
                        </div>
                        <div
                          className="dash-session-progress"
                          title={progress}
                          style={
                            session.status === 'FAILED' ||
                            session.status === 'TIMEOUT' ||
                            session.status === 'ABORTED'
                              ? { color: 'var(--state-error)' }
                              : undefined
                          }
                        >
                          {progress || '—'}
                        </div>
                        <div className="dash-session-time" title={formatDateTime(timeIso)}>
                          {formatTimeAgo(timeIso)}
                        </div>
                        <div className="dash-session-actions">{renderSessionAction(session)}</div>
                      </div>
                    );
                  })}
                </div>
                <div className="dash-session-footer">
                  <span>
                    当前筛选显示 {visibleSessions.length} / {filteredSessions.length} 条
                    {filteredSessions.length > visibleSessions.length
                      ? `（最近 ${SESSION_PAGE_SIZE} 条）`
                      : ''}
                  </span>
                  {filteredSessions.length > visibleSessions.length && (
                    <button type="button" className="dash-link-btn" onClick={() => navigate('/sessions')}>
                      查看全部分析 <ArrowRight size={12} />
                    </button>
                  )}
                </div>
              </>
            )}
          </div>
        </section>

        {/* 工作动态 / 需要关注 */}
        <section className="dash-card" aria-label="工作动态">
          <div className="dash-card-header">
            <div className="dash-card-title-wrap">
              <h2 className="dash-card-title">工作动态</h2>
              <p className="dash-card-subtitle">最近发生的分析进展与知识沉淀事件</p>
            </div>
          </div>
          <div className="dash-card-body" style={{ paddingLeft: 10, paddingRight: 10 }}>
            {sessionsQuery.isLoading && recentKnowledgeQuery.isLoading ? (
              <DynamicsSkeleton rows={5} />
            ) : (
              <>
                {activityKnowledgeError && !sessionsQuery.isError && (
                  <div className="dash-section-error-banner">
                    <span>知识动态加载失败</span>
                    <button type="button" onClick={() => void recentKnowledgeQuery.refetch()}>
                      重试
                    </button>
                  </div>
                )}
                {sessionsQuery.isError && activityEvents.length > 0 && (
                  <div className="dash-section-error-banner">
                    <span>会话动态加载失败</span>
                    <button type="button" onClick={() => void sessionsQuery.refetch()}>
                      重试
                    </button>
                  </div>
                )}
                {(sessionsQuery.isError || activityKnowledgeError) && activityEvents.length === 0 ? (
                  <EmptyBlock
                    tone="error"
                    icon={<AlertCircle size={18} />}
                    title="动态加载失败"
                    description="暂时无法获取工作动态，请稍后重试。"
                    actions={
                      <Button
                        variant="ghost"
                        size="small"
                        icon={<RefreshCw size={13} />}
                        onClick={() => {
                          void sessionsQuery.refetch();
                          void recentKnowledgeQuery.refetch();
                        }}
                      >
                        重新加载
                      </Button>
                    }
                  />
                ) : activityEvents.length === 0 ? (
                  <EmptyBlock
                    icon={<Activity size={18} />}
                    title="暂无工作动态"
                    description="新建一次需求分析后，任务状态变化和知识沉淀会实时出现在这里。"
                    actions={
                      <Button variant="accent" size="small" icon={<Plus size={13} />} onClick={() => navigate('/analysis/new')}>
                        新建分析
                      </Button>
                    }
                  />
                ) : (
                  <div className="dash-dynamics-list">
                    {activityEvents.map((event) => (
                      <button
                        key={event.key}
                        type="button"
                        className="dash-dynamic-item"
                        onClick={() => navigate(event.to)}
                      >
                        <span className={`dash-dynamic-icon tone-${event.tone}`}>{event.icon}</span>
                        <span className="dash-dynamic-main">
                          <span className="dash-dynamic-head">
                            <span className="dash-dynamic-type">{event.label}</span>
                          </span>
                          <span className="dash-dynamic-desc" title={event.title}>
                            {event.title}
                          </span>
                          <span className="dash-dynamic-meta">
                            {event.projectName && <span>{event.projectName}</span>}
                            {event.typeLabel && <span>{event.typeLabel}</span>}
                            {event.projectName && <span className="dot" />}
                            <span title={formatDateTime(event.timestamp)}>
                              {formatTimeAgo(event.timestamp)}
                            </span>
                          </span>
                        </span>
                      </button>
                    ))}
                  </div>
                )}
              </>
            )}
          </div>
        </section>
      </div>

      <div className="dash-bottom-grid">
        {/* 最近知识更新 */}
        <section className="dash-card" aria-label="最近知识更新">
          <div className="dash-card-header">
            <div className="dash-card-title-wrap">
              <h2 className="dash-card-title">最近知识更新</h2>
              <p className="dash-card-subtitle">
                AI 分析后沉淀到项目知识库的最新需求、决策、约束与风险
              </p>
            </div>
            <div className="dash-card-actions">
              <button type="button" className="dash-link-btn" onClick={() => navigate('/knowledge')}>
                知识库 <ArrowRight size={12} />
              </button>
            </div>
          </div>
          <div className="dash-card-body" style={{ paddingLeft: 12, paddingRight: 12 }}>
            {recentKnowledgeQuery.isLoading ? (
              <SkeletonRows rows={5} />
            ) : knowledgeError ? (
              <EmptyBlock
                tone="error"
                icon={<AlertCircle size={18} />}
                title="知识更新加载失败"
                description="暂时无法获取最近知识沉淀，请稍后重试。"
                actions={
                  <Button variant="ghost" size="small" icon={<RefreshCw size={13} />} onClick={() => void recentKnowledgeQuery.refetch()}>
                    重新加载
                  </Button>
                }
              />
            ) : recentKnowledge.length === 0 ? (
              <EmptyBlock
                icon={<BookOpen size={18} />}
                title="暂无知识沉淀"
                description="完成一次分析并审批通过后，需求、决策与风险等知识会沉淀到这里。"
                actions={
                  <>
                    <Button variant="accent" size="small" icon={<Plus size={13} />} onClick={() => navigate('/analysis/new')}>
                      新建分析
                    </Button>
                    <Button variant="ghost" size="small" onClick={() => navigate('/knowledge')}>
                      查看知识库
                    </Button>
                  </>
                }
              />
            ) : (
              <div className="dash-knowledge-list">
                {recentKnowledge.slice(0, KNOWLEDGE_DISPLAY_LIMIT).map((item: RecentKnowledgeItem) => {
                  const type = item.knowledge_type;
                  const color = getKnowledgeTypeColor(type);
                  const label = getKnowledgeTypeLabel(type);
                  const title = getKnowledgeRecentTitle(item);
                  const projectName = item.project_id
                    ? projectMap.get(item.project_id) ?? '未知项目'
                    : '未归属项目';
                  const target = item.project_id
                    ? `/projects/${item.project_id}/knowledge/assets?node=${item.id}`
                    : '/knowledge';
                  return (
                    <button
                      key={item.id}
                      type="button"
                      className="dash-knowledge-item"
                      onClick={() => navigate(target)}
                      title="查看知识详情"
                    >
                      <span
                        className="dash-knowledge-icon"
                        style={{ background: `${color}14`, color }}
                      >
                        {KNOWLEDGE_ICONS[type] ?? <BookOpen size={14} />}
                      </span>
                      <span className="dash-knowledge-main">
                        <span className="dash-knowledge-title" title={title}>
                          {title}
                        </span>
                        <span className="dash-knowledge-meta">
                          <span className="type-label" style={{ color }}>
                            {label}
                          </span>
                          <span>·</span>
                          <span className="project-name" title={projectName}>
                            {projectName}
                          </span>
                          <span>·</span>
                          <span title={formatDateTime(item.updated_at)}>
                            {formatTimeAgo(item.updated_at)}
                          </span>
                        </span>
                      </span>
                      <ChevronRight size={14} className="dash-knowledge-arrow" />
                    </button>
                  );
                })}
              </div>
            )}
          </div>
        </section>

        {/* 热门领域 */}
        <section className="dash-card" aria-label="热门领域">
          <div className="dash-card-header">
            <div className="dash-card-title-wrap">
              <h2 className="dash-card-title">热门领域</h2>
              <p className="dash-card-subtitle">按知识标签统计的领域分布</p>
            </div>
          </div>
          <div className="dash-card-body" style={{ paddingLeft: 12, paddingRight: 12 }}>
            {hotTopicsQuery.isLoading ? (
              <TopicsSkeleton />
            ) : hotTopicsQuery.isError ? (
              <EmptyBlock
                tone="error"
                icon={<AlertCircle size={18} />}
                title="热门领域加载失败"
                description="暂时无法获取领域分布，请稍后重试。"
                actions={
                  <Button variant="ghost" size="small" icon={<RefreshCw size={13} />} onClick={() => void hotTopicsQuery.refetch()}>
                    重新加载
                  </Button>
                }
              />
            ) : hotTopics.length === 0 ? (
              <EmptyBlock
                icon={<Layers size={18} />}
                title="暂无热门领域"
                description="知识库积累内容后，这里会展示标签领域的资产分布。"
                actions={
                  <Button variant="ghost" size="small" onClick={() => navigate('/knowledge')}>
                    查看知识库
                  </Button>
                }
              />
            ) : (
              <div className="dash-topic-list">
                {hotTopics.slice(0, TOPIC_DISPLAY_LIMIT).map((topic: HotTopic) => {
                  const label = formatTopicLabel(topic.topic);
                  const pct = Math.max(6, Math.round((topic.count / maxTopicCount) * 100));
                  return (
                    <button
                      key={topic.topic}
                      type="button"
                      className="dash-topic-item"
                      onClick={() => navigate('/knowledge')}
                      title={`前往知识库查看「${label}」相关领域`}
                    >
                      <span className="dash-topic-head">
                        <span className="dash-topic-name">{label}</span>
                        <span className="dash-topic-count">{formatNumber(topic.count)} 条</span>
                      </span>
                      <span className="dash-topic-track">
                        <span className="dash-topic-fill" style={{ width: `${pct}%` }} />
                      </span>
                    </button>
                  );
                })}
              </div>
            )}
          </div>
        </section>
      </div>
    </div>
  );
}

const taskButtonStyle: React.CSSProperties = {
  display: 'block',
  width: '100%',
  padding: '6px 0',
  border: 'none',
  borderBottom: '1px solid var(--color-divider)',
  background: 'transparent',
  textAlign: 'left',
  color: 'var(--color-text-secondary)',
  fontSize: 12,
  cursor: 'pointer',
  overflow: 'hidden',
  textOverflow: 'ellipsis',
  whiteSpace: 'nowrap',
};
