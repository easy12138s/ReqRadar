import { useMemo, useState } from 'react';
import {
  ArrowDownLeft,
  ArrowUpRight,
  ChevronDown,
  ChevronRight,
  ExternalLink,
  FolderKanban,
  Layers,
  ListTree,
} from 'lucide-react';
import type { KnowledgeEntry } from '@/types/knowledge';
import { edgeTypeConfig, freshnessConfig, knowledgeTypeConfig } from '@/constants/statusMappings';
import type {
  HierarchyRelation,
  HierarchyRequirement,
  KnowledgeHierarchy,
} from '@/utils/knowledgeGraph';

interface KnowledgeGraphHierarchyViewProps {
  hierarchy: KnowledgeHierarchy;
  selectedNodeId: string | null;
  onSelectNode: (nodeId: string) => void;
  onOpenFullDetail: (nodeId: string) => void;
}

const REQUIREMENT_PAGE_SIZE = 36;

function RelationRow({
  relation,
  onSelectNode,
}: {
  relation: HierarchyRelation;
  onSelectNode: (id: string) => void;
}) {
  const other = relation.other;
  const edgeCfg = edgeTypeConfig[relation.edge.edge_type];
  return (
    <button
      type="button"
      className="kg-hier-relation"
      onClick={(event) => {
        event.stopPropagation();
        onSelectNode(relation.otherId);
      }}
    >
      <span style={{ color: edgeCfg?.color ?? 'var(--color-text-tertiary)', display: 'inline-flex' }}>
        {relation.direction === 'out' ? <ArrowUpRight size={13} /> : <ArrowDownLeft size={13} />}
      </span>
      <span
        className="kg-hier-edge-pill"
        style={{ color: edgeCfg?.color ?? 'var(--color-text-tertiary)', background: 'var(--color-bg-secondary)' }}
      >
        {edgeCfg?.label ?? relation.edge.edge_type}
      </span>
      <span className="kg-hier-relation-title">
        {other ? other.topic : relation.otherId}
      </span>
      {other && (
        <span
          className="kg-hier-type-dot"
          title={knowledgeTypeConfig[other.knowledge_type]?.label ?? other.knowledge_type}
          style={{ background: knowledgeTypeConfig[other.knowledge_type]?.color ?? 'var(--color-text-tertiary)' }}
        />
      )}
    </button>
  );
}

function RequirementRow({
  item,
  selected,
  onSelectNode,
  onOpenFullDetail,
}: {
  item: HierarchyRequirement;
  selected: boolean;
  onSelectNode: (id: string) => void;
  onOpenFullDetail: (id: string) => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const { node } = item;
  const freshCfg = freshnessConfig[node.freshness] ?? freshnessConfig.active;
  const typeColor = knowledgeTypeConfig[node.knowledge_type]?.color ?? 'var(--color-text-tertiary)';
  const hasRelations = item.relationCount > 0;
  return (
    <div className={`kg-hier-req${selected ? ' selected' : ''}`}>
      <div className="kg-hier-req-row">
        <button
          type="button"
          className="kg-hier-expand"
          onClick={() => setExpanded((v) => !v)}
          disabled={!hasRelations}
          title={hasRelations ? '展开真实关联资产' : '暂无真实关联关系'}
        >
          {hasRelations ? (
            expanded ? <ChevronDown size={13} /> : <ChevronRight size={13} />
          ) : (
            <span className="kg-hier-expand-dot" />
          )}
        </button>
        <span className="kg-hier-type-dot" style={{ background: typeColor }} />
        {node.requirement_key && <code className="kg-hier-req-key">{node.requirement_key}</code>}
        <button
          type="button"
          className="kg-hier-req-title"
          onClick={() => onSelectNode(node.knowledge_id)}
          title={node.topic}
        >
          {node.topic}
        </button>
        <span
          className="kg-hier-fresh"
          style={{ color: freshCfg.color, background: freshCfg.bg }}
          title={`新鲜度：${freshCfg.label}`}
        >
          {freshCfg.label}
        </span>
        {hasRelations && (
          <button
            type="button"
            className="kg-hier-rel-count"
            onClick={() => setExpanded((v) => !v)}
            title="查看关联关系"
          >
            {item.relationCount}
          </button>
        )}
        <button
          type="button"
          className="kg-hier-detail-btn"
          onClick={() => onOpenFullDetail(node.knowledge_id)}
          title="查看完整详情"
        >
          <ExternalLink size={12} />
        </button>
      </div>
      <div className="kg-hier-req-tags">
        {(node.tags ?? []).slice(0, 4).map((tag) => (
          <span key={tag} className="kg-tag">
            {tag}
          </span>
        ))}
      </div>
      {expanded && hasRelations && (
        <div className="kg-hier-relations">
          {item.relations.map((relation) => (
            <RelationRow key={relation.edge.key} relation={relation} onSelectNode={onSelectNode} />
          ))}
        </div>
      )}
    </div>
  );
}

function AssetRow({
  node,
  selected,
  onSelectNode,
}: {
  node: KnowledgeEntry;
  selected: boolean;
  onSelectNode: (id: string) => void;
}) {
  const color = knowledgeTypeConfig[node.knowledge_type]?.color ?? 'var(--color-text-tertiary)';
  const label = knowledgeTypeConfig[node.knowledge_type]?.label ?? node.knowledge_type;
  return (
    <button
      type="button"
      className={`kg-hier-asset${selected ? ' selected' : ''}`}
      onClick={() => onSelectNode(node.knowledge_id)}
    >
      <span className="kg-hier-type-dot" style={{ background: color }} />
      <span className="kg-hier-asset-type" style={{ color }}>
        {label}
      </span>
      <span className="kg-hier-asset-title">{node.topic}</span>
    </button>
  );
}

export default function KnowledgeGraphHierarchyView({
  hierarchy,
  selectedNodeId,
  onSelectNode,
  onOpenFullDetail,
}: KnowledgeGraphHierarchyViewProps) {
  const [expandedCommunities, setExpandedCommunities] = useState<Set<string>>(() => {
    const first = hierarchy.communities[0]?.community.id;
    return new Set(first ? [first] : []);
  });
  const [expandedModules, setExpandedModules] = useState<Set<string>>(new Set());
  const [moduleLimits, setModuleLimits] = useState<Map<string, number>>(new Map());
  const [expandedAssetGroups, setExpandedAssetGroups] = useState<Set<string>>(new Set());
  // 初始仅展开首个社区；其余可手动展开，避免首屏节点过多。

  const allCommunityIds = useMemo(
    () => hierarchy.communities.map((c) => c.community.id),
    [hierarchy],
  );
  const allModuleKeys = useMemo(() => {
    const keys: string[] = [];
    for (const c of hierarchy.communities) {
      for (const m of c.modules) keys.push(`${c.community.id}:${m.name}`);
    }
    return keys;
  }, [hierarchy]);
  const allAssetGroupIds = useMemo(
    () => hierarchy.communities.filter((c) => c.assetsWithoutRequirement.length > 0).map((c) => c.community.id),
    [hierarchy],
  );
  const allExpanded = allCommunityIds.every((id) => expandedCommunities.has(id)) &&
    allModuleKeys.every((key) => expandedModules.has(key)) &&
    allAssetGroupIds.every((id) => expandedAssetGroups.has(id));

  const toggleSet = (setter: React.Dispatch<React.SetStateAction<Set<string>>>, key: string) => {
    setter((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  };

  return (
    <div className="kg-hierarchy-panel">
      <div className="kg-hierarchy-topbar">
        <div className="kg-hierarchy-root">
          <span className="kg-hierarchy-root-icon">
            <ListTree size={15} />
          </span>
          <div>
            <div className="kg-hierarchy-root-title">{hierarchy.projectName}</div>
            <div className="kg-hierarchy-root-sub">
              项目 → 主题社区 → 功能模块 → 需求 → 真实关联资产 · 共 {hierarchy.totalNodes} 个节点
            </div>
          </div>
        </div>
        <div className="kg-hierarchy-actions">
          <button
            type="button"
            className="kg-action-btn"
            onClick={() => {
              if (allExpanded) {
                setExpandedCommunities(new Set());
                setExpandedModules(new Set());
                setExpandedAssetGroups(new Set());
              } else {
                setExpandedCommunities(new Set(allCommunityIds));
                setExpandedModules(new Set(allModuleKeys));
                setExpandedAssetGroups(new Set(allAssetGroupIds));
              }
            }}
          >
            <Layers size={13} /> {allExpanded ? '全部收起' : '展开全部层级'}
          </button>
        </div>
      </div>

      <div className="kg-hierarchy-tree">
        {hierarchy.communities.map((communityItem) => {
          const cid = communityItem.community.id;
          const communityExpanded = expandedCommunities.has(cid);
          return (
            <section key={cid} className="kg-hier-community">
              <button
                type="button"
                className="kg-hier-community-head"
                onClick={() => toggleSet(setExpandedCommunities, cid)}
                aria-expanded={communityExpanded}
              >
                {communityExpanded ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
                <span
                  className="kg-hier-community-dot"
                  style={{ background: communityItem.community.color }}
                />
                <span className="kg-hier-community-name">{communityItem.community.label}</span>
                <span className="kg-hier-community-desc">{communityItem.community.description}</span>
                <span className="kg-hier-count-pill">{communityItem.totalNodes}</span>
              </button>

              {communityExpanded && (
                <div className="kg-hier-community-body">
                  {communityItem.modules.map((moduleItem) => {
                    const moduleKey = `${cid}:${moduleItem.name}`;
                    const moduleExpanded = expandedModules.has(moduleKey);
                    const limit = moduleLimits.get(moduleKey) ?? REQUIREMENT_PAGE_SIZE;
                    const requirements = moduleItem.requirements.slice(0, limit);
                    return (
                      <div key={moduleKey} className="kg-hier-module">
                        <button
                          type="button"
                          className="kg-hier-module-head"
                          onClick={() => toggleSet(setExpandedModules, moduleKey)}
                          aria-expanded={moduleExpanded}
                        >
                          {moduleExpanded ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                          <FolderKanban size={14} style={{ color: 'var(--color-text-tertiary)' }} />
                          <span className="kg-hier-module-name">{moduleItem.name}</span>
                          <span className="kg-hier-module-meta">
                            {moduleItem.totalNodes} 个需求
                          </span>
                        </button>
                        {moduleExpanded && (
                          <div className="kg-hier-req-list">
                            {requirements.map((item) => (
                              <RequirementRow
                                key={item.node.knowledge_id}
                                item={item}
                                selected={selectedNodeId === item.node.knowledge_id}
                                onSelectNode={onSelectNode}
                                onOpenFullDetail={onOpenFullDetail}
                              />
                            ))}
                            {moduleItem.requirements.length > requirements.length && (
                              <button
                                type="button"
                                className="kg-hier-more-btn"
                                onClick={() =>
                                  setModuleLimits((prev) => {
                                    const next = new Map(prev);
                                    next.set(moduleKey, limit + REQUIREMENT_PAGE_SIZE);
                                    return next;
                                  })
                                }
                              >
                                显示更多需求（剩余 {moduleItem.requirements.length - requirements.length}）
                              </button>
                            )}
                          </div>
                        )}
                      </div>
                    );
                  })}

                  {communityItem.assetsWithoutRequirement.length > 0 && (
                    <div className="kg-hier-module">
                      <button
                        type="button"
                        className="kg-hier-module-head"
                        onClick={() => toggleSet(setExpandedAssetGroups, cid)}
                        aria-expanded={expandedAssetGroups.has(cid)}
                      >
                        {expandedAssetGroups.has(cid) ? (
                          <ChevronDown size={14} />
                        ) : (
                          <ChevronRight size={14} />
                        )}
                        <span className="kg-hier-module-name">独立知识资产</span>
                        <span className="kg-hier-module-meta">
                          {communityItem.assetsWithoutRequirement.length} 个未直接关联需求的资产
                        </span>
                      </button>
                      {expandedAssetGroups.has(cid) && (
                        <div className="kg-hier-asset-list">
                          {communityItem.assetsWithoutRequirement.map((node) => (
                            <AssetRow
                              key={node.knowledge_id}
                              node={node}
                              selected={selectedNodeId === node.knowledge_id}
                              onSelectNode={onSelectNode}
                            />
                          ))}
                        </div>
                      )}
                    </div>
                  )}
                  {communityItem.modules.length === 0 &&
                    communityItem.assetsWithoutRequirement.length === 0 && (
                      <div className="kg-empty-relations" style={{ padding: '8px 16px' }}>
                        该主题下暂无符合筛选条件的知识
                      </div>
                    )}
                </div>
              )}
            </section>
          );
        })}
      </div>
    </div>
  );
}
