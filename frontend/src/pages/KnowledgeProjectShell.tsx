import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { message, Spin } from 'antd';
import { Outlet, useLocation, useNavigate, useParams } from 'react-router-dom';
import { BookOpen, GitBranch, History, LayoutDashboard, ListChecks, RefreshCw, Settings2, Sparkles, Wrench } from 'lucide-react';
import type { ReactNode } from 'react';
import { getProject } from '@/api/projects';
import { getKnowledgeOverview, rebuildProjectKnowledge } from '@/api/knowledge';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';
import { invalidateProjectKnowledge } from '@/utils/knowledgeQuery';

interface TabDef {
  key: string;
  label: string;
  path: string;
  icon: ReactNode;
  count?: number;
  countTone?: 'default' | 'warning';
  exact?: boolean;
}

function extractErrorMessage(err: unknown, fallback: string): string {
  const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  if (typeof detail === 'string') return detail;
  if (detail && typeof detail === 'object' && 'error' in detail) {
    const inner = (detail as { error?: { message?: string } }).error;
    if (inner?.message) return inner.message;
  }
  return fallback;
}

export default function KnowledgeProjectShell() {
  const { projectId = '' } = useParams<{ projectId: string }>();
  const location = useLocation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const projectQuery = useQuery({
    queryKey: ['project', projectId],
    queryFn: () => getProject(projectId),
    enabled: !!projectId,
  });

  const overviewQuery = useQuery({
    queryKey: ['knowledge-overview', projectId],
    queryFn: () => getKnowledgeOverview(projectId),
    enabled: !!projectId,
    staleTime: 15_000,
  });

  const rebuildMutation = useMutation({
    mutationFn: () => rebuildProjectKnowledge(projectId),
    onSuccess: (res) => {
      invalidateProjectKnowledge(queryClient, projectId);
      if (res.pending) {
        message.success(`知识候选已提交审批：${res.pending} 条，请前往待审队列处理`);
        navigate(`/knowledge/${projectId}/pending`);
      } else {
        message.success(`知识库重建完成：新增 ${res.created} 条（当前共 ${res.total} 条）`);
      }
    },
    onError: (err: unknown) => message.error(extractErrorMessage(err, '知识库重建失败，请稍后重试')),
  });

  if (!projectId) {
    return (
      <div style={{ display: 'flex', justifyContent: 'center', padding: '80px 0' }}>
        <Spin />
      </div>
    );
  }

  const base = `/knowledge/${projectId}`;
  const overview = overviewQuery.data;
  const tabs: TabDef[] = [
    { key: 'overview', label: '总览', path: base, icon: <LayoutDashboard size={14} />, exact: true },
    {
      key: 'entries',
      label: '知识条目',
      path: `${base}/entries`,
      icon: <BookOpen size={14} />,
      count: overview?.nodes.total,
    },
    { key: 'graph', label: '知识图谱', path: `${base}/graph`, icon: <GitBranch size={14} /> },
    {
      key: 'pending',
      label: '待审队列',
      path: `${base}/pending`,
      icon: <ListChecks size={14} />,
      count: overview?.pending.batches,
      countTone: (overview?.pending.batches ?? 0) > 0 ? 'warning' : 'default',
    },
    { key: 'audit', label: '变更审计', path: `${base}/audit`, icon: <History size={14} /> },
    { key: 'ops', label: '运维', path: `${base}/ops`, icon: <Wrench size={14} /> },
    { key: 'manage', label: '知识管理', path: `${base}/manage`, icon: <Settings2 size={14} /> },
  ];

  const isActive = (tab: TabDef) => {
    if (tab.exact) return location.pathname === tab.path || location.pathname === `${tab.path}/`;
    return location.pathname === tab.path || location.pathname.startsWith(`${tab.path}/`);
  };

  return (
    <div>
      <PageHeader
        title={projectQuery.data?.name ?? '项目知识库'}
        subtitle={`项目知识库${projectQuery.data?.description ? ` · ${projectQuery.data.description}` : ''}`}
        back
        backTo="/knowledge"
        actions={
          <>
            <Button
              variant="ghost"
              size="small"
              icon={<RefreshCw size={14} />}
              onClick={() => {
                invalidateProjectKnowledge(queryClient, projectId);
                void queryClient.invalidateQueries({ queryKey: ['project', projectId] });
              }}
            >
              刷新
            </Button>
            <Button
              variant="accent"
              size="small"
              icon={<Sparkles size={14} />}
              disabled={rebuildMutation.isPending}
              onClick={() => rebuildMutation.mutate()}
            >
              {rebuildMutation.isPending ? '重建中...' : 'AI 重建'}
            </Button>
          </>
        }
      />

      <div
        role="tablist"
        aria-label="知识库导航"
        className="knowledge-tabs"
      >
        {tabs.map((tab) => {
          const active = isActive(tab);
          return (
            <button
              key={tab.key}
              type="button"
              role="tab"
              aria-selected={active}
              className={`knowledge-tab${active ? ' active' : ''}`}
              onClick={() => navigate(tab.path)}
            >
              {tab.icon}
              <span>{tab.label}</span>
              {tab.count != null && tab.count > 0 && (
                <span className={`knowledge-tab-count${tab.countTone === 'warning' ? ' warning' : ''}`}>
                  {tab.count}
                </span>
              )}
            </button>
          );
        })}
      </div>

      <div style={{ paddingTop: '4px' }}>
        <Outlet />
      </div>
    </div>
  );
}
