import { useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Spin, Empty } from 'antd';
import { BookOpen, ArrowRight, FolderKanban, GitBranch, Clock3, Layers } from 'lucide-react';
import { listProjects } from '@/api/projects';
import { getRecentKnowledge } from '@/api/knowledge';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';
import StatusTag from '@/components/ui/StatusTag';
import { freshnessConfig, knowledgeTypeConfig } from '@/constants/statusMappings';
import type { FreshnessStatus, KnowledgeType } from '@/types/knowledge';
import { formatTimeAgo, formatNumber } from '@/utils/format';
import { getKnowledgeTypeLabel } from '@/utils/knowledgeFormat';

export default function KnowledgeHubPage() {
  const navigate = useNavigate();
  const { data: projectsData, isLoading } = useQuery({
    queryKey: ['projects', 'knowledge-hub'],
    queryFn: () => listProjects({ limit: 100 }),
  });
  const { data: recent } = useQuery({
    queryKey: ['knowledge', 'recent', 'hub'],
    queryFn: () => getRecentKnowledge(8),
  });

  if (isLoading) {
    return (
      <div style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', height: 400 }}>
        <Spin size="large" />
      </div>
    );
  }

  const projects = projectsData?.items ?? [];
  const stats = projectsData?.stats ?? {};
  const totalKnowledge = projects.reduce(
    (sum, project) => sum + Number(stats[project.id]?.knowledge_count ?? 0),
    0,
  );

  return (
    <div>
      <PageHeader title="知识库" subtitle="项目长期知识图谱、需求投影与审批治理入口" />

      {projects.length > 0 && (
        <div className="kpi-grid" style={{ marginBottom: 18 }}>
          <div className="kpi-card">
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 10 }}>
              <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)' }}>项目数</span>
              <span style={{ display: 'inline-flex', width: 28, height: 28, alignItems: 'center', justifyContent: 'center', borderRadius: 8, background: '#F2F2F2', color: '#111111' }}>
                <FolderKanban size={15} />
              </span>
            </div>
            <div style={{ fontSize: 24, fontWeight: 650, color: 'var(--color-text-primary)', lineHeight: 1.15 }}>
              {projects.length}
            </div>
            <div style={{ marginTop: 6, fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>可访问项目知识库</div>
          </div>
          <div className="kpi-card">
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 10 }}>
              <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)' }}>知识总数</span>
              <span style={{ display: 'inline-flex', width: 28, height: 28, alignItems: 'center', justifyContent: 'center', borderRadius: 8, background: '#FAF5FF', color: '#7C3AED' }}>
                <Layers size={15} />
              </span>
            </div>
            <div style={{ fontSize: 24, fontWeight: 650, color: 'var(--color-text-primary)', lineHeight: 1.15 }}>
              {formatNumber(totalKnowledge)}
            </div>
            <div style={{ marginTop: 6, fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>跨项目已生效知识节点</div>
          </div>
          <div className="kpi-card">
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 10 }}>
              <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)' }}>知识入口</span>
              <span style={{ display: 'inline-flex', width: 28, height: 28, alignItems: 'center', justifyContent: 'center', borderRadius: 8, background: '#EFF6FF', color: '#2563EB' }}>
                <GitBranch size={15} />
              </span>
            </div>
            <div style={{ fontSize: 15, fontWeight: 600, color: 'var(--color-text-primary)', lineHeight: 1.4 }}>
              总览 · 图谱 · 审批 · 审计
            </div>
            <div style={{ marginTop: 6, fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>进入项目后按 Tab 切换完整能力</div>
          </div>
        </div>
      )}

      {projects.length === 0 ? (
        <div className="knowledge-panel" style={{ padding: '48px 0' }}>
          <Empty description="暂无项目，请先创建项目">
            <Button variant="primary" onClick={() => navigate('/projects')}>前往项目管理</Button>
          </Empty>
        </div>
      ) : (
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(320px, 1fr))', gap: '16px', marginBottom: '20px' }}>
          {projects.map((project) => {
            const projectStats = stats[project.id];
            return (
              <div
                key={project.id}
                onClick={() => navigate(`/projects/${project.id}/knowledge`)}
                role="button"
                tabIndex={0}
                className="knowledge-hub-card"
                onKeyDown={(e) => {
                  if (e.key === 'Enter') navigate(`/projects/${project.id}/knowledge`);
                }}
              >
                <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                  <FolderKanban size={16} style={{ color: 'var(--color-text-secondary)' }} />
                  <span style={{ fontSize: 'var(--text-base)', fontWeight: 600, color: 'var(--color-text-primary)' }}>
                    {project.name}
                  </span>
                </div>
                <p style={{ margin: 0, fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)', minHeight: '18px', lineHeight: 1.5 }}>
                  {project.description || '暂无描述'}
                </p>
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginTop: 'auto', gap: 8 }}>
                  <span style={{ display: 'inline-flex', alignItems: 'center', gap: '4px', fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)' }}>
                    <BookOpen size={13} />
                    {formatNumber(projectStats?.knowledge_count ?? 0)} 条知识
                  </span>
                  <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
                    <button
                      type="button"
                      className="knowledge-link-btn"
                      onClick={(e) => {
                        e.stopPropagation();
                        navigate(`/projects/${project.id}/cognition/graph`);
                      }}
                    >
                      <GitBranch size={12} /> 图谱
                    </button>
                    <span style={{ display: 'inline-flex', alignItems: 'center', gap: '4px', fontSize: 'var(--text-xs)', color: 'var(--rr-accent)', fontWeight: 500 }}>
                      进入 <ArrowRight size={13} />
                    </span>
                  </span>
                </div>
              </div>
            );
          })}
        </div>
      )}

      <div className="knowledge-panel">
        <h2 style={{ margin: '0 0 12px 0', fontSize: 'var(--text-base)', fontWeight: 600, color: 'var(--color-text-primary)' }}>
          最近更新
        </h2>
        {!recent || recent.length === 0 ? (
          <div style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-tertiary)' }}>暂无知识更新记录</div>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
            {recent.map((item) => {
              const typeCfg = knowledgeTypeConfig[item.knowledge_type as KnowledgeType] ?? {
                color: '#6B7280',
                label: getKnowledgeTypeLabel(item.knowledge_type),
              };
              const freshCfg = freshnessConfig[item.freshness as FreshnessStatus] ?? freshnessConfig.active;
              const title = String(item.payload?.title ?? item.payload?.name ?? item.payload?.topic ?? item.knowledge_type);
              const clickable = Boolean(item.project_id);
              return (
                <div
                  key={item.id}
                  role={clickable ? 'button' : undefined}
                  tabIndex={clickable ? 0 : undefined}
                  className={`knowledge-audit-row${clickable ? ' clickable' : ''}`}
                  onClick={() => {
                    if (item.project_id) {
                      navigate(`/projects/${item.project_id}/knowledge/assets?node=${item.id}`);
                    }
                  }}
                  onKeyDown={(e) => {
                    if (clickable && item.project_id && (e.key === 'Enter' || e.key === ' ')) {
                      e.preventDefault();
                      navigate(`/projects/${item.project_id}/knowledge/assets?node=${item.id}`);
                    }
                  }}
                >
                  <StatusTag color={typeCfg.color} bg={`${typeCfg.color}1A`} label={typeCfg.label} size="small" />
                  <span
                    style={{
                      flex: 1,
                      minWidth: 0,
                      overflow: 'hidden',
                      textOverflow: 'ellipsis',
                      whiteSpace: 'nowrap',
                      fontSize: 'var(--text-sm)',
                      color: 'var(--color-text-primary)',
                      textAlign: 'left',
                    }}
                  >
                    {title}
                  </span>
                  <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4, fontSize: 'var(--text-xs)', color: freshCfg.color, flexShrink: 0 }}>
                    <span style={{ width: 5, height: 5, borderRadius: '50%', background: freshCfg.color }} />
                    {freshCfg.label}
                  </span>
                  <span style={{ display: 'inline-flex', alignItems: 'center', gap: 3, fontSize: 'var(--text-xs)', color: 'var(--color-text-quaternary)', flexShrink: 0 }}>
                    <Clock3 size={11} />
                    {formatTimeAgo(item.updated_at)}
                  </span>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
