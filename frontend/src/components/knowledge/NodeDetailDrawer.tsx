import { useMemo } from 'react';
import { Link } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Drawer, Spin } from 'antd';
import { ArrowDownLeft, ArrowUpRight, Clock3, ExternalLink, GitBranch, Sparkles } from 'lucide-react';
import { getKnowledgeDetail, getKnowledgeSubgraph } from '@/api/knowledge';
import type { KnowledgeEntry } from '@/types/knowledge';
import { freshnessConfig, knowledgeTypeConfig } from '@/constants/statusMappings';
import { formatConfidence, formatDateTime, shortId, truncateId } from '@/utils/format';
import Button from '@/components/ui/Button';
import StatusTag from '@/components/ui/StatusTag';

export interface NodeDetailDrawerProps {
  projectId: string;
  nodeId: string | null;
  open: boolean;
  onClose: () => void;
  /** 点击关联节点时切换当前预览对象 */
  onSelectNode?: (nodeId: string) => void;
  /** 图谱页：将当前节点的一跳邻居展开到画布 */
  onExpandNeighbors?: (nodeId: string) => void | Promise<void>;
  expanding?: boolean;
}

export function nodeDetailPath(projectId: string, nodeId: string, knowledgeType?: string): string {
  if (knowledgeType === 'ModuleProfile' || knowledgeType === 'module_profile') {
    return `/projects/${projectId}/cognition/structure/modules/${nodeId}`;
  }
  return `/projects/${projectId}/cognition/nodes/${nodeId}`;
}

/** 节点快速预览抽屉：仅展示摘要、基本属性与关联摘要，完整内容进入独立详情页。 */
export default function NodeDetailDrawer({
  projectId,
  nodeId,
  open,
  onClose,
  onSelectNode,
  onExpandNeighbors,
  expanding,
}: NodeDetailDrawerProps) {
  const detailQuery = useQuery({
    queryKey: ['knowledge-detail', projectId, nodeId],
    queryFn: () => getKnowledgeDetail(projectId, nodeId!),
    enabled: open && !!nodeId,
  });
  const subgraphQuery = useQuery({
    queryKey: ['knowledge-subgraph', projectId, nodeId],
    queryFn: () => getKnowledgeSubgraph(projectId, nodeId!, { depth: 1, max_nodes: 60 }),
    enabled: open && !!nodeId,
  });

  const detail = detailQuery.data;
  const subgraph = subgraphQuery.data;
  const relations = useMemo(() => {
    if (!nodeId || !subgraph) return [];
    const nodeMap = new Map<string, KnowledgeEntry>();
    for (const n of subgraph.nodes ?? []) nodeMap.set(n.knowledge_id, n);
    return (subgraph.edges ?? [])
      .filter((e) => e.source === nodeId || e.target === nodeId)
      .map((e, index) => {
        const outgoing = e.source === nodeId;
        const otherId = outgoing ? e.target : e.source;
        const other = nodeMap.get(otherId);
        return {
          key: `${e.source}-${e.target}-${e.edge_type}-${index}`,
          outgoing,
          otherId,
          otherTitle: other?.topic || truncateId(otherId),
          edgeType: e.edge_type,
        };
      });
  }, [nodeId, subgraph]);

  const typeCfg = detail ? knowledgeTypeConfig[detail.knowledge_type] ?? { color: 'var(--color-text-tertiary)', label: detail.node_type ?? detail.knowledge_type } : null;
  const freshCfg = detail ? freshnessConfig[detail.freshness] ?? freshnessConfig.active : null;
  const properties = Object.entries(detail?.properties ?? {})
    .filter(([, value]) => value !== undefined && value !== null && value !== '')
    .slice(0, 6);
  const fullPath = detail ? nodeDetailPath(projectId, detail.knowledge_id || nodeId!, detail.knowledge_type) : '#';

  return (
    <Drawer
      title={<span style={{ fontSize: 'var(--text-base)', fontWeight: 600 }}>节点预览</span>}
      placement="right"
      width={480}
      open={open}
      onClose={onClose}
    >
      {detailQuery.isLoading ? (
        <div style={{ display: 'flex', justifyContent: 'center', padding: '80px 0' }}><Spin /></div>
      ) : detailQuery.isError || !detail ? (
        <div style={{ padding: '40px 0', textAlign: 'center', color: 'var(--color-text-secondary)' }}>
          <p>加载节点预览失败</p>
          <Button variant="ghost" size="small" onClick={() => void detailQuery.refetch()}>重试</Button>
        </div>
      ) : (
        <div className="node-preview">
          <h2 className="node-preview-title">{detail.topic}</h2>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, alignItems: 'center' }}>
            <StatusTag color={typeCfg?.color ?? 'var(--color-text-tertiary)'} bg="var(--color-bg-secondary)" label={typeCfg?.label ?? detail.knowledge_type} size="small" />
            <StatusTag color={freshCfg?.color ?? 'var(--state-success)'} bg={freshCfg?.bg ?? 'var(--state-success-bg)'} label={freshCfg?.label ?? detail.freshness} size="small" />
            {detail.vector_ready && <span className="rr-muted" style={{ fontSize: 'var(--text-xs)' }}>向量就绪</span>}
          </div>
          <div className="node-preview-meta">
            <span><Sparkles size={12} color="var(--rr-accent)" /> 置信度 {formatConfidence(detail.confidence)}</span>
            <span><Clock3 size={12} /> {formatDateTime(detail.created_at)}</span>
            {detail.requirement_key && <span className="mono">{detail.requirement_key}</span>}
          </div>

          {detail.content && (
            <div className="node-preview-section">
              <div className="node-preview-label">摘要</div>
              <p className="node-preview-summary" style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)', lineHeight: 1.65 }}>{detail.content.slice(0, 400)}</p>
            </div>
          )}

          {properties.length > 0 && (
            <div className="node-preview-section">
              <div className="node-preview-label">基本属性</div>
              <div className="rr-definition" style={{ gridTemplateColumns: '100px minmax(0,1fr)' }}>
                {properties.map(([key, value]) => (
                  <div key={key} style={{ display: 'contents' }}>
                    <dt>{key}</dt>
                    <dd>
                      {typeof value === 'object' && value !== null ? (
                        <span className="mono" style={{ fontSize: 'var(--text-xs)', wordBreak: 'break-all' }}>
                          {JSON.stringify(value)}
                        </span>
                      ) : String(value)}
                    </dd>
                  </div>
                ))}
              </div>
            </div>
          )}

          <div className="node-preview-section">
            <div className="node-preview-label">
              <GitBranch size={12} /> 关联摘要（{relations.length}）
              {subgraph?.truncated && <span className="rr-muted">· 仅展示部分</span>}
            </div>
            {subgraphQuery.isLoading ? (
              <div className="rr-muted">加载关系中...</div>
            ) : relations.length === 0 ? (
              <div className="rr-muted">暂无关联关系（孤立节点）</div>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                {relations.slice(0, 5).map((rel) => (
                  <button
                    key={rel.key}
                    type="button"
                    className="rr-list-row"
                    disabled={!onSelectNode}
                    onClick={() => onSelectNode?.(rel.otherId)}
                    style={{ border: '1px solid var(--color-border-light)', borderRadius: 'var(--radius-sm)', padding: '6px 8px', background: 'var(--color-bg)', cursor: onSelectNode ? 'pointer' : 'default', fontSize: 'var(--text-xs)', textAlign: 'left' }}
                  >
                    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4, color: 'var(--rr-accent)', flexShrink: 0 }}>
                      {rel.outgoing ? <ArrowUpRight size={12} /> : <ArrowDownLeft size={12} />}
                      {rel.edgeType}
                    </span>
                    <span className="rr-truncate" style={{ flex: 1 }}>{rel.otherTitle}</span>
                  </button>
                ))}
                {relations.length > 5 && <span className="rr-muted">还有 {relations.length - 5} 条关系，进入完整详情查看。</span>}
              </div>
            )}
          </div>

          {detail.tags && detail.tags.length > 0 && (
            <div className="node-preview-section">
              <div className="node-preview-label">标签</div>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
                {detail.tags.slice(0, 8).map((tag) => <span key={tag} className="rr-status-badge tone-neutral">#{tag}</span>)}
              </div>
            </div>
          )}

          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', paddingTop: 12, borderTop: '1px solid var(--color-divider)', marginTop: 16 }}>
            <Link to={fullPath} onClick={onClose}>
              <Button variant="primary" size="sm" icon={<ExternalLink size={13} />}>查看完整详情</Button>
            </Link>
            {onExpandNeighbors && (
              <Button variant="secondary" size="sm" icon={<GitBranch size={13} />} loading={expanding} onClick={() => void onExpandNeighbors(detail.knowledge_id)}>
                在图中展开邻居
              </Button>
            )}
          </div>
          <div className="rr-muted" style={{ marginTop: 8, fontSize: 'var(--text-xs)' }}>节点 ID：{shortId(detail.knowledge_id, 12)}</div>
        </div>
      )}
    </Drawer>
  );
}
