import { useMemo } from 'react';
import { Link, useParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { message } from 'antd';
import { ArrowRight, Clock3, RefreshCw, ShieldCheck } from 'lucide-react';
import { getCognition, getCognitionAudit, recomputeGovernance } from '@/api/cognition';
import { getProjectKnowledge } from '@/api/knowledge';
import type { KnowledgeEntry } from '@/types/knowledge';
import { usePermission } from '@/hooks/usePermission';
import { dimensionLabels, dimensionToneMap, freshnessConfig } from '@/constants/statusMappings';
import { formatDateTime, formatTimeAgo } from '@/utils/format';
import { extractErrorMessage } from '@/utils/errors';
import Card from '@/components/ui/Card';
import Button from '@/components/ui/Button';
import StatusBadge from '@/components/ui/StatusBadge';
import EmptyState from '@/components/ui/EmptyState';
import ErrorState from '@/components/ui/ErrorState';
import Skeleton from '@/components/ui/Skeleton';
import ProjectProfilePage from '@/pages/ProjectProfilePage';

const ENTITY_GROUPS: Array<{ type: string; title: string }> = [
  { type: 'Requirement', title: '重要需求' },
  { type: 'ModuleProfile', title: '核心模块' },
  { type: 'Decision', title: '技术决策' },
  { type: 'Constraint', title: '业务约束' },
  { type: 'Risk', title: '风险' },
];

import { normalizeTechStack } from '@/utils/techStack';

function flattenTechStack(raw: unknown): string[] {
  return normalizeTechStack(raw, 10);
}

export default function CognitionOverviewPage() {
  const { projectId = '' } = useParams<{ projectId: string }>();
  const perm = usePermission(projectId);
  const queryClient = useQueryClient();
  const cognitionQuery = useQuery({ queryKey: ['project-cognition', projectId], queryFn: () => getCognition(projectId), enabled: !!projectId });
  const knowledgeQuery = useQuery({ queryKey: ['project-knowledge-cognition-overview', projectId], queryFn: () => getProjectKnowledge(projectId, { limit: 200 }), enabled: !!projectId });
  const auditQuery = useQuery({ queryKey: ['project-cognition-audit', projectId], queryFn: () => getCognitionAudit(projectId), enabled: !!projectId, retry: false });

  const recomputeMutation = useMutation({
    mutationFn: () => recomputeGovernance(projectId),
    onSuccess: (res) => {
      message.success(`治理属性重算完成，变更 ${String((res as { changed?: number }).changed ?? 0)} 条`);
      void queryClient.invalidateQueries({ queryKey: ['project-cognition-audit', projectId] });
      void queryClient.invalidateQueries({ queryKey: ['project-cognition', projectId] });
    },
    onError: (err) => message.error(extractErrorMessage(err, '治理属性重算失败')),
  });

  const entries = useMemo(() => knowledgeQuery.data?.items ?? [], [knowledgeQuery.data]);
  const groupedEntities = useMemo(() => {
    const result: Record<string, KnowledgeEntry[]> = {};
    for (const group of ENTITY_GROUPS) {
      result[group.type] = entries.filter((entry) => {
        const type = entry.node_type ?? entry.knowledge_type;
        if (type !== group.type) return false;
        if (group.type === 'ModuleProfile' && (entry.properties?.module_kind ?? 'business') === 'code_directory') return false;
        return true;
      });
    }
    return result;
  }, [entries]);

  if (cognitionQuery.isLoading) {
    return (
      <div className="rr-page">
        <Skeleton variant="cards" rows={1} />
        <Skeleton rows={5} />
        <div className="rr-two-col"><Skeleton rows={4} /><Skeleton rows={4} /></div>
      </div>
    );
  }
  if (cognitionQuery.isError) {
    return (
      <div className="rr-page">
        <div className="rr-panel"><ErrorState title="认知数据加载失败" description="暂时无法获取项目认知，请稍后重试。" onRetry={() => void cognitionQuery.refetch()} /></div>
      </div>
    );
  }
  if (!cognitionQuery.data) {
    return (
      <div className="rr-page">
        <div className="rr-panel">
          <EmptyState
            icon={<ShieldCheck size={22} />}
            title="项目尚未建立认知"
            description="接入数据源并启动认知构建后，这里会展示维度覆盖、核心实体与关注事项。"
            actions={<Link to={`/projects/${projectId}/sources`}><Button variant="primary">前往数据源</Button></Link>}
          />
        </div>
      </div>
    );
  }

  const cognition = cognitionQuery.data;
  const knowledgeTotal = knowledgeQuery.data?.total ?? entries.length;
  const profile = cognition.profile ?? {};
  const props = (profile.properties as Record<string, unknown> | undefined) ?? {};
  const scan = cognition.scan ?? {};
  const techStack = flattenTechStack(props.tech_stack).length ? flattenTechStack(props.tech_stack) : flattenTechStack(scan.tech_stack);
  const description = String(props.description ?? cognition.project.description ?? '—');
  const rawDomain = props.business_domain ?? props.domain;
  const domainDimension = (cognition.dimensions ?? []).find((d) => d.key === 'domain');
  const domain = rawDomain
    ? String(rawDomain)
    : domainDimension?.item_count
      ? `已沉淀 ${domainDimension.item_count} 条领域知识`
      : '—';
  const architecture = String(props.architecture ?? scan.architecture_style ?? '—');
  const dimensions = cognition.dimensions ?? [];
  const readyDimensions = dimensions.filter((d) => d.status === 'ready').length;
  const pendingCount = dimensions.reduce((sum, d) => sum + (d.pending_count ?? 0), 0);
  const staleCount = dimensions.reduce((sum, d) => sum + (d.stale_count ?? 0), 0);
  const audit = auditQuery.data;
  const hasAnyEntity = entries.length > 0;

  return (
    <div className="rr-page">
      <div className="rr-panel" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', fontSize: 'var(--text-sm)' }}>
          <span><span className="rr-muted">项目：</span><strong>{cognition.project.name}</strong></span>
          <span><span className="rr-muted">业务领域：</span>{domain}</span>
          <span><span className="rr-muted">架构：</span>{architecture}</span>
        </div>
        <p className="rr-clamp-2" style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)', lineHeight: 1.6 }} title={description}>{description}</p>
        {techStack.length > 0 && (
          <div className="rr-chip-row">
            {techStack.slice(0, 10).map((tech) => <StatusBadge key={tech} label={tech} tone="neutral" size="small" />)}
          </div>
        )}
        <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap', paddingTop: 10, borderTop: '1px solid var(--color-divider)' }}>
          <span style={{ fontSize: 'var(--text-sm)' }}>维度覆盖 <strong>{readyDimensions}/{dimensions.length || 7}</strong></span>
          <span className="rr-muted">认知节点 <strong style={{ color: 'var(--color-text-primary)' }}>{knowledgeTotal}</strong></span>
          <span className="rr-muted">待确认 <strong style={{ color: pendingCount > 0 ? 'var(--state-warning)' : 'var(--color-text-primary)' }}>{pendingCount}</strong></span>
          <span className="rr-muted">过期 <strong style={{ color: staleCount > 0 ? 'var(--state-warning)' : 'var(--color-text-primary)' }}>{staleCount}</strong></span>
          <span className="rr-muted">关注 <strong style={{ color: cognition.attention.length > 0 ? 'var(--state-warning)' : 'var(--color-text-primary)' }}>{cognition.attention.length}</strong></span>
          <span style={{ marginLeft: 'auto', display: 'inline-flex', gap: 12, flexWrap: 'wrap' }}>
            <Link to={`/projects/${projectId}/cognition#overview`} style={{ fontSize: 'var(--text-sm)' }}>查看画像蓝图 <ArrowRight size={12} /></Link>
            <Link to={`/projects/${projectId}/cognition/structure?view=graph`} style={{ fontSize: 'var(--text-sm)' }}>打开关系图谱 <ArrowRight size={12} /></Link>
          </span>
        </div>
      </div>

      <Card title="维度覆盖与缺失" extra={<Link to={`/projects/${projectId}/sources`} style={{ fontSize: 'var(--text-sm)' }}>数据源与构建 <ArrowRight size={12} /></Link>}>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(170px, 1fr))', gap: 10 }}>
          {dimensions.map((dim) => {
            const tone = dimensionToneMap[dim.status] ?? { label: dim.status, tone: 'neutral' as const };
            const label = dimensionLabels[dim.key] ?? dim.label;
            return (
              <Link key={dim.key} to={`/projects/${projectId}/cognition#${dim.key}`} className="rr-card rr-card--interactive" style={{ textDecoration: 'none', color: 'inherit', padding: 12, background: 'var(--color-bg)' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', gap: 6, alignItems: 'center' }}>
                  <span style={{ fontSize: 'var(--text-sm)', fontWeight: 600 }}>{label}</span>
                  <StatusBadge label={tone.label} tone={tone.tone} size="small" />
                </div>
                <div className="rr-muted" style={{ marginTop: 6 }}>{dim.item_count} 条 · 过期 {dim.stale_count} · 待确认 {dim.pending_count}</div>
                {dim.status === 'empty' && <div style={{ marginTop: 6, fontSize: 'var(--text-xs)', color: 'var(--rr-accent)' }}>去数据源补充 →</div>}
              </Link>
            );
          })}
          {dimensions.length === 0 && <span className="rr-muted">暂无维度数据</span>}
        </div>
      </Card>

      {audit && (
        <details className="rr-panel">
          <summary style={{ cursor: 'pointer', display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', listStyle: 'none' }}>
            <strong style={{ fontSize: 'var(--text-base)' }}>认知质量审计</strong>
            <StatusBadge label={audit.ready ? '通过' : audit.failed_checks.length > 0 ? '未通过' : '有警告'} tone={audit.ready ? 'success' : audit.failed_checks.length > 0 ? 'error' : 'warning'} size="small" />
            <span className="rr-muted">检查 {audit.checks.length} 项 · 证据覆盖 {(audit.knowledge.sourced_or_verified_ratio * 100).toFixed(1)}%</span>
            {perm.canManage && (
              <Button
                variant="secondary"
                size="sm"
                icon={<RefreshCw size={12} />}
                loading={recomputeMutation.isPending}
                onClick={(e) => { e.preventDefault(); recomputeMutation.mutate(); }}
                style={{ marginLeft: 'auto' }}
              >
                重算治理属性
              </Button>
            )}
          </summary>
          <div style={{ marginTop: 12, display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(190px, 1fr))', gap: 8 }}>
            {audit.checks.map((check) => (
              <div key={check.key} className="rr-panel" style={{ padding: 10, background: 'var(--color-bg)' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', gap: 6, alignItems: 'center' }}>
                  <strong style={{ fontSize: 'var(--text-sm)' }}>{check.label}</strong>
                  <StatusBadge label={check.status === 'pass' ? '通过' : check.status === 'warn' ? '警告' : '未通过'} tone={check.status === 'pass' ? 'success' : check.status === 'warn' ? 'warning' : 'error'} size="small" />
                </div>
                <div className="rr-muted" style={{ marginTop: 4, lineHeight: 1.5 }}>{check.detail}</div>
              </div>
            ))}
          </div>
          <div style={{ display: 'flex', gap: 14, flexWrap: 'wrap', fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)', marginTop: 12 }}>
            <span>代码模块 {audit.code.code_modules ?? 0}</span>
            <span>代码依赖 {audit.code.code_dependencies ?? 0}</span>
            <span>需求关联 {audit.code.requirement_code_links ?? 0}</span>
            <span>Git 提交 {audit.code.git_commits ?? 0}</span>
            <span>待复核知识 {audit.knowledge.needs_review ?? 0}</span>
          </div>
        </details>
      )}

      <div className="rr-two-col">
        <Card title="核心认知实体" extra={<Link to={`/projects/${projectId}/cognition/knowledge`} style={{ fontSize: 'var(--text-sm)' }}>查看全部知识 <ArrowRight size={12} /></Link>}>
          {knowledgeQuery.isLoading ? <Skeleton rows={4} /> : !hasAnyEntity ? (
            <EmptyState compact title="暂无已入库认知实体" description="可通过数据源导入或审批知识候选生成。" />
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
              {ENTITY_GROUPS.map((group) => {
                const items = groupedEntities[group.type] ?? [];
                if (items.length === 0) return null;
                return (
                  <div key={group.type}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 4 }}>
                      <span style={{ fontSize: 'var(--text-sm)', fontWeight: 600 }}>{group.title}</span>
                      <span className="rr-muted">{items.length}</span>
                    </div>
                    <div style={{ display: 'flex', flexDirection: 'column' }}>
                      {items.slice(0, 5).map((entry) => {
                        const fresh = freshnessConfig[entry.freshness];
                        const nodeId = entry.knowledge_id ?? entry.id;
                        return (
                          <Link key={nodeId} to={`/projects/${projectId}/cognition/knowledge?node=${nodeId}`} className="rr-list-row" style={{ textDecoration: 'none', color: 'inherit', padding: '6px 0' }}>
                            <span className="rr-truncate" style={{ flex: 1, fontSize: 'var(--text-sm)' }} title={entry.title || entry.topic}>{entry.title || entry.topic}</span>
                            <StatusBadge label={fresh?.label ?? entry.freshness} tone={fresh?.tone ?? 'neutral'} size="small" />
                          </Link>
                        );
                      })}
                    </div>
                  </div>
                );
              })}
              {ENTITY_GROUPS.every((g) => (groupedEntities[g.type] ?? []).length === 0) && <span className="rr-muted">暂无需求/模块/决策/约束/风险类实体。</span>}
            </div>
          )}
        </Card>

        <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          <Card title="需要关注与确认">
            {cognition.attention.length === 0 ? (
              <EmptyState compact icon={<ShieldCheck size={20} />} title="暂无需要关注的问题" description="认知维度无明显缺口或冲突。" />
            ) : (
              <div>
                {cognition.attention.slice(0, 5).map((item, idx) => (
                  <div key={`${item.kind}-${idx}`} className="rr-list-row">
                    <div className="rr-list-row-main">
                      <div style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-primary)' }}>{item.message}</div>
                      {item.action && <Link to={item.action.route} style={{ fontSize: 'var(--text-xs)' }}>{item.action.label} →</Link>}
                    </div>
                  </div>
                ))}
                <div style={{ display: 'flex', gap: 12, marginTop: 8, flexWrap: 'wrap' }}>
                  <Link to={`/projects/${projectId}/cognition/knowledge?section=pending`} style={{ fontSize: 'var(--text-sm)' }}>前往待审批 <ArrowRight size={12} /></Link>
                  <Link to={`/projects/${projectId}/cognition/history?view=evolution`} style={{ fontSize: 'var(--text-sm)' }}>查看认知演进 <ArrowRight size={12} /></Link>
                </div>
              </div>
            )}
          </Card>

          <Card title="最近认知活动" extra={<Link to={`/projects/${projectId}/cognition/history?view=evolution`} style={{ fontSize: 'var(--text-sm)' }}>演进 <ArrowRight size={12} /></Link>}>
            {cognition.recent_activity.length === 0 ? <div className="rr-muted">暂无近期活动</div> : (
              <div>
                {cognition.recent_activity.slice(0, 8).map((item, idx) => (
                  <div key={`${item.kind}-${idx}`} className="rr-list-row" style={{ padding: '7px 0' }}>
                    <div className="rr-list-row-main">
                      <div style={{ fontSize: 'var(--text-sm)' }}>{item.title}</div>
                      <div className="rr-muted">{item.actor || '系统'}{item.at ? ` · ${formatDateTime(item.at)}` : ''}</div>
                    </div>
                    {item.at && <span className="rr-muted" title={formatDateTime(item.at)}>{formatTimeAgo(item.at)}</span>}
                  </div>
                ))}
              </div>
            )}
          </Card>
        </div>
      </div>

      {knowledgeQuery.isError && (
        <div className="rr-banner warning"><Clock3 size={14} /> 核心实体与知识统计加载失败，可稍后刷新页面重试。</div>
      )}

      <ProjectProfilePage embedded />
    </div>
  );
}
