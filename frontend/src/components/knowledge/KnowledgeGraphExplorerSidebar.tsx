import { useMemo, useState } from 'react';
import {
  ArrowDownLeft,
  ArrowRight,
  ArrowUpRight,
  Crosshair,
  ExternalLink,
  Info,
  Route,
  X,
} from 'lucide-react';
import type { KnowledgeEntry } from '@/types/knowledge';
import { edgeTypeConfig, freshnessConfig, knowledgeTypeConfig } from '@/constants/statusMappings';
import type {
  ExplorerEdge,
  GraphExplorerLayout,
  GraphExplorerLayoutCommunity,
  GraphPathResult,
} from '@/utils/knowledgeGraph';
import { shortTopic } from '@/utils/knowledgeGraph';

interface KnowledgeGraphExplorerSidebarProps {
  mode: 'map' | 'focus' | 'hierarchy';
  nodes: KnowledgeEntry[];
  edges: ExplorerEdge[];
  layout: GraphExplorerLayout;
  communities: GraphExplorerLayoutCommunity[];
  visibleCommunityCounts: Map<string, number>;
  activeCommunityId: string | null;
  selectedNodeId: string | null;
  selectedEdge: ExplorerEdge | null;
  path: GraphPathResult | null;
  pathPicking: boolean;
  focusDepth: 1 | 2 | 3;
  focusedNodeId: string | null;
  disabledEdgeTypes: Set<string>;
  edgeTypeCounts: Record<string, number>;
  totalProjectNodes: number;
  graphTruncated: boolean;
  onSelectNode: (nodeId: string) => void;
  onClearSelection: () => void;
  onEnterCommunity: (communityId: string) => void;
  onExitCommunity: () => void;
  onOpenFullDetail: (nodeId: string) => void;
  onFocusNode: (nodeId: string) => void;
  onStartPathPick: () => void;
  onCancelPathPick: () => void;
  onClearPath: () => void;
  onSetFocusDepth: (depth: 1 | 2 | 3) => void;
  onToggleEdgeType: (edgeType: string) => void;
}

function EdgeTypePill({ edgeType }: { edgeType: string }) {
  const color = edgeTypeConfig[edgeType]?.color ?? 'var(--color-text-tertiary)';
  const label = edgeTypeConfig[edgeType]?.label ?? edgeType;
  return (
    <span
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        gap: 4,
        fontSize: 'var(--text-xs)',
        fontWeight: 500,
        color,
        background: 'var(--color-bg-secondary)',
        border: '1px solid var(--color-border-light)',
        borderRadius: 4,
        padding: '1px 6px',
        lineHeight: 1.6,
        flexShrink: 0,
      }}
    >
      {label}
    </span>
  );
}

function NodeTypePill({ node }: { node: KnowledgeEntry }) {
  const color = knowledgeTypeConfig[node.knowledge_type]?.color ?? 'var(--color-text-tertiary)';
  const label = knowledgeTypeConfig[node.knowledge_type]?.label ?? node.knowledge_type;
  return (
    <span
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        gap: 4,
        fontSize: 'var(--text-xs)',
        fontWeight: 500,
        color,
        background: 'var(--color-bg-secondary)',
        border: '1px solid var(--color-border-light)',
        borderRadius: 4,
        padding: '1px 6px',
        lineHeight: 1.6,
        flexShrink: 0,
      }}
    >
      <span style={{ width: 5, height: 5, borderRadius: '50%', background: color }} />
      {label}
    </span>
  );
}

function formatPropertyValue(value: unknown): string {
  if (value === null || value === undefined) return '—';
  if (typeof value === 'object') return JSON.stringify(value);
  return String(value);
}

export default function KnowledgeGraphExplorerSidebar({
  mode,
  nodes,
  edges,
  layout,
  communities,
  visibleCommunityCounts,
  activeCommunityId,
  selectedNodeId,
  selectedEdge,
  path,
  pathPicking,
  focusDepth,
  focusedNodeId,
  disabledEdgeTypes,
  edgeTypeCounts,
  totalProjectNodes,
  graphTruncated,
  onSelectNode,
  onClearSelection,
  onEnterCommunity,
  onExitCommunity,
  onOpenFullDetail,
  onFocusNode,
  onStartPathPick,
  onCancelPathPick,
  onClearPath,
  onSetFocusDepth,
  onToggleEdgeType,
}: KnowledgeGraphExplorerSidebarProps) {
  const nodeById = useMemo(() => new Map(nodes.map((n) => [n.knowledge_id, n])), [nodes]);
  const selectedNode = selectedNodeId ? nodeById.get(selectedNodeId) ?? null : null;
  const [nodeQuery, setNodeQuery] = useState('');
  const [nodeLimit, setNodeLimit] = useState(40);
  const accessibleNodes = useMemo(() => {
    const kw = nodeQuery.trim().toLowerCase();
    return nodes
      .filter((n) => !kw || `${n.topic} ${n.title ?? ''} ${n.requirement_key ?? ''} ${(n.tags ?? []).join(' ')}`.toLowerCase().includes(kw))
      .sort((a, b) => a.topic.localeCompare(b.topic, 'zh-CN'));
  }, [nodes, nodeQuery]);

  const visibleCommunityStats = useMemo(() => {
    const counts = new Map<string, { total: number; byType: Record<string, number> }>();
    for (const node of nodes) {
      const cid = layout.nodeCommunity.get(node.knowledge_id) ?? 'other';
      const current = counts.get(cid) ?? { total: 0, byType: {} };
      current.total += 1;
      current.byType[node.knowledge_type] = (current.byType[node.knowledge_type] ?? 0) + 1;
      counts.set(cid, current);
    }
    return counts;
  }, [nodes, layout.nodeCommunity]);

  const presentNodeTypes = useMemo(() => {
    const counts = new Map<string, number>();
    for (const node of nodes) counts.set(node.knowledge_type, (counts.get(node.knowledge_type) ?? 0) + 1);
    return Array.from(counts.entries()).sort((a, b) => b[1] - a[1]);
  }, [nodes]);

  const activeCommunity = activeCommunityId
    ? communities.find((c) => c.id === activeCommunityId) ?? null
    : null;

  const selectedRelations = useMemo(() => {
    if (!selectedNode) return [];
    return edges
      .filter((e) => e.source === selectedNode.knowledge_id || e.target === selectedNode.knowledge_id)
      .map((edge) => {
        const outgoing = edge.source === selectedNode.knowledge_id;
        const otherId = outgoing ? edge.target : edge.source;
        return { edge, outgoing, otherId, other: nodeById.get(otherId) };
      });
  }, [selectedNode, edges, nodeById]);

  const nodeLabel = (id: string) => {
    const node = nodeById.get(id);
    return node ? shortTopic(node.topic, 34) : shortTopic(id, 12);
  };

  const renderOverview = () => (
    <>
      <div className="kg-side-section">
        <div className="kg-side-title-row">
          <span className="kg-side-title">图谱概览</span>
          {graphTruncated && (
            <span className="kg-warn-pill" title="图谱节点超过快照上限，已截断">
              已截断
            </span>
          )}
        </div>
        <div className="kg-stat-grid">
          <div>
            <strong>{nodes.length}</strong>
            <span>当前节点</span>
          </div>
          <div>
            <strong>{edges.length}</strong>
            <span>真实关系</span>
          </div>
          <div>
            <strong>{visibleCommunityStats.size}</strong>
            <span>主题社区</span>
          </div>
          <div>
            <strong>{Math.max(0, totalProjectNodes - nodes.length)}</strong>
            <span>已过滤节点</span>
          </div>
        </div>
      </div>

      <div className="kg-side-section">
        <div className="kg-side-title-row">
          <span className="kg-side-title">主题社区</span>
          <span className="kg-side-subtle">按标签 / 模块 / 标题聚类</span>
        </div>
        <div className="kg-community-list">
          {communities
            .filter((c) => (visibleCommunityCounts.get(c.id) ?? 0) > 0)
            .sort(
              (a, b) =>
                (visibleCommunityStats.get(b.id)?.total ?? 0) -
                (visibleCommunityStats.get(a.id)?.total ?? 0),
            )
            .map((community) => {
              const stat = visibleCommunityStats.get(community.id) ?? { total: 0, byType: {} };
              const isActive = activeCommunityId === community.id;
              return (
                <button
                  key={community.id}
                  type="button"
                  className={`kg-community-item${isActive ? ' active' : ''}`}
                  onClick={() => (isActive ? onExitCommunity() : onEnterCommunity(community.id))}
                  title={community.description}
                >
                  <span
                    className="kg-community-dot"
                    style={{ background: community.color, boxShadow: `0 0 0 3px ${community.color}1F` }}
                  />
                  <span className="kg-community-main">
                    <span className="kg-community-name">{community.label}</span>
                    <span className="kg-community-bar">
                      {Object.entries(stat.byType)
                        .sort((a, b) => b[1] - a[1])
                        .map(([type, count]) => (
                          <span
                            key={type}
                            style={{
                              width: `${(count / Math.max(1, stat.total)) * 100}%`,
                              background: knowledgeTypeConfig[type as keyof typeof knowledgeTypeConfig]?.color ?? 'var(--color-text-tertiary)',
                            }}
                          />
                        ))}
                    </span>
                  </span>
                  <span className="kg-community-count">{stat.total}</span>
                </button>
              );
            })}
        </div>
      </div>

      <div className="kg-side-section">
        <div className="kg-side-title-row">
          <span className="kg-side-title">节点类型</span>
          <span className="kg-side-subtle">视觉编码</span>
        </div>
        <div className="kg-legend-grid">
          {presentNodeTypes.map(([type, count]) => {
            const cfg = knowledgeTypeConfig[type as keyof typeof knowledgeTypeConfig];
            return (
              <div key={type} className="kg-legend-item">
                <span
                  className="kg-legend-dot"
                  style={{ background: cfg?.color ?? 'var(--color-text-tertiary)' }}
                />
                <span>{cfg?.label ?? type}</span>
                <em>{count}</em>
              </div>
            );
          })}
        </div>
      </div>

      <div className="kg-side-section">
        <div className="kg-side-title-row">
          <span className="kg-side-title">关系类型</span>
          <span className="kg-side-subtle">点击筛选连线</span>
        </div>
        <div className="kg-legend-grid">
          {Object.entries(edgeTypeCounts)
            .sort((a, b) => b[1] - a[1])
            .map(([type, count]) => {
              const cfg = edgeTypeConfig[type];
              const disabled = disabledEdgeTypes.has(type);
              return (
                <button
                  key={type}
                  type="button"
                  className={`kg-legend-item kg-legend-button${disabled ? ' disabled' : ''}`}
                  onClick={() => onToggleEdgeType(type)}
                  title={disabled ? '点击显示该关系' : '点击隐藏该关系'}
                  aria-pressed={!disabled}
                >
                  <span
                    className="kg-legend-line"
                    style={{ background: disabled ? 'var(--color-border)' : cfg?.color ?? 'var(--color-text-tertiary)' }}
                  />
                  <span>{cfg?.label ?? type}</span>
                  <em>{count}</em>
                </button>
              );
            })}
        </div>
      </div>

      <div className="kg-side-section">
        <div className="kg-side-title-row">
          <span className="kg-side-title">节点列表</span>
          <span className="kg-side-subtle">键盘可用 · Enter 选中</span>
        </div>
        <label className="sr-only" htmlFor="graph-node-search">搜索节点列表</label>
        <input
          id="graph-node-search"
          value={nodeQuery}
          onChange={(e) => { setNodeQuery(e.target.value); setNodeLimit(40); }}
          placeholder="搜索节点标题 / 需求编号 / 标签…"
          className="knowledge-input"
          style={{ width: '100%', marginBottom: 8 }}
        />
        <div role="listbox" aria-label="图谱节点列表" style={{ display: 'flex', flexDirection: 'column', gap: 4, maxHeight: 260, overflowY: 'auto' }}>
          {accessibleNodes.slice(0, nodeLimit).map((node) => {
            const cfg = knowledgeTypeConfig[node.knowledge_type];
            return (
              <button
                key={node.knowledge_id}
                type="button"
                role="option"
                aria-selected={selectedNodeId === node.knowledge_id}
                className="knowledge-node-row"
                onClick={() => onSelectNode(node.knowledge_id)}
                onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onSelectNode(node.knowledge_id); } }}
              >
                <span style={{ width: 6, height: 6, borderRadius: '50%', background: cfg?.color ?? 'var(--color-text-tertiary)', flexShrink: 0 }} />
                <span className="rr-truncate" style={{ flex: 1, fontSize: 'var(--text-xs)' }}>{node.topic}</span>
                <span style={{ fontSize: 12, color: 'var(--color-text-tertiary)', flexShrink: 0 }}>{cfg?.label ?? node.knowledge_type}</span>
              </button>
            );
          })}
          {accessibleNodes.length === 0 && <span className="rr-muted">没有匹配的节点</span>}
        </div>
        {accessibleNodes.length > nodeLimit && (
          <button type="button" className="knowledge-link-btn" style={{ marginTop: 6 }} onClick={() => setNodeLimit((v) => v + 40)}>
            显示更多节点（剩余 {accessibleNodes.length - nodeLimit}）
          </button>
        )}
      </div>

      <div className="kg-side-note">
        <Info size={13} />
        <span>社区用于空间布局与主题浏览，依据现有标签、模块、版本与标题自动聚类；连线仅来自真实知识关系数据。</span>
      </div>
    </>
  );

  const renderNodeInspector = (node: KnowledgeEntry) => {
    const freshCfg = freshnessConfig[node.freshness] ?? freshnessConfig.active;
    const communityId = layout.nodeCommunity.get(node.knowledge_id);
    const community = communityId ? communities.find((c) => c.id === communityId) : undefined;
    const sourceEntries = Object.entries(node.source ?? {}).filter(
      ([, value]) => value !== null && value !== undefined && value !== '',
    );
    const propertyEntries = Object.entries(node.properties ?? {}).filter(
      ([, value]) => value !== null && value !== undefined && value !== '',
    );
    const isFocusCenter = mode === 'focus' && focusedNodeId === node.knowledge_id;
    const relationLimit = 80;
    return (
      <>
        <div className="kg-side-header">
          <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
            <NodeTypePill node={node} />
            <span
              className="kg-freshness-pill"
              style={{ color: freshCfg.color, background: freshCfg.bg }}
            >
              {freshCfg.label}
            </span>
            {node.requirement_key && <code className="kg-key-code">{node.requirement_key}</code>}
            {node.version != null && node.version > 1 && (
              <span className="kg-side-subtle">v{node.version}</span>
            )}
          </div>
          <button
            type="button"
            className="kg-icon-btn"
            title="关闭详情"
            onClick={onClearSelection}
          >
            <X size={15} />
          </button>
        </div>

        <div style={{ padding: '0 16px 14px' }}>
          <h3 className="kg-inspector-title">{node.topic}</h3>
          {community && (
            <button
              type="button"
              className="kg-community-chip"
              onClick={() => onEnterCommunity(community.id)}
              title="进入所属主题社区"
            >
              <span style={{ background: community.color }} />
              {community.label}
            </button>
          )}
          {(node.content_preview || node.content) && (
            <p className="kg-inspector-desc">
              {node.content_preview || shortTopic(node.content ?? '', 220)}
            </p>
          )}
          {(node.tags ?? []).length > 0 && (
            <div className="kg-tag-row">
              {(node.tags ?? []).slice(0, 12).map((tag) => (
                <span key={tag} className="kg-tag">
                  {tag}
                </span>
              ))}
            </div>
          )}

          <div className="kg-inspector-actions">
            <button type="button" className="kg-action-btn primary" onClick={() => onOpenFullDetail(node.knowledge_id)}>
              <ExternalLink size={13} /> 查看完整详情
            </button>
            {!isFocusCenter ? (
              <button type="button" className="kg-action-btn" onClick={() => onFocusNode(node.knowledge_id)}>
                <Crosshair size={13} /> 以它为中心探索
              </button>
            ) : null}
            {pathPicking ? (
              <button type="button" className="kg-action-btn active" onClick={onCancelPathPick}>
                <Route size={13} /> 取消路径选择
              </button>
            ) : (
              <button type="button" className="kg-action-btn" onClick={onStartPathPick}>
                <Route size={13} /> 关系路径追踪
              </button>
            )}
          </div>

          {isFocusCenter && (
            <div className="kg-depth-row">
              <span className="kg-side-subtle">探索深度</span>
              <div className="kg-depth-segment">
                {([1, 2] as const).map((depth) => (
                  <button
                    key={depth}
                    type="button"
                    className={focusDepth === depth ? 'active' : ''}
                    onClick={() => onSetFocusDepth(depth)}
                  >
                    {depth === 1 ? '一度关联' : '展开二度'}
                  </button>
                ))}
              </div>
            </div>
          )}

          {pathPicking && (
            <div className="kg-path-pick-banner">
              <Route size={13} />
              <span>请点击画布中的目标节点，高亮真实关系路径</span>
            </div>
          )}

          {path && (
            <div className="kg-path-card">
              <div className="kg-path-card-head">
                <span>
                  <Route size={12} /> 关系路径 · {path.nodeIds.length - 1} 步
                </span>
                <button type="button" onClick={onClearPath}>
                  清除
                </button>
              </div>
              <div className="kg-path-chain">
                {path.nodeIds.map((id, idx) => (
                  <span key={`${id}-${idx}`} className="kg-path-node">
                    <button type="button" onClick={() => onSelectNode(id)}>
                      {nodeLabel(id)}
                    </button>
                    {idx < path.edges.length && (
                      <span className="kg-path-edge">
                        <EdgeTypePill edgeType={path.edges[idx].edge_type} />
                        <ArrowRight size={11} />
                      </span>
                    )}
                  </span>
                ))}
              </div>
            </div>
          )}

          {sourceEntries.length > 0 && (
            <details className="kg-detail-block">
              <summary>来源信息</summary>
              <div className="kg-kv-list">
                {sourceEntries.slice(0, 10).map(([key, value]) => (
                  <div key={key} className="kg-kv-row">
                    <span>{key}</span>
                    <em title={formatPropertyValue(value)}>{formatPropertyValue(value)}</em>
                  </div>
                ))}
              </div>
            </details>
          )}

          {propertyEntries.length > 0 && (
            <details className="kg-detail-block">
              <summary>属性信息</summary>
              <div className="kg-kv-list">
                {propertyEntries.slice(0, 12).map(([key, value]) => (
                  <div key={key} className="kg-kv-row">
                    <span>{key}</span>
                    <em title={formatPropertyValue(value)}>{formatPropertyValue(value)}</em>
                  </div>
                ))}
              </div>
            </details>
          )}
        </div>

        <div className="kg-side-section">
          <div className="kg-side-title-row">
            <span className="kg-side-title">关联关系</span>
            <span className="kg-side-subtle">{selectedRelations.length} 条真实关系</span>
          </div>
          {selectedRelations.length === 0 ? (
            <div className="kg-empty-relations">
              该节点暂无直接关联关系。
              {mode === 'map' && ' 可切换到关系探索或通过搜索定位关联知识。'}
            </div>
          ) : (
            <div className="kg-relations-list">
              {selectedRelations.slice(0, relationLimit).map(({ edge, outgoing, otherId, other }) => (
                <button
                  key={edge.key}
                  type="button"
                  className="kg-relation-item"
                  onClick={() => onSelectNode(otherId)}
                >
                  <span className="kg-relation-direction">
                    {outgoing ? <ArrowUpRight size={13} /> : <ArrowDownLeft size={13} />}
                  </span>
                  <span className="kg-relation-main">
                    <span className="kg-relation-title">{other ? shortTopic(other.topic, 36) : shortTopic(otherId, 12)}</span>
                    <span className="kg-relation-meta">
                      <EdgeTypePill edgeType={edge.edge_type} />
                      {other && <NodeTypePill node={other} />}
                    </span>
                  </span>
                </button>
              ))}
              {selectedRelations.length > relationLimit && (
                <div className="kg-side-subtle" style={{ padding: '4px 2px' }}>
                  还有 {selectedRelations.length - relationLimit} 条关系，可在完整详情中查看
                </div>
              )}
            </div>
          )}
        </div>
      </>
    );
  };

  const renderEdgeInspector = (edge: ExplorerEdge) => {
    const source = nodeById.get(edge.source);
    const target = nodeById.get(edge.target);
    const cfg = edgeTypeConfig[edge.edge_type];
    const props = edge.properties ?? {};
    const entries = Object.entries(props).filter(
      ([, value]) => value !== null && value !== undefined && value !== '',
    );
    return (
      <>
        <div className="kg-side-header">
          <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
            <span className="kg-side-title">关系详情</span>
            <EdgeTypePill edgeType={edge.edge_type} />
          </div>
          <button type="button" className="kg-icon-btn" title="关闭关系详情" onClick={onClearSelection}>
            <X size={15} />
          </button>
        </div>
        <div style={{ padding: '0 16px 14px' }}>
          <div className="kg-edge-endpoints">
            <button type="button" onClick={() => onSelectNode(edge.source)} disabled={!source}>
              {source ? shortTopic(source.topic, 40) : shortTopic(edge.source, 12)}
            </button>
            <span className="kg-edge-arrow" style={{ color: cfg?.color ?? 'var(--color-text-tertiary)' }}>
              <ArrowRight size={16} />
            </span>
            <button type="button" onClick={() => onSelectNode(edge.target)} disabled={!target}>
              {target ? shortTopic(target.topic, 40) : shortTopic(edge.target, 12)}
            </button>
          </div>
          <div className="kg-edge-type-line">
            <span style={{ color: cfg?.color ?? 'var(--color-text-tertiary)', fontWeight: 600 }}>
              {cfg?.label ?? edge.edge_type}
            </span>
            <code>{edge.edge_type}</code>
          </div>
          {entries.length === 0 ? (
            <div className="kg-empty-relations">该关系暂无附加属性。</div>
          ) : (
            <div className="kg-kv-list" style={{ marginTop: 10 }}>
              {entries.map(([key, value]) => (
                <div key={key} className="kg-kv-row">
                  <span>{key}</span>
                  <em title={formatPropertyValue(value)}>{formatPropertyValue(value)}</em>
                </div>
              ))}
            </div>
          )}
          <div className="kg-inspector-actions" style={{ marginTop: 12 }}>
            {source && (
              <button type="button" className="kg-action-btn" onClick={() => onFocusNode(source.knowledge_id)}>
                <Crosshair size={13} /> 聚焦来源节点
              </button>
            )}
            {target && (
              <button type="button" className="kg-action-btn" onClick={() => onFocusNode(target.knowledge_id)}>
                <Crosshair size={13} /> 聚焦目标节点
              </button>
            )}
          </div>
        </div>
      </>
    );
  };

  return (
    <aside className="kg-sidebar" aria-label="知识图谱侧边栏">
      {selectedEdge
        ? renderEdgeInspector(selectedEdge)
        : selectedNode
          ? renderNodeInspector(selectedNode)
          : (
            <>
              {activeCommunity && mode === 'map' && (
                <div className="kg-side-section kg-active-community-card">
                  <div className="kg-side-title-row">
                    <span className="kg-side-title" style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                      <span
                        style={{
                          width: 8,
                          height: 8,
                          borderRadius: '50%',
                          background: activeCommunity.color,
                        }}
                      />
                      {activeCommunity.label}
                    </span>
                    <button type="button" className="kg-action-btn" onClick={onExitCommunity}>
                      返回全局
                    </button>
                  </div>
                  <p className="kg-inspector-desc" style={{ marginTop: 6 }}>
                    {activeCommunity.description}
                  </p>
                </div>
              )}
              {renderOverview()}
            </>
          )}
    </aside>
  );
}
