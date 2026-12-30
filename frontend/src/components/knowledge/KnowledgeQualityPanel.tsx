import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { RefreshCw, Search } from 'lucide-react';
import { getKnowledgeOverview, getProjectKnowledge } from '@/api/knowledge';
import type { KnowledgeEntry } from '@/types/knowledge';
import Button from '@/components/ui/Button';
import StatusBadge from '@/components/ui/StatusBadge';
import ErrorState from '@/components/ui/ErrorState';
import Skeleton from '@/components/ui/Skeleton';
import JsonViewer from '@/components/ui/JsonViewer';
import { usePermission } from '@/hooks/usePermission';
import { formatNumber, shortId } from '@/utils/format';
import { getKnowledgeTypeLabel } from '@/utils/knowledgeFormat';

/** 项目知识质量检查（孤儿 / 重复 / 向量健康），不包含系统级运维队列与重建任务。 */
export default function KnowledgeQualityPanel({ projectId }: { projectId: string }) {
  const perm = usePermission(projectId);
  const [orphanKeyword, setOrphanKeyword] = useState('');
  const [orphanLimit, setOrphanLimit] = useState(20);

  const overviewQuery = useQuery({
    queryKey: ['knowledge-overview', projectId],
    queryFn: () => getKnowledgeOverview(projectId),
    enabled: !!projectId && perm.canManage,
    retry: false,
  });
  const knowledgeQuery = useQuery({
    queryKey: ['knowledge', projectId],
    queryFn: () => getProjectKnowledge(projectId, { limit: 200 }),
    enabled: !!projectId && perm.canManage,
    retry: false,
  });

  const nodeMap = useMemo(() => {
    const map = new Map<string, KnowledgeEntry>();
    for (const item of knowledgeQuery.data?.items ?? []) map.set(item.knowledge_id ?? item.id ?? '', item);
    return map;
  }, [knowledgeQuery.data]);

  if (!perm.canManage) {
    return <div className="rr-muted">质量检查仅项目所有者、管理员与 PM 可用。</div>;
  }
  if (overviewQuery.isLoading) return <Skeleton variant="cards" rows={3} />;
  if (overviewQuery.isError || !overviewQuery.data) {
    return <ErrorState compact title="质量检查数据加载失败" description="暂时无法获取项目质量概览。" onRetry={() => void overviewQuery.refetch()} />;
  }

  const overview = overviewQuery.data;
  const embedding = overview.health.embedding;
  const embeddingOk = embedding.ok === true;
  const readyPct = Math.round((overview.embeddings.ready_ratio ?? 0) * 100);
  const orphans = overview.quality.orphan_node_ids.filter((id) => {
    if (!orphanKeyword.trim()) return true;
    const node = nodeMap.get(id);
    return `${node?.topic ?? ''} ${node?.knowledge_type ?? ''} ${id}`.toLowerCase().includes(orphanKeyword.trim().toLowerCase());
  });

  return (
    <div className="quality-panel">
      <div className="rr-toolbar" style={{ justifyContent: 'space-between' }}>
        <div>
          <h3 className="rr-card-title">知识质量检查</h3>
          <p className="rr-muted" style={{ marginTop: 2 }}>检查孤儿节点、重复分组与向量健康状态；系统级运维请前往系统设置 / 系统运维。</p>
        </div>
        <Button variant="secondary" size="sm" icon={<RefreshCw size={13} />} onClick={() => { void overviewQuery.refetch(); void knowledgeQuery.refetch(); }}>刷新</Button>
      </div>

      <div className="rr-metric-grid">
        <div className="rr-panel"><div className="rr-metric-label">向量检索服务</div><div style={{ marginTop: 6 }}><StatusBadge label={embeddingOk ? '正常' : embedding.ok === false ? '不可达' : '未知'} tone={embeddingOk ? 'success' : embedding.ok === false ? 'error' : 'neutral'} dot /></div><div className="rr-metric-hint" style={{ marginTop: 6 }}>{embedding.model ? `${embedding.model} · ${embedding.dimension ?? '—'} 维` : '未返回模型信息'}</div></div>
        <div className="rr-panel"><div className="rr-metric-label">重排序（Rerank）</div><div style={{ marginTop: 6 }}><StatusBadge label={embedding.has_rerank ? '已加载' : '未加载'} tone={embedding.has_rerank ? 'success' : 'neutral'} /></div><div className="rr-metric-hint" style={{ marginTop: 6 }}>用于知识检索结果精排</div></div>
        <div className="rr-panel"><div className="rr-metric-label">向量就绪</div><div className="rr-metric-value">{overview.embeddings.ready}/{overview.embeddings.total}</div><div className="rr-metric-hint">{readyPct}% 知识节点已有向量</div></div>
        <div className="rr-panel"><div className="rr-metric-label">孤儿节点 / 重复分组</div><div className="rr-metric-value" style={{ color: overview.quality.orphan_nodes > 0 ? 'var(--state-warning)' : undefined }}>{formatNumber(overview.quality.orphan_nodes)} / {overview.quality.duplicate_groups_count}</div><div className="rr-metric-hint">无真实关系 / 同名重复</div></div>
      </div>

      <div className="rr-two-col">
        <div className="rr-panel">
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, marginBottom: 10 }}>
            <h4 className="rr-card-title">孤儿节点（{overview.quality.orphan_nodes}）</h4>
            <div style={{ position: 'relative' }}>
              <Search size={13} style={{ position: 'absolute', left: 8, top: '50%', transform: 'translateY(-50%)', color: 'var(--color-text-tertiary)' }} />
              <input className="knowledge-input" style={{ height: 30, width: 180, paddingLeft: 26 }} placeholder="搜索孤儿节点…" value={orphanKeyword} onChange={(e) => { setOrphanKeyword(e.target.value); setOrphanLimit(20); }} aria-label="搜索孤儿节点" />
            </div>
          </div>
          {overview.quality.orphan_node_ids.length === 0 ? <div className="rr-muted">无孤儿节点，图谱连通性良好。</div> : orphans.length === 0 ? <div className="rr-muted">没有匹配的孤儿节点。</div> : (
            <>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 4, maxHeight: 260, overflowY: 'auto' }}>
                {orphans.slice(0, orphanLimit).map((id) => {
                  const node = nodeMap.get(id);
                  return (
                    <Link key={id} to={`/projects/${projectId}/cognition/nodes/${id}`} className="knowledge-node-row" style={{ textDecoration: 'none' }}>
                      <StatusBadge label={getKnowledgeTypeLabel(node?.knowledge_type)} tone="neutral" size="small" />
                      <span className="rr-truncate" style={{ flex: 1, fontSize: 'var(--text-sm)' }}>{node?.topic ?? shortId(id, 14)}</span>
                    </Link>
                  );
                })}
              </div>
              {orphans.length > orphanLimit && <Button variant="ghost" size="sm" style={{ marginTop: 8 }} onClick={() => setOrphanLimit((v) => v + 20)}>显示更多（剩余 {orphans.length - orphanLimit}）</Button>}
            </>
          )}
        </div>

        <div className="rr-panel">
          <h4 className="rr-card-title" style={{ marginBottom: 10 }}>重复分组（{overview.quality.duplicate_groups_count} 组 / {overview.quality.duplicate_node_count} 节点）</h4>
          {overview.quality.duplicate_groups.length === 0 ? <div className="rr-muted">无重复标题节点，数据质量良好。</div> : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8, maxHeight: 280, overflowY: 'auto' }}>
              {overview.quality.duplicate_groups.map((group) => (
                <div key={`${group.type}-${group.title}`} style={{ border: '1px solid var(--color-border-light)', borderRadius: 'var(--radius-md)', padding: '8px 10px', background: 'var(--color-bg)' }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 'var(--text-xs)' }}>
                    <StatusBadge label={getKnowledgeTypeLabel(group.type)} tone="neutral" size="small" />
                    <span className="rr-truncate" style={{ flex: 1 }}>{group.title}</span>
                    <span className="rr-muted">×{group.count}</span>
                  </div>
                  <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginTop: 6 }}>
                    {group.node_ids.map((id) => <Link key={id} to={`/projects/${projectId}/cognition/nodes/${id}`} className="knowledge-link-btn mono">{shortId(id, 8)}</Link>)}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>

      <details className="rr-panel">
        <summary style={{ cursor: 'pointer', fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)' }}>技术说明与原始指标</summary>
        <div style={{ marginTop: 10 }}>
          <JsonViewer value={{ embeddings: overview.embeddings, quality: { ...overview.quality, orphan_node_ids: overview.quality.orphan_node_ids.slice(0, 5) }, health: overview.health }} summary="展开原始指标" maxLines={10} />
        </div>
      </details>
    </div>
  );
}
