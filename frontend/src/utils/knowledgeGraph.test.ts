import { describe, expect, it } from 'vitest';
import type { KnowledgeEntry, KnowledgeGraphEdge } from '@/types/knowledge';
import {
  buildExplorerLayout,
  buildFocusLayout,
  buildKnowledgeCommunities,
  buildKnowledgeHierarchy,
  findGraphPath,
  withEdgeKeys,
} from './knowledgeGraph';

function makeNode(
  id: string,
  type: KnowledgeEntry['knowledge_type'],
  topic: string,
  properties: Record<string, unknown> = {},
  tags: string[] = [],
): KnowledgeEntry {
  return {
    knowledge_id: id,
    project_id: 'p1',
    knowledge_type: type,
    topic,
    content: '',
    confidence: 1,
    freshness: 'active',
    status: 'approved',
    evidence_ids: [],
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    properties,
    tags,
  };
}

const EXTRA_MEDICAL = Array.from({ length: 12 }, (_, idx) =>
  makeNode(`rm${idx}`, 'Requirement', `医保三期目录需求 ${idx}`, { module: '医保' }, ['医保三期']),
);
const EXTRA_INVENTORY = Array.from({ length: 12 }, (_, idx) =>
  makeNode(`ri${idx}`, 'Requirement', `药库库存管理 ${idx}`, { module: '药库' }, ['药库']),
);

const NODES: KnowledgeEntry[] = [
  makeNode('r1', 'Requirement', '医保目录查询', { module: '医保' }, ['医保三期']),
  makeNode('r2', 'Requirement', '医保结算对账', { module: '医保' }, ['医保三期']),
  makeNode('r3', 'Requirement', '药库库存盘点', { module: '药库' }, ['药库']),
  makeNode('r4', 'Requirement', '云HIS-一期存档-预约挂号', { module: '预约挂号' }, ['一期存档']),
  makeNode('c1', 'CodeSnippet', '目录查询代码', { name: 'QueryCode' }),
  makeNode('s1', 'Solution', '医保目录方案', { approach: 'a' }),
  ...EXTRA_MEDICAL,
  ...EXTRA_INVENTORY,
];

const EDGES: KnowledgeGraphEdge[] = [
  { source: 'r1', target: 'c1', edge_type: 'implements' },
  { source: 'r2', target: 'r1', edge_type: 'relates_to' },
  { source: 's1', target: 'r1', edge_type: 'references' },
];

describe('knowledgeGraph utilities', () => {
  it('clusters by metadata and propagates theme through real edges', () => {
    const { communities, nodeCommunity } = buildKnowledgeCommunities(NODES, EDGES);
    expect(communities.length).toBeGreaterThan(0);
    expect(nodeCommunity.get('r1')).toBe('medical3');
    expect(nodeCommunity.get('r2')).toBe('medical3');
    // asset nodes inherit the community of their real-edge neighbors
    expect(nodeCommunity.get('c1')).toBe('medical3');
    expect(nodeCommunity.get('s1')).toBe('medical3');
    expect(nodeCommunity.get('r3')).not.toBe(nodeCommunity.get('r1'));
  });

  it('builds deterministic non-overlapping explorer layout for all nodes', () => {
    const edges = withEdgeKeys(EDGES);
    const first = buildExplorerLayout(NODES, edges);
    const second = buildExplorerLayout(NODES, edges);
    expect(first.nodePositions.size).toBe(NODES.length);
    expect(first.communities.length).toBeGreaterThan(0);
    for (const node of NODES) {
      const p1 = first.nodePositions.get(node.knowledge_id);
      const p2 = second.nodePositions.get(node.knowledge_id);
      expect(p1).toBeDefined();
      expect(p1?.x).toBeCloseTo(p2?.x ?? NaN, 6);
      expect(p1?.y).toBeCloseTo(p2?.y ?? NaN, 6);
    }
    // layout centers should be separated (packed communities, not stacked)
    const centers = first.communities.map((c) => c.center);
    const unique = new Set(centers.map((c) => `${Math.round(c.x)},${Math.round(c.y)}`));
    expect(unique.size).toBe(centers.length);
  });

  it('builds focus layout with depth expansion and real edges', () => {
    const edges = withEdgeKeys(EDGES);
    const depth1 = buildFocusLayout(NODES, edges, 'r1', 1);
    expect(depth1).not.toBeNull();
    expect(depth1?.nodeIds.sort()).toEqual(['c1', 'r1', 'r2', 's1']);
    expect(depth1?.edges).toHaveLength(3);
    expect(depth1?.layers.get('r2')).toBe(1);

    const depth2 = buildFocusLayout(NODES, edges, 'c1', 2);
    expect(depth2?.nodeIds).toContain('r1');
    expect(depth2?.nodeIds).toContain('r2');
    expect(depth2?.layers.get('r2')).toBe(2);
  });

  it('finds real shortest paths and returns null for disconnected nodes', () => {
    const edges = withEdgeKeys(EDGES);
    const path = findGraphPath(edges, 'r3', 'c1');
    expect(path).toBeNull();
    const path2 = findGraphPath(edges, 'r2', 'c1');
    expect(path2?.nodeIds).toEqual(['r2', 'r1', 'c1']);
    expect(path2?.edges.map((e) => e.edge_type)).toEqual(['relates_to', 'implements']);
  });

  it('builds hierarchy from communities, real module fields and real relations', () => {
    const edges = withEdgeKeys(EDGES);
    const { communities, nodeCommunity } = buildKnowledgeCommunities(NODES, EDGES);
    const hierarchy = buildKnowledgeHierarchy(NODES, edges, communities, nodeCommunity, '测试项目');
    expect(hierarchy.projectName).toBe('测试项目');
    expect(hierarchy.totalNodes).toBe(NODES.length);
    const medical = hierarchy.communities.find((c) => c.community.id === 'medical3');
    expect(medical).toBeDefined();
    const module = medical?.modules.find((m) => m.name === '医保');
    expect(module?.requirements.length).toBe(14);
    const r1 = module?.requirements.find((r) => r.node.knowledge_id === 'r1');
    expect(r1?.relations.some((rel) => rel.otherId === 'c1' && rel.edge.edge_type === 'implements')).toBe(true);
    expect(r1?.assetCount).toBeGreaterThanOrEqual(2);
  });
});
