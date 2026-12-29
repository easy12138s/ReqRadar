import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Maximize2, Minus, Plus } from 'lucide-react';
import type { KnowledgeEntry } from '@/types/knowledge';
import { edgeTypeConfig, knowledgeTypeConfig } from '@/constants/statusMappings';
import {
  pointInPolygon,
  shortTopic,
  type ExplorerEdge,
  type FocusLayout,
  type GraphExplorerLayout,
  type GraphExplorerLayoutCommunity,
  type Point,
} from '@/utils/knowledgeGraph';

export interface GraphPathHighlight {
  nodeIds: string[];
  edgeKeys: string[];
}

export interface KnowledgeGraphExplorerCanvasProps {
  mode: 'map' | 'focus';
  nodes: KnowledgeEntry[];
  edges: ExplorerEdge[];
  layout: GraphExplorerLayout;
  focusLayout: FocusLayout | null;
  communities: GraphExplorerLayoutCommunity[];
  visibleCommunityCounts: Map<string, number>;
  activeCommunityId: string | null;
  selectedNodeId: string | null;
  selectedEdgeKey: string | null;
  path: GraphPathHighlight | null;
  searchMatchIds: Set<string>;
  newNodeIds: Set<string>;
  newNodePulseToken: number;
  resetSignal: number;
  height?: number;
  onSelectNode: (nodeId: string) => void;
  onSelectEdge: (edge: ExplorerEdge | null) => void;
  onEnterCommunity: (communityId: string) => void;
  onExitCommunity: () => void;
  onClearSelection: () => void;
}

interface Camera {
  x: number;
  y: number;
  zoom: number;
}

interface CameraAnimation {
  from: Camera;
  to: Camera;
  start: number;
  duration: number;
}

interface ScreenRect {
  x: number;
  y: number;
  width: number;
  height: number;
}

type HoverTarget =
  | { kind: 'node'; id: string }
  | { kind: 'edge'; key: string }
  | { kind: 'community'; id: string }
  | null;

type TooltipState = (NonNullable<HoverTarget> & { x: number; y: number }) | null;

interface LatestRef {
  props: KnowledgeGraphExplorerCanvasProps;
  nodeById: Map<string, KnowledgeEntry>;
  edgeByKey: Map<string, ExplorerEdge>;
  adjacency: Map<string, Set<string>>;
  communityById: Map<string, GraphExplorerLayoutCommunity>;
  communityIndex: Map<string, number>;
}

const MIN_ZOOM = 0.12;
const MAX_ZOOM = 4.2;
const EDGE_COLORS: Record<string, string> = Object.fromEntries(
  Object.entries(edgeTypeConfig).map(([key, cfg]) => [key, cfg.color]),
);

function easeOutCubic(t: number): number {
  return 1 - Math.pow(1 - t, 3);
}

function hashString(text: string): number {
  let hash = 2166136261;
  for (let i = 0; i < text.length; i += 1) {
    hash ^= text.charCodeAt(i);
    hash = Math.imul(hash, 16777619);
  }
  return hash >>> 0;
}

function clamp(value: number, min: number, max: number): number {
  return Math.max(min, Math.min(max, value));
}

const cssColorCache = new Map<string, string>();

/** Canvas 无法直接解析 CSS 变量，读取根元素实际颜色并缓存。 */
function resolveColor(color: string): string {
  if (!color || !color.startsWith('var(')) return color;
  const cached = cssColorCache.get(color);
  if (cached) return cached;
  let resolved = '#6B7280';
  if (typeof document !== 'undefined') {
    const match = color.match(/var\((--[^,)]+)/);
    const raw = match ? getComputedStyle(document.documentElement).getPropertyValue(match[1]).trim() : '';
    if (raw) resolved = raw;
  }
  cssColorCache.set(color, resolved);
  return resolved;
}

function edgeColor(edgeType: string): string {
  return resolveColor(EDGE_COLORS[edgeType] ?? '#6B7280');
}

function nodeColor(node: KnowledgeEntry): string {
  return resolveColor(knowledgeTypeConfig[node.knowledge_type]?.color ?? '#6B7280');
}

function rgba(colorInput: string, alpha: number): string {
  const hex = resolveColor(colorInput);
  const raw = hex.replace('#', '');
  if (raw.length === 3) {
    const r = parseInt(raw[0] + raw[0], 16);
    const g = parseInt(raw[1] + raw[1], 16);
    const b = parseInt(raw[2] + raw[2], 16);
    return `rgba(${r}, ${g}, ${b}, ${alpha})`;
  }
  if (raw.length !== 6) return `rgba(107, 114, 128, ${alpha})`;
  const r = parseInt(raw.slice(0, 2), 16);
  const g = parseInt(raw.slice(2, 4), 16);
  const b = parseInt(raw.slice(4, 6), 16);
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

function traceSmoothClosedPath(
  ctx: CanvasRenderingContext2D,
  points: Array<{ x: number; y: number }>,
): void {
  if (points.length < 3) return;
  const first = points[0];
  const last = points[points.length - 1];
  ctx.beginPath();
  ctx.moveTo((first.x + last.x) / 2, (first.y + last.y) / 2);
  for (let i = 0; i < points.length; i += 1) {
    const current = points[i];
    const next = points[(i + 1) % points.length];
    ctx.quadraticCurveTo(current.x, current.y, (current.x + next.x) / 2, (current.y + next.y) / 2);
  }
  ctx.closePath();
}

function roundedRect(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  width: number,
  height: number,
  radius: number,
): void {
  const r = Math.min(radius, width / 2, height / 2);
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.arcTo(x + width, y, x + width, y + height, r);
  ctx.arcTo(x + width, y + height, x, y + height, r);
  ctx.arcTo(x, y + height, x, y, r);
  ctx.arcTo(x, y, x + width, y, r);
  ctx.closePath();
}

function truncateText(
  ctx: CanvasRenderingContext2D,
  text: string,
  maxWidth: number,
): string {
  if (ctx.measureText(text).width <= maxWidth) return text;
  let output = text;
  while (output.length > 2 && ctx.measureText(`${output}…`).width > maxWidth) {
    output = output.slice(0, -1);
  }
  return `${output}…`;
}

function rectsOverlap(a: ScreenRect, b: ScreenRect, pad = 3): boolean {
  return !(
    a.x + a.width + pad < b.x ||
    b.x + b.width + pad < a.x ||
    a.y + a.height + pad < b.y ||
    b.y + b.height + pad < a.y
  );
}

function edgeCurveControl(
  s1: { x: number; y: number },
  s2: { x: number; y: number },
  key: string,
  crossCommunity: boolean,
): { x: number; y: number } {
  const dx = s2.x - s1.x;
  const dy = s2.y - s1.y;
  const dist = Math.hypot(dx, dy) || 1;
  const sign = hashString(key) % 2 === 0 ? 1 : -1;
  const base = crossCommunity ? 24 : 9;
  const offset = sign * Math.min(base, Math.max(4, dist * 0.07));
  return {
    x: (s1.x + s2.x) / 2 - (dy / dist) * offset,
    y: (s1.y + s2.y) / 2 + (dx / dist) * offset,
  };
}

function pointToSegmentDistance(
  px: number,
  py: number,
  ax: number,
  ay: number,
  bx: number,
  by: number,
): number {
  const dx = bx - ax;
  const dy = by - ay;
  const lengthSq = dx * dx + dy * dy;
  if (lengthSq === 0) return Math.hypot(px - ax, py - ay);
  let t = ((px - ax) * dx + (py - ay) * dy) / lengthSq;
  t = clamp(t, 0, 1);
  return Math.hypot(px - (ax + t * dx), py - (ay + t * dy));
}

function drawArrowHead(
  ctx: CanvasRenderingContext2D,
  fromX: number,
  fromY: number,
  toX: number,
  toY: number,
  color: string,
  alpha: number,
  size = 6,
): void {
  const angle = Math.atan2(toY - fromY, toX - fromX);
  ctx.save();
  ctx.globalAlpha = alpha;
  ctx.fillStyle = color;
  ctx.beginPath();
  ctx.moveTo(toX, toY);
  ctx.lineTo(toX - size * Math.cos(angle - 0.42), toY - size * Math.sin(angle - 0.42));
  ctx.lineTo(toX - size * Math.cos(angle + 0.42), toY - size * Math.sin(angle + 0.42));
  ctx.closePath();
  ctx.fill();
  ctx.restore();
}

export default function KnowledgeGraphExplorerCanvas({
  mode,
  nodes,
  edges,
  layout,
  focusLayout,
  communities,
  visibleCommunityCounts,
  activeCommunityId,
  selectedNodeId,
  selectedEdgeKey,
  path,
  searchMatchIds,
  newNodeIds,
  newNodePulseToken,
  resetSignal,
  height = 680,
  onSelectNode,
  onSelectEdge,
  onEnterCommunity,
  onExitCommunity,
  onClearSelection,
}: KnowledgeGraphExplorerCanvasProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const tooltipRef = useRef<HTMLDivElement | null>(null);
  const [hover, setHover] = useState<TooltipState | null>(null);
  const hoverStateRef = useRef<TooltipState | null>(null);
  hoverStateRef.current = hover;

  const nodeById = useMemo(() => new Map(nodes.map((n) => [n.knowledge_id, n])), [nodes]);
  const edgeByKey = useMemo(() => new Map(edges.map((e) => [e.key, e])), [edges]);
  const adjacency = useMemo(() => {
    const map = new Map<string, Set<string>>();
    for (const edge of edges) {
      const a = map.get(edge.source) ?? new Set<string>();
      a.add(edge.target);
      map.set(edge.source, a);
      const b = map.get(edge.target) ?? new Set<string>();
      b.add(edge.source);
      map.set(edge.target, b);
    }
    return map;
  }, [edges]);
  const communityById = useMemo(
    () => new Map(communities.map((c) => [c.id, c])),
    [communities],
  );
  const communityIndex = useMemo(
    () => new Map(communities.map((c, index) => [c.id, index])),
    [communities],
  );

  const latestRef = useRef<LatestRef>({
    props: {
      mode,
      nodes,
      edges,
      layout,
      focusLayout,
      communities,
      visibleCommunityCounts,
      activeCommunityId,
      selectedNodeId,
      selectedEdgeKey,
      path,
      searchMatchIds,
      newNodeIds,
      newNodePulseToken,
      resetSignal,
      height,
      onSelectNode,
      onSelectEdge,
      onEnterCommunity,
      onExitCommunity,
      onClearSelection,
    },
    nodeById,
    edgeByKey,
    adjacency,
    communityById,
    communityIndex,
  });
  latestRef.current = {
    props: {
      mode,
      nodes,
      edges,
      layout,
      focusLayout,
      communities,
      visibleCommunityCounts,
      activeCommunityId,
      selectedNodeId,
      selectedEdgeKey,
      path,
      searchMatchIds,
      newNodeIds,
      newNodePulseToken,
      resetSignal,
      height,
      onSelectNode,
      onSelectEdge,
      onEnterCommunity,
      onExitCommunity,
      onClearSelection,
    },
    nodeById,
    edgeByKey,
    adjacency,
    communityById,
    communityIndex,
  };

  const engineRef = useRef<{
    schedule: () => void;
    fit: (animate?: boolean) => void;
    focusSelected: (nodeId: string) => void;
    pulseNodes: (ids: string[]) => void;
    restartReveal: (focus?: boolean) => void;
    pathChanged: () => void;
  } | null>(null);

  const reducedMotionRef = useRef(false);

  useEffect(() => {
    if (typeof window === 'undefined' || !window.matchMedia) return;
    const mq = window.matchMedia('(prefers-reduced-motion: reduce)');
    reducedMotionRef.current = mq.matches;
    const handler = (event: MediaQueryListEvent) => {
      reducedMotionRef.current = event.matches;
      engineRef.current?.schedule();
    };
    mq.addEventListener?.('change', handler);
    return () => mq.removeEventListener?.('change', handler);
  }, []);

  // ── 画布引擎：绘制、相机、命中测试、指针交互 ──────────────────────────
  useEffect(() => {
    const container = containerRef.current;
    const canvas = canvasRef.current;
    if (!container || !canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    const sizeRef = { width: 0, height: 0, dpr: 1 };
    const cameraRef: { current: Camera } = { current: { x: 0, y: 0, zoom: 0.6 } };
    const cameraAnimRef: { current: CameraAnimation | null } = { current: null };
    const nodeOverridesRef = { current: new Map<string, Point>() };
    const communityLabelRectsRef = { current: new Map<string, ScreenRect>() };
    const revealStartRef = { current: 0 };
    const revealFocusRef = { current: false };
    const selectionPulseRef = { current: null as { id: string; start: number } | null };
    const pathStartRef = { current: 0 };
    const pulseStartRef = { current: new Map<string, number>() };
    const rafRef = { current: null as number | null };
    const draggingRef = {
      current: {
        active: false,
        moved: false,
        kind: 'pan' as 'pan' | 'node',
        nodeId: null as string | null,
        startX: 0,
        startY: 0,
        lastX: 0,
        lastY: 0,
        startCamera: { x: 0, y: 0, zoom: 1 },
        nodeStartWorld: null as Point | null,
        nodeStartScreen: null as { x: number; y: number } | null,
      },
    };
    const hoverRef: { current: HoverTarget } = { current: null };
    let pendingFit = true;
    let lastLayoutKey = '';

    const effectivePos = (id: string): Point | undefined => {
      const override = nodeOverridesRef.current.get(id);
      if (override) return override;
      const { props } = latestRef.current;
      if (props.mode === 'focus' && props.focusLayout) return props.focusLayout.positions.get(id);
      return props.layout.nodePositions.get(id);
    };

    const worldToScreen = (point: Point): { x: number; y: number } => {
      const cam = cameraRef.current;
      return {
        x: (point.x - cam.x) * cam.zoom + sizeRef.width / 2,
        y: (point.y - cam.y) * cam.zoom + sizeRef.height / 2,
      };
    };

    const screenToWorld = (x: number, y: number): Point => {
      const cam = cameraRef.current;
      return {
        x: (x - sizeRef.width / 2) / cam.zoom + cam.x,
        y: (y - sizeRef.height / 2) / cam.zoom + cam.y,
      };
    };

    const getCurrentBounds = () => {
      const { props } = latestRef.current;
      if (props.mode === 'focus' && props.focusLayout) return props.focusLayout.bounds;
      if (props.activeCommunityId) {
        const community = props.communities.find((c) => c.id === props.activeCommunityId);
        if (community) return community.bounds;
      }
      return props.layout.bounds;
    };

    const computeFitCamera = (): Camera => {
      const bounds = getCurrentBounds();
      const padX = sizeRef.width < 640 ? 26 : 48;
      const padTop = 54;
      const padBottom = 48;
      const availW = Math.max(120, sizeRef.width - padX * 2);
      const availH = Math.max(120, sizeRef.height - padTop - padBottom);
      const zoom = clamp(
        Math.min(availW / Math.max(bounds.width, 1), availH / Math.max(bounds.height, 1)),
        MIN_ZOOM,
        2.2,
      );
      const centerX = (bounds.minX + bounds.maxX) / 2;
      const centerY = (bounds.minY + bounds.maxY) / 2 + (padTop - padBottom) / (2 * zoom);
      return { x: centerX, y: centerY, zoom };
    };

    const animateCameraTo = (to: Camera, duration = 560) => {
      if (reducedMotionRef.current) {
        cameraAnimRef.current = null;
        cameraRef.current = to;
        return;
      }
      cameraAnimRef.current = {
        from: { ...cameraRef.current },
        to,
        start: performance.now(),
        duration,
      };
    };

    const fit = (animate = true) => {
      if (sizeRef.width === 0 || sizeRef.height === 0) {
        pendingFit = true;
        return;
      }
      pendingFit = false;
      const to = computeFitCamera();
      if (animate) animateCameraTo(to);
      else {
        cameraAnimRef.current = null;
        cameraRef.current = to;
      }
      schedule();
    };

    const nodeRadius = (node: KnowledgeEntry, zoom: number, focusLayer?: number): number => {
      const { props } = latestRef.current;
      const deg = props.layout.degrees.get(node.knowledge_id) ?? 0;
      const importance = Math.min(1, Math.log2(deg + 1) / 5.2);
      if (props.mode === 'focus') {
        if (focusLayer === 0) return 18;
        if (focusLayer === 1) return 7.4 + importance * 4.6;
        return 5 + importance * 2.8;
      }
      const typeBase =
        node.knowledge_type === 'ProjectProfile'
          ? 5.4
          : node.knowledge_type === 'Requirement'
            ? 3.2
            : 4.3;
      const activeBoost = props.activeCommunityId ? 1.22 : 1;
      const zoomBoost = 0.72 + Math.min(0.82, Math.max(0, zoom) * 0.62);
      const radius = (typeBase + importance * 3.1) * zoomBoost * activeBoost;
      return clamp(radius, 1.9, props.activeCommunityId ? 11.5 : 8.8);
    };

    const visibleEdgesForMap = (): ExplorerEdge[] => {
      const { props } = latestRef.current;
      if (!props.activeCommunityId) return props.edges;
      const nodeCommunity = props.layout.nodeCommunity;
      return props.edges.filter(
        (edge) =>
          nodeCommunity.get(edge.source) === props.activeCommunityId ||
          nodeCommunity.get(edge.target) === props.activeCommunityId,
      );
    };

    const hitTest = (sx: number, sy: number): HoverTarget => {
      const { props } = latestRef.current;
      // 1. 节点（反向优先级：仅命中当前可见交互节点）
      let bestNode: { id: string; dist: number } | null = null;
      const activeCommunity = props.activeCommunityId;
      for (const node of props.nodes) {
        if (
          props.mode === 'map' &&
          activeCommunity &&
          props.layout.nodeCommunity.get(node.knowledge_id) !== activeCommunity
        ) {
          continue;
        }
        const pos = effectivePos(node.knowledge_id);
        if (!pos) continue;
        const screen = worldToScreen(pos);
        const layer = props.focusLayout?.layers.get(node.knowledge_id);
        const radius = nodeRadius(node, cameraRef.current.zoom, layer);
        const hitRadius = Math.max(radius + 4, 7);
        const dist = Math.hypot(sx - screen.x, sy - screen.y);
        if (dist <= hitRadius && (!bestNode || dist < bestNode.dist)) {
          bestNode = { id: node.knowledge_id, dist };
        }
      }
      if (bestNode) return { kind: 'node', id: bestNode.id };

      // 2. 社区标签
      if (props.mode === 'map' && !activeCommunity) {
        for (const [communityId, rect] of communityLabelRectsRef.current.entries()) {
          if (sx >= rect.x - 2 && sx <= rect.x + rect.width + 2 && sy >= rect.y - 2 && sy <= rect.y + rect.height + 2) {
            return { kind: 'community', id: communityId };
          }
        }
      }

      // 3. 关系边（近邻命中；焦点模式为直线，地图模式为曲线）
      const focusMode = props.mode === 'focus';
      const candidateEdges = focusMode && props.focusLayout ? props.focusLayout.edges : visibleEdgesForMap();
      let bestEdge: { key: string; dist: number } | null = null;
      const nodePosCache = new Map<string, { x: number; y: number }>();
      for (const edge of candidateEdges) {
        const getScreen = (id: string) => {
          const cached = nodePosCache.get(id);
          if (cached) return cached;
          const pos = effectivePos(id);
          const scr = pos ? worldToScreen(pos) : null;
          if (scr) nodePosCache.set(id, scr);
          return scr;
        };
        const s1 = getScreen(edge.source);
        const s2 = getScreen(edge.target);
        if (!s1 || !s2) continue;
        let minDist = Infinity;
        if (focusMode) {
          minDist = pointToSegmentDistance(sx, sy, s1.x, s1.y, s2.x, s2.y);
        } else {
          const cross =
            props.layout.nodeCommunity.get(edge.source) !==
            props.layout.nodeCommunity.get(edge.target);
          const ctrl = edgeCurveControl(s1, s2, edge.key, cross);
          let prevX = s1.x;
          let prevY = s1.y;
          const steps = 8;
          for (let i = 1; i <= steps; i += 1) {
            const t = i / steps;
            const inv = 1 - t;
            const x = inv * inv * s1.x + 2 * inv * t * ctrl.x + t * t * s2.x;
            const y = inv * inv * s1.y + 2 * inv * t * ctrl.y + t * t * s2.y;
            minDist = Math.min(minDist, pointToSegmentDistance(sx, sy, prevX, prevY, x, y));
            prevX = x;
            prevY = y;
          }
        }
        if (minDist <= (focusMode ? 8 : 7) && (!bestEdge || minDist < bestEdge.dist)) {
          bestEdge = { key: edge.key, dist: minDist };
        }
      }
      if (bestEdge) return { kind: 'edge', key: bestEdge.key };

      // 4. 社区区域（点击进入）
      if (props.mode === 'map' && !activeCommunity) {
        for (const community of props.communities) {
          const count = props.visibleCommunityCounts.get(community.id) ?? 0;
          if (count === 0) continue;
          if (community.hull.length >= 3) {
            const screenHull = community.hull.map((p) => worldToScreen(p));
            if (pointInPolygon({ x: sx, y: sy }, screenHull)) {
              return { kind: 'community', id: community.id };
            }
          } else {
            const center = worldToScreen(community.center);
            if (Math.hypot(sx - center.x, sy - center.y) <= community.radius * cameraRef.current.zoom) {
              return { kind: 'community', id: community.id };
            }
          }
        }
      }
      return null;
    };

    const updateCursor = (target: HoverTarget) => {
      if (!canvas) return;
      if (draggingRef.current.active) {
        canvas.style.cursor = draggingRef.current.kind === 'node' ? 'grabbing' : 'grabbing';
      } else if (target?.kind === 'node') {
        canvas.style.cursor = 'pointer';
      } else if (target?.kind === 'edge') {
        canvas.style.cursor = 'pointer';
      } else if (target?.kind === 'community') {
        canvas.style.cursor = 'pointer';
      } else {
        canvas.style.cursor = 'grab';
      }
    };

    const hoverKeyOf = (target: HoverTarget): string => {
      if (!target) return '';
      if (target.kind === 'edge') return `edge:${target.key}`;
      return `${target.kind}:${target.id}`;
    };
    const setHoverTarget = (target: HoverTarget, x: number, y: number) => {
      const prev = hoverRef.current;
      const changed = hoverKeyOf(prev) !== hoverKeyOf(target);
      hoverRef.current = target;
      updateCursor(target);
      if (tooltipRef.current) {
        tooltipRef.current.style.transform = `translate(${Math.min(x + 16, sizeRef.width - 24)}px, ${y + 16}px)`;
      }
      if (changed) {
        if (target) setHover({ ...target, x, y });
        else setHover(null);
      } else if (target && hoverStateRef.current) {
        // 仅更新内容定位，不额外触发重绘
        hoverStateRef.current = { ...target, x, y };
      }
    };

    const drawMap = (now: number, elapsedReveal: number, reduced: boolean) => {
      const { props, communityById: commById, communityIndex: commIndex } = latestRef.current;
      const cam = cameraRef.current;
      const width = sizeRef.width;
      const height = sizeRef.height;
      const activeId = props.activeCommunityId;
      const selectedId = props.selectedNodeId;
      const pathNodeSet = new Set(props.path?.nodeIds ?? []);
      const pathEdgeSet = new Set(props.path?.edgeKeys ?? []);
      const pathEdgeIndex = new Map((props.path?.edgeKeys ?? []).map((key, idx) => [key, idx]));
      const hasPath = pathNodeSet.size > 0;
      const neighborSet = selectedId ? latestRef.current.adjacency.get(selectedId) ?? new Set<string>() : null;
      const hoverTarget = hoverRef.current;
      const selectedEdge = props.selectedEdgeKey ? latestRef.current.edgeByKey.get(props.selectedEdgeKey) : undefined;
      const visibleNodeSet = new Set(props.nodes.map((n) => n.knowledge_id));
      const hiddenByActive = (id: string) =>
        !!activeId && props.layout.nodeCommunity.get(id) !== activeId;

      // ── 社区背景 ──
      const hoveredCommunity = hoverTarget?.kind === 'community' ? hoverTarget.id : null;
      for (const community of props.communities) {
        const count = props.visibleCommunityCounts.get(community.id) ?? 0;
        if (count === 0) continue;
        const isActive = community.id === activeId;
        const isHovered = community.id === hoveredCommunity;
        if (activeId && !isActive) {
          // 非活动社区仅保留非常淡的轮廓
          const hullScreen = community.hull.map((p) => worldToScreen(p));
          if (hullScreen.length >= 3) {
            traceSmoothClosedPath(ctx, hullScreen);
            ctx.globalAlpha = 0.22;
            ctx.fillStyle = rgba(community.color, 0.06);
            ctx.fill();
            ctx.strokeStyle = rgba(community.color, 0.16);
            ctx.lineWidth = 1;
            ctx.stroke();
            ctx.globalAlpha = 1;
          }
          continue;
        }
        const hullScreen = community.hull.map((p) => worldToScreen(p));
        if (hullScreen.length < 3) continue;
        traceSmoothClosedPath(ctx, hullScreen);
        const fillAlpha = activeId ? 0.1 : isHovered ? 0.095 : 0.062;
        const gradient = ctx.createRadialGradient(
          worldToScreen(community.center).x,
          worldToScreen(community.center).y,
          10,
          worldToScreen(community.center).x,
          worldToScreen(community.center).y,
          Math.max(80, community.radius * cam.zoom * 1.25),
        );
        gradient.addColorStop(0, rgba(community.color, fillAlpha * 1.5));
        gradient.addColorStop(1, rgba(community.color, fillAlpha * 0.45));
        ctx.fillStyle = gradient;
        ctx.fill();
        ctx.strokeStyle = rgba(community.color, isActive ? 0.45 : isHovered ? 0.42 : 0.24);
        ctx.lineWidth = isActive ? 1.6 : 1.1;
        ctx.stroke();
      }

      // ── 关系边 ──
      const mapEdges = visibleEdgesForMap();
      for (const edge of mapEdges) {
        const srcPos = effectivePos(edge.source);
        const dstPos = effectivePos(edge.target);
        if (!srcPos || !dstPos) continue;
        const s1 = worldToScreen(srcPos);
        const s2 = worldToScreen(dstPos);
        if (
          (s1.x < -80 && s2.x < -80) ||
          (s1.x > width + 80 && s2.x > width + 80) ||
          (s1.y < -80 && s2.y < -80) ||
          (s1.y > height + 80 && s2.y > height + 80)
        ) {
          continue;
        }
        const srcComm = props.layout.nodeCommunity.get(edge.source);
        const dstComm = props.layout.nodeCommunity.get(edge.target);
        const cross = srcComm !== dstComm;
        if (activeId && srcComm !== activeId && dstComm !== activeId) continue;
        const ctrl = edgeCurveControl(s1, s2, edge.key, cross && props.mode === 'map');
        const color = edgeColor(edge.edge_type);
        const isSelected = selectedEdge?.key === edge.key;
        const isPath = pathEdgeSet.has(edge.key);
        const pathIdx = isPath ? pathEdgeIndex.get(edge.key) ?? 0 : 0;
        const pathProgress = isPath
          ? reduced
            ? 1
            : clamp((now - pathStartRef.current - pathIdx * 140) / 320, 0, 1)
          : 1;
        if (isPath && pathProgress <= 0) continue;
        const relatedToSelected =
          !!selectedId && (edge.source === selectedId || edge.target === selectedId);
        let alpha = cross ? 0.13 : 0.17;
        let lineWidth = cross ? 0.9 : 0.85;
        if (activeId) {
          alpha = srcComm === activeId && dstComm === activeId ? 0.3 : 0.24;
          lineWidth = 1;
        }
        if (selectedId) {
          if (relatedToSelected) {
            alpha = 0.82;
            lineWidth = 1.7;
          } else if (!hasPath) {
            alpha *= 0.22;
          }
        }
        if (hasPath) {
          if (isPath) {
            alpha = 0.2 + 0.75 * pathProgress;
            lineWidth = 1.2 + 1.2 * pathProgress;
          } else {
            alpha *= 0.16;
          }
        }
        if (isSelected) {
          alpha = 1;
          lineWidth = 2.6;
        }
        if (hoverTarget?.kind === 'edge' && hoverTarget.key === edge.key) {
          alpha = Math.max(alpha, 0.9);
          lineWidth = Math.max(lineWidth, 2);
        }
        ctx.save();
        ctx.globalAlpha = alpha;
        ctx.strokeStyle = isPath || isSelected ? (isSelected ? '#7C3AED' : color) : color;
        ctx.lineWidth = lineWidth;
        ctx.lineCap = 'round';
        ctx.beginPath();
        ctx.moveTo(s1.x, s1.y);
        ctx.quadraticCurveTo(ctrl.x, ctrl.y, s2.x, s2.y);
        ctx.stroke();
        if (isPath) {
          // 关系路径渐进式高亮（De Casteljau 截取 0..progress 子曲线）
          const t = pathProgress;
          const q0x = (1 - t) * s1.x + t * ctrl.x;
          const q0y = (1 - t) * s1.y + t * ctrl.y;
          const q1x = (1 - t) * ctrl.x + t * s2.x;
          const q1y = (1 - t) * ctrl.y + t * s2.y;
          const rx = (1 - t) * q0x + t * q1x;
          const ry = (1 - t) * q0y + t * q1y;
          ctx.save();
          ctx.globalAlpha = Math.min(1, pathProgress + 0.1);
          ctx.strokeStyle = '#7C3AED';
          ctx.lineWidth = 2.8;
          ctx.setLineDash([7, 5]);
          ctx.lineDashOffset = reduced ? 0 : -(now - pathStartRef.current) * 0.025;
          ctx.beginPath();
          ctx.moveTo(s1.x, s1.y);
          ctx.quadraticCurveTo(q0x, q0y, rx, ry);
          ctx.stroke();
          ctx.restore();
        }
        const arrowAlpha = isPath ? pathProgress : alpha;
        if (
          arrowAlpha >= 0.9 &&
          (isSelected || isPath || relatedToSelected || (hoverTarget?.kind === 'edge' && hoverTarget.key === edge.key))
        ) {
          drawArrowHead(ctx, ctrl.x, ctrl.y, s2.x, s2.y, isSelected || isPath ? '#7C3AED' : color, Math.min(1, arrowAlpha + 0.1), isPath ? 7 : 5.5);
        }
        ctx.restore();
      }

      // ── 节点 ──
      const nodeScreenCache = new Map<string, { x: number; y: number; r: number }>();
      const nowPulseActive = (id: string): number => {
        const start = pulseStartRef.current.get(id);
        if (!start) return 0;
        const t = (now - start) / 1150;
        if (t < 0 || t > 1) return 0;
        return t;
      };
      for (const node of props.nodes) {
        const id = node.knowledge_id;
        if (activeId && hiddenByActive(id)) continue;
        const pos = effectivePos(id);
        if (!pos) continue;
        const screen = worldToScreen(pos);
        const radius = nodeRadius(node, cam.zoom);
        if (
          screen.x < -40 ||
          screen.x > width + 40 ||
          screen.y < -40 ||
          screen.y > height + 40
        ) {
          continue;
        }
        nodeScreenCache.set(id, { x: screen.x, y: screen.y, r: radius });
        // 入场动画（社区错峰 + 节点错峰）
        const commId = props.layout.nodeCommunity.get(id) ?? 'other';
        const cIdx = commIndex.get(commId) ?? 0;
        const delay = reduced ? 0 : cIdx * 38 + (hashString(id) % 90);
        const reveal = reduced ? 1 : clamp((elapsedReveal - delay) / 380, 0, 1);
        if (reveal <= 0) continue;
        const easedReveal = easeOutCubic(reveal);
        const isSelected = selectedId === id;
        const isNeighbor = neighborSet?.has(id) ?? false;
        const isHovered = hoverTarget?.kind === 'node' && hoverTarget.id === id;
        const isSearch = props.searchMatchIds.has(id);
        const isPathNode = pathNodeSet.has(id);
        const color = nodeColor(node);
        let alpha = 0.92;
        if (selectedId) {
          if (isSelected || isNeighbor || isPathNode) alpha = 1;
          else alpha = hasPath ? 0.14 : 0.2;
        }
        if (hasPath && !isPathNode) alpha = Math.min(alpha, 0.14);
        if (isSearch) alpha = Math.max(alpha, 0.95);
        ctx.save();
        ctx.globalAlpha = alpha * easedReveal;
        const drawRadius = radius * (0.72 + easedReveal * 0.28);

        // 新知识脉冲
        const pulseT = nowPulseActive(id);
        if (pulseT > 0) {
          ctx.save();
          ctx.globalAlpha = (1 - pulseT) * 0.65 * easedReveal;
          ctx.strokeStyle = '#7C3AED';
          ctx.lineWidth = 2;
          ctx.beginPath();
          ctx.arc(screen.x, screen.y, drawRadius + 3 + pulseT * 18, 0, Math.PI * 2);
          ctx.stroke();
          ctx.restore();
        }

        if (isSelected) {
          const pulse = (now - (selectionPulseRef.current?.start ?? 0)) / 680;
          if (!reduced && pulse >= 0 && pulse <= 1) {
            ctx.save();
            ctx.globalAlpha = (1 - easeOutCubic(pulse)) * 0.45;
            ctx.strokeStyle = '#7C3AED';
            ctx.lineWidth = 2;
            ctx.beginPath();
            ctx.arc(screen.x, screen.y, drawRadius + 4 + easeOutCubic(pulse) * 18, 0, Math.PI * 2);
            ctx.stroke();
            ctx.restore();
          }
          ctx.save();
          ctx.globalAlpha = 0.14 * easedReveal;
          ctx.fillStyle = '#7C3AED';
          ctx.beginPath();
          ctx.arc(screen.x, screen.y, drawRadius + 8, 0, Math.PI * 2);
          ctx.fill();
          ctx.restore();
          ctx.strokeStyle = '#7C3AED';
          ctx.lineWidth = 2.4;
          ctx.beginPath();
          ctx.arc(screen.x, screen.y, drawRadius + 3.2, 0, Math.PI * 2);
          ctx.stroke();
        }
        if (isNeighbor && selectedId && !isSelected) {
          ctx.strokeStyle = rgba(color, 0.7);
          ctx.lineWidth = 1.8;
          ctx.beginPath();
          ctx.arc(screen.x, screen.y, drawRadius + 3, 0, Math.PI * 2);
          ctx.stroke();
        }
        if (isPathNode) {
          ctx.strokeStyle = 'rgba(124, 58, 237, 0.85)';
          ctx.lineWidth = 1.8;
          ctx.setLineDash([3, 2]);
          ctx.beginPath();
          ctx.arc(screen.x, screen.y, drawRadius + 4.5, 0, Math.PI * 2);
          ctx.stroke();
          ctx.setLineDash([]);
        }
        if (isSearch) {
          ctx.strokeStyle = '#F59E0B';
          ctx.lineWidth = 1.8;
          ctx.setLineDash([3, 2]);
          ctx.beginPath();
          ctx.arc(screen.x, screen.y, drawRadius + 4.5, 0, Math.PI * 2);
          ctx.stroke();
          ctx.setLineDash([]);
        }
        if (isHovered) {
          ctx.strokeStyle = '#FFFFFF';
          ctx.lineWidth = 2.4;
          ctx.beginPath();
          ctx.arc(screen.x, screen.y, drawRadius + 3.5, 0, Math.PI * 2);
          ctx.stroke();
          ctx.strokeStyle = rgba(color, 0.8);
          ctx.lineWidth = 1.2;
          ctx.beginPath();
          ctx.arc(screen.x, screen.y, drawRadius + 4.5, 0, Math.PI * 2);
          ctx.stroke();
        }
        if (radius > 6 && (isSelected || isHovered || isPathNode || isNeighbor)) {
          ctx.shadowColor = rgba(color, 0.55);
          ctx.shadowBlur = 12;
        }
        ctx.fillStyle = color;
        ctx.beginPath();
        ctx.arc(screen.x, screen.y, drawRadius, 0, Math.PI * 2);
        ctx.fill();
        ctx.shadowBlur = 0;
        ctx.strokeStyle = 'rgba(255,255,255,0.95)';
        ctx.lineWidth = drawRadius > 4 ? 1.2 : 0.8;
        ctx.stroke();
        if (drawRadius >= 5.5) {
          ctx.fillStyle = 'rgba(255,255,255,0.35)';
          ctx.beginPath();
          ctx.arc(screen.x - drawRadius * 0.25, screen.y - drawRadius * 0.28, drawRadius * 0.26, 0, Math.PI * 2);
          ctx.fill();
        }
        ctx.restore();
      }

      // ── 社区标签 ──
      communityLabelRectsRef.current.clear();
      const placedRects: ScreenRect[] = [];
      ctx.save();
      ctx.textBaseline = 'middle';
      if (!activeId) {
        for (const community of props.communities) {
          const count = props.visibleCommunityCounts.get(community.id) ?? 0;
          if (count === 0) continue;
          const anchor = worldToScreen(community.labelAnchor);
          if (anchor.x < -80 || anchor.x > width + 80 || anchor.y < -40 || anchor.y > height + 40) continue;
          const isHovered = community.id === hoveredCommunity;
          const label = community.label;
          const countLabel = `${count}`;
          ctx.font = `${isHovered ? '600' : '500'} 12px Inter, "Noto Sans SC", sans-serif`;
          const labelWidth = ctx.measureText(label).width;
          ctx.font = '500 10px Inter, "Noto Sans SC", sans-serif';
          const countWidth = ctx.measureText(countLabel).width;
          const pillW = 10 + 8 + 5 + labelWidth + 6 + countWidth + 9;
          const pillH = 24;
          const x = anchor.x - pillW / 2;
          const y = anchor.y - pillH / 2;
          const rect = { x, y, width: pillW, height: pillH };
          if (placedRects.some((r) => rectsOverlap(r, rect, 4))) continue;
          placedRects.push(rect);
          communityLabelRectsRef.current.set(community.id, rect);
          ctx.globalAlpha = 0.96;
          roundedRect(ctx, x, y, pillW, pillH, 12);
          ctx.fillStyle = isHovered ? 'rgba(255,255,255,0.98)' : 'rgba(255,255,255,0.9)';
          ctx.fill();
          ctx.strokeStyle = rgba(community.color, isHovered ? 0.55 : 0.28);
          ctx.lineWidth = 1;
          ctx.stroke();
          ctx.beginPath();
          ctx.fillStyle = community.color;
          ctx.arc(x + 14, y + pillH / 2, 3.5, 0, Math.PI * 2);
          ctx.fill();
          ctx.font = `${isHovered ? '600' : '500'} 12px Inter, "Noto Sans SC", sans-serif`;
          ctx.fillStyle = '#111111';
          ctx.fillText(label, x + 22, y + pillH / 2 + 0.5);
          ctx.font = '500 10px Inter, "Noto Sans SC", sans-serif';
          ctx.fillStyle = '#6B7280';
          ctx.fillText(countLabel, x + 22 + labelWidth + 5, y + pillH / 2 + 0.5);
        }
      } else {
        const activeCommunity = commById.get(activeId);
        if (activeCommunity) {
          ctx.font = '600 12px Inter, "Noto Sans SC", sans-serif';
          const label = activeCommunity.label;
          const count = `${props.visibleCommunityCounts.get(activeId) ?? 0} 节点`;
          const labelWidth = ctx.measureText(label).width;
          ctx.font = '500 10px Inter, "Noto Sans SC", sans-serif';
          const countWidth = ctx.measureText(count).width;
          const w = 24 + labelWidth + 7 + countWidth + 12;
          const x = 16;
          const y = 16;
          roundedRect(ctx, x, y, w, 28, 14);
          ctx.fillStyle = 'rgba(255,255,255,0.92)';
          ctx.fill();
          ctx.strokeStyle = rgba(activeCommunity.color, 0.35);
          ctx.stroke();
          ctx.beginPath();
          ctx.fillStyle = activeCommunity.color;
          ctx.arc(x + 14, y + 14, 4, 0, Math.PI * 2);
          ctx.fill();
          ctx.font = '600 12px Inter, "Noto Sans SC", sans-serif';
          ctx.fillStyle = '#111111';
          ctx.fillText(label, x + 24, y + 14.5);
          ctx.fillStyle = '#6B7280';
          ctx.font = '500 10px Inter, "Noto Sans SC", sans-serif';
          ctx.fillText(count, x + 24 + labelWidth + 7, y + 14.5);
          ctx.font = '600 12px Inter, "Noto Sans SC", sans-serif';
        }
      }
      ctx.restore();

      // ── 节点标签（LOD + 碰撞避让） ──
      const labelCandidates: Array<{ node: KnowledgeEntry; priority: number; forced?: boolean }> = [];
      const seenCandidates = new Set<string>();
      const addCandidate = (node: KnowledgeEntry, priority: number, forced = false) => {
        if (seenCandidates.has(node.knowledge_id)) return;
        if (activeId && hiddenByActive(node.knowledge_id)) return;
        seenCandidates.add(node.knowledge_id);
        labelCandidates.push({ node, priority, forced });
      };
      if (selectedId) {
        const selected = latestRef.current.nodeById.get(selectedId);
        if (selected) addCandidate(selected, 10000, true);
      }
      if (hoverTarget?.kind === 'node') {
        const hoveredNode = latestRef.current.nodeById.get(hoverTarget.id);
        if (hoveredNode) addCandidate(hoveredNode, 9500, true);
      }
      for (const id of pathNodeSet) {
        const n = latestRef.current.nodeById.get(id);
        if (n) addCandidate(n, 9000, true);
      }
      if (props.searchMatchIds.size > 0) {
        for (const id of Array.from(props.searchMatchIds).slice(0, 24)) {
          const n = latestRef.current.nodeById.get(id);
          if (n) addCandidate(n, 8500, true);
        }
      }
      const zoom = cam.zoom;
      if (activeId) {
        const activeNodes = props.nodes.filter((n) => !hiddenByActive(n.knowledge_id));
        const limit =
          zoom < 0.55 ? 14 : zoom < 0.85 ? 32 : zoom < 1.25 ? 55 : 72;
        [...activeNodes]
          .sort((a, b) => {
            const da = props.layout.degrees.get(a.knowledge_id) ?? 0;
            const db = props.layout.degrees.get(b.knowledge_id) ?? 0;
            if (da !== db) return db - da;
            return a.knowledge_id.localeCompare(b.knowledge_id);
          })
          .slice(0, limit)
          .forEach((node, idx) => addCandidate(node, 1000 - idx));
      } else {
        const perCommunity = zoom < 0.45 ? 1 : zoom < 0.7 ? 2 : zoom < 1.0 ? 4 : 6;
        const totalCap = zoom < 0.45 ? 16 : zoom < 0.8 ? 28 : 56;
        for (const community of props.communities) {
          const count = props.visibleCommunityCounts.get(community.id) ?? 0;
          if (count === 0) continue;
          const rank = commIndex.get(community.id) ?? 0;
          community.topNodeIds
            .map((id) => latestRef.current.nodeById.get(id))
            .filter((n): n is KnowledgeEntry => !!n && visibleNodeSet.has(n.knowledge_id))
            .slice(0, perCommunity)
            .forEach((node, idx) => addCandidate(node, 600 - rank * 8 - idx));
        }
        // 高连接度节点始终有机会显示
        const threshold = Math.max(3, props.layout.maxDegree * 0.25);
        [...props.nodes]
          .filter((n) => (props.layout.degrees.get(n.knowledge_id) ?? 0) >= threshold)
          .sort(
            (a, b) =>
              (props.layout.degrees.get(b.knowledge_id) ?? 0) -
              (props.layout.degrees.get(a.knowledge_id) ?? 0),
          )
          .slice(0, 14)
          .forEach((node, idx) => addCandidate(node, 500 - idx));
        if (labelCandidates.length > totalCap) {
          // 保留 forced 与最高优先级
          labelCandidates.sort((a, b) => b.priority - a.priority);
          labelCandidates.length = totalCap;
        }
      }

      ctx.save();
      ctx.textBaseline = 'middle';
      ctx.font = '500 11px Inter, "Noto Sans SC", sans-serif';
      const drawNodeLabel = (node: KnowledgeEntry, forced: boolean) => {
        const screen = nodeScreenCache.get(node.knowledge_id);
        if (!screen) return;
        const text = truncateText(ctx, shortTopic(node.topic, forced ? 30 : 22), 168);
        const textWidth = ctx.measureText(text).width;
        const labelHeight = 18;
        let labelX = screen.x + screen.r + 5;
        const labelY = screen.y - labelHeight / 2;
        if (labelX + textWidth > width - 8) {
          labelX = Math.max(4, screen.x - screen.r - 5 - textWidth);
        }
        if (
          labelX < -textWidth ||
          labelX > width + 10 ||
          labelY < -labelHeight ||
          labelY > height + 10
        ) {
          return;
        }
        const rect = { x: labelX - 2, y: labelY, width: textWidth + 4, height: labelHeight };
        if (!forced && placedRects.some((r) => rectsOverlap(r, rect, 2))) return;
        placedRects.push(rect);
        if (forced) {
          ctx.save();
          roundedRect(ctx, rect.x - 3, rect.y - 1, rect.width + 6, rect.height + 2, 5);
          ctx.fillStyle = 'rgba(255,255,255,0.92)';
          ctx.fill();
          ctx.strokeStyle = 'rgba(124,58,237,0.25)';
          ctx.lineWidth = 1;
          ctx.stroke();
          ctx.restore();
        } else {
          ctx.save();
          ctx.strokeStyle = 'rgba(255,255,255,0.86)';
          ctx.lineWidth = 3;
          ctx.strokeText(text, labelX, labelY + labelHeight / 2);
          ctx.restore();
        }
        ctx.fillStyle = forced ? '#111111' : '#374151';
        ctx.font = `${forced ? '600' : '500'} 11px Inter, "Noto Sans SC", sans-serif`;
        ctx.fillText(text, labelX, labelY + labelHeight / 2 + 0.5);
        ctx.font = '500 11px Inter, "Noto Sans SC", sans-serif';
      };
      const sortedCandidates = [...labelCandidates].sort((a, b) => b.priority - a.priority);
      for (const candidate of sortedCandidates) {
        drawNodeLabel(candidate.node, !!candidate.forced);
      }
      ctx.restore();
    };

    const drawFocus = (now: number, elapsedReveal: number, reduced: boolean) => {
      const { props } = latestRef.current;
      const focusLayoutData = props.focusLayout;
      if (!focusLayoutData) return;
      const cam = cameraRef.current;
      const width = sizeRef.width;
      const height = sizeRef.height;
      const focusId = focusLayoutData.focusId;
      const pathNodeSet = new Set(props.path?.nodeIds ?? []);
      const pathEdgeSet = new Set(props.path?.edgeKeys ?? []);
      const pathEdgeIndex = new Map((props.path?.edgeKeys ?? []).map((key, idx) => [key, idx]));
      const hasPath = pathNodeSet.size > 0;
      const hoverTarget = hoverRef.current;
      const selectedEdge = props.selectedEdgeKey ? latestRef.current.edgeByKey.get(props.selectedEdgeKey) : undefined;
      const nodeScreenCache = new Map<string, { x: number; y: number; r: number }>();

      // 层级参考圆环
      const layerMaxRadius = new Map<number, number>();
      for (const [id, pos] of focusLayoutData.positions.entries()) {
        const layer = focusLayoutData.layers.get(id) ?? 0;
        if (layer === 0) continue;
        const dist = Math.hypot(pos.x, pos.y);
        layerMaxRadius.set(layer, Math.max(layerMaxRadius.get(layer) ?? 0, dist));
      }
      const centerScreen = worldToScreen({ x: 0, y: 0 });
      ctx.save();
      ctx.setLineDash([4, 6]);
      for (const [layer, radiusWorld] of layerMaxRadius.entries()) {
        if (radiusWorld <= 0) continue;
        ctx.strokeStyle = layer === 1 ? 'rgba(124,58,237,0.14)' : 'rgba(100,116,139,0.12)';
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.arc(centerScreen.x, centerScreen.y, radiusWorld * cam.zoom, 0, Math.PI * 2);
        ctx.stroke();
        if (radiusWorld * cam.zoom > 80) {
          ctx.save();
          ctx.setLineDash([]);
          ctx.font = '500 10px Inter, "Noto Sans SC", sans-serif';
          ctx.fillStyle = 'rgba(107,114,128,0.65)';
          ctx.fillText(`${layer} 度关联`, centerScreen.x + 8, centerScreen.y - radiusWorld * cam.zoom - 6);
          ctx.restore();
        }
      }
      ctx.restore();

      // 关系边
      const edgeLabelRects: ScreenRect[] = [];
      const focusEdges = focusLayoutData.edges;
      const showAllEdgeLabels = focusEdges.length <= 38;
      const pathElapsed = props.path ? now - pathStartRef.current : 0;
      for (const edge of focusEdges) {
        const srcPos = focusLayoutData.positions.get(edge.source);
        const dstPos = focusLayoutData.positions.get(edge.target);
        if (!srcPos || !dstPos) continue;
        const s1 = worldToScreen(srcPos);
        const s2 = worldToScreen(dstPos);
        const color = edgeColor(edge.edge_type);
        const isSelected = selectedEdge?.key === edge.key;
        const isPath = pathEdgeSet.has(edge.key);
        const isHovered = hoverTarget?.kind === 'edge' && hoverTarget.key === edge.key;
        const relatedToFocus = edge.source === focusId || edge.target === focusId;
        let alpha = relatedToFocus ? 0.62 : 0.4;
        let lineWidth = relatedToFocus ? 1.5 : 1.1;
        if (props.selectedNodeId && !hasPath) {
          const related = edge.source === props.selectedNodeId || edge.target === props.selectedNodeId;
          alpha = related ? 0.75 : 0.18;
        }
        if (hasPath) {
          alpha = isPath ? 0.95 : 0.12;
          lineWidth = isPath ? 2.5 : 1;
        }
        if (isSelected || isHovered) {
          alpha = 1;
          lineWidth = Math.max(lineWidth, 2.4);
        }
        ctx.save();
        ctx.globalAlpha = alpha;
        ctx.strokeStyle = isPath ? '#7C3AED' : isSelected || isHovered ? color : rgba(color, 0.9);
        ctx.lineWidth = lineWidth;
        ctx.lineCap = 'round';
        ctx.beginPath();
        ctx.moveTo(s1.x, s1.y);
        ctx.lineTo(s2.x, s2.y);
        ctx.stroke();
        // 箭头
        const angle = Math.atan2(s2.y - s1.y, s2.x - s1.x);
        const targetNode = latestRef.current.nodeById.get(edge.target);
        const targetLayer = focusLayoutData.layers.get(edge.target);
        const targetOffset =
          targetLayer === 0
            ? 19
            : targetNode
              ? nodeRadius(targetNode, cam.zoom, targetLayer) + 3
              : 8;
        const arrowX = s2.x - Math.cos(angle) * targetOffset;
        const arrowY = s2.y - Math.sin(angle) * targetOffset;
        drawArrowHead(ctx, s1.x, s1.y, arrowX, arrowY, isPath ? '#7C3AED' : color, Math.min(1, alpha + 0.12), 6.5);
        // 渐进式路径高亮
        if (isPath && props.path) {
          const idx = pathEdgeIndex.get(edge.key) ?? 0;
          const progress = reduced ? 1 : clamp((pathElapsed - idx * 140) / 320, 0, 1);
          if (progress > 0) {
            ctx.globalAlpha = progress;
            ctx.strokeStyle = '#7C3AED';
            ctx.lineWidth = 3.2;
            ctx.setLineDash([7, 5]);
            ctx.lineDashOffset = reduced ? 0 : -pathElapsed * 0.025;
            ctx.beginPath();
            ctx.moveTo(s1.x, s1.y);
            ctx.lineTo(s1.x + (s2.x - s1.x) * progress, s1.y + (s2.y - s1.y) * progress);
            ctx.stroke();
            ctx.setLineDash([]);
          }
        }
        ctx.restore();

        // 关系标签
        if (showAllEdgeLabels || isSelected || isHovered || isPath) {
          const midX = (s1.x + s2.x) / 2;
          const midY = (s1.y + s2.y) / 2;
          const label = edgeTypeConfig[edge.edge_type]?.label ?? edge.edge_type;
          ctx.save();
          ctx.font = '500 9.5px Inter, "Noto Sans SC", sans-serif';
          const textW = ctx.measureText(label).width;
          const pillW = textW + 12;
          const pillH = 17;
          const rect = { x: midX - pillW / 2, y: midY - pillH / 2, width: pillW, height: pillH };
          const overlaps = edgeLabelRects.some((r) => rectsOverlap(r, rect, 2));
          if (isSelected || isHovered || isPath || !overlaps) {
            edgeLabelRects.push(rect);
            ctx.globalAlpha = isSelected || isHovered || isPath ? 0.98 : 0.82;
            roundedRect(ctx, rect.x, rect.y, pillW, pillH, 6);
            ctx.fillStyle = 'rgba(255,255,255,0.9)';
            ctx.fill();
            ctx.strokeStyle = rgba(color, 0.25);
            ctx.lineWidth = 1;
            ctx.stroke();
            ctx.fillStyle = color;
            ctx.textBaseline = 'middle';
            ctx.fillText(label, rect.x + 6, rect.y + pillH / 2 + 0.5);
          }
          ctx.restore();
        }
      }

      // 节点
      for (const node of props.nodes) {
        const id = node.knowledge_id;
        if (!focusLayoutData.positions.has(id)) continue;
        const layer = focusLayoutData.layers.get(id) ?? 0;
        const pos = effectivePos(id);
        if (!pos) continue;
        const screen = worldToScreen(pos);
        const radius = nodeRadius(node, cam.zoom, layer);
        if (
          screen.x < -60 ||
          screen.x > width + 60 ||
          screen.y < -60 ||
          screen.y > height + 60
        ) {
          continue;
        }
        nodeScreenCache.set(id, { x: screen.x, y: screen.y, r: radius });
        const delay = reduced ? 0 : layer * 70 + (hashString(id) % 90);
        const reveal = reduced ? 1 : clamp((elapsedReveal - delay) / 340, 0, 1);
        if (reveal <= 0) continue;
        const easedReveal = easeOutCubic(reveal);
        const color = nodeColor(node);
        const isFocus = id === focusId;
        const isSelected = props.selectedNodeId === id;
        const isHovered = hoverTarget?.kind === 'node' && hoverTarget.id === id;
        const isSearch = props.searchMatchIds.has(id);
        const isPathNode = pathNodeSet.has(id);
        let alpha = layer === 0 ? 1 : layer === 1 ? 0.95 : 0.82;
        if (hasPath && !isPathNode) alpha *= 0.25;
        if (props.selectedNodeId && !isFocus && !isPathNode) {
          const neighbor = latestRef.current.adjacency.get(props.selectedNodeId)?.has(id);
          if (!neighbor) alpha *= 0.4;
        }
        if (isSearch) alpha = 1;
        ctx.save();
        ctx.globalAlpha = alpha * easedReveal;
        const drawRadius = radius * (0.74 + easedReveal * 0.26);
        const pulseStart = pulseStartRef.current.get(id);
        if (pulseStart) {
          const pulseT = (now - pulseStart) / 1150;
          if (pulseT >= 0 && pulseT <= 1) {
            ctx.save();
            ctx.globalAlpha = (1 - pulseT) * 0.7;
            ctx.strokeStyle = '#7C3AED';
            ctx.lineWidth = 2;
            ctx.beginPath();
            ctx.arc(screen.x, screen.y, drawRadius + 4 + pulseT * 22, 0, Math.PI * 2);
            ctx.stroke();
            ctx.restore();
          }
        }
        if (isFocus) {
          ctx.save();
          ctx.globalAlpha = 0.12 * easedReveal;
          ctx.fillStyle = '#7C3AED';
          ctx.beginPath();
          ctx.arc(screen.x, screen.y, drawRadius + 16, 0, Math.PI * 2);
          ctx.fill();
          ctx.restore();
          ctx.save();
          ctx.globalAlpha = 0.28 * easedReveal;
          ctx.strokeStyle = '#7C3AED';
          ctx.lineWidth = 1.5;
          ctx.beginPath();
          ctx.arc(screen.x, screen.y, drawRadius + 10, 0, Math.PI * 2);
          ctx.stroke();
          ctx.restore();
        }
        if (isSelected && !isFocus) {
          const pulse = (now - (selectionPulseRef.current?.start ?? 0)) / 680;
          if (!reduced && pulse >= 0 && pulse <= 1) {
            ctx.save();
            ctx.globalAlpha = (1 - easeOutCubic(pulse)) * 0.45;
            ctx.strokeStyle = '#7C3AED';
            ctx.lineWidth = 2;
            ctx.beginPath();
            ctx.arc(screen.x, screen.y, drawRadius + 4 + easeOutCubic(pulse) * 16, 0, Math.PI * 2);
            ctx.stroke();
            ctx.restore();
          }
          ctx.strokeStyle = '#7C3AED';
          ctx.lineWidth = 2.2;
          ctx.beginPath();
          ctx.arc(screen.x, screen.y, drawRadius + 3.4, 0, Math.PI * 2);
          ctx.stroke();
        }
        if (isPathNode) {
          ctx.strokeStyle = 'rgba(124,58,237,0.85)';
          ctx.lineWidth = 1.8;
          ctx.setLineDash([3, 2]);
          ctx.beginPath();
          ctx.arc(screen.x, screen.y, drawRadius + 4.8, 0, Math.PI * 2);
          ctx.stroke();
          ctx.setLineDash([]);
        }
        if (isSearch) {
          ctx.strokeStyle = '#F59E0B';
          ctx.lineWidth = 1.8;
          ctx.setLineDash([3, 2]);
          ctx.beginPath();
          ctx.arc(screen.x, screen.y, drawRadius + 4.8, 0, Math.PI * 2);
          ctx.stroke();
          ctx.setLineDash([]);
        }
        if (isHovered) {
          ctx.strokeStyle = 'rgba(255,255,255,0.98)';
          ctx.lineWidth = 2.4;
          ctx.beginPath();
          ctx.arc(screen.x, screen.y, drawRadius + 3.8, 0, Math.PI * 2);
          ctx.stroke();
          ctx.strokeStyle = rgba(color, 0.85);
          ctx.lineWidth = 1.2;
          ctx.beginPath();
          ctx.arc(screen.x, screen.y, drawRadius + 4.8, 0, Math.PI * 2);
          ctx.stroke();
        }
        if (isFocus || isHovered || isSelected || isPathNode) {
          ctx.shadowColor = rgba(isFocus ? '#7C3AED' : color, 0.5);
          ctx.shadowBlur = 16;
        }
        ctx.fillStyle = color;
        ctx.beginPath();
        ctx.arc(screen.x, screen.y, drawRadius, 0, Math.PI * 2);
        ctx.fill();
        ctx.shadowBlur = 0;
        ctx.strokeStyle = 'rgba(255,255,255,0.96)';
        ctx.lineWidth = isFocus ? 2.2 : 1.4;
        ctx.stroke();
        if (isFocus) {
          ctx.fillStyle = '#FFFFFF';
          ctx.beginPath();
          ctx.arc(screen.x, screen.y, drawRadius * 0.34, 0, Math.PI * 2);
          ctx.fill();
        }
        ctx.restore();
      }

      // 节点标签
      const placedLabels: ScreenRect[] = [...edgeLabelRects];
      const candidates = props.nodes
        .filter((n) => focusLayoutData.positions.has(n.knowledge_id))
        .map((node) => {
          const layer = focusLayoutData.layers.get(node.knowledge_id) ?? 0;
          let priority = 100 - layer * 15;
          if (node.knowledge_id === focusId) priority = 10000;
          if (node.knowledge_id === props.selectedNodeId) priority = Math.max(priority, 9000);
          if (hoverTarget?.kind === 'node' && hoverTarget.id === node.knowledge_id) priority = 9500;
          if (pathNodeSet.has(node.knowledge_id)) priority = Math.max(priority, 8000);
          if (props.searchMatchIds.has(node.knowledge_id)) priority = Math.max(priority, 7000);
          priority += Math.min(30, latestRef.current.adjacency.get(node.knowledge_id)?.size ?? 0);
          return { node, layer, priority };
        })
        .sort((a, b) => b.priority - a.priority);

      ctx.save();
      ctx.textBaseline = 'middle';
      for (const candidate of candidates) {
        const { node, layer } = candidate;
        const screen = nodeScreenCache.get(node.knowledge_id);
        if (!screen) continue;
        const isFocus = node.knowledge_id === focusId;
        const isForced =
          isFocus ||
          node.knowledge_id === props.selectedNodeId ||
          (hoverTarget?.kind === 'node' && hoverTarget.id === node.knowledge_id) ||
          pathNodeSet.has(node.knowledge_id) ||
          props.searchMatchIds.has(node.knowledge_id);
        if (layer >= 2 && !isForced && cam.zoom < 0.5 && candidates.length > 45) continue;
        ctx.font = `${isFocus ? '600' : '500'} ${isFocus ? 12.5 : 11}px Inter, "Noto Sans SC", sans-serif`;
        const text = truncateText(ctx, shortTopic(node.topic, isFocus ? 30 : 24), 190);
        const textWidth = ctx.measureText(text).width;
        const labelHeight = 18;
        let labelX = screen.x + screen.r + 6;
        const labelY = screen.y - labelHeight / 2;
        if (labelX + textWidth > width - 8) {
          labelX = Math.max(4, screen.x - screen.r - 6 - textWidth);
        }
        const rect = { x: labelX - 3, y: labelY, width: textWidth + 6, height: labelHeight };
        if (!isForced && placedLabels.some((r) => rectsOverlap(r, rect, 2))) continue;
        placedLabels.push(rect);
        if (isForced) {
          ctx.save();
          roundedRect(ctx, rect.x, rect.y - 1, rect.width, rect.height + 2, 5);
          ctx.fillStyle = isFocus ? 'rgba(250,245,255,0.95)' : 'rgba(255,255,255,0.93)';
          ctx.fill();
          ctx.strokeStyle = isFocus ? 'rgba(124,58,237,0.35)' : 'rgba(226,226,226,0.9)';
          ctx.lineWidth = 1;
          ctx.stroke();
          ctx.restore();
        } else {
          ctx.save();
          ctx.strokeStyle = 'rgba(255,255,255,0.9)';
          ctx.lineWidth = 3;
          ctx.strokeText(text, labelX, labelY + labelHeight / 2);
          ctx.restore();
        }
        ctx.fillStyle = isFocus ? '#111111' : '#374151';
        ctx.fillText(text, labelX, labelY + labelHeight / 2 + 0.5);
      }
      ctx.restore();
    };

    const draw = () => {
      const now = performance.now();
      const { props } = latestRef.current;
      const width = sizeRef.width;
      const height = sizeRef.height;
      if (width === 0 || height === 0) return;
      if (pendingFit) {
        pendingFit = false;
        cameraRef.current = computeFitCamera();
        cameraAnimRef.current = null;
        revealStartRef.current = now;
      }
      const dpr = sizeRef.dpr;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, width, height);

      // 相机动画
      let cameraAnimating = false;
      const anim = cameraAnimRef.current;
      if (anim) {
        const t = clamp((now - anim.start) / anim.duration, 0, 1);
        const eased = easeOutCubic(t);
        cameraRef.current = {
          x: anim.from.x + (anim.to.x - anim.from.x) * eased,
          y: anim.from.y + (anim.to.y - anim.from.y) * eased,
          zoom: anim.from.zoom + (anim.to.zoom - anim.from.zoom) * eased,
        };
        if (t >= 1) cameraAnimRef.current = null;
        else cameraAnimating = true;
      }

      const reduced = reducedMotionRef.current;
      const elapsedReveal = reduced ? 99999 : now - revealStartRef.current;
      if (props.mode === 'focus' && props.focusLayout) {
        drawFocus(now, elapsedReveal, reduced);
      } else {
        drawMap(now, elapsedReveal, reduced);
      }

      // 清理过期脉冲
      for (const [id, start] of pulseStartRef.current.entries()) {
        if (now - start > 1200) pulseStartRef.current.delete(id);
      }

      const revealActive = !reduced && elapsedReveal < 1200;
      const selectionActive =
        !!selectionPulseRef.current &&
        (() => {
          const el = now - (selectionPulseRef.current?.start ?? 0);
          if (el > 720) {
            selectionPulseRef.current = null;
            return false;
          }
          return el >= 0;
        })();
      const pathActive =
        !!props.path &&
        !reduced &&
        now - pathStartRef.current <
          800 + (props.path.edgeKeys.length + 1) * 140;
      const pulseActive = pulseStartRef.current.size > 0;
      if (cameraAnimating || revealActive || selectionActive || pathActive || pulseActive) {
        schedule();
      }
    };

    const schedule = () => {
      if (rafRef.current !== null) return;
      rafRef.current = window.requestAnimationFrame(() => {
        rafRef.current = null;
        draw();
      });
    };

    const resize = () => {
      const rect = container.getBoundingClientRect();
      if (rect.width === 0 || rect.height === 0) return;
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      sizeRef.width = rect.width;
      sizeRef.height = rect.height;
      sizeRef.dpr = dpr;
      canvas.width = Math.round(rect.width * dpr);
      canvas.height = Math.round(rect.height * dpr);
      canvas.style.width = `${rect.width}px`;
      canvas.style.height = `${rect.height}px`;
      if (pendingFit || lastLayoutKey === '') {
        pendingFit = true;
      }
      schedule();
    };

    const focusSelected = (nodeId: string) => {
      const { props } = latestRef.current;
      if (props.mode !== 'map') return;
      const pos = effectivePos(nodeId);
      if (!pos) return;
      selectionPulseRef.current = { id: nodeId, start: performance.now() };
      if (props.path && props.path.nodeIds.length > 0) {
        schedule();
        return;
      }
      const targetZoom = props.activeCommunityId
        ? clamp(Math.max(cameraRef.current.zoom * 1.18, 1.25), 1.05, 2.1)
        : clamp(Math.max(cameraRef.current.zoom * 1.75, 0.92), 0.7, 1.6);
      animateCameraTo({ x: pos.x, y: pos.y, zoom: targetZoom }, 520);
      revealStartRef.current = performance.now() - 2000;
      schedule();
    };

    const pulseNodes = (ids: string[]) => {
      if (ids.length === 0) return;
      const now = performance.now();
      for (const id of ids) pulseStartRef.current.set(id, now);
      schedule();
    };

    const restartReveal = (focus = false) => {
      revealStartRef.current = performance.now();
      revealFocusRef.current = focus;
      selectionPulseRef.current = null;
      pathStartRef.current = performance.now();
      nodeOverridesRef.current.clear();
      schedule();
    };

    const pathChanged = () => {
      pathStartRef.current = performance.now();
      schedule();
    };

    engineRef.current = {
      schedule,
      fit,
      focusSelected,
      pulseNodes,
      restartReveal,
      pathChanged,
    };

    // ── 事件监听 ──
    const handlePointerDown = (event: PointerEvent) => {
      if (event.button !== 0) return;
      const rect = canvas.getBoundingClientRect();
      const x = event.clientX - rect.left;
      const y = event.clientY - rect.top;
      const hit = hitTest(x, y);
      const { props } = latestRef.current;
      const drag = draggingRef.current;
      drag.active = true;
      drag.moved = false;
      drag.startX = x;
      drag.startY = y;
      drag.lastX = x;
      drag.lastY = y;
      drag.startCamera = { ...cameraRef.current };
      drag.kind = 'pan';
      drag.nodeId = null;
      drag.nodeStartWorld = null;
      drag.nodeStartScreen = null;
      if (hit?.kind === 'node') {
        const nodePos = effectivePos(hit.id);
        if (nodePos) {
          drag.kind = 'node';
          drag.nodeId = hit.id;
          drag.nodeStartWorld = { ...nodePos };
          drag.nodeStartScreen = { x, y };
        }
      }
      try {
        canvas.setPointerCapture(event.pointerId);
      } catch {
        // ignore
      }
      updateCursor(hoverRef.current);
      void props;
    };

    const handlePointerMove = (event: PointerEvent) => {
      const rect = canvas.getBoundingClientRect();
      const x = event.clientX - rect.left;
      const y = event.clientY - rect.top;
      const drag = draggingRef.current;
      if (drag.active) {
        const dx = x - drag.startX;
        const dy = y - drag.startY;
        if (!drag.moved && Math.hypot(dx, dy) > 3.5) drag.moved = true;
        if (drag.moved) {
          if (drag.kind === 'node' && drag.nodeId && drag.nodeStartWorld) {
            nodeOverridesRef.current.set(drag.nodeId, {
              x: drag.nodeStartWorld.x + dx / cameraRef.current.zoom,
              y: drag.nodeStartWorld.y + dy / cameraRef.current.zoom,
            });
          } else {
            cameraAnimRef.current = null;
            cameraRef.current = {
              ...cameraRef.current,
              x: drag.startCamera.x - dx / drag.startCamera.zoom,
              y: drag.startCamera.y - dy / drag.startCamera.zoom,
            };
          }
          schedule();
        }
        drag.lastX = x;
        drag.lastY = y;
        return;
      }
      const hit = hitTest(x, y);
      setHoverTarget(hit, x, y);
      schedule();
    };

    const handlePointerUp = (event: PointerEvent) => {
      const rect = canvas.getBoundingClientRect();
      const x = event.clientX - rect.left;
      const y = event.clientY - rect.top;
      const drag = draggingRef.current;
      if (!drag.active) return;
      drag.active = false;
      try {
        canvas.releasePointerCapture(event.pointerId);
      } catch {
        // ignore
      }
      if (drag.moved) {
        if (hoverRef.current) updateCursor(hoverRef.current);
        else updateCursor(null);
        return;
      }
      const hit = hitTest(x, y);
      const { props } = latestRef.current;
      if (!hit) {
        if (props.mode === 'map' && props.activeCommunityId) {
          // 背景点击保留社区视图，仅取消选中
          if (props.selectedNodeId || props.selectedEdgeKey) props.onClearSelection();
        } else if (props.selectedNodeId || props.selectedEdgeKey) {
          props.onClearSelection();
        }
      } else if (hit.kind === 'node') {
        props.onSelectNode(hit.id);
      } else if (hit.kind === 'edge') {
        const edge = latestRef.current.edgeByKey.get(hit.key);
        if (edge) props.onSelectEdge(edge);
      } else if (hit.kind === 'community') {
        props.onEnterCommunity(hit.id);
      }
      schedule();
    };

    const handlePointerLeave = () => {
      if (!draggingRef.current.active) {
        hoverRef.current = null;
        setHover(null);
        updateCursor(null);
        schedule();
      }
    };

    const handleWheel = (event: WheelEvent) => {
      event.preventDefault();
      const rect = canvas.getBoundingClientRect();
      const x = event.clientX - rect.left;
      const y = event.clientY - rect.top;
      const cam = cameraRef.current;
      const world = screenToWorld(x, y);
      const factor = Math.exp(-event.deltaY * 0.0013);
      const zoom = clamp(cam.zoom * factor, MIN_ZOOM, MAX_ZOOM);
      cameraAnimRef.current = null;
      cameraRef.current = {
        x: world.x - (x - sizeRef.width / 2) / zoom,
        y: world.y - (y - sizeRef.height / 2) / zoom,
        zoom,
      };
      schedule();
    };

    const handleDoubleClick = (event: MouseEvent) => {
      const rect = canvas.getBoundingClientRect();
      const x = event.clientX - rect.left;
      const y = event.clientY - rect.top;
      const hit = hitTest(x, y);
      if (hit?.kind === 'community') {
        latestRef.current.props.onEnterCommunity(hit.id);
      } else if (hit?.kind === 'node') {
        latestRef.current.props.onSelectNode(hit.id);
      }
    };

    canvas.addEventListener('pointerdown', handlePointerDown);
    canvas.addEventListener('pointermove', handlePointerMove);
    canvas.addEventListener('pointerup', handlePointerUp);
    canvas.addEventListener('pointercancel', handlePointerUp);
    canvas.addEventListener('pointerleave', handlePointerLeave);
    canvas.addEventListener('wheel', handleWheel, { passive: false });
    canvas.addEventListener('dblclick', handleDoubleClick);

    const observer = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(resize) : null;
    observer?.observe(container);
    resize();
    window.addEventListener('resize', resize);

    // 初始 key 记录，避免首次布局重复 fit
    lastLayoutKey = `${latestRef.current.props.mode}:${latestRef.current.props.activeCommunityId ?? ''}:${latestRef.current.props.focusLayout?.focusId ?? ''}`;
    revealStartRef.current = performance.now();
    pendingFit = true;
    schedule();

    return () => {
      canvas.removeEventListener('pointerdown', handlePointerDown);
      canvas.removeEventListener('pointermove', handlePointerMove);
      canvas.removeEventListener('pointerup', handlePointerUp);
      canvas.removeEventListener('pointercancel', handlePointerUp);
      canvas.removeEventListener('pointerleave', handlePointerLeave);
      canvas.removeEventListener('wheel', handleWheel);
      canvas.removeEventListener('dblclick', handleDoubleClick);
      window.removeEventListener('resize', resize);
      observer?.disconnect();
      if (rafRef.current !== null) cancelAnimationFrame(rafRef.current);
      engineRef.current = null;
      void lastLayoutKey;
      void revealFocusRef;
    };
  }, []);

  // 每次 props 更新触发重绘
  useEffect(() => {
    engineRef.current?.schedule();
  });

  // 模式 / 社区 / 中心节点 / 深度 / 重置 变化时重新适配视图并播放入场动画
  const fitKey = `${mode}:${activeCommunityId ?? ''}:${focusLayout?.focusId ?? ''}:${focusLayout?.depth ?? ''}:${layout.bounds.width.toFixed(0)}x${layout.bounds.height.toFixed(0)}:${resetSignal}`;
  useEffect(() => {
    engineRef.current?.restartReveal(mode === 'focus');
    engineRef.current?.fit(true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fitKey]);

  // 选中节点：地图模式平滑聚焦
  const prevSelectedRef = useRef<string | null>(null);
  useEffect(() => {
    if (selectedNodeId && selectedNodeId !== prevSelectedRef.current) {
      engineRef.current?.focusSelected(selectedNodeId);
    }
    prevSelectedRef.current = selectedNodeId;
  }, [selectedNodeId]);

  // 新节点脉冲
  useEffect(() => {
    if (newNodePulseToken > 0 && newNodeIds.size > 0) {
      engineRef.current?.pulseNodes(Array.from(newNodeIds));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [newNodePulseToken]);

  // 路径变化：重置渐进动画计时
  useEffect(() => {
    engineRef.current?.pathChanged();
  }, [path]);

  const resetView = useCallback(() => {
    engineRef.current?.fit(true);
  }, []);

  const zoomBy = useCallback((factor: number) => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const rect = canvas.getBoundingClientRect();
    const event = new WheelEvent('wheel', {
      deltaY: -Math.log(factor) / 0.0013,
      clientX: rect.left + rect.width / 2,
      clientY: rect.top + rect.height / 2,
      bubbles: true,
      cancelable: true,
    });
    canvas.dispatchEvent(event);
  }, []);

  const tooltipNode = hover?.kind === 'node' ? nodeById.get(hover.id) : undefined;
  const tooltipEdge = hover?.kind === 'edge' ? edgeByKey.get(hover.key) : undefined;
  const tooltipCommunity = hover?.kind === 'community' ? communityById.get(hover.id) : undefined;
  const tooltipNodeSource = tooltipNode ? nodeById.get(tooltipNode.knowledge_id) : undefined;

  return (
    <div
      ref={containerRef}
      className="kg-canvas-shell"
      style={{ height }}
    >
      <canvas
        ref={canvasRef}
        className="kg-canvas"
        role="img"
        aria-label={`知识图谱探索画布：当前展示 ${nodes.length} 个节点与 ${edges.length} 条真实关系；可使用右侧节点列表键盘选择节点`}
      />

      {mode === 'map' && activeCommunityId && (
        <button
          type="button"
          className="kg-canvas-chip kg-canvas-chip-button"
          onClick={onExitCommunity}
          style={{ left: 16, top: 54 }}
        >
          ← 返回全局
        </button>
      )}

      <div className="kg-canvas-zoom">
        <button type="button" title="放大" onClick={() => zoomBy(1.28)}>
          <Plus size={15} />
        </button>
        <button type="button" title="缩小" onClick={() => zoomBy(0.78)}>
          <Minus size={15} />
        </button>
        <button type="button" title="适应画布" aria-label="适应画布" onClick={resetView}>
          <Maximize2 size={14} />
        </button>
      </div>

      <div className="kg-canvas-hint">
        {mode === 'focus'
          ? '点击邻居切换探索中心 · 点击连线查看关系详情 · 滚轮缩放 · 拖拽平移'
          : activeCommunityId
            ? '已进入社区 · 滚轮放大查看节点 · 点击节点查看关联 · 拖拽平移'
            : '点击社区进入 · 点击节点探索关联 · 点击连线查看详情 · 滚轮缩放 · 拖拽平移'}
      </div>

      {hover && (tooltipNode || tooltipEdge || tooltipCommunity) && (
        <div
          ref={tooltipRef}
          className="kg-tooltip"
          style={{ transform: `translate(${Math.min(hover.x + 16, Math.max(12, (containerRef.current?.clientWidth ?? 640) - 300))}px, ${Math.min(hover.y + 16, Math.max(12, (containerRef.current?.clientHeight ?? 680) - 140))}px)` }}
        >
          {tooltipNode && tooltipNodeSource && (
            <>
              <div className="kg-tooltip-title">{shortTopic(tooltipNode.topic, 48)}</div>
              <div className="kg-tooltip-meta">
                <span style={{ color: nodeColor(tooltipNode) }}>
                  {knowledgeTypeConfig[tooltipNode.knowledge_type]?.label ?? tooltipNode.knowledge_type}
                </span>
                {tooltipNode.requirement_key ? ` · ${tooltipNode.requirement_key}` : ''}
              </div>
              {tooltipNode.content_preview && (
                <div className="kg-tooltip-desc">{shortTopic(tooltipNode.content_preview, 110)}</div>
              )}
              <div className="kg-tooltip-hint">点击查看关联网络</div>
            </>
          )}
          {tooltipEdge && (
            <>
              <div className="kg-tooltip-title">
                {edgeTypeConfig[tooltipEdge.edge_type]?.label ?? tooltipEdge.edge_type}
              </div>
              <div className="kg-tooltip-meta">
                {shortTopic(nodeById.get(tooltipEdge.source)?.topic ?? tooltipEdge.source, 24)} →{' '}
                {shortTopic(nodeById.get(tooltipEdge.target)?.topic ?? tooltipEdge.target, 24)}
              </div>
              <div className="kg-tooltip-hint">点击查看关系详情</div>
            </>
          )}
          {tooltipCommunity && (
            <>
              <div className="kg-tooltip-title">{tooltipCommunity.label}</div>
              <div className="kg-tooltip-meta">
                {visibleCommunityCounts.get(tooltipCommunity.id) ?? tooltipCommunity.nodeIds.length} 个知识节点 · 主题社区
              </div>
              <div className="kg-tooltip-desc">{tooltipCommunity.description}</div>
              <div className="kg-tooltip-hint">点击进入社区</div>
            </>
          )}
        </div>
      )}
    </div>
  );
}
