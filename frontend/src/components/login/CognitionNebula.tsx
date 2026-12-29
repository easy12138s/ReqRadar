import { useEffect, useRef, useState, type CSSProperties } from 'react';

/**
 * Project Cognition 认知星云（登录页左侧视觉层）
 *
 * - 纯 Canvas 2D 渲染：深空丝缕星云 + 8 颗三维非共面主星 + 300 个结构化知识节点；
 * - 交互原则：悬停只原地放大光晕，主星屏幕位置严格不变（冻结场景几何时间与视角）；
 * - React state 仅在聚焦信息卡切换时更新，避免每帧触发 React 重渲染。
 */

type MasterType = 'project' | 'domain' | 'requirement' | 'solution' | 'module' | 'code' | 'risk' | 'knowledge';
type SubType = Exclude<MasterType, 'project'>;

interface TypeDef {
  label: string;
  zh: string;
  title: string;
  color: string;
  glow: string;
  haloR: number;
  desc: string;
}

const TYPE_ORDER: SubType[] = ['domain', 'requirement', 'solution', 'module', 'code', 'risk', 'knowledge'];

const TYPE_DEFS: Record<MasterType, TypeDef> = {
  project: {
    label: 'PROJECT',
    zh: '项目',
    title: '项目认知核心',
    color: '#DCE8FF',
    glow: '#7EA2FF',
    haloR: 112,
    desc: '项目认知的核心引力场，持续汇聚领域边界、需求目标、技术方案、模块代码与历史知识，形成统一且可演进的上下文。',
  },
  domain: {
    label: 'DOMAIN',
    zh: '领域',
    title: '业务领域',
    color: '#E8BE7A',
    glow: '#D99B3E',
    haloR: 58,
    desc: '界定业务问题的范围与边界，承载领域术语、核心规则与稳定的能力分区。',
  },
  requirement: {
    label: 'REQUIREMENT',
    zh: '需求',
    title: '需求认知',
    color: '#8FA8FF',
    glow: '#5B7CFA',
    haloR: 66,
    desc: '承载业务目标、范围边界与验收标准，是连接业务语境与工程实现的起点。',
  },
  solution: {
    label: 'DECISION',
    zh: '方案',
    title: '方案与决策',
    color: '#BE9BFF',
    glow: '#925CF5',
    haloR: 60,
    desc: '记录可选方案、架构权衡与技术决策理由，连接「为什么做」与「怎么做」。',
  },
  module: {
    label: 'MODULE',
    zh: '模块',
    title: '系统模块',
    color: '#6ED2FF',
    glow: '#2CA8E8',
    haloR: 62,
    desc: '职责清晰的业务或技术功能分区，是需求影响分析与变更评估的基本单元。',
  },
  code: {
    label: 'CODE',
    zh: '代码',
    title: '代码实现',
    color: '#5EE8C5',
    glow: '#22C79B',
    haloR: 60,
    desc: '文件、类与函数级的可执行工程事实，验证需求与方案是否真正落地。',
  },
  risk: {
    label: 'RISK',
    zh: '风险',
    title: '风险与约束',
    color: '#FF8E9C',
    glow: '#F05A70',
    haloR: 56,
    desc: '标记交付、架构与稳定性中的不确定因素，随代码与需求演进而持续校准。',
  },
  knowledge: {
    label: 'KNOWLEDGE',
    zh: '知识',
    title: '知识资产',
    color: '#EAE3CF',
    glow: '#C9BA96',
    haloR: 58,
    desc: '沉淀团队规范、历史经验与最佳实践，让每一次新分析都能复用已有认知。',
  },
};

// 主星骨干语义连接：外圈相邻主链 + 核心辐条 + 局部跨链（空间相邻、不交叉）
const MAIN_LINKS: Array<[string, string, string]> = [
  ['project', 'domain', '聚合领域'],
  ['project', 'requirement', '承载需求'],
  ['project', 'solution', '选择方案'],
  ['risk', 'requirement', '约束边界'],
  ['requirement', 'solution', '拆解方案'],
  ['solution', 'code', '落到代码'],
  ['code', 'module', '归属模块'],
  ['module', 'knowledge', '沉淀规范'],
  ['knowledge', 'domain', '定义术语'],
  ['domain', 'risk', '识别风险'],
  ['domain', 'module', '划分职责'],
];

// 主星三维基准坐标（非同一平面：深度 z ∈ [-130, +135]，近大远小）
const MASTER_3D: Record<MasterType, { x: number; y: number; z: number }> = {
  project: { x: 0, y: 0, z: 0 },
  requirement: { x: 210, y: -35, z: 110 },
  solution: { x: 240, y: 92, z: -115 },
  code: { x: -55, y: 170, z: 90 },
  module: { x: -205, y: 70, z: 15 },
  knowledge: { x: -265, y: -65, z: -130 },
  domain: { x: -145, y: -135, z: -20 },
  risk: { x: 75, y: -185, z: 135 },
};

interface MasterNode {
  id: string;
  type: MasterType;
  def: TypeDef;
  bx: number;
  by: number;
  bz: number;
  phase: number;
  wx: number;
  wy: number;
  wz: number;
  satellites: KnowledgeNode[];
}

interface KnowledgeNode {
  id: string;
  code: string;
  parent: MasterNode;
  type: SubType;
  def: TypeDef;
  clusterIdx: number;
  ox0: number;
  oy0: number;
  oz0: number;
  coreR: number;
  alpha: number;
  phase: number;
  ox: number;
  oy: number;
  oz: number;
  wx: number;
  wy: number;
  wz: number;
}

type GraphNode = MasterNode | KnowledgeNode;

interface KnowledgeEdge {
  a: GraphNode;
  b: GraphNode;
  kind: 'local' | 'spoke' | 'bridge';
  owner: string;
}

interface ScreenPoint {
  x: number;
  y: number;
  z: number;
  persp: number;
}

interface StarParticle {
  x: number;
  y: number;
  r: number;
  alpha: number;
  depth: number;
  phase: number;
  temp: number;
  cross: boolean;
}

interface BokehSpot {
  nx: number;
  ny: number;
  r: number;
  alpha: number;
  color: string;
  driftX: number;
  driftY: number;
  parallaxMul: number;
  phase: number;
}

interface InfoCardData {
  id: string;
  label: string;
  color: string;
  title: string;
  desc: string;
  meta: string;
}

function seededRandom(seed: number) {
  let s = seed >>> 0;
  return () => {
    s = (s * 1664525 + 1013904223) >>> 0;
    return s / 4294967296;
  };
}

const clamp = (v: number, min: number, max: number) => Math.max(min, Math.min(max, v));
const lerp = (a: number, b: number, t: number) => a + (b - a) * t;

function hexToRgb(color: string) {
  if (typeof color !== 'string') return { r: 255, g: 255, b: 255 };
  if (color.startsWith('rgb')) {
    const parts = color.match(/[\d.]+/g) || [];
    return { r: Number(parts[0]) || 0, g: Number(parts[1]) || 0, b: Number(parts[2]) || 0 };
  }
  const n = parseInt(color.replace('#', ''), 16);
  if (!Number.isFinite(n)) return { r: 255, g: 255, b: 255 };
  return { r: (n >> 16) & 255, g: (n >> 8) & 255, b: n & 255 };
}

function rgba(color: string, alpha: number) {
  const { r, g, b } = hexToRgb(color);
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

function mixHex(hexA: string, hexB: string, t: number) {
  const a = hexToRgb(hexA);
  const b = hexToRgb(hexB);
  return `rgb(${Math.round(lerp(a.r, b.r, t))}, ${Math.round(lerp(a.g, b.g, t))}, ${Math.round(lerp(a.b, b.b, t))})`;
}

function isMasterNode(obj: GraphNode): obj is MasterNode {
  return 'satellites' in obj;
}

function makeRadialSprite(size: number, draw: (c: CanvasRenderingContext2D, mid: number) => void) {
  const off = document.createElement('canvas');
  off.width = size;
  off.height = size;
  const c = off.getContext('2d');
  if (!c) return off;
  draw(c, size / 2);
  return off;
}

function makeNebulaSprite(seed: number, stops: string[], hole = 0.05) {
  const size = 1024;
  return makeRadialSprite(size, (c, mid) => {
    const rand = seededRandom(seed);
    const cx = mid;
    const cy = mid;

    c.globalCompositeOperation = 'lighter';

    // 少量柔和底雾
    for (let i = 0; i < 14; i += 1) {
      const angle = rand() * Math.PI * 2;
      const dist = rand() * 160;
      const x = cx + Math.cos(angle) * dist;
      const y = cy + Math.sin(angle) * dist * 0.7;
      const r = 170 + rand() * 150;
      const col = stops[Math.floor(rand() * stops.length)];
      const g = c.createRadialGradient(0, 0, 0, 0, 0, r);
      g.addColorStop(0, rgba(col, 0.028));
      g.addColorStop(0.55, rgba(col, 0.012));
      g.addColorStop(1, rgba(col, 0));
      c.save();
      c.translate(x, y);
      c.rotate(rand() * Math.PI);
      c.scale(1.4, 0.78);
      c.fillStyle = g;
      c.beginPath();
      c.arc(0, 0, r, 0, Math.PI * 2);
      c.fill();
      c.restore();
    }

    // 细长旋臂云丝
    for (let i = 0; i < 210; i += 1) {
      const t = i / 210;
      const arm = i % 3;
      const armAngle = t * 4.6 + arm * 2.09 + (rand() - 0.5) * 0.4;
      const armR = 24 + Math.pow(t, 0.9) * 360 + (rand() - 0.5) * 52;
      const x = cx + Math.cos(armAngle) * armR;
      const y = cy + Math.sin(armAngle) * armR * 0.72;
      const r = 28 + rand() * 62;
      const col = stops[Math.floor(rand() * stops.length)];
      const alpha = 0.022 + rand() * 0.032;
      const g = c.createRadialGradient(0, 0, 0, 0, 0, r);
      g.addColorStop(0, rgba(col, alpha));
      g.addColorStop(0.4, rgba(col, alpha * 0.38));
      g.addColorStop(1, rgba(col, 0));
      c.save();
      c.translate(x, y);
      c.rotate(armAngle + Math.PI * 0.44 + (rand() - 0.5) * 0.35);
      c.scale(2.4 + rand() * 1.8, 0.24 + rand() * 0.2);
      c.fillStyle = g;
      c.beginPath();
      c.arc(0, 0, r, 0, Math.PI * 2);
      c.fill();
      c.restore();
    }

    // 暗尘埃裂隙
    c.globalCompositeOperation = 'destination-out';
    for (let i = 0; i < 16; i += 1) {
      const angle = rand() * 4.8 + (i % 3) * 1.5 + rand() * 0.3;
      const dist = 45 + rand() * 240;
      const x = cx + Math.cos(angle) * dist;
      const y = cy + Math.sin(angle) * dist * 0.72;
      const r = 24 + rand() * 38;
      const g = c.createRadialGradient(0, 0, 0, 0, 0, r);
      g.addColorStop(0, `rgba(0,0,0,${0.16 + rand() * 0.18})`);
      g.addColorStop(0.6, 'rgba(0,0,0,0.06)');
      g.addColorStop(1, 'rgba(0,0,0,0)');
      c.save();
      c.translate(x, y);
      c.rotate(angle + Math.PI * 0.46);
      c.scale(3.2 + rand() * 1.6, 0.2 + rand() * 0.12);
      c.fillStyle = g;
      c.beginPath();
      c.arc(0, 0, r, 0, Math.PI * 2);
      c.fill();
      c.restore();
    }

    // 高亮云脊
    c.globalCompositeOperation = 'lighter';
    for (let i = 0; i < 110; i += 1) {
      const t = i / 110;
      const armAngle = t * 4.4 + (i % 2) * Math.PI + 0.25 + (rand() - 0.5) * 0.22;
      const armR = 20 + t * 320 + (rand() - 0.5) * 30;
      const x = cx + Math.cos(armAngle) * armR;
      const y = cy + Math.sin(armAngle) * armR * 0.72;
      const r = 20 + rand() * 38;
      const col = stops[Math.floor(rand() * stops.length)];
      const alpha = 0.05 + rand() * 0.07;
      const g = c.createRadialGradient(0, 0, 0, 0, 0, r);
      g.addColorStop(0, rgba(col, alpha));
      g.addColorStop(0.45, rgba(col, alpha * 0.35));
      g.addColorStop(1, rgba(col, 0));
      c.save();
      c.translate(x, y);
      c.rotate(armAngle + Math.PI * 0.42);
      c.scale(3.4 + rand() * 2, 0.2 + rand() * 0.16);
      c.fillStyle = g;
      c.beginPath();
      c.arc(0, 0, r, 0, Math.PI * 2);
      c.fill();
      c.restore();
    }

    // 外缘柔和羽化
    c.globalCompositeOperation = 'destination-in';
    const mask = c.createRadialGradient(cx, cy, size * hole, cx, cy, size * 0.5);
    mask.addColorStop(0, 'rgba(0,0,0,1)');
    mask.addColorStop(0.55, 'rgba(0,0,0,0.9)');
    mask.addColorStop(0.82, 'rgba(0,0,0,0.38)');
    mask.addColorStop(1, 'rgba(0,0,0,0)');
    c.fillStyle = mask;
    c.fillRect(0, 0, size, size);
  });
}

function makeHaloSprite(color: string, glow: string) {
  return makeRadialSprite(256, (c, mid) => {
    const g = c.createRadialGradient(mid, mid, 0, mid, mid, mid);
    g.addColorStop(0, rgba(color, 0.52));
    g.addColorStop(0.16, rgba(glow, 0.3));
    g.addColorStop(0.42, rgba(glow, 0.09));
    g.addColorStop(0.75, rgba(glow, 0.018));
    g.addColorStop(1, rgba(glow, 0));
    c.fillStyle = g;
    c.fillRect(0, 0, 256, 256);
  });
}

function makeCoreSprite(color: string, glow: string, isProject: boolean) {
  return makeRadialSprite(256, (c, mid) => {
    c.globalCompositeOperation = 'lighter';
    const g = c.createRadialGradient(mid, mid, 0, mid, mid, mid);
    g.addColorStop(0, 'rgba(255,255,255,1)');
    g.addColorStop(0.028, 'rgba(255,255,255,0.96)');
    g.addColorStop(0.06, rgba(mixHex(color, '#FFFFFF', 0.4), 0.72));
    g.addColorStop(0.12, rgba(color, 0.4));
    g.addColorStop(0.25, rgba(glow, 0.15));
    g.addColorStop(0.5, rgba(glow, 0.03));
    g.addColorStop(1, rgba(glow, 0));
    c.fillStyle = g;
    c.fillRect(0, 0, 256, 256);

    const spikeLen = isProject ? 256 * 0.34 : 256 * 0.2;
    const drawLineSpike = (angle: number, len: number, alpha: number) => {
      c.save();
      c.translate(mid, mid);
      c.rotate(angle);
      const lg = c.createLinearGradient(-len, 0, len, 0);
      lg.addColorStop(0, rgba(color, 0));
      lg.addColorStop(0.36, rgba(color, alpha * 0.35));
      lg.addColorStop(0.5, rgba('#FFFFFF', alpha));
      lg.addColorStop(0.64, rgba(color, alpha * 0.35));
      lg.addColorStop(1, rgba(color, 0));
      c.strokeStyle = lg;
      c.lineWidth = isProject ? 0.85 : 0.7;
      c.beginPath();
      c.moveTo(-len, 0);
      c.lineTo(len, 0);
      c.stroke();
      c.restore();
    };
    drawLineSpike(-0.22, spikeLen, isProject ? 0.75 : 0.32);
    drawLineSpike(Math.PI / 2 - 0.22, spikeLen * 0.72, isProject ? 0.5 : 0.2);
  });
}

function makeNodeSprite(color: string, glow: string) {
  return makeRadialSprite(96, (c, mid) => {
    const g = c.createRadialGradient(mid, mid, 0, mid, mid, mid);
    g.addColorStop(0, 'rgba(255,255,255,1)');
    g.addColorStop(0.08, 'rgba(255,255,255,0.85)');
    g.addColorStop(0.18, rgba(color, 0.5));
    g.addColorStop(0.42, rgba(glow, 0.16));
    g.addColorStop(1, rgba(glow, 0));
    c.fillStyle = g;
    c.fillRect(0, 0, 96, 96);
  });
}

function quadraticPoint(p0: { x: number; y: number }, pc: { x: number; y: number }, p2: { x: number; y: number }, t: number) {
  const u = 1 - t;
  return {
    x: u * u * p0.x + 2 * u * t * pc.x + t * t * p2.x,
    y: u * u * p0.y + 2 * u * t * pc.y + t * t * p2.y,
  };
}

export default function CognitionNebula() {
  const stageRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [card, setCard] = useState<InfoCardData | null>(null);
  const [liveText, setLiveText] = useState('');

  useEffect(() => {
    const stageEl = stageRef.current;
    const canvasEl = canvasRef.current;
    if (!stageEl || !canvasEl) return;
    const maybeCtx = canvasEl.getContext('2d');
    if (!maybeCtx) return; // jsdom 等非渲染环境优雅降级

    // 声明为非空类型别名，供下方提升的函数声明安全闭包捕获
    const ctx: CanvasRenderingContext2D = maybeCtx;
    const canvas: HTMLCanvasElement = canvasEl;
    const stage: HTMLDivElement = stageEl;

    /* ── 离屏纹理与星云资产 ── */
    const NEBULA_MAIN = makeNebulaSprite(90210, ['#2B56C8', '#3B6BE0', '#2242A0', '#4A58C8']);
    const NEBULA_COOL = makeNebulaSprite(53177, ['#1D8596', '#2670B0', '#1F9E9A', '#2E5EB0'], 0.1);
    const NEBULA_WARM = makeNebulaSprite(77441, ['#D8A45C', '#C78E48', '#B88B52', '#7E5FA8'], 0.04);
    const HALO_SPRITES: Record<string, HTMLCanvasElement> = {};
    const CORE_SPRITES: Record<string, HTMLCanvasElement> = {};
    const NODE_SPRITES: Record<string, HTMLCanvasElement> = {};
    for (const [type, def] of Object.entries(TYPE_DEFS)) {
      HALO_SPRITES[type] = makeHaloSprite(def.color, def.glow);
      CORE_SPRITES[type] = makeCoreSprite(def.color, def.glow, type === 'project');
      NODE_SPRITES[type] = makeNodeSprite(def.color, def.glow);
    }

    /* ── 场景数据构建 ── */
    const MASTERS: MasterNode[] = [];
    const SATELLITES: KnowledgeNode[] = [];
    const KNOWLEDGE_EDGES: KnowledgeEdge[] = [];

    const pBase = MASTER_3D.project;
    MASTERS.push({
      id: 'project', type: 'project', def: TYPE_DEFS.project,
      bx: pBase.x, by: pBase.y, bz: pBase.z, phase: 0.4,
      wx: 0, wy: 0, wz: 0, satellites: [],
    });

    const COUNTS: Record<SubType, number> = {
      domain: 34, requirement: 52, solution: 36, module: 46, code: 52, risk: 26, knowledge: 40,
    };
    const CODE_PREFIX: Record<SubType, string> = {
      domain: 'DOM', requirement: 'REQ', solution: 'DEC', module: 'MOD', code: 'COD', risk: 'RSK', knowledge: 'KNW',
    };
    const rand = seededRandom(778899);
    const gauss = () => (rand() + rand() + rand() - 1.5) / 1.5;

    TYPE_ORDER.forEach((type, i) => {
      const def = TYPE_DEFS[type];
      const base = MASTER_3D[type];
      const master: MasterNode = {
        id: type, type, def, bx: base.x, by: base.y, bz: base.z,
        phase: i * 1.37 + 0.8, wx: 0, wy: 0, wz: 0, satellites: [],
      };
      MASTERS.push(master);

      const count = COUNTS[type];
      const baseA = rand() * Math.PI * 2;
      const clusterAngles = [baseA, baseA + 2.09 + (rand() - 0.5) * 0.5, baseA + 4.18 + (rand() - 0.5) * 0.5];
      for (let k = 0; k < count; k += 1) {
        let ox0: number;
        let oy0: number;
        let oz0: number;
        if (k % 5 === 0) {
          const ratio = -(0.16 + rand() * 0.62);
          ox0 = master.bx * ratio + gauss() * 18;
          oy0 = master.by * ratio + gauss() * 16;
          oz0 = master.bz * ratio * 0.6 + gauss() * 24;
        } else {
          const cluster = k % 3;
          const centerR = 32 + cluster * 22 + rand() * 22;
          const a = clusterAngles[cluster] + gauss() * 0.8;
          ox0 = Math.cos(a) * centerR + gauss() * 14;
          oy0 = Math.sin(a) * centerR * 0.78 + gauss() * 12;
          oz0 = Math.sin(a + cluster) * centerR * 0.45 + gauss() * 22;
        }
        const node: KnowledgeNode = {
          id: `${type}-k${String(k + 1).padStart(2, '0')}`,
          code: `${CODE_PREFIX[type]}-${String(k + 1).padStart(2, '0')}`,
          parent: master, type, def, clusterIdx: k % 3,
          ox0, oy0, oz0, coreR: 0.85 + rand() * 0.8, alpha: 0.36 + rand() * 0.38,
          phase: rand() * Math.PI * 2, ox: ox0, oy: oy0, oz: oz0, wx: 0, wy: 0, wz: 0,
        };
        master.satellites.push(node);
        SATELLITES.push(node);
      }

      // 最小间距松弛：避免节点重叠过曝白斑
      const list = master.satellites;
      for (let iter = 0; iter < 4; iter += 1) {
        for (let i = 0; i < list.length; i += 1) {
          for (let j = i + 1; j < list.length; j += 1) {
            const a = list[i];
            const b = list[j];
            let dx = b.ox0 - a.ox0;
            let dy = b.oy0 - a.oy0;
            let d = Math.hypot(dx, dy);
            if (d < 17) {
              if (d < 0.01) { dx = 1; dy = 0.5; d = Math.hypot(dx, dy); }
              const push = (17 - d) * 0.5;
              const ux = dx / d;
              const uy = dy / d;
              a.ox0 -= ux * push; a.oy0 -= uy * push;
              b.ox0 += ux * push; b.oy0 += uy * push;
            }
          }
        }
      }
    });

    const addEdge = (a: GraphNode, b: GraphNode, kind: KnowledgeEdge['kind']) => {
      if (a === b) return;
      const aOwner = isMasterNode(a) ? a.id : a.parent.id;
      KNOWLEDGE_EDGES.push({ a, b, kind, owner: aOwner });
    };

    for (const m of MASTERS) {
      if (m.type === 'project') continue;
      const list = m.satellites;
      for (let i = 0; i < list.length; i += 1) {
        const a = list[i];
        const cand: Array<{ b: KnowledgeNode; d2: number }> = [];
        for (let j = 0; j < list.length; j += 1) {
          if (i === j) continue;
          const b = list[j];
          const dx = a.ox0 - b.ox0;
          const dy = a.oy0 - b.oy0;
          cand.push({ b, d2: dx * dx + dy * dy + (a.clusterIdx === b.clusterIdx ? 0 : 600) });
        }
        cand.sort((x, y) => x.d2 - y.d2);
        addEdge(a, cand[0].b, 'local');
        if (i % 3 === 0 && cand[1]) addEdge(a, cand[1].b, 'local');
      }
      const sortedByR = [...list].sort((a, b) => Math.hypot(a.ox0, a.oy0) - Math.hypot(b.ox0, b.oy0));
      sortedByR.slice(0, Math.round(list.length * 0.38)).forEach((n, idx) => {
        if (idx % 2 === 0) addEdge(n, m, 'spoke');
      });
    }

    const masterById = new Map(MASTERS.map((m) => [m.id, m]));
    MAIN_LINKS.forEach(([idA, idB]) => {
      const mA = masterById.get(idA);
      const mB = masterById.get(idB);
      if (!mA || !mB || mA.type === 'project' || mB.type === 'project') return;
      for (let k = 0; k < 2; k += 1) {
        const a = mA.satellites[(k * 7 + 3) % mA.satellites.length];
        const b = mB.satellites[(k * 11 + 5) % mB.satellites.length];
        addEdge(a, b, 'bridge');
      }
    });

    const LINK_ADJ = new Map<string, Array<{ other: string; label: string; index: number }>>();
    MASTERS.forEach((m) => LINK_ADJ.set(m.id, []));
    MAIN_LINKS.forEach(([a, b, label], index) => {
      LINK_ADJ.get(a)!.push({ other: b, label, index });
      LINK_ADJ.get(b)!.push({ other: a, label, index });
    });

    const KNOWLEDGE_PULSES: Array<{ edge: KnowledgeEdge; speed: number; offset: number }> = [];
    const pulseRand = seededRandom(99123);
    for (let i = 0; i < 64; i += 1) {
      KNOWLEDGE_PULSES.push({
        edge: KNOWLEDGE_EDGES[Math.floor(pulseRand() * KNOWLEDGE_EDGES.length)],
        speed: 0.12 + pulseRand() * 0.22,
        offset: pulseRand(),
      });
    }

    /* ── 运行时状态 ── */
    const reducedMotionQuery = window.matchMedia('(prefers-reduced-motion: reduce)');
    const state = {
      width: 0, height: 0, dpr: 1, compact: false,
      originX: 0, originY: 0, worldScale: 1,
      rotY: -0.06, rotX: 0.04,
      panX: 0, panY: 0, zoom: 1,
      parallaxX: 0, parallaxY: 0,
      pointerNX: 0, pointerNY: 0,
      pointerX: -9999, pointerY: -9999, pointerIn: false,
      hoveredId: null as string | null,
      selectedId: null as string | null,
      detailId: null as string | null,
      detailMix: 0,
      reducedMotion: reducedMotionQuery.matches,
      sceneTimeSec: 0,
      lastFrame: 0,
      rafId: null as number | null,
      stars: [] as StarParticle[],
      bokeh: [] as BokehSpot[],
      shootingStar: null as { start: number; duration: number; x: number; y: number; dx: number; dy: number } | null,
      nextShootingAt: 5200,
      focusGlow: new Map(MASTERS.map((m) => [m.id, 0])),
      masterScreen: new Map<string, ScreenPoint>(),
      satScreen: new Map<string, ScreenPoint>(),
    };
    let renderedCardId: string | null = null;
    let hoverLeaveTimer: ReturnType<typeof setTimeout> | null = null;
    let disposed = false;

    function setupCanvas() {
      const rect = stage!.getBoundingClientRect();
      const width = Math.max(1, rect.width);
      const height = Math.max(1, rect.height);
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      state.width = width;
      state.height = height;
      state.dpr = dpr;
      state.compact = width < 680;
      canvas!.width = Math.round(width * dpr);
      canvas!.height = Math.round(height * dpr);

      if (state.compact) {
        state.originX = width * 0.5;
        state.originY = height * 0.65;
        state.worldScale = (width * 0.47) / 330;
      } else {
        state.originX = width * 0.515;
        state.originY = height * 0.61;
        state.worldScale = Math.min((width * 0.5) / 330, (height * 0.38) / 320);
      }

      const srand = seededRandom(20261224);
      state.stars = Array.from({ length: state.compact ? 170 : 360 }, () => {
        const bright = srand();
        return {
          x: srand(), y: srand(),
          r: bright > 0.96 ? 1.15 + srand() * 0.5 : 0.32 + srand() * 0.75,
          alpha: bright > 0.96 ? 0.45 + srand() * 0.38 : 0.1 + srand() * 0.34,
          depth: 0.35 + srand() * 0.9,
          phase: srand() * Math.PI * 2,
          temp: srand(),
          cross: bright > 0.99,
        };
      });

      if (!state.bokeh.length) {
        const br = seededRandom(66123);
        const palette = ['#6CC6E8', '#8AB4FF', '#5FB8C8', '#8AB4FF', '#E2C38A', '#7CC8E0'];
        for (let i = 0; i < 18; i += 1) {
          const nx = 0.04 + br() * 0.92;
          const ny = 0.08 + br() * 0.88;
          if (nx < 0.52 && ny < 0.34) continue;
          if (nx > 0.64 && ny > 0.74) continue;
          state.bokeh.push({
            nx, ny, r: 18 + br() * 34, alpha: 0.016 + br() * 0.018,
            color: palette[i % palette.length],
            driftX: (br() - 0.5) * 0.006, driftY: -0.002 - br() * 0.004,
            parallaxMul: 2.2 + br() * 2.4, phase: br() * Math.PI * 2,
          });
        }
      }
    }

    function computeWorldPositions(timeSec: number) {
      const precession = timeSec * 0.014;
      const cosP = Math.cos(precession);
      const sinP = Math.sin(precession);
      for (const m of MASTERS) {
        if (m.type === 'project') {
          m.wx = 0;
          m.wy = Math.sin(timeSec * 0.28) * 2;
          m.wz = 0;
          continue;
        }
        m.wx = m.bx * cosP - m.bz * sinP;
        m.wz = m.bx * sinP + m.bz * cosP;
        m.wy = m.by + Math.sin(timeSec * 0.22 + m.phase) * 6;
      }

      const microRot = timeSec * 0.012;
      const cosR = Math.cos(microRot);
      const sinR = Math.sin(microRot);
      for (const s of SATELLITES) {
        const breath = 1 + Math.sin(timeSec * 0.28 + s.phase) * 0.03;
        s.ox = (s.ox0 * cosR - s.oy0 * sinR) * breath;
        s.oy = (s.ox0 * sinR + s.oy0 * cosR) * breath;
        s.oz = s.oz0 + Math.sin(timeSec * 0.3 + s.phase) * 3;
        s.wx = s.parent.wx + s.ox;
        s.wy = s.parent.wy + s.oy;
        s.wz = s.parent.wz + s.oz;
      }
    }

    function projectPoint(wx: number, wy: number, wz: number): ScreenPoint {
      const cy = Math.cos(state.rotY);
      const sy = Math.sin(state.rotY);
      const cx = Math.cos(state.rotX);
      const sx = Math.sin(state.rotX);
      const x1 = wx * cy - wz * sy;
      const z1 = wx * sy + wz * cy;
      const y2 = wy * cx - z1 * sx;
      const z2 = wy * sx + z1 * cx;

      const fov = 1350;
      const persp = fov / Math.max(400, fov - z2);
      const s = state.worldScale * state.zoom * persp;
      return {
        x: state.originX + x1 * s + state.panX + state.parallaxX * (0.7 + z2 / 1400),
        y: state.originY + y2 * s + state.panY + state.parallaxY * (0.7 + z2 / 1400),
        z: z2,
        persp,
      };
    }

    function getScreenOf(obj: GraphNode): ScreenPoint | undefined {
      return isMasterNode(obj) ? state.masterScreen.get(obj.id) : state.satScreen.get(obj.id);
    }

    function drawRotatedSprite(sprite: HTMLCanvasElement, x: number, y: number, size: number, angle: number, alpha: number) {
      ctx.save();
      ctx.translate(x, y);
      ctx.rotate(angle);
      ctx.globalAlpha = alpha;
      ctx.drawImage(sprite, -size / 2, -size / 2, size, size);
      ctx.restore();
    }

    function drawNebula(time: number) {
      ctx.save();
      ctx.globalCompositeOperation = 'lighter';
      const breathe = state.reducedMotion ? 0 : Math.sin(time * 0.00008) * 0.025;
      const cx = state.originX + state.panX * 0.65 + state.parallaxX * 0.3;
      const cy = state.originY + state.panY * 0.65 + state.parallaxY * 0.3;
      const unit = state.width * 1.12;
      const rot1 = (state.reducedMotion ? 0 : time * 0.000003) + 0.42;

      drawRotatedSprite(NEBULA_MAIN, cx - unit * 0.01, cy - unit * 0.01, unit * (1.1 + breathe), rot1, 1.0);
      drawRotatedSprite(NEBULA_COOL, cx - unit * 0.19, cy + unit * 0.1, unit * 0.94, rot1 * 0.5 - 0.85, 0.66);
      drawRotatedSprite(NEBULA_COOL, cx + unit * 0.22, cy - unit * 0.19, unit * 0.82, rot1 + 2.1, 0.34);
      drawRotatedSprite(NEBULA_WARM, cx + unit * 0.025, cy - unit * 0.015, unit * 0.86, -rot1 * 0.6 + 0.5, 0.34);
      ctx.restore();
    }

    function drawStarField(time: number) {
      ctx.save();
      for (const s of state.stars) {
        const twinkle = state.reducedMotion ? 1 : 0.72 + Math.sin(time * 0.0011 + s.phase) * 0.28;
        const x = (((s.x + state.parallaxX * s.depth * 0.0009) % 1) + 1) % 1 * state.width;
        const y = (((s.y + state.parallaxY * s.depth * 0.0009) % 1) + 1) % 1 * state.height;
        const alpha = s.alpha * twinkle;
        const tint = s.temp > 0.82 ? '#FFE6C4' : s.temp > 0.4 ? '#E4ECFF' : '#B8D0FF';
        ctx.beginPath();
        ctx.arc(x, y, s.r, 0, Math.PI * 2);
        ctx.fillStyle = rgba(tint, alpha);
        ctx.fill();
      }

      if (!state.reducedMotion) {
        if (!state.shootingStar && time > state.nextShootingAt) {
          const srand = seededRandom(Math.floor(time));
          state.shootingStar = {
            start: time,
            duration: 1300 + srand() * 500,
            x: state.width * (0.35 + srand() * 0.5),
            y: state.height * (0.12 + srand() * 0.2),
            dx: -state.width * (0.14 + srand() * 0.08),
            dy: state.height * (0.09 + srand() * 0.05),
          };
          state.nextShootingAt = time + 11000 + srand() * 7000;
        }
        const star = state.shootingStar;
        if (star) {
          const p = (time - star.start) / star.duration;
          if (p >= 1) {
            state.shootingStar = null;
          } else {
            const e = 1 - Math.pow(1 - p, 3);
            const x = star.x + star.dx * e;
            const y = star.y + star.dy * e;
            const g = ctx.createLinearGradient(x, y, x - star.dx * 0.18, y - star.dy * 0.18);
            const a = Math.sin(p * Math.PI) * 0.28;
            g.addColorStop(0, rgba('#DCE8FF', a));
            g.addColorStop(1, rgba('#DCE8FF', 0));
            ctx.strokeStyle = g;
            ctx.lineWidth = 1;
            ctx.lineCap = 'round';
            ctx.beginPath();
            ctx.moveTo(x, y);
            ctx.lineTo(x - star.dx * 0.18, y - star.dy * 0.18);
            ctx.stroke();
          }
        }
      }
      ctx.restore();
    }

    function drawOrbitGuides(time: number) {
      if (state.compact) return;
      const rings = [215, 285, 345];
      const detailActive = state.detailMix > 0.01;
      ctx.save();
      rings.forEach((baseR, idx) => {
        const steps = 120;
        const alphaBase = (detailActive ? 0.035 : 0.075) - idx * 0.012;
        ctx.beginPath();
        for (let i = 0; i <= steps; i += 1) {
          const theta = (i / steps) * Math.PI * 2;
          const x = Math.cos(theta) * baseR;
          const y = Math.sin(theta) * baseR * 0.66;
          const p = projectPoint(x, y, Math.sin(theta) * baseR * 0.3);
          if (i === 0) ctx.moveTo(p.x, p.y);
          else ctx.lineTo(p.x, p.y);
        }
        ctx.closePath();
        ctx.strokeStyle = rgba('#9BB8FF', alphaBase);
        ctx.lineWidth = 0.8;
        ctx.stroke();

        if (!state.reducedMotion) {
          const head = (time * 0.000035 + idx * 0.34) % 1;
          const seg = 0.075;
          ctx.beginPath();
          for (let i = 0; i <= 20; i += 1) {
            const theta = ((head - seg * (i / 20) + 1) % 1) * Math.PI * 2;
            const p = projectPoint(Math.cos(theta) * baseR, Math.sin(theta) * baseR * 0.66, Math.sin(theta) * baseR * 0.3);
            if (i === 0) ctx.moveTo(p.x, p.y);
            else ctx.lineTo(p.x, p.y);
          }
          ctx.strokeStyle = rgba('#C7D8FF', detailActive ? 0.06 : 0.16);
          ctx.lineWidth = 0.95;
          ctx.lineCap = 'round';
          ctx.stroke();
        }
      });
      ctx.restore();
    }

    // spoke 汇聚线在主星外围 20px 处收束截断，避免线束穿心过曝
    function spokeEnds(e: KnowledgeEdge, pa: ScreenPoint, pb: ScreenPoint): [number, number, number, number] {
      const aIsMaster = isMasterNode(e.a);
      const bIsMaster = isMasterNode(e.b);
      if (!aIsMaster && !bIsMaster) return [pa.x, pa.y, pb.x, pb.y];
      const m = aIsMaster ? pa : pb;
      const o = aIsMaster ? pb : pa;
      const d = Math.hypot(o.x - m.x, o.y - m.y) || 1;
      const trim = Math.min(20, d * 0.35);
      const mx = m.x + ((o.x - m.x) / d) * trim;
      const my = m.y + ((o.y - m.y) / d) * trim;
      return aIsMaster ? [mx, my, o.x, o.y] : [o.x, o.y, mx, my];
    }

    function drawSatelliteWeb() {
      const detailMix = state.detailMix;
      const detailId = state.detailId;
      ctx.save();
      ctx.lineCap = 'round';

      ctx.lineWidth = 0.55;
      for (const type of TYPE_ORDER) {
        ctx.beginPath();
        let count = 0;
        for (const e of KNOWLEDGE_EDGES) {
          const eaType = e.a.type || 'project';
          const edgeGroup = isMasterNode(e.a) === false && isMasterNode(e.b) === false && e.a.parent.id !== e.b.parent.id
            ? 'bridge'
            : eaType;
          if (edgeGroup !== type) continue;
          const pa = getScreenOf(e.a);
          const pb = getScreenOf(e.b);
          if (!pa || !pb) continue;
          const [x1, y1, x2, y2] = e.kind === 'spoke' ? spokeEnds(e, pa, pb) : [pa.x, pa.y, pb.x, pb.y];
          ctx.moveTo(x1, y1);
          ctx.lineTo(x2, y2);
          count += 1;
        }
        if (count) {
          ctx.strokeStyle = rgba(TYPE_DEFS[type].color, lerp(0.125, 0.04, detailMix));
          ctx.stroke();
        }
      }

      if (detailId && detailMix > 0.01 && detailId !== 'project') {
        const def = TYPE_DEFS[detailId as MasterType];
        if (def) {
          ctx.beginPath();
          for (const e of KNOWLEDGE_EDGES) {
            if (!(e.owner === detailId && e.kind !== 'bridge')) continue;
            const pa = getScreenOf(e.a);
            const pb = getScreenOf(e.b);
            if (!pa || !pb) continue;
            const [x1, y1, x2, y2] = e.kind === 'spoke' ? spokeEnds(e, pa, pb) : [pa.x, pa.y, pb.x, pb.y];
            ctx.moveTo(x1, y1);
            ctx.lineTo(x2, y2);
          }
          ctx.lineWidth = 0.65;
          ctx.strokeStyle = rgba(def.color, 0.24 * detailMix);
          ctx.stroke();
        }
      }

      ctx.beginPath();
      for (const e of KNOWLEDGE_EDGES) {
        if (e.kind !== 'bridge') continue;
        const pa = getScreenOf(e.a);
        const pb = getScreenOf(e.b);
        if (!pa || !pb) continue;
        ctx.moveTo(pa.x, pa.y);
        ctx.lineTo(pb.x, pb.y);
      }
      ctx.lineWidth = 0.65;
      ctx.strokeStyle = rgba('#B9CEFF', lerp(0.13, 0.035, detailMix));
      ctx.stroke();
      ctx.restore();
    }

    function linkGeometry(aId: string, bId: string) {
      const pa = state.masterScreen.get(aId);
      const pb = state.masterScreen.get(bId);
      if (!pa || !pb) return null;
      const mx = (pa.x + pb.x) / 2;
      const my = (pa.y + pb.y) / 2;
      const dx = pb.x - pa.x;
      const dy = pb.y - pa.y;
      const dist = Math.hypot(dx, dy) || 1;
      const centerX = state.originX + state.panX;
      const centerY = state.originY + state.panY;
      const rx = mx - centerX;
      const ry = my - centerY;
      const rLen = Math.hypot(rx, ry) || 1;
      const isSpoke = aId === 'project' || bId === 'project';
      let bend = Math.min(30, dist * 0.15);
      let nx = -ry / rLen;
      let ny = rx / rLen;
      if (isSpoke) {
        nx = -dy / dist;
        ny = dx / dist;
        bend = dist * 0.06;
      }
      return { pa, pb, pc: { x: mx + nx * bend, y: my + ny * bend } };
    }

    function drawMainLinks(time: number) {
      const detailMix = state.detailMix;
      const activeRel = new Set<number>();
      if (state.detailId) {
        for (const rel of LINK_ADJ.get(state.detailId) || []) activeRel.add(rel.index);
      }

      ctx.save();
      MAIN_LINKS.forEach(([aId, bId, label], index) => {
        const geo = linkGeometry(aId, bId);
        if (!geo) return;
        const { pa, pb, pc } = geo;
        const defA = TYPE_DEFS[aId as MasterType];
        const defB = TYPE_DEFS[bId as MasterType];
        const isActive = activeRel.has(index) && detailMix > 0.01;
        const ambientAlpha = lerp(0.16, 0.04, detailMix);
        const alpha = isActive ? lerp(ambientAlpha, 0.78, detailMix) : ambientAlpha;

        ctx.beginPath();
        ctx.moveTo(pa.x, pa.y);
        ctx.quadraticCurveTo(pc.x, pc.y, pb.x, pb.y);
        const grad = ctx.createLinearGradient(pa.x, pa.y, pb.x, pb.y);
        grad.addColorStop(0, rgba(defA.color, alpha * (isActive ? 0.85 : 0.75)));
        grad.addColorStop(0.5, rgba('#DCE6FF', alpha * 0.9));
        grad.addColorStop(1, rgba(defB.color, alpha * (isActive ? 0.85 : 0.75)));
        ctx.strokeStyle = grad;
        ctx.lineWidth = isActive ? 1.25 : 0.9;
        ctx.stroke();

        const pulses = isActive ? 2 : 1;
        for (let k = 0; k < pulses; k += 1) {
          const speed = isActive ? 0.00022 : 0.00009;
          const t = state.reducedMotion
            ? (k + 1) / (pulses + 1)
            : (time * speed + index * 0.137 + k / pulses) % 1;
          const pt = quadraticPoint(pa, pc, pb, t);
          const tail = quadraticPoint(pa, pc, pb, Math.max(0, t - 0.09));
          const lg = ctx.createLinearGradient(tail.x, tail.y, pt.x, pt.y);
          const glowA = isActive ? 0.95 * detailMix + 0.2 : 0.52;
          lg.addColorStop(0, rgba(defB.color, 0));
          lg.addColorStop(1, rgba(mixHex(defB.color, '#FFFFFF', 0.45), glowA));
          ctx.beginPath();
          ctx.moveTo(tail.x, tail.y);
          ctx.lineTo(pt.x, pt.y);
          ctx.strokeStyle = lg;
          ctx.lineWidth = isActive ? 1.5 : 1.1;
          ctx.lineCap = 'round';
          ctx.stroke();

          ctx.beginPath();
          ctx.arc(pt.x, pt.y, isActive ? 1.8 : 1.2, 0, Math.PI * 2);
          ctx.fillStyle = rgba('#F4F7FF', isActive ? 0.95 * detailMix : 0.6);
          ctx.fill();
        }

        if (isActive && detailMix > 0.3 && !state.compact) {
          const mid = quadraticPoint(pa, pc, pb, 0.5);
          ctx.save();
          ctx.globalAlpha = ((detailMix - 0.3) / 0.7) * 0.92;
          ctx.font = '500 10px "PingFang SC", "Microsoft YaHei", sans-serif';
          ctx.textAlign = 'center';
          ctx.textBaseline = 'middle';
          ctx.shadowColor = 'rgba(2, 5, 16, 0.96)';
          ctx.shadowBlur = 7;
          ctx.fillStyle = '#D9E5FF';
          ctx.fillText(label, mid.x, mid.y);
          ctx.restore();
        }
      });
      ctx.restore();
    }

    function drawSatellites(time: number) {
      ctx.save();
      ctx.globalCompositeOperation = 'lighter';
      const detailId = state.detailId;
      const detailMix = state.detailMix;

      for (const s of SATELLITES) {
        const p = state.satScreen.get(s.id);
        if (!p) continue;
        const isChildOfDetail = Boolean(detailId && s.parent.id === detailId);
        const twinkle = state.reducedMotion ? 1 : 0.82 + Math.sin(time * 0.0016 + s.phase) * 0.18;
        let alpha = s.alpha * twinkle;
        if (detailId) {
          if (detailId === 'project') alpha *= 1.1;
          else if (isChildOfDetail) alpha = lerp(alpha, Math.min(1, alpha * 1.45), detailMix);
          else alpha = lerp(alpha, alpha * 0.36, detailMix);
        }

        let boost = 0;
        if (state.pointerIn) {
          const md = Math.hypot(p.x - state.pointerX, p.y - state.pointerY);
          if (md < 105) {
            const f = 1 - md / 105;
            boost = f * f * 0.85;
          }
        }

        const depthScale = 1 + p.z / 900;
        const r = s.coreR * depthScale * (isChildOfDetail ? lerp(1, 1.2, detailMix) : 1) * (1 + boost * 0.35);
        const spriteR = Math.max(2.6, r * 4.6) * state.worldScale;
        ctx.globalAlpha = clamp(alpha * 0.85 + boost, 0, 1);
        ctx.drawImage(NODE_SPRITES[s.type], p.x - spriteR, p.y - spriteR, spriteR * 2, spriteR * 2);
      }
      ctx.restore();

      // 聚焦维度：精选最多 4 个不重叠且避让文字的代表性编号
      if (detailId && detailId !== 'project' && detailMix > 0.25 && !state.compact) {
        const detailMaster = masterById.get(detailId);
        const mp = state.masterScreen.get(detailId);
        if (!detailMaster || !mp) return;
        const def = detailMaster.def;
        const relLabelPts = [];
        for (const rel of LINK_ADJ.get(detailId) || []) {
          const geo = linkGeometry(detailId, rel.other);
          if (geo) relLabelPts.push(quadraticPoint(geo.pa, geo.pc, geo.pb, 0.5));
        }
        const sorted = detailMaster.satellites
          .map((s) => ({ s, p: state.satScreen.get(s.id) }))
          .filter((x): x is { s: KnowledgeNode; p: ScreenPoint } => x.p !== undefined && x.p.z > -30)
          .sort((a, b) => Math.hypot(a.p.x - mp.x, a.p.y - mp.y) - Math.hypot(b.p.x - mp.x, b.p.y - mp.y));

        const chosen: Array<{ code: string; p: ScreenPoint; lx: number; ly: number }> = [];
        for (const item of sorted) {
          if (chosen.length >= 4) break;
          const lx = item.p.x + 12;
          const ly = item.p.y - 9;
          if (Math.hypot(lx - mp.x, ly - (mp.y + 30)) < 52) continue;
          if (!relLabelPts.every((pt) => Math.hypot(pt.x - (lx + 14), pt.y - ly) > 56)) continue;
          if (!chosen.every((c) => Math.hypot(c.lx - lx, c.ly - ly) >= 44)) continue;
          chosen.push({ code: item.s.code, p: item.p, lx, ly });
        }

        ctx.save();
        ctx.globalAlpha = ((detailMix - 0.25) / 0.75) * 0.78;
        ctx.font = '500 8.5px "JetBrains Mono", monospace';
        ctx.textAlign = 'left';
        ctx.textBaseline = 'middle';
        for (const { code, p, lx, ly } of chosen) {
          const bx = lx + 15;
          const bg = ctx.createRadialGradient(bx, ly, 2, bx, ly, 24);
          bg.addColorStop(0, 'rgba(4, 8, 20, 0.72)');
          bg.addColorStop(1, 'rgba(4, 8, 20, 0)');
          ctx.fillStyle = bg;
          ctx.beginPath();
          ctx.arc(bx, ly, 24, 0, Math.PI * 2);
          ctx.fill();

          ctx.strokeStyle = rgba(def.color, 0.34);
          ctx.lineWidth = 0.6;
          ctx.beginPath();
          ctx.moveTo(p.x + 3, p.y - 3);
          ctx.lineTo(lx - 3, ly + 1);
          ctx.stroke();

          ctx.fillStyle = mixHex(def.color, '#FFFFFF', 0.48);
          ctx.fillText(code, lx, ly);
        }
        ctx.restore();
      }
    }

    function drawMasterNode(m: MasterNode, time: number) {
      const p = state.masterScreen.get(m.id);
      if (!p) return;
      const def = m.def;
      const glow = state.focusGlow.get(m.id) || 0;
      const detailMix = state.detailMix;
      const isFocus = state.detailId === m.id;
      const isNeighbor = state.detailId ? (LINK_ADJ.get(state.detailId) || []).some((r) => r.other === m.id) : false;

      let dimFactor = 1;
      if (detailMix > 0.001 && state.detailId !== 'project') {
        if (isFocus) dimFactor = 1.1;
        else if (isNeighbor) dimFactor = 1.02;
        else dimFactor = lerp(1, 0.52, detailMix);
      }

      const breath = state.reducedMotion ? 1 : 1 + Math.sin(time * 0.0011 + m.phase) * 0.03;
      const scale = state.worldScale * state.zoom * p.persp;
      const depthAlpha = clamp(0.9 + p.z / 1200, 0.76, 1.05);

      // 外层柔光晕：悬停时放大，但位置不变
      const haloR = def.haloR * scale * breath * (1 + glow * 0.52);
      ctx.save();
      ctx.globalCompositeOperation = 'lighter';
      ctx.globalAlpha = clamp(dimFactor * 0.82 * depthAlpha * (1 + glow * 0.2), 0.3, 1);
      ctx.drawImage(HALO_SPRITES[m.type], p.x - haloR, p.y - haloR, haloR * 2, haloR * 2);
      ctx.restore();

      // 锐利星核
      const coreDrawR = (m.type === 'project' ? 82 : 48) * scale * (1 + glow * 0.72);
      ctx.save();
      ctx.globalCompositeOperation = 'lighter';
      ctx.globalAlpha = clamp(dimFactor, 0.45, 1);
      ctx.drawImage(CORE_SPRITES[m.type], p.x - coreDrawR, p.y - coreDrawR, coreDrawR * 2, coreDrawR * 2);
      ctx.restore();

      // 暖白恒星内核
      const hotR = (m.type === 'project' ? 4.4 : 3.0) * scale * (1 + glow * 0.58);
      ctx.save();
      ctx.globalCompositeOperation = 'lighter';
      const hg = ctx.createRadialGradient(p.x, p.y, 0, p.x, p.y, hotR);
      hg.addColorStop(0, 'rgba(255, 250, 240, 1)');
      hg.addColorStop(0.45, rgba(mixHex(def.color, '#FFF4E0', 0.6), 0.88));
      hg.addColorStop(1, rgba(def.color, 0));
      ctx.fillStyle = hg;
      ctx.beginPath();
      ctx.arc(p.x, p.y, hotR, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();

      // 聚焦细环（仅悬停/选中时出现）
      if (glow > 0.03) {
        const r1 = m.type === 'project' ? 24 : 17 + glow * 2;
        ctx.save();
        ctx.strokeStyle = rgba(def.color, glow * 0.46);
        ctx.lineWidth = 0.85;
        ctx.beginPath();
        ctx.arc(p.x, p.y, r1, 0, Math.PI * 2);
        ctx.stroke();

        const rot = state.reducedMotion ? 0 : time * 0.00035;
        ctx.strokeStyle = rgba('#FFFFFF', glow * 0.42);
        ctx.lineWidth = 0.9;
        ctx.beginPath();
        ctx.arc(p.x, p.y, r1 + 6, rot, rot + 0.85);
        ctx.stroke();
        ctx.beginPath();
        ctx.arc(p.x, p.y, r1 + 6, rot + Math.PI, rot + Math.PI + 0.85);
        ctx.stroke();
        ctx.restore();
      }
    }

    function drawMasterLabels() {
      const detailMix = state.detailMix;
      const cx = state.originX + state.panX;
      const cy = state.originY + state.panY;

      const items = MASTERS.map((m) => {
        const p = state.masterScreen.get(m.id)!;
        const def = m.def;
        const isDetail = state.detailId === m.id;
        const isNeighbor = state.detailId ? (LINK_ADJ.get(state.detailId) || []).some((r) => r.other === m.id) : false;

        let alpha = m.type === 'project' ? 0.96 : 0.88;
        if (detailMix > 0.001) {
          if (isDetail || state.detailId === 'project') alpha = lerp(alpha, 1, detailMix);
          else if (isNeighbor) alpha = lerp(alpha, 0.95, detailMix);
          else alpha = lerp(alpha, 0.26, detailMix);
        }

        let lx = p.x;
        let ly = p.y;
        let align: CanvasTextAlign = 'center';
        if (m.type === 'project') {
          ly = p.y + (state.compact ? 24 : 30);
        } else {
          const dx = p.x - cx;
          const dy = p.y - cy;
          const len = Math.hypot(dx, dy) || 1;
          const offset = (state.compact ? 17 : 25) + (state.worldScale - 1) * 10;
          lx = p.x + (dx / len) * offset * 0.75;
          ly = p.y + (dy / len) * offset;
          if (Math.abs(dx / len) > 0.86) {
            align = dx > 0 ? 'left' : 'right';
            lx = p.x + (dx > 0 ? 1 : -1) * (offset * 0.82);
            ly = p.y + (dy / len) * 12;
          }
        }
        return { m, def, isDetail, alpha, lx, ly, align, halfW: align === 'center' ? 26 : 48 };
      });

      for (let pass = 0; pass < 2; pass += 1) {
        for (let i = 0; i < items.length; i += 1) {
          for (let j = i + 1; j < items.length; j += 1) {
            const a = items[i];
            const b = items[j];
            if (Math.abs(a.ly - b.ly) < 31 && Math.abs(a.lx - b.lx) < a.halfW + b.halfW) {
              const push = (31 - Math.abs(a.ly - b.ly)) * 0.5;
              if (a.ly <= b.ly) { a.ly -= push; b.ly += push; } else { a.ly += push; b.ly -= push; }
            }
          }
        }
      }

      for (const item of items) {
        const { m, def, isDetail, alpha, align } = item;
        let lx = item.lx;
        const ly = item.ly;
        if (align === 'center') lx = clamp(lx, 36, state.width - 36);
        else if (align === 'left') lx = clamp(lx, 8, state.width - 76);
        else lx = clamp(lx, 76, state.width - 8);

        // 标签深空暗影底，局部压暗星点保证可读
        const labelCenterX = align === 'center' ? lx : align === 'left' ? lx + 26 : lx - 26;
        const labelCenterY = ly + 6;
        ctx.save();
        ctx.globalAlpha = m.type === 'project' ? 0.55 : alpha * 0.55;
        const shade = ctx.createRadialGradient(labelCenterX, labelCenterY, 2, labelCenterX, labelCenterY, 38);
        shade.addColorStop(0, 'rgba(4, 8, 20, 0.85)');
        shade.addColorStop(0.55, 'rgba(4, 8, 20, 0.45)');
        shade.addColorStop(1, 'rgba(4, 8, 20, 0)');
        ctx.fillStyle = shade;
        ctx.fillRect(labelCenterX - 40, labelCenterY - 40, 80, 80);
        ctx.restore();

        ctx.save();
        ctx.globalAlpha = alpha;
        ctx.textAlign = align;
        ctx.textBaseline = 'middle';
        ctx.shadowColor = 'rgba(2, 5, 16, 0.98)';
        ctx.shadowBlur = 7;
        if ('letterSpacing' in ctx) ctx.letterSpacing = '0.5px';

        if (m.type === 'project') {
          ctx.font = `600 ${state.compact ? 12 : 13.5}px "PingFang SC", "Microsoft YaHei", sans-serif`;
          ctx.fillStyle = '#F4F8FF';
          ctx.fillText('项目认知', lx, ly);
          if ('letterSpacing' in ctx) ctx.letterSpacing = '1.4px';
          ctx.font = '500 8.5px "JetBrains Mono", monospace';
          ctx.fillStyle = rgba('#B4CAFF', 0.85);
          ctx.fillText('PROJECT CORE', lx, ly + 15);
        } else {
          const zhSize = state.compact ? 10.5 : isDetail ? 13 : 12;
          ctx.font = `${isDetail ? 600 : 500} ${zhSize}px "PingFang SC", "Microsoft YaHei", sans-serif`;
          ctx.fillStyle = isDetail ? '#FFFFFF' : '#E6EEFF';
          ctx.fillText(def.zh, lx, ly);
          if ('letterSpacing' in ctx) ctx.letterSpacing = '1.2px';
          ctx.font = '500 8px "JetBrains Mono", monospace';
          ctx.fillStyle = rgba(def.color, 0.95);
          ctx.fillText(def.label, lx, ly + 13.5);
        }
        ctx.restore();
      }
    }

    function drawKnowledgePulses(time: number) {
      if (state.reducedMotion) return;
      ctx.save();
      ctx.globalCompositeOperation = 'lighter';
      for (const p of KNOWLEDGE_PULSES) {
        const e = p.edge;
        const pa = getScreenOf(e.a);
        const pb = getScreenOf(e.b);
        if (!pa || !pb) continue;
        const isRelated = Boolean(state.detailId && (e.owner === state.detailId || state.detailId === 'project'));
        const alpha = lerp(0.42, isRelated ? 0.92 : 0.1, state.detailMix);
        const t = (time * 0.001 * p.speed * (isRelated ? 1.8 : 1) + p.offset) % 1;
        const x = pa.x + (pb.x - pa.x) * t;
        const y = pa.y + (pb.y - pa.y) * t;
        if (!Number.isFinite(x) || !Number.isFinite(y)) continue;
        const r = e.kind === 'bridge' ? 6.5 : 5;
        const g = ctx.createRadialGradient(x, y, 0, x, y, r);
        const col = TYPE_DEFS[e.a.type || 'project'].color;
        g.addColorStop(0, rgba('#FFFFFF', alpha));
        g.addColorStop(0.4, rgba(col, alpha * 0.5));
        g.addColorStop(1, rgba(col, 0));
        ctx.fillStyle = g;
        ctx.beginPath();
        ctx.arc(x, y, r, 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.restore();
    }

    function drawForegroundHaze(time: number) {
      ctx.save();
      ctx.globalCompositeOperation = 'lighter';
      const drift = state.reducedMotion ? 0 : Math.sin(time * 0.00005) * 30;
      const x = state.originX + state.width * 0.22 + drift + state.parallaxX * 1.8;
      const y = state.originY - state.height * 0.16 + state.parallaxY * 1.6;
      drawRotatedSprite(NEBULA_COOL, x, y, state.width * 0.72, time * 0.000002, 0.11);

      for (const b of state.bokeh) {
        const driftX = state.reducedMotion ? 0 : time * 0.001 * b.driftX;
        const driftY = state.reducedMotion ? 0 : time * 0.001 * b.driftY;
        const nx = ((b.nx + driftX) % 1 + 1) % 1;
        const ny = ((b.ny + driftY) % 1 + 1) % 1;
        const bx = nx * state.width + state.parallaxX * b.parallaxMul;
        const by = ny * state.height + state.parallaxY * b.parallaxMul;
        const shimmer = state.reducedMotion ? 1 : 0.85 + Math.sin(time * 0.0004 + b.phase) * 0.15;
        const a = b.alpha * shimmer;
        const r = b.r * (state.compact ? 0.7 : 1);
        const g = ctx.createRadialGradient(bx, by, 0, bx, by, r);
        g.addColorStop(0, rgba(b.color, a * 0.75));
        g.addColorStop(0.82, rgba(b.color, a * 0.9));
        g.addColorStop(0.95, rgba(b.color, a * 1.25));
        g.addColorStop(1, rgba(b.color, 0));
        ctx.fillStyle = g;
        ctx.beginPath();
        ctx.arc(bx, by, r, 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.restore();
    }

    function draw(time: number) {
      ctx.setTransform(state.dpr, 0, 0, state.dpr, 0, 0);
      ctx.clearRect(0, 0, state.width, state.height);

      computeWorldPositions(state.sceneTimeSec);
      for (const m of MASTERS) state.masterScreen.set(m.id, projectPoint(m.wx, m.wy, m.wz));
      for (const s of SATELLITES) state.satScreen.set(s.id, projectPoint(s.wx, s.wy, s.wz));

      drawNebula(time);
      drawStarField(time);
      drawOrbitGuides(time);
      drawSatelliteWeb();
      drawMainLinks(time);
      drawSatellites(time);
      drawKnowledgePulses(time);
      drawForegroundHaze(time);

      const sorted = [...MASTERS].sort((a, b) => state.masterScreen.get(a.id)!.z - state.masterScreen.get(b.id)!.z);
      for (const m of sorted) drawMasterNode(m, time);
      drawMasterLabels();
    }

    function syncCard() {
      const detailId = state.detailId;
      const nextId = detailId || null;
      if (nextId === renderedCardId) return;
      renderedCardId = nextId;
      if (detailId) {
        const def = TYPE_DEFS[detailId as MasterType];
        if (!def) return;
        const relCount = detailId === 'project' ? MASTERS.length - 1 : (LINK_ADJ.get(detailId) || []).length;
        const satCount = detailId === 'project' ? SATELLITES.length : masterById.get(detailId)!.satellites.length;
        const meta = detailId === 'project'
          ? `${MASTERS.length - 1} 大认知维度 · ${SATELLITES.length} 个知识节点 · ${MAIN_LINKS.length + KNOWLEDGE_EDGES.length} 条关联`
          : `${relCount} 组跨域关联 · ${satCount} 个知识节点 · 可追踪上下文`;
        setCard({ id: detailId, label: def.label, color: def.color, title: def.title, desc: def.desc, meta });
        setLiveText(`已聚焦${def.title}。${def.desc}`);
      } else {
        setCard(null);
        setLiveText('已返回全局星云视图。');
      }
    }

    function updateCamera(time: number, dt: number) {
      if (!state.hoveredId && !state.reducedMotion) {
        state.sceneTimeSec += dt;
      }
      const targetDetail = state.hoveredId || state.selectedId || null;
      if (targetDetail !== state.detailId) {
        state.detailId = targetDetail;
        syncCard();
      }

      const ease = state.reducedMotion ? 1 : 1 - Math.exp(-dt * 4.2);
      const glowEase = state.reducedMotion ? 1 : 1 - Math.exp(-dt * 6.5);

      const focusActive = Boolean(state.hoveredId || state.selectedId);
      if (!state.reducedMotion && !focusActive) {
        const targetRotY = Math.sin(time * 0.00006) * 0.09 + state.pointerNX * 0.065;
        const targetRotX = 0.04 + Math.sin(time * 0.000045) * 0.03 + state.pointerNY * 0.045;
        state.rotY = lerp(state.rotY, targetRotY, ease * 0.7);
        state.rotX = lerp(state.rotX, targetRotX, ease * 0.7);

        state.parallaxX = lerp(state.parallaxX, state.pointerNX * -14, ease * 0.6);
        state.parallaxY = lerp(state.parallaxY, state.pointerNY * -10, ease * 0.6);
      }

      const focusTarget = state.hoveredId || state.selectedId;
      for (const m of MASTERS) {
        const target = m.id === focusTarget ? 1 : 0;
        state.focusGlow.set(m.id, lerp(state.focusGlow.get(m.id) || 0, target, glowEase));
      }

      const targetMix = state.detailId ? 1 : 0;
      state.detailMix = lerp(state.detailMix, targetMix, ease);
    }

    function frame(time: number) {
      state.rafId = null;
      if (disposed) return;
      const dt = state.lastFrame ? Math.min(0.05, (time - state.lastFrame) / 1000) : 1 / 60;
      state.lastFrame = time;
      updateCamera(time, dt);
      draw(time);
      if (!state.reducedMotion && !disposed) {
        state.rafId = requestAnimationFrame(frame);
      }
    }

    function requestRender() {
      if (disposed) return;
      if (state.reducedMotion) {
        updateCamera(0, 1 / 60);
        draw(0);
        return;
      }
      if (state.rafId === null) {
        state.lastFrame = 0;
        state.rafId = requestAnimationFrame(frame);
      }
    }

    /* ── 交互：悬停 / 点击 / 键盘 ── */
    function hitTestMaster(sx: number, sy: number): MasterNode | null {
      let best: MasterNode | null = null;
      let bestDist = Infinity;
      for (const m of MASTERS) {
        const p = state.masterScreen.get(m.id);
        if (!p) continue;
        const isCurrentHover = m.id === state.hoveredId;
        const baseR = m.type === 'project' ? 30 : 23;
        const hitR = isCurrentHover ? baseR * 1.6 : Math.max(baseR, baseR * state.worldScale * p.persp);
        const d = Math.hypot(sx - p.x, sy - p.y);
        if (d <= hitR && (d < bestDist || isCurrentHover)) {
          if (isCurrentHover) return m;
          best = m;
          bestDist = d;
        }
      }
      return best;
    }

    function setHovered(id: string | null) {
      if (state.hoveredId === id) return;
      state.hoveredId = id;
      canvas.style.cursor = id ? 'pointer' : 'default';
      requestRender();
    }

    function clearAll() {
      state.hoveredId = null;
      state.selectedId = null;
      canvas.style.cursor = 'default';
      requestRender();
    }

    function pointerPos(event: PointerEvent | MouseEvent) {
      const rect = canvas.getBoundingClientRect();
      return { x: event.clientX - rect.left, y: event.clientY - rect.top };
    }

    const onPointerMove = (event: PointerEvent) => {
      if (event.pointerType === 'touch') return;
      const pos = pointerPos(event);
      state.pointerX = pos.x;
      state.pointerY = pos.y;
      state.pointerIn = true;
      state.pointerNX = (pos.x / state.width - 0.5) * 2;
      state.pointerNY = (pos.y / state.height - 0.5) * 2;

      const hit = hitTestMaster(pos.x, pos.y);
      if (hit) {
        if (hoverLeaveTimer) { clearTimeout(hoverLeaveTimer); hoverLeaveTimer = null; }
        setHovered(hit.id);
      } else if (state.hoveredId && !hoverLeaveTimer) {
        hoverLeaveTimer = setTimeout(() => {
          hoverLeaveTimer = null;
          setHovered(null);
        }, 140);
      }
    };

    const onPointerLeave = () => {
      if (hoverLeaveTimer) { clearTimeout(hoverLeaveTimer); hoverLeaveTimer = null; }
      state.pointerIn = false;
      state.pointerX = -9999;
      state.pointerY = -9999;
      state.pointerNX = 0;
      state.pointerNY = 0;
      setHovered(null);
    };

    const onClick = (event: MouseEvent) => {
      const pos = pointerPos(event);
      const hit = hitTestMaster(pos.x, pos.y);
      if (hit) {
        if (state.selectedId === hit.id) clearAll();
        else {
          state.selectedId = hit.id;
          requestRender();
        }
      } else {
        clearAll();
      }
    };

    const onKeyDown = (event: KeyboardEvent) => {
      if (['ArrowRight', 'ArrowDown', 'ArrowLeft', 'ArrowUp'].includes(event.key)) {
        event.preventDefault();
        const dir = event.key === 'ArrowRight' || event.key === 'ArrowDown' ? 1 : -1;
        const list = MASTERS.map((m) => m.id);
        const curId = state.hoveredId || state.selectedId || 'project';
        const idx = list.indexOf(curId);
        const next = list[(idx + dir + list.length) % list.length];
        state.hoveredId = next;
        requestRender();
      } else if (event.key === 'Enter' || event.key === ' ') {
        const target = state.hoveredId || state.selectedId;
        if (target) {
          event.preventDefault();
          state.selectedId = target;
          state.hoveredId = null;
          requestRender();
        }
      } else if (event.key === 'Escape') {
        event.preventDefault();
        clearAll();
      }
    };

    const onReducedMotionChange = () => {
      state.reducedMotion = reducedMotionQuery.matches;
      if (state.rafId !== null) cancelAnimationFrame(state.rafId);
      state.rafId = null;
      requestRender();
    };

    canvas.addEventListener('pointermove', onPointerMove);
    canvas.addEventListener('pointerleave', onPointerLeave);
    canvas.addEventListener('click', onClick);
    stage.addEventListener('keydown', onKeyDown);
    reducedMotionQuery.addEventListener?.('change', onReducedMotionChange);

    const ro = new ResizeObserver(() => {
      setupCanvas();
      requestRender();
    });
    ro.observe(stage);

    setupCanvas();
    requestRender();

    return () => {
      disposed = true;
      if (state.rafId !== null) cancelAnimationFrame(state.rafId);
      if (hoverLeaveTimer) clearTimeout(hoverLeaveTimer);
      ro.disconnect();
      canvas.removeEventListener('pointermove', onPointerMove);
      canvas.removeEventListener('pointerleave', onPointerLeave);
      canvas.removeEventListener('click', onClick);
      stage.removeEventListener('keydown', onKeyDown);
      reducedMotionQuery.removeEventListener?.('change', onReducedMotionChange);
    };
  }, []);

  return (
    <section className="rr-brand-panel" aria-label="ReqRadar Project Cognition">
      <header className="rr-brand-header">
        <div className="rr-brand">
          <svg className="rr-brand-logo" viewBox="0 0 32 32" fill="none" aria-hidden="true">
            <defs>
              <linearGradient id="rrLoginLogoGrad" x1="4" y1="4" x2="28" y2="28" gradientUnits="userSpaceOnUse">
                <stop stopColor="#C7D6FF" />
                <stop offset="0.55" stopColor="#7C9DFF" />
                <stop offset="1" stopColor="#5EEAD4" />
              </linearGradient>
            </defs>
            <circle cx="16" cy="16" r="12.5" stroke="url(#rrLoginLogoGrad)" strokeWidth="1.3" opacity="0.72" />
            <circle cx="16" cy="16" r="8" stroke="url(#rrLoginLogoGrad)" strokeWidth="1.1" opacity="0.4" />
            <path d="M16 16L24.6 9.8" stroke="#B9D7FF" strokeWidth="1.4" strokeLinecap="round" />
            <path d="M16 10.2A5.8 5.8 0 0 1 21.8 16" stroke="#5EEAD4" strokeWidth="1.5" strokeLinecap="round" />
            <circle cx="16" cy="16" r="2.1" fill="#F2F6FF" />
            <circle cx="24.6" cy="9.8" r="1.3" fill="#5EEAD4" />
          </svg>
          <span className="rr-brand-name">ReqRadar</span>
        </div>
      </header>

      <div className="rr-intro">
        <div className="rr-intro-eyebrow">Project Cognition System</div>
        <p className="rr-intro-title" style={{ margin: 0 }}>
          让项目拥有
          <br />
          <span className="rr-intro-accent">持续演进的认知</span>
        </p>
      </div>

      <div
        ref={stageRef}
        className="rr-nebula-stage"
        tabIndex={0}
        role="application"
        aria-label="项目认知星云。悬停主星查看维度，点击展开关联网络；方向键切换，回车选择，Esc 返回全局。"
      >
        <canvas ref={canvasRef} className="rr-nebula-canvas" aria-hidden="true" />
      </div>

      <aside
        className={`rr-nebula-info-card${card ? ' visible' : ''}`}
        aria-live="polite"
        style={{ '--type-color': card?.color ?? '#9fb2e6' } as CSSProperties}
      >
        {card && (
          <>
            <div className="rr-ic-top">
              <span className="rr-ic-dot" />
              <span>{card.label} · PROJECT COGNITION</span>
            </div>
            <h3 className="rr-ic-title">{card.title}</h3>
            <p className="rr-ic-desc">{card.desc}</p>
            <div className="rr-ic-meta">{card.meta}</div>
          </>
        )}
      </aside>

      <div className="sr-only" aria-live="polite">{liveText}</div>
    </section>
  );
}
