import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Empty, Spin, message } from 'antd';
import { useParams, useSearchParams } from 'react-router-dom';
import {
  Crosshair,
  Download,
  Filter,
  ListTree,
  Network,
  RotateCcw,
  Search,
  X,
} from 'lucide-react';
import { getKnowledgeGraphExplorer } from '@/api/knowledge';
import { getProject } from '@/api/projects';
import type { KnowledgeType } from '@/types/knowledge';
import KnowledgeGraphExplorerCanvas from '@/components/knowledge/KnowledgeGraphExplorerCanvas';
import KnowledgeGraphExplorerSidebar from '@/components/knowledge/KnowledgeGraphExplorerSidebar';
import KnowledgeGraphHierarchyView from '@/components/knowledge/KnowledgeGraphHierarchyView';
import NodeDetailDrawer from '@/components/knowledge/NodeDetailDrawer';
import Button from '@/components/ui/Button';
import { freshnessConfig, knowledgeTypeConfig } from '@/constants/statusMappings';
import {
  buildFocusLayout,
  buildKnowledgeHierarchy,
  findGraphPath,
  getCachedExplorerLayout,
  withEdgeKeys,
  type ExplorerEdge,
  type GraphPathResult,
} from '@/utils/knowledgeGraph';
import type { KnowledgeEntry } from '@/types/knowledge';

type ExplorerMode = 'map' | 'focus' | 'hierarchy';

const ALL_TYPES = Object.keys(knowledgeTypeConfig) as KnowledgeType[];
const TYPE_ORDER = Object.keys(knowledgeTypeConfig) as KnowledgeType[];

function matchesStatus(node: KnowledgeEntry, status: string): boolean {
  const isArchived = node.status === 'archived' || node.is_deleted === true;
  if (status === 'all') return true;
  if (status === 'archived') return isArchived;
  return !isArchived;
}

function matchesQuery(node: KnowledgeEntry, query: string): boolean {
  if (!query) return true;
  const props = node.properties ?? {};
  const haystack = [
    node.topic,
    node.title,
    node.requirement_key,
    (node.tags ?? []).join(' '),
    node.content_preview,
    props.module,
    props.version,
    props.source_doc,
  ]
    .filter(Boolean)
    .join(' ')
    .toLowerCase();
  return haystack.includes(query.toLowerCase());
}

function initialModeFromParam(raw: string | null): ExplorerMode {
  if (raw === 'explore' || raw === 'focus') return 'focus';
  if (raw === 'hierarchy') return 'hierarchy';
  return 'map';
}

export default function KnowledgeGraphPage() {
  const { projectId = '' } = useParams<{ projectId: string }>();
  const [searchParams, setSearchParams] = useSearchParams();
  const requestedNodeId = searchParams.get('node');
  const initialQ = searchParams.get('q') ?? '';
  const initialStatus = searchParams.get('status') || 'approved';
  const initialFreshness = searchParams.get('freshness') || '';
  const initialTypes = (() => {
    const raw = searchParams.get('types');
    if (!raw) return new Set<KnowledgeType>(ALL_TYPES);
    const picked = raw.split(',').filter((t): t is KnowledgeType => (ALL_TYPES as string[]).includes(t));
    return picked.length > 0 ? new Set<KnowledgeType>(picked) : new Set<KnowledgeType>(ALL_TYPES);
  })();
  const [mode, setMode] = useState<ExplorerMode>(() => initialModeFromParam(searchParams.get('mode')));
  const [queryInput, setQueryInput] = useState(initialQ);
  const [query, setQuery] = useState(initialQ);
  const [status, setStatus] = useState(initialStatus);
  const [freshness, setFreshness] = useState(initialFreshness);
  const [selectedTypes, setSelectedTypes] = useState<Set<KnowledgeType>>(initialTypes);
  const [filterOpen, setFilterOpen] = useState(false);
  const [disabledEdgeTypes, setDisabledEdgeTypes] = useState<Set<string>>(new Set());
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(() => requestedNodeId);
  const [canvasHeight, setCanvasHeight] = useState(() => Math.max(520, Math.min(760, (typeof window !== 'undefined' ? window.innerHeight : 900) - 300)));
  const prevNodeForUrlRef = useRef<string | null>(selectedNodeId);
  const [selectedEdgeKey, setSelectedEdgeKey] = useState<string | null>(null);
  const [activeCommunityId, setActiveCommunityId] = useState<string | null>(null);
  const [focusNodeId, setFocusNodeId] = useState<string | null>(null);
  const [focusDepth, setFocusDepth] = useState<1 | 2 | 3>(1);
  const [drawerNodeId, setDrawerNodeId] = useState<string | null>(() => requestedNodeId);
  const [path, setPath] = useState<GraphPathResult | null>(null);
  const [pathPicking, setPathPicking] = useState(false);
  const [resetSignal, setResetSignal] = useState(0);
  const [newNodeIds, setNewNodeIds] = useState<Set<string>>(new Set());
  const [newNodePulseToken, setNewNodePulseToken] = useState(0);

  const lastWrittenNodeRef = useRef<string | null>(null);
  // 仅响应外部深链 ?node=；本页写回 URL 导致的参数变化不重置筛选状态。
  useEffect(() => {
    if (!requestedNodeId || requestedNodeId === selectedNodeId || requestedNodeId === lastWrittenNodeRef.current) return;
    setStatus('all');
    setSelectedTypes(new Set(ALL_TYPES));
    setSelectedNodeId(requestedNodeId);
    setDrawerNodeId(requestedNodeId);
  }, [requestedNodeId, selectedNodeId]);

  // URL 契约：mode=community|explore|hierarchy、q/types/status/freshness/node 可分享；默认值不写入。
  useEffect(() => {
    const nodeChanged = prevNodeForUrlRef.current !== selectedNodeId;
    prevNodeForUrlRef.current = selectedNodeId;
    lastWrittenNodeRef.current = selectedNodeId;
    setSearchParams((prev) => {
      const next = new URLSearchParams(prev);
      if (mode === 'map') next.delete('mode');
      else next.set('mode', mode === 'focus' ? 'explore' : 'hierarchy');
      if (query) next.set('q', query); else next.delete('q');
      if (status === 'approved') next.delete('status'); else next.set('status', status);
      if (freshness) next.set('freshness', freshness); else next.delete('freshness');
      if (selectedTypes.size === ALL_TYPES.length) next.delete('types');
      else next.set('types', Array.from(selectedTypes).join(','));
      const urlNode = selectedNodeId || drawerNodeId;
      if (urlNode) next.set('node', urlNode); else next.delete('node');
      return next;
    }, { replace: !nodeChanged });
  }, [mode, query, status, freshness, selectedTypes, selectedNodeId, drawerNodeId, setSearchParams]);

  useEffect(() => {
    const onResize = () => setCanvasHeight(Math.max(520, Math.min(760, window.innerHeight - 300)));
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, []);

  const explorerQuery = useQuery({
    queryKey: ['knowledge-graph-explorer', projectId],
    queryFn: () => getKnowledgeGraphExplorer(projectId, { status: 'all' }),
    enabled: !!projectId,
    staleTime: 30_000,
  });

  const projectQuery = useQuery({
    queryKey: ['project', projectId],
    queryFn: () => getProject(projectId),
    enabled: !!projectId,
    staleTime: 60_000,
  });

  // 搜索输入防抖
  useEffect(() => {
    const timer = setTimeout(() => setQuery(queryInput.trim()), 260);
    return () => clearTimeout(timer);
  }, [queryInput]);

  const allNodes = useMemo(() => explorerQuery.data?.nodes ?? [], [explorerQuery.data]);
  const allEdges = useMemo(
    () => withEdgeKeys(explorerQuery.data?.edges ?? []),
    [explorerQuery.data],
  );
  const layout = useMemo(
    () => getCachedExplorerLayout(allNodes, allEdges),
    [allNodes, allEdges],
  );

  // 检测图谱刷新后的新增节点，触发短暂脉冲动画
  const prevNodeIdsRef = useRef<Set<string>>(new Set());
  const prevProjectRef = useRef(projectId);
  useEffect(() => {
    if (!explorerQuery.data) return;
    const current = new Set(explorerQuery.data.nodes.map((n) => n.knowledge_id));
    if (prevProjectRef.current !== projectId) {
      prevProjectRef.current = projectId;
      prevNodeIdsRef.current = current;
      return;
    }
    if (prevNodeIdsRef.current.size > 0) {
      const added = Array.from(current).filter((id) => !prevNodeIdsRef.current.has(id));
      if (added.length > 0 && added.length < 500) {
        setNewNodeIds(new Set(added));
        setNewNodePulseToken((token) => token + 1);
      }
    }
    prevNodeIdsRef.current = current;
  }, [explorerQuery.data, projectId]);

  const filteredNodes = useMemo(
    () =>
      allNodes.filter(
        (node) =>
          selectedTypes.has(node.knowledge_type) &&
          matchesStatus(node, status) &&
          (!freshness || node.freshness === freshness) &&
          matchesQuery(node, query),
      ),
    [allNodes, selectedTypes, status, freshness, query],
  );
  const filteredNodeSet = useMemo(
    () => new Set(filteredNodes.map((n) => n.knowledge_id)),
    [filteredNodes],
  );

  const nodeVisibleEdges = useMemo(
    () =>
      allEdges.filter(
        (edge) => filteredNodeSet.has(edge.source) && filteredNodeSet.has(edge.target),
      ),
    [allEdges, filteredNodeSet],
  );
  const visibleEdges = useMemo(
    () =>
      nodeVisibleEdges.filter((edge) => !disabledEdgeTypes.has(edge.edge_type)),
    [nodeVisibleEdges, disabledEdgeTypes],
  );
  const visibleEdgeKeySet = useMemo(() => new Set(visibleEdges.map((e) => e.key)), [visibleEdges]);

  const edgeTypeCounts = useMemo(() => {
    const counts: Record<string, number> = {};
    for (const edge of nodeVisibleEdges) {
      counts[edge.edge_type] = (counts[edge.edge_type] ?? 0) + 1;
    }
    return counts;
  }, [nodeVisibleEdges]);

  const visibleCommunityCounts = useMemo(() => {
    const counts = new Map<string, number>();
    for (const node of filteredNodes) {
      const cid = layout.nodeCommunity.get(node.knowledge_id) ?? 'other';
      counts.set(cid, (counts.get(cid) ?? 0) + 1);
    }
    return counts;
  }, [filteredNodes, layout.nodeCommunity]);

  const searchMatchIds = useMemo(
    () => (query ? new Set(filteredNodes.map((n) => n.knowledge_id)) : new Set<string>()),
    [query, filteredNodes],
  );

  // 过滤后修正选中/社区/路径状态（图谱数据加载前不清理深链选中的节点）
  useEffect(() => {
    if (!explorerQuery.data) return;
    if (selectedNodeId && !filteredNodeSet.has(selectedNodeId)) {
      setSelectedNodeId(null);
    }
    if (selectedEdgeKey && !visibleEdgeKeySet.has(selectedEdgeKey)) {
      setSelectedEdgeKey(null);
    }
    if (activeCommunityId && (visibleCommunityCounts.get(activeCommunityId) ?? 0) === 0) {
      setActiveCommunityId(null);
    }
    if (path && path.edgeKeys.some((key) => !visibleEdgeKeySet.has(key))) {
      setPath(null);
      setPathPicking(false);
    }
  }, [
    filteredNodeSet,
    visibleEdgeKeySet,
    visibleCommunityCounts,
    selectedNodeId,
    selectedEdgeKey,
    activeCommunityId,
    path,
    drawerNodeId,
    explorerQuery.data,
  ]);

  const effectiveFocusId = useMemo(() => {
    if (focusNodeId && filteredNodeSet.has(focusNodeId)) return focusNodeId;
    if (selectedNodeId && filteredNodeSet.has(selectedNodeId)) return selectedNodeId;
    const candidates = [...filteredNodes].sort((a, b) => {
      const da = layout.degrees.get(a.knowledge_id) ?? 0;
      const db = layout.degrees.get(b.knowledge_id) ?? 0;
      if ((da > 0) !== (db > 0)) return da > 0 ? -1 : 1;
      if (da !== db) return db - da;
      return a.knowledge_id.localeCompare(b.knowledge_id);
    });
    return (
      candidates.find((n) => n.knowledge_type === 'Requirement' && (layout.degrees.get(n.knowledge_id) ?? 0) > 0)
        ?.knowledge_id ??
      candidates[0]?.knowledge_id ??
      null
    );
  }, [focusNodeId, selectedNodeId, filteredNodeSet, filteredNodes, layout.degrees]);

  const focusLayout = useMemo(
    () =>
      mode === 'focus' && effectiveFocusId
        ? buildFocusLayout(filteredNodes, visibleEdges, effectiveFocusId, focusDepth)
        : null,
    [mode, effectiveFocusId, filteredNodes, visibleEdges, focusDepth],
  );

  const hierarchy = useMemo(
    () =>
      mode === 'hierarchy'
        ? buildKnowledgeHierarchy(
            filteredNodes,
            visibleEdges,
            layout.communities,
            layout.nodeCommunity,
            projectQuery.data?.name ?? '项目知识图谱',
          )
        : null,
    [
      mode,
      filteredNodes,
      visibleEdges,
      layout.communities,
      layout.nodeCommunity,
      projectQuery.data?.name,
    ],
  );

  const selectedEdge = useMemo(
    () => (selectedEdgeKey ? visibleEdges.find((edge) => edge.key === selectedEdgeKey) ?? null : null),
    [selectedEdgeKey, visibleEdges],
  );

  const activeFilterCount =
    (query ? 1 : 0) +
    (status !== 'approved' ? 1 : 0) +
    (freshness ? 1 : 0) +
    (selectedTypes.size !== ALL_TYPES.length ? 1 : 0) +
    (disabledEdgeTypes.size > 0 ? 1 : 0);
  const filterPanelCount =
    (status !== 'approved' ? 1 : 0) +
    (freshness ? 1 : 0) +
    (selectedTypes.size !== ALL_TYPES.length ? 1 : 0);

  const clearFilters = useCallback(() => {
    setQueryInput('');
    setQuery('');
    setStatus('approved');
    setFreshness('');
    setSelectedTypes(new Set(ALL_TYPES));
    setDisabledEdgeTypes(new Set());
    setSelectedNodeId(null);
    setSelectedEdgeKey(null);
    setActiveCommunityId(null);
    setPath(null);
    setPathPicking(false);
    setResetSignal((v) => v + 1);
  }, []);

  const toggleType = (type: KnowledgeType) => {
    setSelectedTypes((prev) => {
      const next = new Set(prev);
      if (next.has(type)) next.delete(type);
      else next.add(type);
      return next;
    });
  };

  const toggleEdgeType = (edgeType: string) => {
    setDisabledEdgeTypes((prev) => {
      const next = new Set(prev);
      if (next.has(edgeType)) next.delete(edgeType);
      else next.add(edgeType);
      return next;
    });
  };

  const clearSelection = useCallback(() => {
    setSelectedNodeId(null);
    setSelectedEdgeKey(null);
    setPathPicking(false);
    setPath(null);
  }, []);

  const handleSelectNode = useCallback(
    (nodeId: string) => {
      if (pathPicking) {
        if (!selectedNodeId) {
          setSelectedNodeId(nodeId);
          return;
        }
        if (nodeId !== selectedNodeId) {
          const result = findGraphPath(visibleEdges, selectedNodeId, nodeId, 6);
          if (result) {
            setPath(result);
            setPathPicking(false);
            setSelectedEdgeKey(null);
            setSelectedNodeId(nodeId);
            if (mode === 'focus') {
              setMode('map');
              setActiveCommunityId(null);
            }
            message.success(`已找到 ${result.nodeIds.length - 1} 步真实关系路径`);
          } else {
            setPathPicking(false);
            message.info('两节点之间在 6 步内没有可用的真实关系路径');
          }
          return;
        }
        setPathPicking(false);
        return;
      }
      setSelectedNodeId(nodeId);
      setSelectedEdgeKey(null);
      if (mode === 'focus') {
        setFocusNodeId(nodeId);
      }
    },
    [mode, pathPicking, selectedNodeId, visibleEdges],
  );

  const handleSelectEdge = useCallback((edge: ExplorerEdge | null) => {
    setPathPicking(false);
    if (!edge) {
      setSelectedEdgeKey(null);
      return;
    }
    setSelectedEdgeKey(edge.key);
    setSelectedNodeId(null);
  }, []);

  const enterFocusMode = useCallback(
    (nodeId?: string | null) => {
      const targetId =
        nodeId && filteredNodeSet.has(nodeId)
          ? nodeId
          : effectiveFocusId ?? filteredNodes[0]?.knowledge_id ?? null;
      if (!targetId) {
        message.info('当前筛选条件下没有可探索的节点');
        return;
      }
      setMode('focus');
      setFocusNodeId(targetId);
      setSelectedNodeId(targetId);
      setSelectedEdgeKey(null);
      setActiveCommunityId(null);
      setPath(null);
      setPathPicking(false);
    },
    [effectiveFocusId, filteredNodeSet, filteredNodes],
  );

  const handleModeChange = (nextMode: ExplorerMode) => {
    if (nextMode === mode) return;
    setSelectedEdgeKey(null);
    setPathPicking(false);
    setPath(null);
    if (nextMode === 'focus') {
      enterFocusMode(selectedNodeId ?? effectiveFocusId);
      return;
    }
    if (nextMode === 'map') {
      setActiveCommunityId(null);
    }
    setMode(nextMode);
  };

  const handleEnterCommunity = useCallback((communityId: string) => {
    if (!layout.communities.some((c) => c.id === communityId)) return;
    setMode('map');
    setActiveCommunityId(communityId);
    setSelectedNodeId(null);
    setSelectedEdgeKey(null);
    setPath(null);
    setPathPicking(false);
  }, [layout.communities]);

  const handleExitCommunity = useCallback(() => {
    setActiveCommunityId(null);
    setSelectedNodeId(null);
    setSelectedEdgeKey(null);
    setResetSignal((v) => v + 1);
  }, []);

  const handleFocusNode = useCallback(
    (nodeId: string) => {
      enterFocusMode(nodeId);
    },
    [enterFocusMode],
  );

  const handleStartPathPick = useCallback(() => {
    if (!selectedNodeId) return;
    if (activeCommunityId) setActiveCommunityId(null);
    setSelectedEdgeKey(null);
    setPath(null);
    setPathPicking(true);
    message.info('请点击画布中的目标节点以追踪真实关系路径');
  }, [activeCommunityId, selectedNodeId]);

  const handleSetFocusDepth = useCallback((depth: 1 | 2 | 3) => {
    setFocusDepth(depth);
    setSelectedEdgeKey(null);
    setPath(null);
    setPathPicking(false);
  }, []);

  const handleExport = () => {
    const payload = {
      project_id: projectId,
      view: mode,
      exported_at: new Date().toISOString(),
      total: explorerQuery.data?.total ?? allNodes.length,
      returned: filteredNodes.length,
      node_count: filteredNodes.length,
      edge_count: visibleEdges.length,
      community_count: visibleCommunityCounts.size,
      total_project_nodes: allNodes.length,
      total_project_edges: allEdges.length,
      truncated: explorerQuery.data?.truncated ?? false,
      communities: layout.communities
        .filter((c) => (visibleCommunityCounts.get(c.id) ?? 0) > 0)
        .map((c) => ({
          id: c.id,
          label: c.label,
          description: c.description,
          count: visibleCommunityCounts.get(c.id) ?? 0,
        })),
      nodes: filteredNodes.map((n) => ({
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
        community_id: layout.nodeCommunity.get(n.knowledge_id) ?? 'other',
      })),
      edges: visibleEdges.map((edge) => ({
        source: edge.source,
        target: edge.target,
        edge_type: edge.edge_type,
        properties: edge.properties,
      })),
    };
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = `knowledge-graph-${projectId.slice(0, 8)}.json`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
    message.success('已导出当前图谱数据');
  };

  const showFocusView = mode === 'focus' && focusLayout && filteredNodes.length > 0;
  const showMapView = mode === 'map' && filteredNodes.length > 0;
  const showHierarchyView = mode === 'hierarchy' && hierarchy && filteredNodes.length > 0;
  const showWorkspace = showMapView || showFocusView || showHierarchyView;

  return (
    <div className="kg-page">
      <div className="knowledge-toolbar kg-toolbar" style={{ position: 'relative', padding: '10px 12px' }}>
        <div className="kg-toolbar-row" style={{ flexWrap: 'nowrap' }}>
          <div className="kg-mode-switch" role="tablist" aria-label="图谱视图模式">
            <button
              type="button"
              role="tab"
              aria-selected={mode === 'map'}
              className={`knowledge-segment${mode === 'map' ? ' active' : ''}`}
              onClick={() => handleModeChange('map')}
              title="全局知识星系 / 社区地图"
            >
              <Network size={13} /> 社区图谱
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={mode === 'focus'}
              className={`knowledge-segment${mode === 'focus' ? ' active' : ''}`}
              onClick={() => handleModeChange('focus')}
              title="以节点为中心探索真实关系"
            >
              <Crosshair size={13} /> 关系探索
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={mode === 'hierarchy'}
              className={`knowledge-segment${mode === 'hierarchy' ? ' active' : ''}`}
              onClick={() => handleModeChange('hierarchy')}
              title="项目 → 主题社区 → 功能模块 → 需求 → 资产"
            >
              <ListTree size={13} /> 层级视图
            </button>
          </div>

          <div className="kg-search-wrap" style={{ minWidth: 160 }}>
            <Search size={14} className="kg-search-icon" />
            <input
              type="text"
              value={queryInput}
              onChange={(e) => setQueryInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') setQuery(queryInput.trim());
              }}
              placeholder="搜索标题 / 需求主键 / 标签 / 模块"
              className="knowledge-input"
              style={{ width: '100%', paddingLeft: 32 }}
              aria-label="搜索图谱节点"
            />
          </div>
          <Button
            variant={filterOpen ? 'secondary' : 'ghost'}
            size="small"
            icon={<Filter size={13} />}
            onClick={() => setFilterOpen((v) => !v)}
            aria-expanded={filterOpen}
          >
            筛选{filterPanelCount > 0 ? ` (${filterPanelCount})` : ''}
          </Button>
          <Button
            variant="ghost"
            size="small"
            icon={<RotateCcw size={13} />}
            onClick={() => setResetSignal((v) => v + 1)}
            disabled={mode === 'hierarchy'}
          >
            重置画布
          </Button>
          <Button
            variant="ghost"
            size="small"
            icon={<Download size={13} />}
            disabled={filteredNodes.length === 0}
            onClick={handleExport}
          >
            导出 JSON
          </Button>
        </div>

        {filterOpen && (
          <div
            role="dialog"
            aria-label="图谱筛选"
            style={{ position: 'absolute', right: 12, top: 'calc(100% + 6px)', zIndex: 40, width: 'min(680px, calc(100vw - 120px))', background: 'var(--color-surface)', border: '1px solid var(--color-border)', borderRadius: 'var(--radius-md)', boxShadow: 'var(--shadow-lg)', padding: 12, display: 'flex', flexDirection: 'column', gap: 10 }}
          >
            <div className="rr-toolbar rr-toolbar--between">
              <strong style={{ fontSize: 'var(--text-sm)' }}>筛选图谱节点</strong>
              <div className="rr-inline-actions">
                {activeFilterCount > 0 && (
                  <Button variant="ghost" size="sm" icon={<RotateCcw size={12} />} onClick={clearFilters}>清除筛选 ({activeFilterCount})</Button>
                )}
                <button type="button" className="rr-copy-btn" aria-label="关闭筛选" onClick={() => setFilterOpen(false)}><X size={15} /></button>
              </div>
            </div>
            <div className="rr-toolbar">
              <select
                value={status}
                onChange={(e) => setStatus(e.target.value)}
                className="knowledge-select"
                aria-label="节点状态"
              >
                <option value="approved">已生效</option>
                <option value="archived">已归档</option>
                <option value="all">全部状态</option>
              </select>
              <select
                value={freshness}
                onChange={(e) => setFreshness(e.target.value)}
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
              <button
                type="button"
                className="knowledge-link-btn"
                onClick={() => setSelectedTypes(new Set(ALL_TYPES))}
              >
                全选类型
              </button>
              <button
                type="button"
                className="knowledge-link-btn"
                onClick={() => setSelectedTypes(new Set())}
              >
                清空类型
              </button>
            </div>
            <div className="kg-type-chips">
              {TYPE_ORDER.map((type) => {
                const on = selectedTypes.has(type);
                const cfg = knowledgeTypeConfig[type];
                const count = allNodes.filter(
                  (n) => n.knowledge_type === type && matchesStatus(n, status),
                ).length;
                return (
                  <button
                    key={type}
                    type="button"
                    onClick={() => toggleType(type)}
                    className={`knowledge-type-chip${on ? ' active' : ''}`}
                    aria-pressed={on}
                    title={`${on ? '点击隐藏' : '点击显示'}${cfg.label}`}
                  >
                    <span
                      style={{
                        width: 7,
                        height: 7,
                        borderRadius: '50%',
                        background: cfg.color,
                        opacity: on ? 1 : 0.35,
                      }}
                    />
                    {cfg.label}
                    <span style={{ opacity: 0.6 }}>{count}</span>
                  </button>
                );
              })}
            </div>
          </div>
        )}
      </div>

      {explorerQuery.isLoading && !explorerQuery.data ? (
        <div className="knowledge-panel" style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', height: 420 }}>
          <Spin />
        </div>
      ) : explorerQuery.isError ? (
        <div className="knowledge-panel" style={{ padding: '56px 0' }}>
          <Empty description="加载知识图谱失败">
            <Button variant="primary" onClick={() => void explorerQuery.refetch()}>
              重试
            </Button>
          </Empty>
        </div>
      ) : selectedTypes.size === 0 ? (
        <div className="knowledge-panel" style={{ padding: '56px 0' }}>
          <Empty description="请至少选择一种节点类型">
            <Button variant="primary" onClick={() => setSelectedTypes(new Set(ALL_TYPES))}>
              显示全部类型
            </Button>
          </Empty>
        </div>
      ) : filteredNodes.length === 0 ? (
        <div className="knowledge-panel" style={{ padding: '56px 0' }}>
          <Empty description="没有符合筛选条件的知识节点">
            {activeFilterCount > 0 && (
              <Button variant="primary" onClick={clearFilters}>
                清除筛选
              </Button>
            )}
          </Empty>
        </div>
      ) : !showWorkspace ? (
        <div className="knowledge-panel" style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', height: 420 }}>
          <Spin />
        </div>
      ) : (
        <>
          {explorerQuery.data?.truncated && (
            <div className="kg-warning-banner">
              图谱节点超过快照上限（{explorerQuery.data.max_nodes}），当前仅加载前 {explorerQuery.data.returned} 个节点；请缩小筛选范围或联系管理员。
            </div>
          )}
          <div className={`kg-workspace${showHierarchyView ? ' hierarchy-mode' : ''}`}>
            <div className="kg-main-panel">
              {showMapView && (
                <KnowledgeGraphExplorerCanvas
                  mode="map"
                  nodes={filteredNodes}
                  edges={visibleEdges}
                  layout={layout}
                  focusLayout={null}
                  communities={layout.communities}
                  visibleCommunityCounts={visibleCommunityCounts}
                  activeCommunityId={activeCommunityId}
                  selectedNodeId={selectedNodeId}
                  selectedEdgeKey={selectedEdgeKey}
                  path={path}
                  searchMatchIds={searchMatchIds}
                  newNodeIds={newNodeIds}
                  newNodePulseToken={newNodePulseToken}
                  resetSignal={resetSignal}
                  height={canvasHeight}
                  onSelectNode={handleSelectNode}
                  onSelectEdge={handleSelectEdge}
                  onEnterCommunity={handleEnterCommunity}
                  onExitCommunity={handleExitCommunity}
                  onClearSelection={clearSelection}
                />
              )}
              {showFocusView && focusLayout && (
                <KnowledgeGraphExplorerCanvas
                  mode="focus"
                  nodes={filteredNodes}
                  edges={visibleEdges}
                  layout={layout}
                  focusLayout={focusLayout}
                  communities={layout.communities}
                  visibleCommunityCounts={visibleCommunityCounts}
                  activeCommunityId={null}
                  selectedNodeId={selectedNodeId}
                  selectedEdgeKey={selectedEdgeKey}
                  path={path}
                  searchMatchIds={searchMatchIds}
                  newNodeIds={newNodeIds}
                  newNodePulseToken={newNodePulseToken}
                  resetSignal={resetSignal}
                  height={canvasHeight}
                  onSelectNode={handleSelectNode}
                  onSelectEdge={handleSelectEdge}
                  onEnterCommunity={(communityId) => {
                    setMode('map');
                    handleEnterCommunity(communityId);
                  }}
                  onExitCommunity={() => handleModeChange('map')}
                  onClearSelection={clearSelection}
                />
              )}
              {showHierarchyView && hierarchy && (
                <KnowledgeGraphHierarchyView
                  hierarchy={hierarchy}
                  selectedNodeId={selectedNodeId}
                  onSelectNode={handleSelectNode}
                  onOpenFullDetail={(id) => { setDrawerNodeId(id); setSelectedNodeId(id); setSearchParams((prev) => { const next = new URLSearchParams(prev); next.set('node', id); return next; }, { replace: true }); }}
                />
              )}
            </div>
            <KnowledgeGraphExplorerSidebar
              mode={mode}
              nodes={filteredNodes}
              edges={visibleEdges}
              layout={layout}
              communities={layout.communities}
              visibleCommunityCounts={visibleCommunityCounts}
              activeCommunityId={activeCommunityId}
              selectedNodeId={selectedNodeId}
              selectedEdge={selectedEdge}
              path={path}
              pathPicking={pathPicking}
              focusDepth={focusDepth}
              focusedNodeId={mode === 'focus' ? effectiveFocusId : null}
              disabledEdgeTypes={disabledEdgeTypes}
              edgeTypeCounts={edgeTypeCounts}
              totalProjectNodes={allNodes.length}
              graphTruncated={explorerQuery.data?.truncated ?? false}
              onSelectNode={handleSelectNode}
              onClearSelection={clearSelection}
              onEnterCommunity={handleEnterCommunity}
              onExitCommunity={handleExitCommunity}
              onOpenFullDetail={(id) => { setDrawerNodeId(id); setSelectedNodeId(id); setSearchParams((prev) => { const next = new URLSearchParams(prev); next.set('node', id); return next; }, { replace: true }); }}
              onFocusNode={handleFocusNode}
              onStartPathPick={handleStartPathPick}
              onCancelPathPick={() => setPathPicking(false)}
              onClearPath={() => setPath(null)}
              onSetFocusDepth={handleSetFocusDepth}
              onToggleEdgeType={toggleEdgeType}
            />
          </div>
          <div className="kg-status-bar">
            <span>
              当前展示 <strong>{filteredNodes.length}</strong> / {allNodes.length} 个节点 ·{' '}
              <strong>{visibleEdges.length}</strong> / {allEdges.length} 条真实关系 ·{' '}
              <strong>{visibleCommunityCounts.size}</strong> 个主题社区
            </span>
            <span className="kg-status-note">
              社区为依据标签/模块/标题与连接关系自动聚类的浏览分区，连线仅代表知识库中的真实关系
            </span>
          </div>
        </>
      )}

      <NodeDetailDrawer
        projectId={projectId}
        nodeId={drawerNodeId}
        open={drawerNodeId !== null}
        onClose={() => {
          setDrawerNodeId(null);
          setSelectedNodeId(null);
        }}
        onSelectNode={(id) => {
          setDrawerNodeId(id);
          setSelectedNodeId(id);
        }}
        onExpandNeighbors={
          mode === 'focus' || mode === 'map'
            ? async (id) => {
                if (!filteredNodeSet.has(id)) {
                  message.info('该节点不在当前筛选结果中');
                  return;
                }
                enterFocusMode(id);
                setFocusDepth(2);
              }
            : undefined
        }
        expanding={false}
      />
    </div>
  );
}
