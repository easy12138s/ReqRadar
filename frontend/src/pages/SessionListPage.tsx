import { useEffect, useMemo, useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Select, Table } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { Activity, ClipboardCheck, Plus, RefreshCw, Search } from 'lucide-react';
import { listSessions } from '@/api/sessions';
import { listProjects } from '@/api/projects';
import { sessionStatusConfig } from '@/constants/statusMappings';
import type { SessionResponse, SessionStatus } from '@/types';
import { formatDateTime, formatTimeAgo, sanitizeDisplayText } from '@/utils/format';
import { matchesSessionFilter } from '@/utils/dashboard';
import { usePermission } from '@/hooks/usePermission';
import { useAnalysisScope } from '@/context/AnalysisContext';
import { analysisPaths, globalAnalysisScope } from '@/utils/analysisContext';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';
import StatusBadge from '@/components/ui/StatusBadge';
import EmptyState from '@/components/ui/EmptyState';
import ErrorState from '@/components/ui/ErrorState';
import Skeleton from '@/components/ui/Skeleton';

const FILTER_MAP: Record<string, string> = {
  active: 'active',
  pending: 'pending',
  completed: 'completed',
  error: 'error',
};

export default function SessionListPage() {
  const navigate = useNavigate();
  const scope = useAnalysisScope();
  const isProjectScope = scope.kind === 'project';
  const [searchParams, setSearchParams] = useSearchParams();
  const projectId = isProjectScope ? scope.projectId : (searchParams.get('projectId') ?? '');
  const paths = analysisPaths(isProjectScope ? scope : globalAnalysisScope());
  const newPath = isProjectScope ? paths.new : (projectId ? `${paths.new}?projectId=${projectId}` : paths.new);
  const perm = usePermission(projectId || undefined);
  const filterParam = searchParams.get('filter') ?? '';
  const statusParam = (searchParams.get('status') ?? '') as SessionStatus | '';
  const qParam = searchParams.get('q') ?? '';
  const page = Math.max(1, Number.parseInt(searchParams.get('page') ?? '1', 10) || 1);
  const [searchInput, setSearchInput] = useState(qParam);
  const [debounced, setDebounced] = useState(qParam);
  const [statusFilter, setStatusFilter] = useState<SessionStatus | ''>(statusParam);

  useEffect(() => { setSearchInput(qParam); }, [qParam]);
  useEffect(() => { setStatusFilter(statusParam); }, [statusParam]);
  useEffect(() => {
    const timer = window.setTimeout(() => setDebounced(searchInput.trim()), 300);
    return () => window.clearTimeout(timer);
  }, [searchInput]);

  useEffect(() => {
    const next = new URLSearchParams(searchParams);
    if (debounced) next.set('q', debounced); else next.delete('q');
    if (debounced !== qParam) next.delete('page');
    if (next.toString() !== searchParams.toString()) setSearchParams(next, { replace: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [debounced]);

  const projectsQuery = useQuery({ queryKey: ['projects'], queryFn: () => listProjects({ limit: 100 }), retry: false });
  const projects = projectsQuery.data?.items ?? [];

  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ['sessions', isProjectScope ? 'project' : 'global', projectId],
    queryFn: () => listSessions({ limit: 100, project_id: projectId || undefined }),
    enabled: isProjectScope ? !!projectId : true,
  });

  const allSessions = useMemo(() => data?.sessions ?? [], [data]);
  const filteredSessions = useMemo(() => {
    const keyword = qParam.trim().toLowerCase();
    return allSessions.filter((s) => {
      if (statusFilter && s.status !== statusFilter) return false;
      if (filterParam && FILTER_MAP[filterParam] && !matchesSessionFilter(s, filterParam as 'active' | 'pending' | 'completed' | 'error')) return false;
      if (keyword && !`${s.session_id} ${s.requirement_text ?? ''}`.toLowerCase().includes(keyword)) return false;
      return true;
    });
  }, [allSessions, qParam, statusFilter, filterParam]);
  const totalPages = Math.max(1, Math.ceil(filteredSessions.length / 20));
  const safePage = Math.min(page, totalPages);
  const paged = filteredSessions.slice((safePage - 1) * 20, safePage * 20);

  const updateParams = (updates: Record<string, string>) => {
    const next = new URLSearchParams(searchParams);
    Object.entries(updates).forEach(([k, v]) => { if (v) next.set(k, v); else next.delete(k); });
    setSearchParams(next, { replace: true });
  };

  const projectSelect = (
    <Select
      showSearch
      optionFilterProp="label"
      placeholder="请选择项目"
      value={projectId || undefined}
      style={{ minWidth: 240 }}
      aria-label="选择项目"
      options={projects.map((p) => ({ value: p.id, label: p.name }))}
      notFoundContent={projectsQuery.isLoading ? '加载中…' : '暂无项目'}
      onChange={(value: string) => {
        const next = new URLSearchParams();
        next.set('projectId', value);
        setSearchParams(next, { replace: true });
      }}
    />
  );

  const columns: ColumnsType<SessionResponse> = [
    ...(!isProjectScope ? [{
      title: '项目',
      dataIndex: 'project_id',
      key: 'project_id',
      width: 150,
      render: (pid: string) => <span className="rr-truncate" style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)' }}>{projects.find((p) => p.id === pid)?.name ?? pid.slice(0, 8)}</span>,
    } as ColumnsType<SessionResponse>[number]] : []),
    {
      title: '需求摘要',
      dataIndex: 'requirement_text',
      key: 'requirement_text',
      render: (text: string | null, record) => (
        <Link to={paths.detail(record.session_id)} className="rr-clamp-2" style={{ color: 'var(--color-text-primary)', fontWeight: 500, lineHeight: 1.5 }} title={sanitizeDisplayText(text)}>
          {sanitizeDisplayText(text) || '未命名会话'}
        </Link>
      ),
    },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      width: 104,
      render: (status: SessionStatus) => {
        const cfg = sessionStatusConfig[status];
        return <StatusBadge label={cfg?.label ?? status} tone={cfg?.tone ?? 'neutral'} size="small" />;
      },
    },
    {
      title: '推理步骤',
      dataIndex: 'total_reasoning_steps',
      key: 'total_reasoning_steps',
      width: 96,
      render: (n: number) => <span className="mono">{n}</span>,
    },
    {
      title: '检查点版本',
      dataIndex: 'last_checkpoint_version',
      key: 'last_checkpoint_version',
      width: 108,
      render: (v: number) => <span className="mono">v{v}</span>,
    },
    {
      title: '创建时间',
      dataIndex: 'created_at',
      key: 'created_at',
      width: 136,
      render: (t: string) => <span title={formatDateTime(t)} style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>{formatTimeAgo(t)}</span>,
    },
    {
      title: '操作',
      key: 'action',
      width: 96,
      render: (_: unknown, record) => (
        <Button variant="ghost" size="small" onClick={() => navigate(paths.detail(record.session_id))}>查看</Button>
      ),
    },
  ];

  return (
    <div className="rr-page rr-page--workspace">
      <PageHeader
        title={isProjectScope ? '变更分析' : '分析中心'}
        subtitle={isProjectScope ? '当前项目的变更分析任务；新建分析自动绑定当前项目，需求输入限定在当前项目。' : '跨项目查看与分析变更任务；可按项目筛选，点击详情保持全局分析上下文。'}
        actions={
          <>
            {!isProjectScope && projectSelect}
            {isProjectScope && (
              <Link to={`/projects/${scope.projectId}/evaluation`}><Button variant="secondary" icon={<ClipboardCheck size={14} />}>评测与验证</Button></Link>
            )}
            {projectId && perm.canWrite && (
              <Button variant="primary" icon={<Plus size={14} />} onClick={() => navigate(newPath)}>新建分析</Button>
            )}
          </>
        }
      />

      <div className="rr-filter-bar">
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
              <div style={{ position: 'relative', flex: '1 1 260px', maxWidth: 420 }}>
                <Search size={15} style={{ position: 'absolute', left: 10, top: '50%', transform: 'translateY(-50%)', color: 'var(--color-text-tertiary)', pointerEvents: 'none' }} />
                <input
                  type="search"
                  aria-label="搜索需求摘要"
                  placeholder="搜索需求摘要…"
                  value={searchInput}
                  onChange={(e) => setSearchInput(e.target.value)}
                  className="knowledge-input"
                  style={{ width: '100%', paddingLeft: 32 }}
                />
              </div>
              <select
                className="knowledge-select"
                aria-label="会话状态"
                value={statusFilter}
                onChange={(e) => {
                  const value = e.target.value as SessionStatus | '';
                  setStatusFilter(value);
                  updateParams({ status: value, filter: '', page: '' });
                }}
              >
                <option value="">全部状态</option>
                {(Object.entries(sessionStatusConfig) as [SessionStatus, { label: string }][]).map(([key, cfg]) => (
                  <option key={key} value={key}>{cfg.label}</option>
                ))}
              </select>
              {(statusFilter || filterParam || qParam) && (
                <Button variant="secondary" size="sm" icon={<RefreshCw size={13} />} onClick={() => { setSearchInput(''); setStatusFilter(''); const next = new URLSearchParams(searchParams); ['q', 'status', 'filter', 'page'].forEach((k) => next.delete(k)); setSearchParams(next, { replace: true }); }}>清除筛选</Button>
              )}
              <span className="rr-muted" style={{ marginLeft: 'auto' }}>共 {filteredSessions.length} 条</span>
            </div>
          </div>

          <div className="rr-panel rr-panel--flush">
            {isLoading ? (
              <div style={{ padding: 16 }}><Skeleton variant="table" rows={6} /></div>
            ) : isError ? (
              <ErrorState title="分析列表加载失败" description="暂时无法获取会话列表，请稍后重试。" onRetry={() => void refetch()} />
            ) : filteredSessions.length === 0 ? (
              <EmptyState
                icon={<Activity size={22} />}
                title={allSessions.length === 0 ? '暂无分析会话' : '没有符合筛选条件的会话'}
                description={allSessions.length === 0 ? '选择需求输入后，ReqRadar 会生成分析过程、报告与证据。' : '可清除筛选查看全部会话。'}
                actions={projectId && perm.canWrite && allSessions.length === 0 ? <Button variant="secondary" icon={<Plus size={14} />} onClick={() => navigate(newPath)}>新建分析</Button> : undefined}
              />
            ) : (
              <Table<SessionResponse>
                dataSource={paged}
                columns={columns}
                rowKey="session_id"
                size="small"
                scroll={{ x: 760 }}
                pagination={{
                  pageSize: 20,
                  current: safePage,
                  total: filteredSessions.length,
                  showSizeChanger: false,
                  onChange: (p) => updateParams({ page: p > 1 ? String(p) : '' }),
                  showTotal: (total) => `共 ${total} 条`,
                }}
              />
            )}
          </div>
    </div>
  );
}
