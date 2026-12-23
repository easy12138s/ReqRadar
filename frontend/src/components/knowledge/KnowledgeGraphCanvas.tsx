import { useCallback, useMemo, useRef } from 'react';
import type { EChartsCoreOption, EChartsType } from 'echarts/core';
import { LocateFixed } from 'lucide-react';
import EChart from './EChart';
import type { KnowledgeEntry, KnowledgeGraphEdge } from '@/types/knowledge';
import { freshnessConfig, knowledgeTypeConfig } from '@/constants/statusMappings';
import { getEdgeTypeColor, getEdgeTypeLabel, getKnowledgeTypeLabel } from '@/utils/knowledgeFormat';

interface KnowledgeGraphCanvasProps {
  nodes: KnowledgeEntry[];
  edges: KnowledgeGraphEdge[];
  height?: number;
  onSelectNode: (nodeId: string) => void;
}

const EDGE_PALETTE = [
  '#9CA3AF',
  '#7C3AED',
  '#2563EB',
  '#16A34A',
  '#CA8A04',
  '#DC2626',
  '#0891B2',
  '#EA580C',
  '#4F46E5',
  '#059669',
  '#D97706',
  '#9333EA',
];

const NODE_SIZE: Record<string, number> = {
  Requirement: 26,
  ProjectProfile: 26,
  ModuleProfile: 20,
  Risk: 18,
  Constraint: 17,
  Decision: 17,
};

function forceParams(n: number) {
  if (n <= 80) return { repulsion: 210, edgeLength: [70, 150], gravity: 0.08 };
  if (n <= 200) return { repulsion: 150, edgeLength: [55, 125], gravity: 0.07 };
  if (n <= 500) return { repulsion: 105, edgeLength: [40, 105], gravity: 0.06 };
  return { repulsion: 75, edgeLength: [30, 85], gravity: 0.05 };
}

function escapeHtml(value: string): string {
  return value
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

export default function KnowledgeGraphCanvas({
  nodes,
  edges,
  height = 560,
  onSelectNode,
}: KnowledgeGraphCanvasProps) {
  const chartRef = useRef<EChartsType | null>(null);

  const handleReady = useCallback((chart: EChartsType) => {
    chartRef.current = chart;
  }, []);

  const handleClick = useCallback(
    (params: unknown) => {
      const p = params as { dataType?: string; data?: { id?: string } };
      if (p?.dataType === 'node' && p.data?.id) {
        onSelectNode(p.data.id);
      }
    },
    [onSelectNode],
  );

  const option = useMemo<EChartsCoreOption>(() => {
    const presentTypes = Array.from(new Set(nodes.map((n) => n.knowledge_type)));
    const categories = presentTypes.map((type) => ({ name: getKnowledgeTypeLabel(type) }));
    const categoryIndex = new Map(presentTypes.map((type, index) => [type, index]));

    const edgeTypes = Array.from(new Set(edges.map((e) => e.edge_type))).sort();
    const edgeColor = new Map(
      edgeTypes.map((type, index) => [
        type,
        getEdgeTypeColor(type) !== '#9CA3AF'
          ? getEdgeTypeColor(type)
          : EDGE_PALETTE[index % EDGE_PALETTE.length],
      ]),
    );

    const degree = new Map<string, number>();
    for (const edge of edges) {
      degree.set(edge.source, (degree.get(edge.source) ?? 0) + 1);
      degree.set(edge.target, (degree.get(edge.target) ?? 0) + 1);
    }

    const nodeSet = new Set(nodes.map((n) => n.knowledge_id));
    const validEdges = edges.filter((e) => nodeSet.has(e.source) && nodeSet.has(e.target));

    const n = nodes.length;
    const force = forceParams(n);
    // 节点较少时直接展示标题；大图隐藏常驻标签避免相互覆盖，悬停/点击时仍显示名称与提示
    const showLabel = n <= 60;
    const glow = n <= 200;
    const layoutAnimation = n <= 150;

    return {
      tooltip: {
        confine: true,
        backgroundColor: '#FFFFFF',
        borderColor: '#E2E2E2',
        borderWidth: 1,
        textStyle: { color: '#111111', fontSize: 12 },
        extraCssText: 'box-shadow: 0 4px 16px rgba(0,0,0,0.08); border-radius: 8px; max-width: 320px; white-space: normal;',
        formatter: (p: unknown) => {
          const param = p as {
            dataType?: string;
            data?: {
              raw?: KnowledgeEntry | KnowledgeGraphEdge;
            };
          };
          if (param.dataType === 'edge') {
            const edge = param.data?.raw as KnowledgeGraphEdge | undefined;
            if (!edge) return '';
            return `<b>${escapeHtml(getEdgeTypeLabel(edge.edge_type))}</b><br/>${escapeHtml(edge.edge_type)}`;
          }
          const node = param.data?.raw as KnowledgeEntry | undefined;
          if (!node) return '';
          const freshCfg = freshnessConfig[node.freshness] ?? freshnessConfig.active;
          const lines = [
            `<b>${escapeHtml(node.topic)}</b>`,
            `${escapeHtml(getKnowledgeTypeLabel(node.knowledge_type))} · ${escapeHtml(freshCfg.label)}${node.status === 'approved' ? '' : ` · ${escapeHtml(node.status ?? '')}`}`,
            node.requirement_key ? `需求主键：${escapeHtml(node.requirement_key)}` : '',
            `向量：${node.vector_ready ? '就绪' : '未生成'}`,
            node.content_preview
              ? `<div style="margin-top:6px;color:#888;max-height:4.5em;overflow:hidden;">${escapeHtml(node.content_preview)}</div>`
              : '',
          ];
          return lines.filter(Boolean).join('<br/>');
        },
      },
      series: [
        {
          type: 'graph',
          layout: 'force',
          roam: true,
          zoom: 1,
          scaleLimit: { min: 0.2, max: 5 },
          draggable: true,
          categories,
          force: {
            ...force,
            layoutAnimation,
            friction: 0.2,
          },
          edgeSymbol: ['none', 'arrow'],
          edgeSymbolSize: 5,
          label: {
            show: showLabel,
            color: '#333333',
            fontSize: 11,
            position: 'right',
            distance: 3,
            formatter: (p: unknown) => {
              const param = p as { data?: { raw?: KnowledgeEntry } };
              const title = param.data?.raw?.topic ?? '';
              return title.length > 12 ? `${title.slice(0, 12)}…` : title;
            },
          },
          emphasis: {
            focus: 'adjacency',
            lineStyle: { width: 2 },
            label: { show: true },
          },
          data: nodes.map((node) => {
            const color = knowledgeTypeConfig[node.knowledge_type]?.color ?? '#6B7280';
            const deg = degree.get(node.knowledge_id) ?? 0;
            const base = NODE_SIZE[node.knowledge_type] ?? 14;
            const size = base + Math.min(deg * 2.5, 10);
            return {
              id: node.knowledge_id,
              name: node.topic,
              category: categoryIndex.get(node.knowledge_type) ?? 0,
              symbolSize: size,
              itemStyle: {
                color,
                borderColor: '#FFFFFF',
                borderWidth: 1.5,
                shadowBlur: glow ? 6 : 0,
                shadowColor: `${color}66`,
              },
              raw: node,
            };
          }),
          links: validEdges.map((edge, index) => ({
            source: edge.source,
            target: edge.target,
            lineStyle: {
              color: edgeColor.get(edge.edge_type) ?? '#9CA3AF',
              width: 1.2,
              curveness: 0.08,
              opacity: 0.75,
            },
            raw: edge,
            key: `${edge.source}-${edge.target}-${edge.edge_type}-${index}`,
          })),
        },
      ],
    };
  }, [nodes, edges]);

  const resetView = () => {
    const chart = chartRef.current;
    if (!chart || chart.isDisposed()) return;
    chart.setOption({ series: [{ zoom: 1, center: ['50%', '50%'] }] });
  };

  return (
    <div
      style={{
        position: 'relative',
        background: 'var(--color-surface)',
        border: '1px solid var(--color-border)',
        borderRadius: 'var(--radius-lg)',
        overflow: 'hidden',
      }}
    >
      <EChart
        option={option}
        height={height}
        onReady={handleReady}
        onClick={handleClick}
        ariaLabel="项目知识图谱"
      />
      <button
        type="button"
        onClick={resetView}
        title="重置视图（缩放与平移复位）"
        style={{
          position: 'absolute',
          top: 12,
          right: 12,
          display: 'inline-flex',
          alignItems: 'center',
          gap: 5,
          height: 28,
          padding: '0 10px',
          fontSize: 'var(--text-xs)',
          color: 'var(--color-text-secondary)',
          background: 'rgba(255,255,255,0.92)',
          border: '1px solid var(--color-border)',
          borderRadius: 'var(--radius-sm)',
          cursor: 'pointer',
          backdropFilter: 'blur(4px)',
        }}
      >
        <LocateFixed size={13} />
        重置视图
      </button>
      <div
        style={{
          position: 'absolute',
          left: 14,
          bottom: 12,
          fontSize: 'var(--text-xs)',
          color: 'var(--color-text-tertiary)',
          background: 'rgba(255,255,255,0.9)',
          border: '1px solid var(--color-border-light)',
          borderRadius: 6,
          padding: '4px 8px',
          pointerEvents: 'none',
        }}
      >
        {nodes.length > 60 ? '节点较多：悬停查看名称 · ' : ''}滚轮缩放 · 拖拽平移 · 点击节点查看详情
      </div>
    </div>
  );
}
