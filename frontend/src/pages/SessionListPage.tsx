import { useEffect, useMemo, useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { keepPreviousData, useQueries, useQuery } from '@tanstack/react-query';
import { Select, Table } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { Activity, ClipboardCheck, Plus, RefreshCw, Search } from 'lucide-react';
import { listAnalysisSessions, type AnalysisSession } from '@/api/analysis';
import { listProjects } from '@/api/projects';
import {
  ANALYSIS_SESSION_LIFECYCLE_OPTIONS,
  qualityStatusMeta,
  runStatusMeta,
  runTypeLabel,
  sessionLifecycleMeta,
  sessionTitleText,
} from '@/constants/analysisLabels';
import { formatDateTime, formatTimeAgo, sanitizeDisplayText } from '@/utils/format';
import { usePermission } from '@/hooks/usePermission';
import { useAuth } from '@/context/AuthContext';
import { hasAnyProjectWrite } from '@/utils/projectCapabilities';
import { analysisPaths } from '@/utils/analysisContext';
import Button from '@/components/ui/Button';
import StatusBadge from '@/components/ui/StatusBadge';
import EmptyState from '@/components/ui/EmptyState';
import ErrorState from '@/components/ui/ErrorState';
import Skeleton from '@/components/ui/Skeleton';

const PAGE_SIZE = 20;
const TAB_VALUES = [
  { value: '', label: '全部' },
  { value: 'ACTIVE', label: '开放中' },
  { value: 'REVIEWABLE', label: '可审阅' },
  { value: 'NEEDS_ATTENTION', label: '需关注' },
  { value: 'COMPLETED', label: '已完成' },
];

export default function SessionListPage() {
  const navigate = useNavigate();
  const { user } = useAuth();
  const [searchParams, setSearchParams] = useSearchParams();
  const projectId = searchParams.get('projectId') ?? '';
  const paths = analysisPaths;
  const newPath = projectId ? `${paths.new}?projectId=${projectId}` : paths.new;
  const perm = usePermission(projectId || undefined);
  const canCreate = projectId
    ? perm.canWrite
    : perm.isGlobalAdmin || hasAnyProjectWrite(user);

  // 兼容旧链接 ?filter=active/completed
  const legacyFilterMap: Record<string, string> = { active: 'ACTIVE', pending: 'REVIEWABLE', completed: 'COMPLETED', error: 'NEEDS_ATTENTION' };
  const legacyFilter = searchParams.get('filter') ?? '';
  const statusParam = searchParams.get('status') ?? legacyFilterMap[legacyFilter] ?? '';
  const qParam = searchParams.get('q') ?? '';
  const page = Math.max(1, Number.parseInt(searchParams.get('page') ?? '1', 10) || 1);

  const [searchInput, setSearchInput] = useState(qParam);
  const [debounced, setDebounced] = useState(qParam);

  useEffect(() => { setSearchInput(qParam); }, [qParam]);
  useEffect(() => {
    const timer = window.setTimeout(() => setDebounced(searchInput.trim()), 300);
    return () => window.clearTimeout(timer);
  }, [searchInput]);

  useEffect(() => {
    if (debounced === qParam) return;
    const next = new URLSearchParams(searchParams);
    if (debounced) next.set('q', debounced); else next.delete('q');
    next.delete('page');
    setSearchParams(next, { replace: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [debounced]);

  const projectsQuery = useQuery({ queryKey: ['projects'], queryFn: () => listProjects({ limit: 100 }), retry: false });
  const projects = useMemo(() => projectsQuery.data?.items ?? [], [projectsQuery.data]);

  const { data, isLoading, isError, refetch, isFetching } = useQuery({
    queryKey: ['sessions', 'global', projectId, statusParam, qParam, page],
    queryFn: () => listAnalysisSessions({
      limit: PAGE_SIZE,
      offset: (page - 1) * PAGE_SIZE,
      project_id: projectId || undefined,
      status: statusParam || undefined,
      q: qParam || undefined,
    }),
    placeholderData: keepPreviousData,
  });

  const countQueries = useQueries({
    queries: TAB_VALUES.map((tab) => ({
      queryKey: ['analysis-session-count', projectId, tab.value],
      queryFn: () => listAnalysisSessions({ limit: 1, project_id: projectId || undefined, status: tab.value || undefined }),
      staleTime: 15_000,
      refetchInterval: 15_000,
    })),
  });

  const rows = useMemo(() => data?.sessions ?? [], [data]);
  const total = data?.total ?? rows.length;

  const updateParams = (updates: Record<string, string>) => {
    const next = new URLSearchParams(searchParams);
    next.delete('filter');
    Object.entries(updates).forEach(([k, v]) => { if (v) next.set(k, v); else next.delete(k); });
    setSearchParams(next, { replace: true });
  };

  const columns: ColumnsType<AnalysisSession> = [
    {
      title: '会话与需求摘要',
      dataIndex: 'title',
      key: 'title',
      render: (_: unknown, record) => {
        const title = sessionTitleText(record);
        const snap = record.input_snapshot ?? {};
        const raw = String(record.requirement_text || snap.requirement_text || snap.analysis_focus || '').trim();
        const firstLine = raw.split('\n').map((s) => s.trim()).find(Boolean) || '';
        const sub = firstLine && firstLine !== title ? firstLine : '';
        return (
          <div style={{ minWidth: 200 }}>
            <Link to={paths.detail(record.session_id)} style={{ color: '#18181B', fontWeight: 600, fontSize: 14, lineHeight: 1.45, display: 'block' }} title={title}>
              {sanitizeDisplayText(title, 52)}
            </Link>
            {sub && (
              <div className="rr-truncate rr-muted" style={{ fontSize: 12, marginTop: 2, maxWidth: 460 }} title={sub}>
                {sanitizeDisplayText(sub, 80)}
              </div>
            )}
          </div>
        );
      },
    },
    {
      title: '项目',
      dataIndex: 'project_id',
      key: 'project_id',
      width: 136,
      render: (pid: string) => (
        <span className="rr-truncate" style={{ display: 'inline-block', maxWidth: 120, fontSize: 13, color: '#3F3F46' }} title={projects.find((p) => p.id === pid)?.name ?? pid}>
          {projects.find((p) => p.id === pid)?.name ?? `${pid.slice(0, 8)}…`}
        </span>
      ),
    },
    {
      title: '生命周期',
      dataIndex: 'status',
      key: 'status',
      width: 102,
      render: (status: string) => {
        const cfg = sessionLifecycleMeta(status);
        return <StatusBadge label={cfg.label} tone={cfg.tone} size="small" />;
      },
    },
    {
      title: '最新 Run',
      key: 'latest_run',
      width: 172,
      render: (_: unknown, r) => {
        const lr = r.latest_run;
        if (!lr) return <span className="rr-muted" style={{ fontSize: 12 }}>尚未运行</span>;
        const meta = runStatusMeta(lr.status);
        return (
          <div>
            <StatusBadge label={meta.label} tone={meta.tone} dot={lr.status === 'RUNNING'} size="small" />
            <div style={{ fontSize: 11, color: '#71717A', marginTop: 3 }}>{runTypeLabel(lr.run_type)} · 轮 {lr.rounds_used ?? 0}</div>
          </div>
        );
      },
    },
    {
      title: '产物与质量',
      key: 'report_summary',
      width: 172,
      render: (_: unknown, r) => {
        const rep = r.report_summary;
        if (!rep || rep.revision_no == null) return <span className="rr-muted" style={{ fontSize: 12 }}>暂无产物</span>;
        const qm = qualityStatusMeta(rep.quality_status ?? undefined);
        return (
          <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
            <strong style={{ fontSize: 12, fontWeight: 600 }}>{rep.artifact_type === 'PLAN' ? 'Plan' : 'Report'} v{rep.revision_no}</strong>
            <StatusBadge label={qm.label} tone={qm.tone} size="small" />
          </div>
        );
      },
    },
    {
      title: '更新时间',
      dataIndex: 'updated_at',
      key: 'updated_at',
      width: 124,
      render: (t: string, r) => <span title={formatDateTime(t || r.created_at)} style={{ fontSize: 12, color: '#71717A' }}>{formatTimeAgo(t || r.created_at)}</span>,
    },
    {
      title: '操作',
      key: 'action',
      width: 88,
      render: (_: unknown, record) => (
        <Link to={paths.detail(record.session_id)} style={{ fontSize: 13 }}>{record.status === 'COMPLETED' ? '查看报告' : '打开'}</Link>
      ),
    },
  ];

  const activeTab = TAB_VALUES.some((t) => t.value === statusParam) ? statusParam : '';
  const hasFilter = !!(statusParam || projectId || qParam);

  return (
    <div className="rr-page rr-page--workspace">
      <div style={{ display: 'flex', alignItems: 'flex-end', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap' }}>
        <div>
          <h1 style={{ margin: 0, fontSize: 20, fontWeight: 600, color: '#18181B' }}>分析中心</h1>
          <p className="rr-muted" style={{ margin: '3px 0 0', fontSize: 13 }}>跨项目跟踪分析会话、最新运行与报告质量状态</p>
        </div>
        {canCreate && (
          <Button variant="primary" icon={<Plus size={15} />} onClick={() => navigate(newPath)}>新建分析</Button>
        )}
      </div>

      <div className="list-tabs" role="tablist" aria-label="会话生命周期快捷筛选">
        {TAB_VALUES.map((tab, idx) => {
          const active = activeTab === tab.value;
          const countData = countQueries[idx]?.data;
          const count = countData ? (countData.total ?? countData.sessions?.length ?? 0) : undefined;
          return (
            <button
              key={tab.value}
              type="button"
              role="tab"
              aria-selected={active}
              className={`list-tab${active ? ' active' : ''}`}
              onClick={() => updateParams({ status: tab.value, page: '' })}
            >
              {tab.label}
              {count !== undefined && <span className="list-tab-count">{count}</span>}
            </button>
          );
        })}
      </div>

      <div className="rr-filter-bar" style={{ padding: '10px 12px', flexDirection: 'row', alignItems: 'center', flexWrap: 'wrap', gap: 10 }}>
        <div style={{ position: 'relative', flex: '1 1 260px', maxWidth: 400 }}>
          <Search size={15} style={{ position: 'absolute', left: 10, top: '50%', transform: 'translateY(-50%)', color: 'var(--color-text-tertiary)', pointerEvents: 'none' }} />
          <input
            type="search"
            aria-label="搜索会话"
            placeholder="搜索标题、需求正文…"
            value={searchInput}
            onChange={(e) => setSearchInput(e.target.value)}
            className="knowledge-input"
            style={{ width: '100%', paddingLeft: 32, height: 32 }}
          />
        </div>
        <Select
          allowClear
          showSearch
          optionFilterProp="label"
          placeholder="全部项目"
          aria-label="选择项目"
          value={projectId || undefined}
          style={{ minWidth: 200, height: 32 }}
          options={projects.map((p) => ({ value: p.id, label: p.name }))}
          notFoundContent={projectsQuery.isLoading ? '加载中…' : '暂无项目'}
          onChange={(value?: string) => {
            updateParams({ projectId: value || '', page: '' });
          }}
        />
        <select
          className="rr-select"
          aria-label="会话状态"
          value={statusParam}
          onChange={(e) => updateParams({ status: e.target.value, page: '' })}
        >
          {ANALYSIS_SESSION_LIFECYCLE_OPTIONS.map((o) => (
            <option key={o.value} value={o.value}>{o.label}</option>
          ))}
        </select>
        {hasFilter && (
          <Button variant="ghost" size="sm" icon={<RefreshCw size={13} />} onClick={() => { setSearchInput(''); setSearchParams(projectId ? { projectId } : {}, { replace: true }); }}>
            清除筛选
          </Button>
        )}
        <span className="rr-muted" style={{ fontSize: 12 }}>{isFetching && !isLoading ? '刷新中… · ' : ''}共 {total} 条</span>
        {projectId && perm.canView && (
          <div style={{ marginLeft: 'auto' }}>
            <Link to={`/projects/${projectId}/evaluation`}><Button variant="ghost" size="sm" icon={<ClipboardCheck size={13} />}>评测与验证</Button></Link>
          </div>
        )}
      </div>

      <div className="rr-panel rr-panel--flush">
        {isLoading ? (
          <div style={{ padding: 16 }}><Skeleton variant="table" rows={6} /></div>
        ) : isError ? (
          <ErrorState title="分析列表加载失败" description="暂时无法获取会话列表，请稍后重试。" onRetry={() => void refetch()} />
        ) : rows.length === 0 ? (
          <EmptyState
            icon={<Activity size={22} />}
            title={total === 0 && !hasFilter ? '暂无分析会话' : '没有符合筛选条件的会话'}
            description={total === 0 && !hasFilter ? '选择需求输入后，ReqRadar 会生成分析报告与证据链。' : '可清除筛选条件查看全部会话。'}
            actions={canCreate && total === 0 && !hasFilter ? <Button variant="primary" icon={<Plus size={14} />} onClick={() => navigate(newPath)}>新建分析</Button> : undefined}
          />
        ) : (
          <Table<AnalysisSession>
            dataSource={rows}
            columns={columns}
            rowKey="session_id"
            size="middle"
            scroll={{ x: 980 }}
            pagination={{
              pageSize: PAGE_SIZE,
              current: page,
              total,
              showSizeChanger: false,
              onChange: (p) => updateParams({ page: p > 1 ? String(p) : '' }),
              showTotal: (t) => `共 ${t} 条`,
            }}
          />
        )}
      </div>
    </div>
  );
}
