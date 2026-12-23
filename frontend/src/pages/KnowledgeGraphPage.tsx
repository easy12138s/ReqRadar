import { useMemo, useState } from 'react';
import { keepPreviousData, useMutation, useQuery } from '@tanstack/react-query';
import { Empty, Spin, message } from 'antd';
import { useParams } from 'react-router-dom';
import {
  ChevronLeft,
  ChevronRight,
  Download,
  GitBranch,
  ListTree,
  Network,
  RotateCcw,
  Search,
} from 'lucide-react';
import {
  getKnowledgeGraph,
  getKnowledgeGraphTree,
  getKnowledgeSubgraph,
} from '@/api/knowledge';
import type {
  KnowledgeEntry,
  KnowledgeGraphEdge,
  KnowledgeType,
} from '@/types/knowledge';
import KnowledgeGraphCanvas from '@/components/knowledge/KnowledgeGraphCanvas';
import NodeDetailDrawer from '@/components/knowledge/NodeDetailDrawer';
import Button from '@/components/ui/Button';
import StatusTag from '@/components/ui/StatusTag';
import { freshnessConfig, knowledgeTypeConfig } from '@/constants/statusMappings';
import {
  getEdgeTypeColor,
  getEdgeTypeLabel,
  getKnowledgeTypeColor,
  getKnowledgeTypeLabel,
} from '@/utils/knowledgeFormat';
import { formatTimeAgo } from '@/utils/format';

const ALL_TYPES = Object.keys(knowledgeTypeConfig) as KnowledgeType[];
const LIMIT_OPTIONS = [100, 200, 300, 500];
const TYPE_ORDER = Object.keys(knowledgeTypeConfig) as KnowledgeType[];

function extractErrorMessage(err: unknown, fallback: string): string {
  const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  if (typeof detail === 'string') return detail;
  if (detail && typeof detail === 'object' && 'error' in detail) {
    const inner = (detail as { error?: { message?: string } }).error;
    if (inner?.message) return inner.message;
  }
  return fallback;
}

function mergeGraph(
  baseNodes: KnowledgeEntry[],
  baseEdges: KnowledgeGraphEdge[],
  extraNodes: KnowledgeEntry[],
  extraEdges: KnowledgeGraphEdge[],
) {
  const nodeMap = new Map<string, KnowledgeEntry>();
  for (const n of baseNodes) nodeMap.set(n.knowledge_id, n);
  for (const n of extraNodes) {
    if (!nodeMap.has(n.knowledge_id)) nodeMap.set(n.knowledge_id, n);
  }
  const edgeMap = new Map<string, KnowledgeGraphEdge>();
  for (const e of [...baseEdges, ...extraEdges]) {
    edgeMap.set(`${e.source}|${e.target}|${e.edge_type}`, e);
  }
  return { nodes: Array.from(nodeMap.values()), edges: Array.from(edgeMap.values()) };
}

function EdgeBadge({
  edgeType,
  direction,
  incomingLabel,
}: {
  edgeType: string;
  direction?: 'out' | 'in';
  incomingLabel?: string;
}) {
  const color = getEdgeTypeColor(edgeType);
  const label = direction === 'in' && incomingLabel ? incomingLabel : getEdgeTypeLabel(edgeType);
  return (
    <span
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        gap: 2,
        fontSize: 10,
        fontWeight: 500,
        color,
        background: `${color}14`,
        borderRadius: 4,
        padding: '1px 6px',
        flexShrink: 0,
        lineHeight: 1.6,
      }}
    >
      {direction === 'out' && '→ '}
      {direction === 'in' && '← '}
      {label}
    </span>
  );
}

function NodeTypeBadge({ type }: { type: string }) {
  const color = getKnowledgeTypeColor(type);
  return (
    <span
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        fontSize: 10,
        fontWeight: 500,
        color,
        background: `${color}14`,
        borderRadius: 4,
        padding: '1px 6px',
        flexShrink: 0,
        lineHeight: 1.6,
      }}
    >
      {getKnowledgeTypeLabel(type)}
    </span>
  );
}

export default function KnowledgeGraphPage() {
  const { projectId = '' } = useParams<{ projectId: string }>();
  const [view, setView] = useState<'graph' | 'tree'>('graph');
  const [queryInput, setQueryInput] = useState('');
  const [query, setQuery] = useState('');
  const [status, setStatus] = useState('approved');
  const [freshness, setFreshness] = useState('');
  const [limit, setLimit] = useState(200);
  const [offset, setOffset] = useState(0);
  const [selectedTypes, setSelectedTypes] = useState<Set<KnowledgeType>>(new Set(ALL_TYPES));
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [extra, setExtra] = useState<{ nodes: KnowledgeEntry[]; edges: KnowledgeGraphEdge[] }>({
    nodes: [],
    edges: [],
  });

  const graphQuery = useQuery({
    queryKey: ['knowledge-graph', projectId, status, freshness, query, limit, offset, Array.from(selectedTypes).sort()],
    queryFn: () =>
      getKnowledgeGraph(projectId, {
        node_types: TYPE_ORDER.filter((t) => selectedTypes.has(t)),
        status,
        freshness: freshness || undefined,
        q: query || undefined,
        limit,
        offset,
      }),
    enabled: !!projectId && view === 'graph' && selectedTypes.size > 0,
    placeholderData: keepPreviousData,
  });

  const treeQuery = useQuery({
    queryKey: ['knowledge-graph-tree', projectId, status, query, offset],
    queryFn: () => getKnowledgeGraphTree(projectId, { status, q: query || undefined, limit: 100, offset }),
    enabled: !!projectId && view === 'tree',
    placeholderData: keepPreviousData,
  });

  const expandMutation = useMutation({
    mutationFn: (nodeId: string) => getKnowledgeSubgraph(projectId, nodeId, { depth: 1, max_nodes: 60 }),
    onSuccess: (data) => {
      const baseNodes = graphQuery.data?.nodes ?? [];
      const baseEdges = graphQuery.data?.edges ?? [];
      const merged = mergeGraph(baseNodes, baseEdges, [...extra.nodes, ...data.nodes], [
        ...extra.edges,
        ...data.edges,
      ]);
      const knownIds = new Set(mergeGraph(baseNodes, baseEdges, extra.nodes, extra.edges).nodes.map((n) => n.knowledge_id));
      const addedNodes = data.nodes.filter((n) => !knownIds.has(n.knowledge_id));
      setExtra({
        nodes: merged.nodes.filter((n) => !baseNodes.some((b) => b.knowledge_id === n.knowledge_id)),
        edges: merged.edges.filter(
          (e) => !baseEdges.some((b) => b.source === e.source && b.target === e.target && b.edge_type === e.edge_type),
        ),
      });
      if (addedNodes.length > 0) {
        message.success(`已展开 ${addedNodes.length} 个邻居节点`);
      } else {
        message.info('没有更多可展开的邻居节点');
      }
    },
    onError: (err: unknown) => message.error(extractErrorMessage(err, '展开邻居失败')),
  });

  const applyQuery = () => {
    setQuery(queryInput.trim());
    setOffset(0);
    setExtra({ nodes: [], edges: [] });
  };

  const clearFilters = () => {
    setQueryInput('');
    setQuery('');
    setStatus('approved');
    setFreshness('');
    setLimit(200);
    setOffset(0);
    setSelectedTypes(new Set(ALL_TYPES));
    setExtra({ nodes: [], edges: [] });
  };

  const toggleType = (type: KnowledgeType) => {
    setSelectedTypes((prev) => {
      const next = new Set(prev);
      if (next.has(type)) next.delete(type);
      else next.add(type);
      return next;
    });
    setOffset(0);
    setExtra({ nodes: [], edges: [] });
  };

  const activeFilterCount =
    (query ? 1 : 0) +
    (status !== 'approved' ? 1 : 0) +
    (freshness ? 1 : 0) +
    (selectedTypes.size !== ALL_TYPES.length ? 1 : 0);

  const graphData = graphQuery.data;
  const merged = useMemo(
    () => mergeGraph(graphData?.nodes ?? [], graphData?.edges ?? [], extra.nodes, extra.edges),
    [graphData, extra],
  );

  const treeData = treeQuery.data;
  const treeView = useMemo(() => {
    if (!treeData) return null;
    const reqMap = new Map(treeData.requirements.map((r) => [r.knowledge_id, r]));
    const assetMap = new Map(treeData.assets.map((a) => [a.knowledge_id, a]));
    const linksByReq = new Map<string, KnowledgeGraphEdge[]>();
    for (const link of treeData.links) {
      if (reqMap.has(link.source)) {
        const arr = linksByReq.get(link.source) ?? [];
        arr.push(link);
        linksByReq.set(link.source, arr);
      }
      if (reqMap.has(link.target)) {
        const arr = linksByReq.get(link.target) ?? [];
        arr.push(link);
        linksByReq.set(link.target, arr);
      }
    }
    return { reqMap, assetMap, linksByReq };
  }, [treeData]);

  const pageStart = graphData ? graphData.offset + 1 : 0;
  const pageEnd = graphData ? graphData.offset + graphData.nodes.length : 0;
  const treeTotal = treeData?.total ?? 0;
  const treeHasMore = treeData?.has_more ?? false;

  const handleExport = () => {
    const payload =
      view === 'graph'
        ? {
            project_id: projectId,
            view: 'graph',
            exported_at: new Date().toISOString(),
            total: graphData?.total ?? merged.nodes.length,
            node_count: merged.nodes.length,
            edge_count: merged.edges.length,
            nodes: merged.nodes.map((n) => ({
              id: n.knowledge_id,
              type: n.knowledge_type,
              title: n.topic,
              freshness: n.freshness,
              status: n.status,
              version: n.version,
              requirement_key: n.requirement_key,
              vector_ready: n.vector_ready,
              tags: n.tags,
              properties: n.properties,
            })),
            edges: merged.edges,
          }
        : {
            project_id: projectId,
            view: 'tree',
            exported_at: new Date().toISOString(),
            total: treeData?.total ?? 0,
            requirements: treeData?.requirements ?? [],
            assets: treeData?.assets ?? [],
            links: treeData?.links ?? [],
          };
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = `knowledge-${view}-${projectId.slice(0, 8)}.json`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
    message.success('已导出当前图谱数据');
  };

  return (
    <div>
      <div className="knowledge-toolbar">
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <div style={{ display: 'inline-flex', gap: 2, background: 'var(--color-bg-secondary)', padding: 3, borderRadius: 8 }}>
            <button
              type="button"
              className={`knowledge-segment${view === 'graph' ? ' active' : ''}`}
              onClick={() => {
                setView('graph');
                setOffset(0);
              }}
            >
              <Network size={13} /> 网图
            </button>
            <button
              type="button"
              className={`knowledge-segment${view === 'tree' ? ' active' : ''}`}
              onClick={() => {
                setView('tree');
                setOffset(0);
              }}
            >
              <ListTree size={13} /> 关系树
            </button>
          </div>
          <div style={{ position: 'relative', flex: '1 1 230px', maxWidth: 360 }}>
            <Search
              size={14}
              style={{
                position: 'absolute',
                left: 10,
                top: '50%',
                transform: 'translateY(-50%)',
                color: 'var(--color-text-tertiary)',
                pointerEvents: 'none',
              }}
            />
            <input
              type="text"
              value={queryInput}
              onChange={(e) => setQueryInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') applyQuery();
              }}
              placeholder="搜索标题 / 需求主键（回车）"
              className="knowledge-input"
              style={{ width: '100%', paddingLeft: 32 }}
            />
          </div>
          <Button variant="ghost" size="small" icon={<Search size={13} />} onClick={applyQuery}>
            搜索
          </Button>
          {activeFilterCount > 0 && (
            <Button variant="ghost" size="small" icon={<RotateCcw size={13} />} onClick={clearFilters}>
              清除筛选 ({activeFilterCount})
            </Button>
          )}
          <Button
            variant="ghost"
            size="small"
            icon={<Download size={13} />}
            disabled={view === 'graph' ? merged.nodes.length === 0 : !treeData || treeData.requirements.length === 0}
            onClick={handleExport}
          >
            导出 JSON
          </Button>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginTop: 10 }}>
          <select
            value={status}
            onChange={(e) => {
              setStatus(e.target.value);
              setOffset(0);
              setExtra({ nodes: [], edges: [] });
            }}
            className="knowledge-select"
            aria-label="节点状态"
          >
            <option value="approved">已生效</option>
            <option value="archived">已归档</option>
            <option value="all">全部状态</option>
          </select>
          {view === 'graph' && (
            <>
              <select
                value={freshness}
                onChange={(e) => {
                  setFreshness(e.target.value);
                  setOffset(0);
                  setExtra({ nodes: [], edges: [] });
                }}
                className="knowledge-select"
                aria-label="新鲜度"
              >
                <option value="">全部新鲜度</option>
                {(Object.entries(freshnessConfig) as [string, { label: string }][]).map(([key, cfg]) => (
                  <option key={key} value={key}>
                    {cfg.label}
                  </option>
                ))}
              </select>
              <select
                value={limit}
                onChange={(e) => {
                  setLimit(Number(e.target.value));
                  setOffset(0);
                  setExtra({ nodes: [], edges: [] });
                }}
                className="knowledge-select"
                aria-label="节点上限"
              >
                {LIMIT_OPTIONS.map((n) => (
                  <option key={n} value={n}>
                    {n} 节点
                  </option>
                ))}
              </select>
            </>
          )}
          {view === 'graph' && (
            <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', flex: 1 }}>
              {TYPE_ORDER.map((type) => {
                const on = selectedTypes.has(type);
                const cfg = knowledgeTypeConfig[type];
                return (
                  <button
                    key={type}
                    type="button"
                    onClick={() => toggleType(type)}
                    className={`knowledge-type-chip${on ? ' active' : ''}`}
                    aria-pressed={on}
                    title={`${on ? '点击隐藏' : '点击显示'}${cfg.label}`}
                  >
                    <span style={{ width: 7, height: 7, borderRadius: '50%', background: cfg.color, opacity: on ? 1 : 0.35 }} />
                    {cfg.label}
                  </button>
                );
              })}
              <button
                type="button"
                className="knowledge-link-btn"
                onClick={() => {
                  setSelectedTypes(new Set(ALL_TYPES));
                  setOffset(0);
                  setExtra({ nodes: [], edges: [] });
                }}
              >
                全选
              </button>
              <button
                type="button"
                className="knowledge-link-btn"
                onClick={() => {
                  setSelectedTypes(new Set());
                  setOffset(0);
                  setExtra({ nodes: [], edges: [] });
                }}
              >
                清空
              </button>
            </div>
          )}
        </div>
      </div>

      {view === 'graph' ? (
        <>
          {selectedTypes.size === 0 ? (
            <div className="knowledge-panel" style={{ padding: '56px 0' }}>
              <Empty description="请至少选择一种节点类型">
                <Button variant="primary" onClick={() => setSelectedTypes(new Set(ALL_TYPES))}>
                  显示全部类型
                </Button>
              </Empty>
            </div>
          ) : graphQuery.isLoading && !graphData ? (
            <div className="knowledge-panel" style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', height: 420 }}>
              <Spin />
            </div>
          ) : graphQuery.isError ? (
            <div className="knowledge-panel" style={{ padding: '56px 0' }}>
              <Empty description="加载知识图谱失败">
                <Button variant="primary" onClick={() => void graphQuery.refetch()}>
                  重试
                </Button>
              </Empty>
            </div>
          ) : merged.nodes.length === 0 ? (
            <div className="knowledge-panel" style={{ padding: '56px 0' }}>
              <Empty description="没有符合筛选条件的知识节点">
                {activeFilterCount > 0 && (
                  <Button variant="primary" onClick={clearFilters}>
                    清除筛选
                  </Button>
                )}
              </Empty>
            </div>
          ) : (
            <>
              <KnowledgeGraphCanvas
                nodes={merged.nodes}
                edges={merged.edges}
                onSelectNode={(id) => setSelectedNodeId(id)}
              />
              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: 12,
                  marginTop: 12,
                  flexWrap: 'wrap',
                  fontSize: 'var(--text-xs)',
                  color: 'var(--color-text-tertiary)',
                }}
              >
                <span>
                  {graphData && graphData.total > 0
                    ? `当前展示 ${pageStart}-${pageEnd} / 共 ${graphData.total} 个节点 · ${merged.edges.length} 条关系`
                    : `共 ${merged.nodes.length} 个节点 · ${merged.edges.length} 条关系`}
                  {extra.nodes.length > 0 ? `（含展开 ${extra.nodes.length} 个邻居）` : ''}
                  {graphData?.has_more ? ' · 结果较多，可减少类型或关键词缩小范围' : ''}
                </span>
                {graphData && graphData.total > limit && (
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                    <Button
                      variant="ghost"
                      size="small"
                      icon={<ChevronLeft size={13} />}
                      disabled={offset <= 0}
                      onClick={() => {
                        setOffset(Math.max(0, offset - limit));
                        setExtra({ nodes: [], edges: [] });
                      }}
                    >
                      上一页
                    </Button>
                    <span>
                      第 {Math.floor(offset / limit) + 1} / {Math.max(1, Math.ceil(graphData.total / limit))} 页
                    </span>
                    <Button
                      variant="ghost"
                      size="small"
                      icon={<ChevronRight size={13} />}
                      disabled={!graphData.has_more}
                      onClick={() => {
                        setOffset(offset + limit);
                        setExtra({ nodes: [], edges: [] });
                      }}
                    >
                      下一页
                    </Button>
                  </div>
                )}
              </div>
            </>
          )}
        </>
      ) : treeQuery.isLoading && !treeData ? (
        <div className="knowledge-panel" style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', height: 320 }}>
          <Spin />
        </div>
      ) : treeQuery.isError ? (
        <div className="knowledge-panel" style={{ padding: '56px 0' }}>
          <Empty description="加载需求关系树失败">
            <Button variant="primary" onClick={() => void treeQuery.refetch()}>
              重试
            </Button>
          </Empty>
        </div>
      ) : !treeData || treeData.requirements.length === 0 ? (
        <div className="knowledge-panel" style={{ padding: '56px 0' }}>
          <Empty description={query ? '没有匹配的需求' : '当前还没有需求知识投影'}>
            {query && (
              <Button variant="primary" onClick={() => { setQueryInput(''); setQuery(''); }}>
                清除搜索
              </Button>
            )}
          </Empty>
        </div>
      ) : (
        <>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
            {treeData.requirements.map((req) => {
              const links = treeView?.linksByReq.get(req.knowledge_id) ?? [];
              const dedupe = new Set<string>();
              const relationRows: Array<{
                key: string;
                edgeType: string;
                outgoing: boolean;
                otherId: string;
                other: KnowledgeEntry | undefined;
              }> = [];
              for (const link of links) {
                const outgoing = link.source === req.knowledge_id;
                const otherId = outgoing ? link.target : link.source;
                if (otherId === req.knowledge_id) continue;
                const key = `${otherId}|${link.edge_type}|${outgoing ? 'out' : 'in'}`;
                if (dedupe.has(key)) continue;
                dedupe.add(key);
                const other = treeView?.reqMap.get(otherId) ?? treeView?.assetMap.get(otherId);
                if (!other) continue;
                relationRows.push({ key, edgeType: link.edge_type, outgoing, otherId, other });
              }
              const otherRequirements = relationRows.filter((r) => treeView?.reqMap.has(r.otherId));
              const assets = relationRows.filter((r) => !treeView?.reqMap.has(r.otherId));
              const freshCfg = freshnessConfig[req.freshness] ?? freshnessConfig.active;
              const version = Number((req.properties?.version as string | number | undefined) ?? req.version ?? '');
              return (
                <div key={req.knowledge_id} className="knowledge-tree-card">
                  <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: 12 }}>
                    <button
                      type="button"
                      onClick={() => setSelectedNodeId(req.knowledge_id)}
                      style={{
                        display: 'flex',
                        flexDirection: 'column',
                        gap: 6,
                        flex: 1,
                        minWidth: 0,
                        textAlign: 'left',
                        background: 'transparent',
                        border: 'none',
                        padding: 0,
                        cursor: 'pointer',
                      }}
                    >
                      <span style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                        <span style={{ fontSize: 'var(--text-base)', fontWeight: 600, color: 'var(--color-text-primary)' }}>
                          {req.topic}
                        </span>
                        <StatusTag
                          color={freshCfg.color}
                          bg={freshCfg.bg}
                          label={freshCfg.label}
                          size="small"
                        />
                        {req.requirement_key && (
                          <code style={{ fontSize: 11, color: 'var(--color-text-tertiary)' }}>{req.requirement_key}</code>
                        )}
                        {!Number.isNaN(version) && version > 0 && (
                          <span style={{ fontSize: 11, color: 'var(--color-text-tertiary)' }}>版本 {version}</span>
                        )}
                        {req.updated_at && (
                          <span style={{ fontSize: 11, color: 'var(--color-text-quaternary)' }}>
                            更新于 {formatTimeAgo(req.updated_at || req.created_at)}
                          </span>
                        )}
                      </span>
                      {req.content_preview && (
                        <span
                          style={{
                            fontSize: 'var(--text-xs)',
                            color: 'var(--color-text-tertiary)',
                            lineHeight: 1.55,
                            overflow: 'hidden',
                            display: '-webkit-box',
                            WebkitLineClamp: 2,
                            WebkitBoxOrient: 'vertical',
                          }}
                        >
                          {req.content_preview}
                        </span>
                      )}
                    </button>
                    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, flexShrink: 0 }}>
                      <span
                        style={{
                          width: 7,
                          height: 7,
                          borderRadius: '50%',
                          background: req.vector_ready ? 'var(--state-success)' : 'var(--color-text-quaternary)',
                        }}
                        title={req.vector_ready ? '向量就绪' : '向量未生成'}
                      />
                      <Button variant="ghost" size="small" onClick={() => setSelectedNodeId(req.knowledge_id)}>
                        查看详情
                      </Button>
                    </span>
                  </div>

                  {otherRequirements.length > 0 && (
                    <div style={{ marginTop: 12, paddingTop: 10, borderTop: '1px solid var(--color-divider)' }}>
                      <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)', marginBottom: 6, display: 'flex', alignItems: 'center', gap: 5 }}>
                        <GitBranch size={12} /> 版本 / 需求关系
                      </div>
                      <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
                        {otherRequirements.map((rel) => (
                          <button
                            key={rel.key}
                            type="button"
                            className="knowledge-relation-row"
                            onClick={() => setSelectedNodeId(rel.otherId)}
                          >
                            <EdgeBadge
                              edgeType={rel.edgeType}
                              direction={rel.outgoing ? 'out' : 'in'}
                              incomingLabel={
                                rel.edgeType === 'supersedes'
                                  ? '被替代'
                                  : rel.edgeType === 'version_of'
                                    ? '被版本引用'
                                    : undefined
                              }
                            />
                            <span style={{ flex: 1, minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)' }}>
                              {rel.other?.topic ?? rel.otherId}
                            </span>
                            {rel.other && (
                              <StatusTag
                                color={freshnessConfig[rel.other.freshness]?.color ?? '#6B7280'}
                                bg={freshnessConfig[rel.other.freshness]?.bg ?? 'rgba(107,114,128,0.1)'}
                                label={freshnessConfig[rel.other.freshness]?.label ?? rel.other.freshness}
                                size="small"
                              />
                            )}
                          </button>
                        ))}
                      </div>
                    </div>
                  )}

                  {assets.length > 0 ? (
                    <div style={{ marginTop: 12, paddingTop: 10, borderTop: '1px solid var(--color-divider)' }}>
                      <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)', marginBottom: 6 }}>
                        关联知识资产 ({assets.length})
                      </div>
                      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(230px, 1fr))', gap: 6 }}>
                        {assets.map((rel) => (
                          <button
                            key={rel.key}
                            type="button"
                            className="knowledge-asset-chip"
                            onClick={() => setSelectedNodeId(rel.otherId)}
                          >
                            <NodeTypeBadge type={rel.other?.knowledge_type ?? ''} />
                            <span style={{ flex: 1, minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', fontSize: 'var(--text-xs)', color: 'var(--color-text-primary)' }}>
                              {rel.other?.topic ?? rel.otherId}
                            </span>
                            <EdgeBadge edgeType={rel.edgeType} />
                          </button>
                        ))}
                      </div>
                    </div>
                  ) : (
                    otherRequirements.length === 0 && (
                      <div style={{ marginTop: 10, fontSize: 'var(--text-xs)', color: 'var(--color-text-quaternary)' }}>
                        暂无关联知识资产
                      </div>
                    )
                  )}
                </div>
              );
            })}
          </div>
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginTop: 12, fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>
            <span>共 {treeTotal} 个需求投影 · 当前页 {treeData.requirements.length} 个</span>
            {treeTotal > treeData.requirements.length && (
              <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <Button
                  variant="ghost"
                  size="small"
                  icon={<ChevronLeft size={13} />}
                  disabled={offset <= 0}
                  onClick={() => setOffset(Math.max(0, offset - 100))}
                >
                  上一页
                </Button>
                <Button
                  variant="ghost"
                  size="small"
                  icon={<ChevronRight size={13} />}
                  disabled={!treeHasMore}
                  onClick={() => setOffset(offset + 100)}
                >
                  下一页
                </Button>
              </div>
            )}
          </div>
        </>
      )}

      <NodeDetailDrawer
        projectId={projectId}
        nodeId={selectedNodeId}
        open={selectedNodeId !== null}
        onClose={() => setSelectedNodeId(null)}
        onSelectNode={(id) => setSelectedNodeId(id)}
        onExpandNeighbors={
          view === 'graph'
            ? async (id) => {
                try {
                  await expandMutation.mutateAsync(id);
                } catch {
                  // 错误提示已在 mutation onError 处理
                }
              }
            : undefined
        }
        expanding={expandMutation.isPending}
      />
    </div>
  );
}
