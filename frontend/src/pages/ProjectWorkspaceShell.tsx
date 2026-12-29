import { useState } from 'react';
import { NavLink, Outlet, useLocation, useNavigate, useParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Dropdown, message } from 'antd';
import { Copy, MoreHorizontal, Settings, Trash2, ClipboardCheck } from 'lucide-react';
import { deleteProject, getProject, listProjects } from '@/api/projects';
import { getCognition } from '@/api/cognition';
import { getKnowledgeOverview } from '@/api/knowledge';
import { usePermission } from '@/hooks/usePermission';
import { extractErrorMessage } from '@/utils/errors';
import { formatDateTime } from '@/utils/format';
import { projectStatusLabel, sourceTypeLabel } from '@/utils/routes';
import { indexStatusConfig } from '@/constants/statusMappings';
import StatusBadge from '@/components/ui/StatusBadge';
import ConfirmDialog from '@/components/ui/ConfirmDialog';
import IconButton from '@/components/ui/IconButton';

const NAV_ITEMS = [
  { to: '', label: '总览', title: '项目总体概览与最近分析', end: true, match: (p: string, base: string) => p === base || p === `${base}/` },
  {
    to: 'cognition',
    label: '项目认知',
    title: '系统对项目结构、模块关系与演进的理解视图',
    match: (p: string, base: string) => p.startsWith(`${base}/cognition`),
  },
  { to: 'analysis', label: '分析', title: '需求影响分析会话与报告', match: (p: string, base: string) => p.startsWith(`${base}/analysis`) },
  {
    to: 'knowledge',
    label: '知识库',
    title: '经审批沉淀的知识资产、待审队列、变更记录与质量治理',
    match: (p: string, base: string) => p.startsWith(`${base}/knowledge`),
  },
  { to: 'sources', label: '数据源', title: '代码仓库、上传目录与索引构建', match: (p: string, base: string) => p.startsWith(`${base}/sources`) },
];

export default function ProjectWorkspaceShell() {
  const { projectId = '' } = useParams<{ projectId: string }>();
  const navigate = useNavigate();
  const location = useLocation();
  const queryClient = useQueryClient();
  const perm = usePermission(projectId);
  const [deleteOpen, setDeleteOpen] = useState(false);

  const { data: project } = useQuery({
    queryKey: ['project', projectId],
    queryFn: () => getProject(projectId),
    enabled: !!projectId,
    staleTime: 60_000,
  });
  const { data: projectsData } = useQuery({
    queryKey: ['projects', 'workspace-switcher'],
    queryFn: () => listProjects({ limit: 100 }),
    staleTime: 60_000,
  });
  const { data: cognition } = useQuery({
    queryKey: ['project-cognition', projectId],
    queryFn: () => getCognition(projectId),
    enabled: !!projectId,
    staleTime: 30_000,
    retry: false,
  });
  const { data: knowledge } = useQuery({
    queryKey: ['knowledge-overview', projectId],
    queryFn: () => getKnowledgeOverview(projectId),
    enabled: !!projectId,
    staleTime: 30_000,
    retry: false,
  });
  const deleteMutation = useMutation({
    mutationFn: () => deleteProject(projectId),
    onSuccess: () => {
      message.success('项目已删除');
      void queryClient.invalidateQueries({ queryKey: ['projects-portfolio'] });
      navigate('/projects');
    },
    onError: (err) => message.error(extractErrorMessage(err, '删除项目失败')),
  });

  const projects = projectsData?.items ?? [];
  const base = `/projects/${projectId}`;
  const status = project?.status ?? '';
  const latestSource = cognition?.sources?.[0];
  const pendingCount = knowledge?.pending?.batches ?? 0;
  const attentionCount = cognition?.attention?.length ?? 0;
  const sectionHint = location.pathname.startsWith(`${base}/cognition`)
    ? '项目认知：从代码与需求中提炼的项目结构、模块关系与演进视图。'
    : location.pathname.startsWith(`${base}/knowledge`)
      ? '知识库：经审批沉淀、可检索复用的知识资产，以及待审、变更与质量治理。'
      : '';

  const switchProject = (nextId: string) => {
    if (!nextId || nextId === projectId) return;
    const suffix = location.pathname.startsWith(`${base}/`) ? location.pathname.slice(base.length) : '';
    const allowed = ['/cognition', '/analysis', '/knowledge', '/sources', '/evaluation', '/settings/general'];
    const keep = allowed.some((prefix) => suffix.startsWith(prefix)) ? suffix : '';
    navigate(`/projects/${nextId}${keep}${location.search}${location.hash}`);
  };

  const moreItems = [
    ...(perm.canManage
      ? [
          {
            key: 'evaluation',
            icon: <ClipboardCheck size={14} />,
            label: '评测与验证',
            onClick: () => navigate(`${base}/evaluation`),
          },
        ]
      : []),
    {
      key: 'copy',
      icon: <Copy size={14} />,
      label: '复制项目链接',
      onClick: () => {
        const url = `${window.location.origin}${import.meta.env.BASE_URL}projects/${projectId}`;
        void navigator.clipboard?.writeText(url);
        message.success('项目链接已复制');
      },
    },
    ...(perm.canManage
      ? [
          { type: 'divider' as const },
          {
            key: 'delete',
            danger: true,
            icon: <Trash2 size={14} />,
            label: '删除项目',
            onClick: () => setDeleteOpen(true),
          },
        ]
      : []),
  ];

  return (
    <div>
      <div className="project-shell-sticky">
        <div className="project-header-row">
          <div style={{ minWidth: 0, flex: 1 }}>
            <div className="project-title-line">
              <h1 title={project?.name}>{project?.name ?? '项目工作空间'}</h1>
              <StatusBadge label={projectStatusLabel(status)} tone={status === 'ready' ? 'success' : status === 'failed' || status === 'error' ? 'error' : status === 'indexing' ? 'accent' : status === 'stale' ? 'warning' : 'neutral'} dot />
              <span className="rr-muted">{sourceTypeLabel(project?.source_type)}</span>
            </div>
            <div className="project-subline">
              {project?.description && <span title={project.description} className="rr-truncate" style={{ maxWidth: 420 }}>{project.description}</span>}
              {project?.description && <span>·</span>}
              <span>{cognition ? `${cognition.sources.length} 个数据源` : '数据源加载中'}</span>
              {latestSource?.index_status && <span>· {indexStatusConfig[latestSource.index_status]?.label ?? latestSource.index_status}</span>}
              {latestSource?.indexed_at && <span title={formatDateTime(latestSource.indexed_at)}>· {formatDateTime(latestSource.indexed_at)} 更新</span>}
              {knowledge && <span>· {knowledge.nodes.total} 知识</span>}
              {attentionCount > 0 && <span style={{ color: 'var(--state-warning)' }}>· {attentionCount} 个关注项</span>}
            </div>
          </div>
          <div className="project-header-actions">
            <label className="sr-only" htmlFor="project-switcher">切换项目</label>
            <select
              id="project-switcher"
              aria-label="切换项目"
              className="project-switcher-select"
              value={projectId}
              onChange={(e) => switchProject(e.target.value)}
            >
              {projects.length === 0 && project && <option value={projectId}>{project.name}</option>}
              {projects.map((item) => (
                <option key={item.id} value={item.id}>{item.name}</option>
              ))}
            </select>
            {perm.canManage && (
              <IconButton label="项目设置" variant="secondary" onClick={() => navigate(`${base}/settings/general`)}>
                <Settings size={16} />
              </IconButton>
            )}
            <Dropdown menu={{ items: moreItems }} trigger={['click']} placement="bottomRight">
              <span>
                <IconButton label="更多项目操作" variant="secondary">
                  <MoreHorizontal size={16} />
                </IconButton>
              </span>
            </Dropdown>
          </div>
        </div>

        <nav className="project-tabs" aria-label="项目导航">
          {NAV_ITEMS.map((item) => {
            const target = item.to ? `${base}/${item.to}` : base;
            const active = item.match(location.pathname, base);
            return (
              <NavLink
                key={item.label}
                to={target}
                end={item.end}
                title={item.title}
                className={() => `project-tab${active ? ' active' : ''}`}
                aria-current={active ? 'page' : undefined}
              >
                {item.label}
                {item.to === 'knowledge' && pendingCount > 0 && <span className="project-tab-count">{pendingCount}</span>}
              </NavLink>
            );
          })}
        </nav>
        {sectionHint && <p className="project-tab-hint">{sectionHint}</p>}
      </div>

      <div className="project-shell-body">
        <Outlet />
      </div>

      <ConfirmDialog
        open={deleteOpen}
        title={`删除项目「${project?.name ?? ''}」？`}
        description="项目将被归档并从项目列表中移除，关联的分析会话与知识数据不再作为活跃项目展示。"
        impact="此操作不可在界面撤销，请确认项目名称与影响范围。"
        confirmText="确认删除项目"
        danger
        loading={deleteMutation.isPending}
        onCancel={() => setDeleteOpen(false)}
        onConfirm={() => deleteMutation.mutate()}
      />
    </div>
  );
}
