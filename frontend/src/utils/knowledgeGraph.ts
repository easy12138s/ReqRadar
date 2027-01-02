import type { KnowledgeEntry, KnowledgeGraphEdge } from '@/types/knowledge';

/* ===================== 基础类型 ===================== */

export interface Point {
  x: number;
  y: number;
}

export interface Bounds {
  minX: number;
  minY: number;
  maxX: number;
  maxY: number;
  width: number;
  height: number;
}

export interface ExplorerEdge extends KnowledgeGraphEdge {
  key: string;
}

export interface GraphCommunity {
  id: string;
  label: string;
  description: string;
  color: string;
  nodeIds: string[];
}

export interface GraphExplorerLayoutCommunity extends GraphCommunity {
  center: Point;
  radius: number;
  bounds: Bounds;
  hull: Point[];
  labelAnchor: Point;
  topNodeIds: string[];
}

export interface GraphExplorerLayout {
  communities: GraphExplorerLayoutCommunity[];
  nodePositions: Map<string, Point>;
  nodeCommunity: Map<string, string>;
  bounds: Bounds;
  degrees: Map<string, number>;
  maxDegree: number;
  edgeCount: number;
}

export interface FocusLayout {
  focusId: string;
  depth: number;
  nodeIds: string[];
  positions: Map<string, Point>;
  layers: Map<string, number>;
  edges: ExplorerEdge[];
  truncated: number;
  bounds: Bounds;
}

/* ===================== 工具函数 ===================== */

export function withEdgeKeys(edges: KnowledgeGraphEdge[]): ExplorerEdge[] {
  return edges.map((edge, index) => ({
    ...edge,
    key: `${edge.source}|${edge.target}|${edge.edge_type}|${index}`,
  }));
}

export function pointInPolygon(point: Point, polygon: Point[]): boolean {
  if (polygon.length < 3) return false;
  let inside = false;
  for (let i = 0, j = polygon.length - 1; i < polygon.length; j = i++) {
    const xi = polygon[i].x;
    const yi = polygon[i].y;
    const xj = polygon[j].x;
    const yj = polygon[j].y;
    const intersects = yi > point.y !== yj > point.y && point.x < ((xj - xi) * (point.y - yi)) / (yj - yi + Number.EPSILON) + xi;
    if (intersects) inside = !inside;
  }
  return inside;
}

function hashString(str: string): number {
  let hash = 2166136261;
  for (let i = 0; i < str.length; i += 1) {
    hash ^= str.charCodeAt(i);
    hash = Math.imul(hash, 16777619);
  }
  return hash >>> 0;
}

function mulberry32(seed: number): () => number {
  let t = seed >>> 0;
  return () => {
    t += 0x6d2b79f5;
    let r = Math.imul(t ^ (t >>> 15), 1 | t);
    r ^= r + Math.imul(r ^ (r >>> 7), 61 | r);
    return ((r ^ (r >>> 14)) >>> 0) / 4294967296;
  };
}

function computeBounds(points: Point[], padding = 0): Bounds {
  if (points.length === 0) {
    return { minX: -padding, minY: -padding, maxX: padding, maxY: padding, width: padding * 2, height: padding * 2 };
  }
  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  for (const p of points) {
    if (p.x < minX) minX = p.x;
    if (p.y < minY) minY = p.y;
    if (p.x > maxX) maxX = p.x;
    if (p.y > maxY) maxY = p.y;
  }
  minX -= padding;
  minY -= padding;
  maxX += padding;
  maxY += padding;
  return { minX, minY, maxX, maxY, width: maxX - minX, height: maxY - minY };
}

function convexHull(points: Point[]): Point[] {
  if (points.length <= 2) return points;
  const sorted = [...points].sort((a, b) => (a.x === b.x ? a.y - b.y : a.x - b.x));
  const cross = (o: Point, a: Point, b: Point) => (a.x - o.x) * (b.y - o.y) - (a.y - o.y) * (b.x - o.x);
  const lower: Point[] = [];
  for (const p of sorted) {
    while (lower.length >= 2 && cross(lower[lower.length - 2], lower[lower.length - 1], p) <= 0) {
      lower.pop();
    }
    lower.push(p);
  }
  const upper: Point[] = [];
  for (let i = sorted.length - 1; i >= 0; i -= 1) {
    const p = sorted[i];
    while (upper.length >= 2 && cross(upper[upper.length - 2], upper[upper.length - 1], p) <= 0) {
      upper.pop();
    }
    upper.push(p);
  }
  lower.pop();
  upper.pop();
  const hull = lower.concat(upper);
  return hull.length >= 3 ? hull : sorted;
}

/* ===================== 社区定义（主题聚类） ===================== */

interface CommunityThemeDef {
  id: string;
  label: string;
  description: string;
  color: string;
}

const COMMUNITY_THEME_DEFS: Record<string, CommunityThemeDef> = {
  archive1: {
    id: 'archive1',
    label: '云HIS 一期存档',
    description: '一期存档规格与历史需求快照',
    color: '#C2410C',
  },
  phase2_rev652: {
    id: 'phase2_rev652',
    label: '二期 Rev652 基线',
    description: '二期 Rev652 历史版本基线与待办需求',
    color: '#7C3AED',
  },
  phase2_history: {
    id: 'phase2_history',
    label: '二期历史版本',
    description: '二期历史迭代版本、旧版流程与快照',
    color: '#4F46E5',
  },
  medical4: {
    id: 'medical4',
    label: '医保四期与优化',
    description: '医保四期、v2.21/v2.22 优化需求',
    color: '#0891B2',
  },
  medical3: {
    id: 'medical3',
    label: '医保三期',
    description: '医保三期目录、对账与结算改造',
    color: '#2563EB',
  },
  medical: {
    id: 'medical',
    label: '医保核心与对账',
    description: '医保基础能力、对账清算与目录对码',
    color: '#0F766E',
  },
  trace: {
    id: 'trace',
    label: '追溯码',
    description: '药品追溯码采集、上传与校验',
    color: '#059669',
  },
  price: {
    id: 'price',
    label: '限价助手',
    description: '医保限价、价格监测与规则',
    color: '#A16207',
  },
  inventory: {
    id: 'inventory',
    label: '药库与进销存',
    description: '药库、库存、采购、报损与 GSP 管理',
    color: '#DB2777',
  },
  mall: {
    id: 'mall',
    label: '商城与订单',
    description: '云药房商城、订单与合作伙伴能力',
    color: '#9333EA',
  },
  clinic: {
    id: 'clinic',
    label: '门诊与收费',
    description: '门诊、挂号、收费与预约流程',
    color: '#B45309',
  },
  patient: {
    id: 'patient',
    label: '患者与运营后台',
    description: '患者档案、病历、机构后台与运营财务',
    color: '#0D9488',
  },
  platform: {
    id: 'platform',
    label: '基础平台与交互',
    description: '基础数据、通用交互组件、打印与工作台',
    color: '#475569',
  },
  project1: {
    id: 'project1',
    label: '云HIS 项目一期',
    description: '项目一期追溯码、打印与进销存建设',
    color: '#65A30D',
  },
  phase34: {
    id: 'phase34',
    label: '云HIS 三期与四期',
    description: '三期、四期新增需求与优化',
    color: '#BE123C',
  },
  phase1: {
    id: 'phase1',
    label: '云HIS 一期',
    description: '一期患者、药库与统一交互需求',
    color: '#0369A1',
  },
  phase2: {
    id: 'phase2',
    label: '云HIS 二期核心',
    description: '二期核心业务与日常迭代',
    color: '#6D28D9',
  },
  profile: {
    id: 'profile',
    label: '项目画像与架构参考',
    description: '项目/业务域画像及其引用的架构知识资产',
    color: '#3B82F6',
  },
  other: {
    id: 'other',
    label: '其他知识',
    description: '尚未归入主要主题的需求与知识资产',
    color: '#64748B',
  },
};

const TYPE_COMMUNITY_META: Record<string, { label: string; description: string; color: string }> = {
  Requirement: { label: '需求', description: '需求条目', color: '#2563EB' },
  Constraint: { label: '约束', description: '约束与规则', color: '#D97706' },
  Decision: { label: '决策', description: '架构与技术决策', color: '#7C3AED' },
  Risk: { label: '风险', description: '风险与注意事项', color: '#DC2626' },
  Pitfall: { label: '踩坑', description: '历史踩坑记录', color: '#EA580C' },
  Glossary: { label: '术语', description: '业务与技术术语', color: '#0891B2' },
  ModuleProfile: { label: '模块', description: '业务模块画像', color: '#0D9488' },
  ProjectProfile: { label: '项目画像', description: '项目整体画像', color: '#4F46E5' },
  CodeSnippet: { label: '代码片段', description: '关键代码实现', color: '#475569' },
  DesignIntent: { label: '设计意图', description: '设计目标与权衡', color: '#9333EA' },
  Solution: { label: '方案', description: '候选与采纳方案', color: '#059669' },
};

const MERGE_INTO_OTHER_KEYS = new Set(['project1', 'phase2', 'phase1', 'phase34', 'other']);
const MIN_COMMUNITY_SIZE = 13;

function getNodeText(node: KnowledgeEntry): string {
  const props = node.properties ?? {};
  return [
    node.topic ?? '',
    (node.tags ?? []).join(' '),
    String(props.module ?? ''),
    String(props.version ?? ''),
  ].join(' ');
}

function classifyRequirementTheme(node: KnowledgeEntry): string {
  const title = node.topic || node.title || '';
  const tags = (node.tags ?? []).join(' ');
  const text = getNodeText(node);

  if (text.includes('一期存档')) return 'archive1';
  if (title.includes('Rev652') || tags.includes('Rev652')) return 'phase2_rev652';
  if (title.includes('历史版本') || title.includes('历史-') || title.includes('历史-v')) {
    return 'phase2_history';
  }
  if (text.includes('医保四期') || title.includes('v2.21医保') || (text.includes('医保') && (title.includes('v2.21') || title.includes('v2.22')))) {
    return 'medical4';
  }
  if (text.includes('医保三期') || title.includes('v2.20医保')) return 'medical3';
  if (text.includes('医保')) return 'medical';
  if (text.includes('追溯码')) return 'trace';
  if (text.includes('限价助手')) return 'price';
  if (/(进销存|药库|库存|采购|报损|GSP|装斗|清斗|商品)/.test(text)) return 'inventory';
  if (/(商城|mall|OSS|订单|合作伙伴)/.test(text)) return 'mall';
  if (/(门诊|收费|挂号|预约|退费)/.test(text)) return 'clinic';
  if (/(患者|病历|医生|机构|后台管理|短信|运营|财务|充值|支付)/.test(text)) return 'patient';
  if (/(打印|工作台|首页|统一交互|组件|基础数据|全局说明|系统|隐藏按钮)/.test(text)) return 'platform';
  if (text.includes('项目一期')) return 'project1';
  if (title.startsWith('云HIS-三期') || title.startsWith('云HIS-四期') || text.includes('三期优化') || text.includes('四期优化')) {
    return 'phase34';
  }
  if (title.startsWith('云HIS-一期') || title.startsWith('云HIS-1期')) return 'phase1';
  if (title.startsWith('云HIS-二期') || title.startsWith('云HIS-2期')) return 'phase2';
  return 'other';
}

/**
 * 构建主题社区：
 * - Requirement 使用现有业务字段（标签 / 模块 / 版本 / 标题）归类；
 * - 其他资产节点通过真实关系向已归类邻居传播社区归属；
 * - 这是用于浏览空间布局的「语义主题聚类」，不伪造业务关系；
 *   真实业务关系始终仅来自传入的 edges。
 */
export function buildKnowledgeCommunities(
  nodes: KnowledgeEntry[],
  edges: KnowledgeGraphEdge[],
): { communities: GraphCommunity[]; nodeCommunity: Map<string, string> } {
  const nodeById = new Map(nodes.map((n) => [n.knowledge_id, n]));
  const idOf = (n: KnowledgeEntry) => n.knowledge_id;
  const adjacency = new Map<string, string[]>();
  for (const edge of edges) {
    if (!nodeById.has(edge.source) || !nodeById.has(edge.target)) continue;
    const a = adjacency.get(edge.source) ?? [];
    a.push(edge.target);
    adjacency.set(edge.source, a);
    const b = adjacency.get(edge.target) ?? [];
    b.push(edge.source);
    adjacency.set(edge.target, b);
  }

  const assignment = new Map<string, string>();
  for (const node of nodes) {
    const id = idOf(node);
    if (node.knowledge_type === 'Requirement') {
      assignment.set(id, classifyRequirementTheme(node));
    } else if (node.knowledge_type === 'ProjectProfile') {
      assignment.set(id, 'profile');
    }
  }

  // 非 Requirement 资产节点：按真实边邻接已归类节点投票传播（最多 3 轮）
  let pending = nodes.filter((n) => !assignment.has(idOf(n)));
  for (let round = 0; round < 3 && pending.length > 0; round += 1) {
    const nextPending: KnowledgeEntry[] = [];
    for (const node of pending) {
      const id = idOf(node);
      const votes = new Map<string, number>();
      for (const neighborId of adjacency.get(id) ?? []) {
        const label = assignment.get(neighborId);
        if (label) votes.set(label, (votes.get(label) ?? 0) + 1);
      }
      if (votes.size > 0) {
        const best = Array.from(votes.entries()).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))[0][0];
        assignment.set(id, best);
      } else {
        nextPending.push(node);
      }
    }
    pending = nextPending;
  }
  for (const node of pending) {
    assignment.set(idOf(node), 'other');
  }
  // 未命中任何业务主题规则的项目（如通用研发项目）退化为按知识类型分组，
  // 避免全部节点都落到「其他知识」。
  const hasDomainTheme = Array.from(assignment.values()).some(
    (value) => value !== 'other' && !value.startsWith('type:'),
  );
  if (!hasDomainTheme) {
    for (const node of nodes) {
      assignment.set(idOf(node), `type:${node.knowledge_type || 'unknown'}`);
    }
  }

  const rawGroups = new Map<string, string[]>();
  for (const node of nodes) {
    const id = idOf(node);
    const key = assignment.get(id) ?? 'other';
    const arr = rawGroups.get(key) ?? [];
    arr.push(id);
    rawGroups.set(key, arr);
  }

  // 合并小社区/稀疏社区到「其他知识」（按类型分组的社区保留）
  const mergedGroups = new Map<string, string[]>();
  for (const [key, ids] of rawGroups.entries()) {
    const target = key.startsWith('type:')
      ? key
      : MERGE_INTO_OTHER_KEYS.has(key) || ids.length < MIN_COMMUNITY_SIZE
        ? 'other'
        : key;
    const arr = mergedGroups.get(target) ?? [];
    arr.push(...ids);
    mergedGroups.set(target, arr);
  }
  if (rawGroups.has('other')) {
    const otherIds = mergedGroups.get('other') ?? [];
    for (const id of rawGroups.get('other') ?? []) {
      if (!otherIds.includes(id)) otherIds.push(id);
    }
    mergedGroups.set('other', otherIds);
  }
  for (let i = 0; i < nodes.length; i += 1) {
    const id = idOf(nodes[i]);
    const assigned = assignment.get(id) ?? 'other';
    const key =
      assigned.startsWith('type:')
        ? assigned
        : MERGE_INTO_OTHER_KEYS.has(assigned) || (rawGroups.get(assigned)?.length ?? 0) < MIN_COMMUNITY_SIZE
          ? 'other'
          : assigned;
    assignment.set(id, key);
  }

  const communities: GraphCommunity[] = Array.from(mergedGroups.entries())
    .filter(([, ids]) => ids.length > 0)
    .map(([key, ids]) => {
      if (key.startsWith('type:')) {
        const typeKey = key.slice(5);
        const meta = TYPE_COMMUNITY_META[typeKey];
        return {
          id: key,
          label: meta?.label ?? typeKey,
          description: meta?.description ?? `按类型归类的 ${typeKey} 节点`,
          color: meta?.color ?? '#64748B',
          nodeIds: ids,
        };
      }
      const def = COMMUNITY_THEME_DEFS[key] ?? COMMUNITY_THEME_DEFS.other;
      return {
        id: def.id,
        label: def.label,
        description: def.description,
        color: def.color,
        nodeIds: ids,
      };
    })
    .sort((a, b) => b.nodeIds.length - a.nodeIds.length || a.label.localeCompare(b.label));

  const nodeCommunity = new Map<string, string>();
  for (const community of communities) {
    for (const id of community.nodeIds) nodeCommunity.set(id, community.id);
  }
  return { communities, nodeCommunity };
}

/* ===================== 布局算法（确定性） ===================== */

function packCircles(
  items: Array<{ id: string; radius: number }>,
  gap: number,
): Map<string, Point> {
  const placed: Array<{ id: string; x: number; y: number; radius: number }> = [];
  const centers = new Map<string, Point>();
  const sorted = [...items].sort((a, b) => b.radius - a.radius || a.id.localeCompare(b.id));
  const maxRing = sorted.reduce((sum, item) => sum + item.radius * 2 + gap, 0) + 80;
  for (const item of sorted) {
    if (placed.length === 0) {
      placed.push({ id: item.id, x: 0, y: 0, radius: item.radius });
      centers.set(item.id, { x: 0, y: 0 });
      continue;
    }
    let chosen: Point | null = null;
    const phase = ((hashString(item.id) % 360) * Math.PI) / 180;
    const fits = (x: number, y: number) => {
      for (const other of placed) {
        const dx = x - other.x;
        const dy = y - other.y;
        const need = item.radius + other.radius + gap;
        if (dx * dx + dy * dy < need * need) return false;
      }
      return true;
    };
    for (let ring = 0; ring <= maxRing && !chosen; ring += 10) {
      if (ring === 0) {
        if (fits(0, 0)) chosen = { x: 0, y: 0 };
        continue;
      }
      const samples = Math.max(10, Math.ceil((2 * Math.PI * ring) / 18));
      for (let sample = 0; sample < samples; sample += 1) {
        const angle = phase + (sample / samples) * Math.PI * 2;
        const x = Math.cos(angle) * ring;
        const y = Math.sin(angle) * ring;
        if (fits(x, y)) {
          chosen = { x, y };
          break;
        }
      }
    }
    if (!chosen) chosen = { x: maxRing, y: 0 };
    placed.push({ id: item.id, x: chosen.x, y: chosen.y, radius: item.radius });
    centers.set(item.id, chosen);
  }
  return centers;
}

function forceLayoutComponent(
  ids: string[],
  edges: Array<[string, string]>,
  seed: number,
): Map<string, Point> {
  const result = new Map<string, Point>();
  const n = ids.length;
  if (n === 1) {
    result.set(ids[0], { x: 0, y: 0 });
    return result;
  }
  const rand = mulberry32(seed);
  const pos = ids.map((id, index) => {
    if (n === 2) {
      return { id, x: index === 0 ? -18 : 18, y: 0, vx: 0, vy: 0 };
    }
    const angle = (index / n) * Math.PI * 2 + rand() * 0.4;
    const radius = 14 + Math.sqrt(n) * 11 + rand() * 6;
    return { id, x: Math.cos(angle) * radius, y: Math.sin(angle) * radius, vx: 0, vy: 0 };
  });
  const indexById = new Map(ids.map((id, i) => [id, i]));
  const edgePairs = edges
    .map(([a, b]) => [indexById.get(a), indexById.get(b)] as const)
    .filter((pair): pair is readonly [number, number] => pair[0] !== undefined && pair[1] !== undefined && pair[0] !== pair[1]);
  const idealLength = n > 160 ? 30 : 36;
  const iterations = n > 160 ? 58 : 78;
  const cell = 42;
  for (let iter = 0; iter < iterations; iter += 1) {
    const cooling = 1 - iter / iterations;
    // 近似网格分桶减少远距离斥力计算
    const grid = new Map<string, number[]>();
    for (let i = 0; i < n; i += 1) {
      const gx = Math.floor(pos[i].x / cell);
      const gy = Math.floor(pos[i].y / cell);
      const key = `${gx},${gy}`;
      const arr = grid.get(key);
      if (arr) arr.push(i);
      else grid.set(key, [i]);
    }
    for (let i = 0; i < n; i += 1) {
      const gx = Math.floor(pos[i].x / cell);
      const gy = Math.floor(pos[i].y / cell);
      for (let ox = -1; ox <= 1; ox += 1) {
        for (let oy = -1; oy <= 1; oy += 1) {
          const bucket = grid.get(`${gx + ox},${gy + oy}`);
          if (!bucket) continue;
          for (const j of bucket) {
            if (j <= i) continue;
            let dx = pos[i].x - pos[j].x;
            let dy = pos[i].y - pos[j].y;
            let dist = Math.hypot(dx, dy);
            if (dist < 0.01) {
              dx = 0.1;
              dy = 0.1;
              dist = 0.2;
            }
            const repulsion = Math.min(16, (idealLength * idealLength) / (dist * dist + 10)) * 0.7;
            const fx = (dx / dist) * repulsion;
            const fy = (dy / dist) * repulsion;
            pos[i].vx += fx;
            pos[i].vy += fy;
            pos[j].vx -= fx;
            pos[j].vy -= fy;
          }
        }
      }
    }
    for (const [ia, ib] of edgePairs) {
      const a = pos[ia];
      const b = pos[ib];
      const dx = b.x - a.x;
      const dy = b.y - a.y;
      const dist = Math.max(1, Math.hypot(dx, dy));
      const force = (dist - idealLength) * 0.035;
      const fx = (dx / dist) * force;
      const fy = (dy / dist) * force;
      a.vx += fx;
      a.vy += fy;
      b.vx -= fx;
      b.vy -= fy;
    }
    for (const p of pos) {
      p.vx -= p.x * 0.004;
      p.vy -= p.y * 0.004;
      const damp = 0.72;
      p.vx *= damp;
      p.vy *= damp;
      const maxStep = 7 * cooling + 0.8;
      const stepLen = Math.hypot(p.vx, p.vy);
      if (stepLen > maxStep) {
        p.vx = (p.vx / stepLen) * maxStep;
        p.vy = (p.vy / stepLen) * maxStep;
      }
      p.x += p.vx;
      p.y += p.vy;
    }
  }
  // 居中
  let cx = 0;
  let cy = 0;
  for (const p of pos) {
    cx += p.x;
    cy += p.y;
  }
  cx /= n;
  cy /= n;
  for (const p of pos) result.set(p.id, { x: p.x - cx, y: p.y - cy });
  return result;
}

function buildCommunityLocalLayout(
  community: GraphCommunity,
  edges: KnowledgeGraphEdge[],
  degrees: Map<string, number>,
): { positions: Map<string, Point>; radius: number } {
  const memberIds = new Set(community.nodeIds);
  const adjacency = new Map<string, string[]>();
  for (const edge of edges) {
    if (!memberIds.has(edge.source) || !memberIds.has(edge.target)) continue;
    const a = adjacency.get(edge.source) ?? [];
    a.push(edge.target);
    adjacency.set(edge.source, a);
    const b = adjacency.get(edge.target) ?? [];
    b.push(edge.source);
    adjacency.set(edge.target, b);
  }
  const visited = new Set<string>();
  const components: string[][] = [];
  const isolated: string[] = [];
  for (const id of community.nodeIds) {
    if (visited.has(id)) continue;
    const neighbors = adjacency.get(id) ?? [];
    if (neighbors.length === 0) {
      visited.add(id);
      isolated.push(id);
      continue;
    }
    const stack = [id];
    const comp: string[] = [];
    visited.add(id);
    while (stack.length > 0) {
      const cur = stack.pop()!;
      comp.push(cur);
      for (const next of adjacency.get(cur) ?? []) {
        if (!visited.has(next)) {
          visited.add(next);
          stack.push(next);
        }
      }
    }
    components.push(comp);
  }

  const localPositions = new Map<string, Point>();
  const clusterItems: Array<{ id: string; radius: number }> = [];
  const clusterData = new Map<string, { positions: Map<string, Point>; radius: number }>();
  components.forEach((comp, idx) => {
    if (comp.length === 1) {
      isolated.push(comp[0]);
      return;
    }
    const compSet = new Set(comp);
    const compEdges: Array<[string, string]> = [];
    for (const edge of edges) {
      if (compSet.has(edge.source) && compSet.has(edge.target)) {
        compEdges.push([edge.source, edge.target]);
      }
    }
    const positions = forceLayoutComponent(comp, compEdges, hashString(`${community.id}:${idx}`));
    let radius = 0;
    for (const p of positions.values()) radius = Math.max(radius, Math.hypot(p.x, p.y));
    radius += 14;
    const key = `cluster-${idx}`;
    clusterItems.push({ id: key, radius });
    clusterData.set(key, { positions, radius });
  });

  const clusterCenters = packCircles(clusterItems, 18);
  let innerRadius = 0;
  for (const item of clusterItems) {
    const center = clusterCenters.get(item.id) ?? { x: 0, y: 0 };
    const data = clusterData.get(item.id)!;
    innerRadius = Math.max(innerRadius, Math.hypot(center.x, center.y) + data.radius);
    for (const [id, p] of data.positions.entries()) {
      localPositions.set(id, { x: p.x + center.x, y: p.y + center.y });
    }
  }

  // 孤立节点按黄金角螺旋分布在组件外围（无组件时直接形成主题星盘）
  const rand = mulberry32(hashString(community.id));
  const baseRadius = clusterItems.length > 0 ? innerRadius + 18 : 0;
  const isolatedSorted = [...isolated].sort((a, b) => {
    const da = degrees.get(a) ?? 0;
    const db = degrees.get(b) ?? 0;
    if (da !== db) return db - da;
    return a.localeCompare(b);
  });
  const spacing = isolatedSorted.length > 140 ? 9.2 : 11.4;
  isolatedSorted.forEach((id, idx) => {
    if (idx === 0 && baseRadius === 0) {
      localPositions.set(id, { x: 0, y: 0 });
      return;
    }
    const angle = idx * 2.399963229728653 + rand() * 0.18;
    const ringRadius = (baseRadius === 0 ? 8.5 : baseRadius) + spacing * Math.sqrt(idx + 0.6);
    localPositions.set(id, {
      x: Math.cos(angle) * ringRadius,
      y: Math.sin(angle) * ringRadius,
    });
  });

  // 居中并按节点数归一化半径（避免大社区局部力导向过度稀疏）
  let cx = 0;
  let cy = 0;
  for (const p of localPositions.values()) {
    cx += p.x;
    cy += p.y;
  }
  const count = Math.max(1, localPositions.size);
  cx /= count;
  cy /= count;
  let radius = 0;
  for (const [id, p] of localPositions.entries()) {
    const shifted = { x: p.x - cx, y: p.y - cy };
    localPositions.set(id, shifted);
    radius = Math.max(radius, Math.hypot(shifted.x, shifted.y));
  }
  const targetRadius = Math.max(58, Math.sqrt(count) * 12.6);
  const scale = radius > 1 ? targetRadius / radius : 1;
  for (const [id, p] of localPositions.entries()) {
    localPositions.set(id, { x: p.x * scale, y: p.y * scale });
  }
  return { positions: localPositions, radius: targetRadius + 26 };
}

const explorerLayoutCache = new WeakMap<KnowledgeEntry[], GraphExplorerLayout>();

/**
 * 带缓存的布局入口：同一份图谱节点数组（React Query 缓存引用）复用确定性布局，
 * 避免切换页签/模式时重复运行力导向计算；过滤条件变化只隐藏节点，不重算坐标。
 */
export function getCachedExplorerLayout(
  nodes: KnowledgeEntry[],
  edges: KnowledgeGraphEdge[],
): GraphExplorerLayout {
  const cached = explorerLayoutCache.get(nodes);
  if (cached) return cached;
  const layout = buildExplorerLayout(nodes, edges);
  explorerLayoutCache.set(nodes, layout);
  return layout;
}

export function buildExplorerLayout(
  nodes: KnowledgeEntry[],
  edges: KnowledgeGraphEdge[],
): GraphExplorerLayout {
  const communityResult = buildKnowledgeCommunities(nodes, edges);
  const nodeById = new Map(nodes.map((n) => [n.knowledge_id, n]));
  const degrees = new Map<string, number>();
  for (const node of nodes) degrees.set(node.knowledge_id, 0);
  for (const edge of edges) {
    if (!nodeById.has(edge.source) || !nodeById.has(edge.target)) continue;
    degrees.set(edge.source, (degrees.get(edge.source) ?? 0) + 1);
    degrees.set(edge.target, (degrees.get(edge.target) ?? 0) + 1);
  }
  const maxDegree = Math.max(1, ...degrees.values());

  const communityLocals = communityResult.communities.map((community) => {
    const local = buildCommunityLocalLayout(community, edges, degrees);
    return { community, ...local };
  });
  const centers = packCircles(
    communityLocals.map((item) => ({ id: item.community.id, radius: item.radius })),
    60,
  );

  const nodePositions = new Map<string, Point>();
  const communities: GraphExplorerLayoutCommunity[] = [];
  const allPoints: Point[] = [];

  for (const item of communityLocals) {
    const center = centers.get(item.community.id) ?? { x: 0, y: 0 };
    const globalPoints: Point[] = [];
    for (const [id, p] of item.positions.entries()) {
      const globalPoint = { x: p.x + center.x, y: p.y + center.y };
      nodePositions.set(id, globalPoint);
      globalPoints.push(globalPoint);
      allPoints.push(globalPoint);
    }
    const bounds = computeBounds(globalPoints, 18);
    const hullRaw = convexHull(globalPoints);
    const hullCenter = {
      x: (bounds.minX + bounds.maxX) / 2,
      y: (bounds.minY + bounds.maxY) / 2,
    };
    const hull =
      hullRaw.length >= 3
        ? hullRaw.map((p) => {
            const dx = p.x - hullCenter.x;
            const dy = p.y - hullCenter.y;
            const dist = Math.hypot(dx, dy) || 1;
            const expand = Math.min(34, Math.max(12, dist * 0.05));
            return { x: p.x + (dx / dist) * expand, y: p.y + (dy / dist) * expand };
          })
        : hullRaw;
    const topNodeIds = [...item.community.nodeIds]
      .map((id) => nodeById.get(id))
      .filter((n): n is KnowledgeEntry => !!n)
      .sort((a, b) => {
        const da = degrees.get(a.knowledge_id) ?? 0;
        const db = degrees.get(b.knowledge_id) ?? 0;
        if (da !== db) return db - da;
        const ta = a.knowledge_type === 'Requirement' ? 1 : 0;
        const tb = b.knowledge_type === 'Requirement' ? 1 : 0;
        if (ta !== tb) return tb - ta;
        return a.knowledge_id.localeCompare(b.knowledge_id);
      })
      .slice(0, 10)
      .map((n) => n.knowledge_id);
    communities.push({
      ...item.community,
      center,
      radius: item.radius,
      bounds,
      hull,
      labelAnchor: { x: hullCenter.x, y: bounds.minY - 2 },
      topNodeIds,
    });
  }

  return {
    communities,
    nodePositions,
    nodeCommunity: communityResult.nodeCommunity,
    bounds: computeBounds(allPoints, 120),
    degrees,
    maxDegree,
    edgeCount: edges.length,
  };
}

export function buildFocusLayout(
  nodes: KnowledgeEntry[],
  edges: ExplorerEdge[],
  focusId: string,
  depth: 1 | 2 | 3 = 1,
  maxNodes = 140,
): FocusLayout | null {
  const nodeById = new Map(nodes.map((n) => [n.knowledge_id, n]));
  if (!nodeById.has(focusId)) return null;
  const adjacency = new Map<string, Array<{ other: string; edge: ExplorerEdge }>>();
  for (const edge of edges) {
    if (!nodeById.has(edge.source) || !nodeById.has(edge.target)) continue;
    const a = adjacency.get(edge.source) ?? [];
    a.push({ other: edge.target, edge });
    adjacency.set(edge.source, a);
    const b = adjacency.get(edge.target) ?? [];
    b.push({ other: edge.source, edge });
    adjacency.set(edge.target, b);
  }

  const selected = new Set<string>([focusId]);
  const parent = new Map<string, string>();
  const layer = new Map<string, number>([[focusId, 0]]);
  let frontier = [focusId];
  let truncated = 0;
  for (let d = 1; d <= depth; d += 1) {
    const nextFrontier: string[] = [];
    for (const id of frontier) {
      const neighbors = (adjacency.get(id) ?? [])
        .map((item) => item.other)
        .filter((other) => !selected.has(other))
        .sort((a, b) => (adjacency.get(b)?.length ?? 0) - (adjacency.get(a)?.length ?? 0) || a.localeCompare(b));
      for (const other of neighbors) {
        if (selected.size >= maxNodes) {
          truncated += 1;
          continue;
        }
        selected.add(other);
        parent.set(other, id);
        layer.set(other, d);
        nextFrontier.push(other);
      }
    }
    frontier = nextFrontier;
    if (frontier.length === 0) break;
  }

  const positions = new Map<string, Point>();
  positions.set(focusId, { x: 0, y: 0 });
  const layers = new Map<number, string[]>();
  for (const [id, d] of layer.entries()) {
    if (d === 0) continue;
    const arr = layers.get(d) ?? [];
    arr.push(id);
    layers.set(d, arr);
  }

  let maxRadius = 0;
  let innerRingRadius = 0;
  for (let d = 1; d <= depth; d += 1) {
    const ids = layers.get(d) ?? [];
    if (ids.length === 0) continue;
    const sorted = [...ids].sort((a, b) => {
      const pa = parent.get(a) ?? '';
      const pb = parent.get(b) ?? '';
      if (pa !== pb) return pa.localeCompare(pb);
      return a.localeCompare(b);
    });
    if (d === 1) {
      if (sorted.length > 20) {
        // 邻居较多时分两圈排布，避免标签严重重叠
        const innerCount = Math.ceil(sorted.length * 0.42);
        const innerNodes = sorted.slice(0, innerCount);
        const outerNodes = sorted.slice(innerCount);
        const radiusInner = Math.max(132, (innerNodes.length * 92) / (2 * Math.PI));
        const radiusOuter = Math.max(radiusInner + 152, (outerNodes.length * 84) / (2 * Math.PI));
        innerNodes.forEach((id, idx) => {
          const angle = -Math.PI / 2 + (idx / Math.max(1, innerNodes.length)) * Math.PI * 2;
          positions.set(id, { x: Math.cos(angle) * radiusInner, y: Math.sin(angle) * radiusInner });
        });
        outerNodes.forEach((id, idx) => {
          const angle =
            -Math.PI / 2 +
            ((idx + 0.5) / Math.max(1, outerNodes.length)) * Math.PI * 2;
          positions.set(id, { x: Math.cos(angle) * radiusOuter, y: Math.sin(angle) * radiusOuter });
        });
        innerRingRadius = radiusInner;
        maxRadius = Math.max(maxRadius, radiusOuter);
      } else {
        const circumferenceNeed = sorted.length * 80;
        const radius = Math.max(128, circumferenceNeed / (2 * Math.PI));
        innerRingRadius = radius;
        sorted.forEach((id, idx) => {
          const angle = -Math.PI / 2 + (idx / Math.max(1, sorted.length)) * Math.PI * 2;
          positions.set(id, { x: Math.cos(angle) * radius, y: Math.sin(angle) * radius });
          maxRadius = Math.max(maxRadius, radius);
        });
      }
    } else {
      const parentAngles = new Map<string, number>();
      for (const [id, pos] of positions.entries()) {
        parentAngles.set(id, Math.atan2(pos.y, pos.x));
      }
      const groups = new Map<string, string[]>();
      for (const id of sorted) {
        const p = parent.get(id) ?? focusId;
        const arr = groups.get(p) ?? [];
        arr.push(id);
        groups.set(p, arr);
      }
      const ringRadius = innerRingRadius + (d - 1) * 148;
      for (const [p, children] of groups.entries()) {
        const baseAngle = parentAngles.get(p) ?? 0;
        const spread = Math.min(Math.PI / 2, Math.max(0.28, children.length * 0.24));
        children.forEach((id, idx) => {
          const t = children.length === 1 ? 0.5 : idx / (children.length - 1);
          const angle = baseAngle + (t - 0.5) * spread;
          positions.set(id, { x: Math.cos(angle) * ringRadius, y: Math.sin(angle) * ringRadius });
          maxRadius = Math.max(maxRadius, ringRadius);
        });
      }
    }
  }

  // 如果选中节点较少，收紧一点半径让画面更饱满
  if (selected.size <= 2) {
    for (const [id, p] of positions.entries()) {
      if (id !== focusId) positions.set(id, { x: p.x * 0.6, y: p.y * 0.6 });
    }
    maxRadius = Math.max(60, maxRadius * 0.6);
  }

  const selectedEdges = edges.filter((e) => selected.has(e.source) && selected.has(e.target));
  const points = Array.from(positions.values());
  return {
    focusId,
    depth,
    nodeIds: Array.from(selected),
    positions,
    layers: layer,
    edges: selectedEdges,
    truncated,
    bounds: computeBounds(points, 110),
  };
}

/* ===================== 关系路径搜索 ===================== */

export interface GraphPathResult {
  nodeIds: string[];
  edges: ExplorerEdge[];
  edgeKeys: string[];
}

export function findGraphPath(
  edges: ExplorerEdge[],
  fromId: string,
  toId: string,
  maxDepth = 5,
): GraphPathResult | null {
  if (fromId === toId) return { nodeIds: [fromId], edges: [], edgeKeys: [] };
  const adjacency = new Map<string, Array<{ other: string; edge: ExplorerEdge }>>();
  for (const edge of edges) {
    const a = adjacency.get(edge.source) ?? [];
    a.push({ other: edge.target, edge });
    adjacency.set(edge.source, a);
    const b = adjacency.get(edge.target) ?? [];
    b.push({ other: edge.source, edge });
    adjacency.set(edge.target, b);
  }
  const queue: Array<{ id: string; depth: number }> = [{ id: fromId, depth: 0 }];
  const visited = new Set<string>([fromId]);
  const prev = new Map<string, { id: string; edge: ExplorerEdge }>();
  let found = false;
  while (queue.length > 0) {
    const cur = queue.shift()!;
    if (cur.depth >= maxDepth) continue;
    for (const { other, edge } of adjacency.get(cur.id) ?? []) {
      if (visited.has(other)) continue;
      visited.add(other);
      prev.set(other, { id: cur.id, edge });
      if (other === toId) {
        found = true;
        queue.length = 0;
        break;
      }
      queue.push({ id: other, depth: cur.depth + 1 });
    }
  }
  if (!found) return null;
  const pathNodes: string[] = [toId];
  const pathEdges: ExplorerEdge[] = [];
  let cursor = toId;
  while (cursor !== fromId) {
    const entry = prev.get(cursor);
    if (!entry) return null;
    pathEdges.unshift(entry.edge);
    pathNodes.unshift(entry.id);
    cursor = entry.id;
  }
  return { nodeIds: pathNodes, edges: pathEdges, edgeKeys: pathEdges.map((e) => e.key) };
}

/* ===================== 层级视图数据 ===================== */

export interface HierarchyRelation {
  edge: ExplorerEdge;
  direction: 'out' | 'in';
  otherId: string;
  other?: KnowledgeEntry;
}

export interface HierarchyRequirement {
  node: KnowledgeEntry;
  relations: HierarchyRelation[];
  relationCount: number;
  assetCount: number;
}

export interface HierarchyModule {
  name: string;
  requirements: HierarchyRequirement[];
  totalNodes: number;
}

export interface HierarchyCommunity {
  community: GraphCommunity;
  modules: HierarchyModule[];
  assetsWithoutRequirement: KnowledgeEntry[];
  totalNodes: number;
}

export interface KnowledgeHierarchy {
  projectName: string;
  communities: HierarchyCommunity[];
  totalNodes: number;
}

export function buildKnowledgeHierarchy(
  nodes: KnowledgeEntry[],
  edges: ExplorerEdge[],
  communities: GraphCommunity[],
  nodeCommunity: Map<string, string>,
  projectName: string,
): KnowledgeHierarchy {
  const nodeById = new Map(nodes.map((n) => [n.knowledge_id, n]));
  const communityById = new Map(communities.map((c) => [c.id, c]));
  const incident = new Map<string, HierarchyRelation[]>();
  for (const edge of edges) {
    if (nodeById.has(edge.source) && nodeById.has(edge.target)) {
      const srcList = incident.get(edge.source) ?? [];
      srcList.push({ edge, direction: 'out', otherId: edge.target, other: nodeById.get(edge.target) });
      incident.set(edge.source, srcList);
      const dstList = incident.get(edge.target) ?? [];
      dstList.push({ edge, direction: 'in', otherId: edge.source, other: nodeById.get(edge.source) });
      incident.set(edge.target, dstList);
    }
  }
  const linkedToRequirement = new Set<string>();
  for (const edge of edges) {
    const src = nodeById.get(edge.source);
    const dst = nodeById.get(edge.target);
    if (src?.knowledge_type === 'Requirement' && dst && dst.knowledge_type !== 'Requirement') {
      linkedToRequirement.add(dst.knowledge_id);
    }
    if (dst?.knowledge_type === 'Requirement' && src && src.knowledge_type !== 'Requirement') {
      linkedToRequirement.add(src.knowledge_id);
    }
  }

  const communityBuckets = new Map<string, KnowledgeEntry[]>();
  for (const node of nodes) {
    const cid = nodeCommunity.get(node.knowledge_id) ?? 'other';
    const arr = communityBuckets.get(cid) ?? [];
    arr.push(node);
    communityBuckets.set(cid, arr);
  }

  const result: HierarchyCommunity[] = [];
  for (const [cid, bucket] of communityBuckets.entries()) {
    const community = communityById.get(cid) ?? {
      id: 'other',
      label: '其他知识',
      description: '其他知识节点',
      color: '#64748B',
      nodeIds: bucket.map((n) => n.knowledge_id),
    };
    const moduleMap = new Map<string, KnowledgeEntry[]>();
    const assetsWithoutRequirement: KnowledgeEntry[] = [];
    for (const node of bucket) {
      if (node.knowledge_type === 'Requirement') {
        const moduleName = String(node.properties?.module ?? '').trim() || '未分模块';
        const arr = moduleMap.get(moduleName) ?? [];
        arr.push(node);
        moduleMap.set(moduleName, arr);
      } else if (!linkedToRequirement.has(node.knowledge_id)) {
        assetsWithoutRequirement.push(node);
      }
    }
    const modules: HierarchyModule[] = Array.from(moduleMap.entries())
      .map(([name, reqs]) => {
        const requirements: HierarchyRequirement[] = reqs
          .sort((a, b) => {
            const ka = a.requirement_key ?? '';
            const kb = b.requirement_key ?? '';
            if (ka !== kb) return ka.localeCompare(kb);
            return a.knowledge_id.localeCompare(b.knowledge_id);
          })
          .map((node) => {
            const relations = (incident.get(node.knowledge_id) ?? []).sort((a, b) => {
              if (a.direction !== b.direction) return a.direction === 'out' ? -1 : 1;
              if (a.edge.edge_type !== b.edge.edge_type) return a.edge.edge_type.localeCompare(b.edge.edge_type);
              return (a.other?.topic ?? a.otherId).localeCompare(b.other?.topic ?? b.otherId);
            });
            return {
              node,
              relations,
              relationCount: relations.length,
              assetCount: relations.filter((r) => r.other && r.other.knowledge_type !== 'Requirement').length,
            };
          });
        return {
          name,
          requirements,
          totalNodes: requirements.length,
        };
      })
      .sort((a, b) => b.requirements.length - a.requirements.length || a.name.localeCompare(b.name));

    assetsWithoutRequirement.sort((a, b) => {
      if (a.knowledge_type !== b.knowledge_type) return a.knowledge_type.localeCompare(b.knowledge_type);
      return a.topic.localeCompare(b.topic);
    });

    result.push({
      community: { ...community, nodeIds: bucket.map((n) => n.knowledge_id) },
      modules,
      assetsWithoutRequirement,
      totalNodes: bucket.length,
    });
  }
  result.sort((a, b) => b.totalNodes - a.totalNodes || a.community.label.localeCompare(b.community.label));
  return { projectName, communities: result, totalNodes: nodes.length };
}

export function shortTopic(topic: string, max = 26): string {
  const text = topic.replace(/\s+/g, ' ').trim();
  if (!text) return '未命名知识';
  return text.length > max ? `${text.slice(0, max)}…` : text;
}

