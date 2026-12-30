import { Link, useNavigate, useParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Activity, AlertTriangle, ArrowRight, BookOpen, Database, Plus, ShieldAlert } from 'lucide-react';
import { getCognition } from '@/api/cognition';
import { getKnowledgeOverview } from '@/api/knowledge';
import { listSessions } from '@/api/sessions';
import { sessionStatusConfig } from '@/constants/statusMappings';
import type { SessionStatus } from '@/types';
import { usePermission } from '@/hooks/usePermission';
import { formatDateTime, formatTimeAgo, sanitizeDisplayText } from '@/utils/format';
import { getAuditActionLabel, getKnowledgeTypeLabel } from '@/utils/knowledgeFormat';
import { dimensionLabels, dimensionToneMap, indexStatusConfig, projectStatusConfig, sourceTypeConfig } from '@/constants/statusMappings';
import Card from '@/components/ui/Card';
import MetricCard from '@/components/ui/MetricCard';
import StatusBadge from '@/components/ui/StatusBadge';
import Skeleton from '@/components/ui/Skeleton';
import ErrorState from '@/components/ui/ErrorState';
import Button from '@/components/ui/Button';
import EmptyState from '@/components/ui/EmptyState';

export default function ProjectOverviewPage() {
  const { projectId = '' } = useParams<{ projectId: string }>();
  const navigate = useNavigate();
  const perm = usePermission(projectId);
  const cognitionQuery = useQuery({
    queryKey: ['project-cognition', projectId],
    queryFn: () => getCognition(projectId),
    enabled: !!projectId,
  });
  const overviewQuery = useQuery({
    queryKey: ['knowledge-overview', projectId],
    queryFn: () => getKnowledgeOverview(projectId),
    enabled: !!projectId,
    staleTime: 15_000,
  });
  const sessionsQuery = useQuery({
    queryKey: ['sessions', 'project-overview', projectId],
    queryFn: () => listSessions({ project_id: projectId, limit: 8 }),
    enabled: !!projectId,
    staleTime: 15_000,
  });

  if (cognitionQuery.isLoading) {
    return (
      <div className="rr-page">
        <Skeleton variant="cards" rows={4} />
        <div className="rr-two-col"><Skeleton rows={5} /><Skeleton rows={5} /></div>
      </div>
    );
  }
  if (cognitionQuery.isError || !cognitionQuery.data) {
    return (
      <div className="rr-page">
        <div className="rr-panel">
          <ErrorState
            title="项目概览加载失败"
            description="暂时无法获取项目认知或概览数据。"
            onRetry={() => void cognitionQuery.refetch()}
          />
        </div>
      </div>
    );
  }

  const cognition = cognitionQuery.data;
  const overview = overviewQuery.data;
  const project = cognition.project;
  const dimensions = cognition.dimensions ?? [];
  const readyDimensions = dimensions.filter((d) => d.status === 'ready').length;
  const attention = cognition.attention ?? [];
  const sessions = sessionsQuery.data?.sessions ?? [];
  const recentSessions = [...sessions].sort((a, b) => new Date(b.created_at).getTime() - new Date(a.created_at).getTime());
  const latestSource = cognition.sources?.[0];
  const pStatus = projectStatusConfig[project.status] ?? { label: project.status || '未知', tone: 'neutral' as const };
  const sourceLabel = sourceTypeConfig[project.source_type ?? '']?.label ?? (project.source_type || '—');
  const pendingCount = overview?.pending.batches ?? 0;
  const changes = overview?.recent_changes ?? [];

  return (
    <div className="rr-page">
      <div className="rr-metric-grid">
        <MetricCard label="项目状态" value={pStatus.label} hint={`来源类型：${sourceLabel}`} tone={project.status === 'ready' ? 'success' : project.status === 'error' || project.status === 'failed' || project.status === 'stale' ? 'warning' : 'default'} />
        <MetricCard label="认知覆盖" value={`${readyDimensions}/${dimensions.length || 7}`} hint="已就绪的认知维度" to={`/projects/${projectId}/cognition`} tone="accent" />
        <MetricCard label="知识资产" value={overview?.nodes.total ?? '—'} hint={`待审批 ${pendingCount} 批次`} to={`/projects/${projectId}/cognition/knowledge`} />
        <MetricCard label="需要关注" value={attention.length} hint="认知缺口、冲突或数据源异常" tone={attention.length > 0 ? 'warning' : 'success'} to={`/projects/${projectId}/cognition`} />
      </div>

      <div className="rr-two-col">
        <Card
          title="需要你关注与处理"
          extra={<Link to={`/projects/${projectId}/cognition`} style={{ fontSize: 'var(--text-sm)' }}>进入项目认知 <ArrowRight size={12} /></Link>}
        >
          {attention.length === 0 && pendingCount === 0 ? (
            <EmptyState compact icon={<ShieldAlert size={20} />} title="项目认知与知识状态良好" description="暂无需要处理的认知缺口或待审批知识。" />
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
              {pendingCount > 0 && (
                <div className="rr-list-row">
                  <div className="rr-list-row-main">
                    <div style={{ fontWeight: 500 }}>待审批知识 · {pendingCount} 个批次</div>
                    <div className="rr-muted">分析或提交产生的知识候选等待人工审批</div>
                  </div>
                  <Link to={`/projects/${projectId}/cognition/knowledge?section=pending`}><Button variant="primary" size="sm">去审批</Button></Link>
                </div>
              )}
              {attention.map((item, idx) => (
                <div key={`${item.kind}-${idx}`} className="rr-list-row">
                  <div className="rr-list-row-main">
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontWeight: 500 }}>
                      <AlertTriangle size={14} style={{ color: 'var(--state-warning)' }} /> {item.message}
                    </div>
                    {item.action && <div className="rr-muted">需要处理：{item.action.label}</div>}
                  </div>
                  <Link to={item.action?.route ?? `/projects/${projectId}/cognition`}>
                    <Button variant="ghost" size="sm">{item.action?.label ?? '查看'} <ArrowRight size={12} /></Button>
                  </Link>
                </div>
              ))}
            </div>
          )}
          <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap', marginTop: 12, paddingTop: 12, borderTop: '1px solid var(--color-divider)', fontSize: 'var(--text-sm)' }}>
            <Database size={14} style={{ color: 'var(--color-text-tertiary)' }} />
            <span>{cognition.sources.length} 个数据源</span>
            {latestSource?.index_status && <StatusBadge label={indexStatusConfig[latestSource.index_status]?.label ?? latestSource.index_status} tone={indexStatusConfig[latestSource.index_status]?.tone ?? 'neutral'} size="small" />}
            {latestSource?.indexed_at && <span className="rr-muted" title={formatDateTime(latestSource.indexed_at)}>最近索引 {formatDateTime(latestSource.indexed_at)}</span>}
            <Link to={`/projects/${projectId}/sources`} style={{ marginLeft: 'auto', fontSize: 'var(--text-xs)' }}>查看数据源 <ArrowRight size={12} /></Link>
          </div>
        </Card>

        <Card
          title="最近分析"
          extra={<Link to={`/analysis?projectId=${projectId}`} style={{ fontSize: 'var(--text-sm)' }}>全部分析 <ArrowRight size={12} /></Link>}
        >
          {sessionsQuery.isLoading ? <Skeleton rows={4} /> : sessionsQuery.isError ? (
            <ErrorState compact title="最近分析加载失败" onRetry={() => void sessionsQuery.refetch()} />
          ) : recentSessions.length === 0 ? (
            <EmptyState compact icon={<Activity size={20} />} title="暂无分析会话" description="新建一次需求影响分析，结果会出现在这里。" actions={perm.canWrite ? <Button variant="secondary" size="sm" icon={<Plus size={13} />} onClick={() => navigate(`/projects/${projectId}/analysis/new`)}>新建分析</Button> : undefined} />
          ) : (
            <div>
              {recentSessions.slice(0, 5).map((session) => {
                const cfg = sessionStatusConfig[session.status as SessionStatus];
                return (
                  <Link key={session.session_id} to={`/projects/${projectId}/analysis/${session.session_id}`} className="rr-list-row" style={{ textDecoration: 'none', color: 'inherit' }}>
                    <div className="rr-list-row-main">
                      <div className="rr-truncate" style={{ fontWeight: 500, color: 'var(--color-text-primary)' }} title={sanitizeDisplayText(session.requirement_text)}>{sanitizeDisplayText(session.requirement_text, 56) || '未命名会话'}</div>
                      <div style={{ marginTop: 4, display: 'flex', gap: 6, alignItems: 'center', fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>
                        <StatusBadge label={cfg?.label ?? session.status} tone={cfg?.tone ?? 'neutral'} size="small" />
                        <span title={formatDateTime(session.created_at)}>{formatTimeAgo(session.created_at)}</span>
                      </div>
                    </div>
                    <ArrowRight size={14} style={{ color: 'var(--color-text-tertiary)' }} />
                  </Link>
                );
              })}
            </div>
          )}
        </Card>
      </div>

      <div className="rr-two-col">
        <Card
          title="最近知识变化"
          extra={<Link to={`/projects/${projectId}/cognition/history`} style={{ fontSize: 'var(--text-sm)' }}>查看变更记录 <ArrowRight size={12} /></Link>}
        >
          {overviewQuery.isLoading ? <Skeleton rows={4} /> : overviewQuery.isError ? (
            <ErrorState compact title="知识变化加载失败" onRetry={() => void overviewQuery.refetch()} />
          ) : changes.length === 0 ? (
            <EmptyState compact icon={<BookOpen size={20} />} title="暂无知识变化" description="审批或写入知识后，这里会显示最近的变更摘要。" actions={<Link to={`/projects/${projectId}/cognition/knowledge`} style={{ fontSize: 'var(--text-sm)' }}>进入知识资产 <ArrowRight size={12} /></Link>} />
          ) : (
            <div>
              {changes.slice(0, 7).map((change, index) => {
                const detail = change.detail ?? {};
                const summary = typeof detail.summary === 'string' && detail.summary.trim()
                  ? detail.summary
                  : typeof detail.title === 'string' && detail.title.trim()
                    ? detail.title
                    : `${getAuditActionLabel(change.action)} · ${getKnowledgeTypeLabel(change.node_type ?? ((typeof detail.node_type === 'string' ? detail.node_type : '') || '知识'))}`;
                const nodeId = change.knowledge_id ?? change.target_id ?? (typeof detail.node_id === 'string' ? detail.node_id : '');
                const to = nodeId ? `/projects/${projectId}/cognition/nodes/${nodeId}` : `/projects/${projectId}/cognition/history`;
                return (
                  <Link key={`${change.id ?? change.operation_id ?? index}`} to={to} className="rr-list-row" style={{ textDecoration: 'none', color: 'inherit' }}>
                    <div className="rr-list-row-main">
                      <div className="rr-clamp-2" style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-primary)' }}>{summary}</div>
                      <div className="rr-muted" style={{ marginTop: 3 }}>
                        {getAuditActionLabel(change.action)} · {getKnowledgeTypeLabel(change.node_type)} · {formatTimeAgo(change.created_at)}
                      </div>
                    </div>
                  </Link>
                );
              })}
              <div style={{ marginTop: 8 }}>
                <Link to={`/projects/${projectId}/cognition/knowledge`} style={{ fontSize: 'var(--text-sm)' }}>进入知识资产 <ArrowRight size={12} /></Link>
              </div>
            </div>
          )}
        </Card>

        <Card title="认知维度" extra={<span className="rr-muted">就绪 {readyDimensions}/{dimensions.length || 7}</span>}>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
            {dimensions.map((dim) => {
              const tone = dimensionToneMap[dim.status] ?? { label: dim.status, tone: 'neutral' as const };
              return (
                <Link
                  key={dim.key}
                  to={`/projects/${projectId}/cognition#${dim.key}`}
                  style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', textDecoration: 'none', color: 'inherit', padding: '6px 0', borderBottom: '1px solid var(--color-divider)', fontSize: 'var(--text-sm)' }}
                >
                  <span>{dimensionLabels[dim.key] ?? dim.label}</span>
                  <span style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                    <StatusBadge label={tone.label} tone={tone.tone} size="small" />
                    <span className="rr-muted">{dim.item_count} 条</span>
                  </span>
                </Link>
              );
            })}
            {dimensions.length === 0 && <span className="rr-muted">暂无维度数据</span>}
          </div>
          <div style={{ marginTop: 10 }}>
            <Link to={`/projects/${projectId}/cognition`} style={{ fontSize: 'var(--text-sm)' }}>打开认知全景 <ArrowRight size={12} /></Link>
          </div>
        </Card>
      </div>
    </div>
  );
}
