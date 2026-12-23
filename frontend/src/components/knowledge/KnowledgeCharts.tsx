import { useMemo } from 'react';
import type { EChartsCoreOption } from 'echarts/core';
import EChart from './EChart';

export interface ChartDatum {
  name: string;
  value: number;
  color?: string;
}

const AXIS_TEXT = '#888888';
const SPLIT_LINE = '#F0F0F0';
const TOOLTIP_BG = '#FFFFFF';
const TOOLTIP_BORDER = '#E2E2E2';
const TEXT_PRIMARY = '#111111';
const DEFAULT_COLORS = ['#7C3AED', '#2563EB', '#16A34A', '#CA8A04', '#DC2626', '#0891B2', '#EA580C', '#9333EA'];

function tooltipBase() {
  return {
    backgroundColor: TOOLTIP_BG,
    borderColor: TOOLTIP_BORDER,
    borderWidth: 1,
    textStyle: { color: TEXT_PRIMARY, fontSize: 12 },
    extraCssText: 'box-shadow: 0 4px 16px rgba(0,0,0,0.08); border-radius: 8px;',
  };
}

export function ChartEmpty({ height = 240, text = '暂无数据' }: { height?: number; text?: string }) {
  return (
    <div
      style={{
        height,
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        color: 'var(--color-text-quaternary)',
        fontSize: 'var(--text-xs)',
      }}
    >
      {text}
    </div>
  );
}

export function DonutChart({
  data,
  height = 248,
  centerLabel,
}: {
  data: ChartDatum[];
  height?: number;
  centerLabel?: string;
}) {
  const total = data.reduce((sum, item) => sum + item.value, 0);
  const option = useMemo<EChartsCoreOption>(() => {
    return {
      color: data.map((d, i) => d.color ?? DEFAULT_COLORS[i % DEFAULT_COLORS.length]),
      tooltip: {
        ...tooltipBase(),
        trigger: 'item',
        formatter: '{b}<br/>{c} 条 ({d}%)',
      },
      legend: {
        type: 'scroll',
        bottom: 0,
        icon: 'circle',
        itemWidth: 8,
        itemHeight: 8,
        itemGap: 12,
        textStyle: { color: '#555555', fontSize: 11 },
        pageTextStyle: { color: AXIS_TEXT },
      },
      title: centerLabel
        ? {
            text: String(total),
            subtext: centerLabel,
            left: 'center',
            top: '34%',
            textStyle: { color: TEXT_PRIMARY, fontSize: 22, fontWeight: 600 },
            subtextStyle: { color: AXIS_TEXT, fontSize: 11 },
          }
        : undefined,
      series: [
        {
          type: 'pie',
          radius: ['48%', '70%'],
          center: ['50%', '43%'],
          avoidLabelOverlap: true,
          itemStyle: { borderRadius: 5, borderColor: '#FFFFFF', borderWidth: 2 },
          label: { show: false },
          emphasis: {
            scale: true,
            label: { show: false },
          },
          data: data.map((d) => ({ name: d.name, value: d.value })),
        },
      ],
    };
  }, [data, centerLabel, total]);

  if (total === 0) return <ChartEmpty height={height} />;
  return <EChart option={option} height={height} ariaLabel={centerLabel ? `${centerLabel}分布` : '分布图'} />;
}

export function HorizontalBarChart({
  data,
  height = 248,
  valueSuffix = '',
}: {
  data: ChartDatum[];
  height?: number;
  valueSuffix?: string;
}) {
  const option = useMemo<EChartsCoreOption>(() => {
    const ordered = [...data].slice(0, 10).reverse();
    return {
      tooltip: {
        ...tooltipBase(),
        trigger: 'axis',
        axisPointer: { type: 'shadow' },
        formatter: (params: unknown) => {
          const arr = Array.isArray(params) ? params : [params];
          const p = arr[0] as { name?: string; value?: number };
          return `${p.name ?? ''}<br/>${p.value ?? 0}${valueSuffix}`;
        },
      },
      grid: { left: 8, right: 24, top: 8, bottom: 8, containLabel: true },
      xAxis: {
        type: 'value',
        axisLabel: { color: AXIS_TEXT, fontSize: 10 },
        splitLine: { lineStyle: { color: SPLIT_LINE } },
        minInterval: 1,
      },
      yAxis: {
        type: 'category',
        data: ordered.map((d) => d.name),
        axisLabel: {
          color: '#555555',
          fontSize: 11,
          width: 110,
          overflow: 'truncate',
        },
        axisLine: { lineStyle: { color: SPLIT_LINE } },
        axisTick: { show: false },
      },
      series: [
        {
          type: 'bar',
          barMaxWidth: 16,
          showBackground: true,
          backgroundStyle: { color: '#F7F7F8', borderRadius: 4 },
          itemStyle: { borderRadius: [0, 4, 4, 0] },
          label: {
            show: true,
            position: 'right',
            color: '#555555',
            fontSize: 11,
            formatter: `{c}${valueSuffix}`,
          },
          data: ordered.map((d, i) => ({
            value: d.value,
            itemStyle: { color: d.color ?? DEFAULT_COLORS[i % DEFAULT_COLORS.length] },
          })),
        },
      ],
    };
  }, [data, valueSuffix]);

  if (data.length === 0) return <ChartEmpty height={height} />;
  return <EChart option={option} height={height} ariaLabel="分布柱状图" />;
}

export function VerticalBarChart({
  data,
  height = 248,
  valueSuffix = '',
}: {
  data: ChartDatum[];
  height?: number;
  valueSuffix?: string;
}) {
  const option = useMemo<EChartsCoreOption>(() => {
    return {
      tooltip: {
        ...tooltipBase(),
        trigger: 'axis',
        axisPointer: { type: 'shadow' },
        formatter: (params: unknown) => {
          const arr = Array.isArray(params) ? params : [params];
          const p = arr[0] as { name?: string; value?: number };
          return `${p.name ?? ''}<br/>${p.value ?? 0}${valueSuffix}`;
        },
      },
      grid: { left: 8, right: 12, top: 20, bottom: 8, containLabel: true },
      xAxis: {
        type: 'category',
        data: data.map((d) => d.name),
        axisLabel: { color: '#555555', fontSize: 11 },
        axisLine: { lineStyle: { color: SPLIT_LINE } },
        axisTick: { show: false },
      },
      yAxis: {
        type: 'value',
        axisLabel: { color: AXIS_TEXT, fontSize: 10 },
        splitLine: { lineStyle: { color: SPLIT_LINE } },
        minInterval: 1,
      },
      series: [
        {
          type: 'bar',
          barMaxWidth: 30,
          itemStyle: { borderRadius: [4, 4, 0, 0] },
          label: { show: true, position: 'top', color: '#555555', fontSize: 11 },
          data: data.map((d, i) => ({
            value: d.value,
            itemStyle: { color: d.color ?? DEFAULT_COLORS[i % DEFAULT_COLORS.length] },
          })),
        },
      ],
    };
  }, [data, valueSuffix]);

  if (data.length === 0) return <ChartEmpty height={height} />;
  return <EChart option={option} height={height} ariaLabel="分布柱状图" />;
}
