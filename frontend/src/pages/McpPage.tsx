import { useMemo, useState } from 'react';
import type { CSSProperties, ReactNode } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Empty, Input, Modal, Spin, Table, message } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import {
  Activity,
  AlertTriangle,
  Ban,
  CheckCircle2,
  Copy,
  Download,
  History,
  Plug,
  Plus,
  RefreshCw,
  RotateCw,
  Search,
} from 'lucide-react';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';
import StatusTag from '@/components/ui/StatusTag';
import PulseDot from '@/components/ui/PulseDot';
import EChart from '@/components/knowledge/EChart';
import {
  createMcpKey,
  getMcpAudit,
  getMcpConfig,
  getMcpMonitorOverview,
  getMcpMonitorRecent,
  getMcpMonitorSearchPerformance,
  getMcpTools,
  listMcpKeys,
  revokeMcpKey,
  rotateMcpKey,
} from '@/api/mcp';
import type {
  CreateMcpKeyResponse,
  McpAuditLog,
  McpKey,
  McpOverviewResponse,
  McpSearchPerformanceResponse,
  McpToolSpec,
} from '@/api/mcp';
import { listProjects } from '@/api/projects';
import { formatDateTime, formatTimeAgo } from '@/utils/format';

type TabId = 'monitor' | 'tools' | 'keys' | 'audit';
type WindowId = '1h' | '6h' | '24h';

const WINDOWS: { value: WindowId; label: string }[] = [
  { value: '1h', label: '最近 1 小时' },
  { value: '6h', label: '最近 6 小时' },
  { value: '24h', label: '最近 24 小时' },
];

const OUTCOME_FILTERS = [
  { value: 'all', label: '全部结果' },
  { value: 'success', label: '成功' },
  { value: 'degraded', label: '降级' },
  { value: 'error', label: '失败' },
];

const filterInputStyle: CSSProperties = {
  height: '32px',
  padding: '0 10px',
  fontSize: 'var(--text-sm)',
  color: 'var(--color-text-primary)',
  background: 'var(--color-surface)',
  border: '1px solid var(--color-border)',
  borderRadius: 'var(--radius-sm)',
  outline: 'none',
  minWidth: '150px',
};

const cardStyle: CSSProperties = {
  background: 'var(--color-surface)',
  border: '1px solid var(--color-border)',
  borderRadius: 'var(--radius-md)',
  padding: '16px 20px',
};

const monoStyle: CSSProperties = {
  fontFamily: 'var(--font-mono)',
  fontSize: 'var(--text-xs)',
  wordBreak: 'break-all',
};

function formatMs(value: number | null | undefined): string {
  if (value === null || value === undefined) return '-';
  if (value >= 1000) return `${(value / 1000).toFixed(2)} s`;
  return `${Math.round(value * 10) / 10} ms`;
}

function formatPercent(value: number | null | undefined): string {
  if (value === null || value === undefined) return '-';
  return `${value.toFixed(1)}%`;
}

function outcomeStatus(outcome?: string, success?: boolean): 'success' | 'degraded' | 'error' {
  if (outcome === 'degraded') return 'degraded';
  if (outcome === 'error' || success === false) return 'error';
  return 'success';
}

export default function McpPage() {
  const [activeTab, setActiveTab] = useState<TabId>('monitor');
  const { data: mcpConfig } = useQuery({
    queryKey: ['mcp-config'],
    queryFn: getMcpConfig,
    refetchInterval: 10000,
  });
  const mcpRunning = Boolean(mcpConfig?.mcp_running);
  const mcpKnown = mcpConfig !== undefined;

  return (
    <div>
      <PageHeader
        title="MCP 管理"
        subtitle="开发 Agent 接入、运行监控、工具目录、访问密钥与调用审计"
        back
        backTo="/settings"
        actions={
          <span style={{ display: 'inline-flex', alignItems: 'center', gap: '6px' }}>
            <PulseDot color={mcpRunning ? 'var(--state-success)' : 'var(--state-error)'} size={8} />
            <StatusTag
              color={mcpRunning ? 'var(--state-success)' : 'var(--state-error)'}
              bg={mcpRunning ? 'var(--state-success-bg)' : 'var(--state-error-bg)'}
              label={
                !mcpKnown
                  ? 'MCP 状态加载中'
                  : mcpRunning
                    ? 'MCP Server 运行中'
                    : 'MCP Server 未运行'
              }
              size="small"
            />
          </span>
        }
      />
      <TabBar active={activeTab} onChange={setActiveTab} />
      <div style={{ marginTop: '20px' }}>
        {activeTab === 'monitor' && <MonitorTab />}
        {activeTab === 'tools' && <ToolsTab />}
        {activeTab === 'keys' && <KeysTab />}
        {activeTab === 'audit' && <AuditTab />}
      </div>
    </div>
  );
}

function TabBar({ active, onChange }: { active: TabId; onChange: (id: TabId) => void }) {
  const tabs: { id: TabId; label: string; icon: ReactNode }[] = [
    { id: 'monitor', label: '概览监控', icon: <Activity size={14} /> },
    { id: 'tools', label: '工具目录', icon: <Plug size={14} /> },
    { id: 'keys', label: '访问密钥', icon: <CheckCircle2 size={14} /> },
    { id: 'audit', label: '调用日志', icon: <History size={14} /> },
  ];
  return (
    <div style={{ display: 'flex', gap: '4px', borderBottom: '1px solid var(--color-border)' }}>
      {tabs.map((tab) => {
        const isActive = tab.id === active;
        return (
          <button
            key={tab.id}
            onClick={() => onChange(tab.id)}
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: '6px',
              padding: '8px 16px',
              fontSize: 'var(--text-sm)',
              fontWeight: isActive ? 600 : 500,
              color: isActive ? 'var(--color-text-primary)' : 'var(--color-text-tertiary)',
              background: 'transparent',
              border: 'none',
              borderBottom: `2px solid ${isActive ? 'var(--color-primary)' : 'transparent'}`,
              cursor: 'pointer',
              transition: 'all var(--transition-fast)',
              marginBottom: '-1px',
            }}
          >
            {tab.icon}
            {tab.label}
          </button>
        );
      })}
    </div>
  );
}

/* ===================== 概览监控 ===================== */

function MonitorTab() {
  const [windowId, setWindowId] = useState<WindowId>('1h');
  const overviewQuery = useQuery({
    queryKey: ['mcp-monitor-overview', windowId],
    queryFn: () => getMcpMonitorOverview(windowId),
    refetchInterval: 15000,
  });
  const searchQuery = useQuery({
    queryKey: ['mcp-monitor-search', windowId],
    queryFn: () => getMcpMonitorSearchPerformance(windowId, 15),
    refetchInterval: 15000,
  });
  const recentQuery = useQuery({
    queryKey: ['mcp-monitor-recent'],
    queryFn: () => getMcpMonitorRecent(15),
    refetchInterval: 15000,
  });

  const overview = overviewQuery.data;
  const searchPerf = searchQuery.data;
  const current = overview?.current;
  const previous = overview?.previous;

  const callChartOption = useMemo(() => {
    const series = overview?.series ?? [];
    return {
      tooltip: { trigger: 'axis' },
      legend: { data: ['调用次数', '错误', '降级'], textStyle: { color: '#94a3b8' } },
      grid: { left: 40, right: 20, top: 36, bottom: 28 },
      xAxis: {
        type: 'category',
        data: series.map((p) => p.ts.slice(11, 16)),
        axisLabel: { color: '#94a3b8', fontSize: 10 },
      },
      yAxis: { type: 'value', axisLabel: { color: '#94a3b8', fontSize: 10 } },
      series: [
        { name: '调用次数', type: 'line', smooth: true, data: series.map((p) => p.calls) },
        { name: '错误', type: 'line', smooth: true, data: series.map((p) => p.error) },
        { name: '降级', type: 'line', smooth: true, data: series.map((p) => p.degraded) },
      ],
    };
  }, [overview?.series]);

  const latencyChartOption = useMemo(() => {
    const series = overview?.series ?? [];
    return {
      tooltip: { trigger: 'axis' },
      legend: { data: ['p50', 'p95', 'p99'], textStyle: { color: '#94a3b8' } },
      grid: { left: 50, right: 20, top: 36, bottom: 28 },
      xAxis: {
        type: 'category',
        data: series.map((p) => p.ts.slice(11, 16)),
        axisLabel: { color: '#94a3b8', fontSize: 10 },
      },
      yAxis: { type: 'value', axisLabel: { color: '#94a3b8', fontSize: 10 } },
      series: [
        { name: 'p50', type: 'line', smooth: true, data: series.map((p) => p.p50_ms) },
        { name: 'p95', type: 'line', smooth: true, data: series.map((p) => p.p95_ms) },
        { name: 'p99', type: 'line', smooth: true, data: series.map((p) => p.p99_ms) },
      ],
    };
  }, [overview?.series]);

  const toolColumns: ColumnsType<NonNullable<McpOverviewResponse['by_tool']>[number]> = [
    { title: '工具', dataIndex: 'tool_name', key: 'tool_name', render: (v: string) => <code style={monoStyle}>{v}</code> },
    { title: '调用', dataIndex: 'total', key: 'total', width: 80 },
    { title: '成功率', dataIndex: 'success_rate', key: 'success_rate', width: 90, render: (v: number) => formatPercent(v) },
    { title: '降级', dataIndex: 'degraded', key: 'degraded', width: 70 },
    { title: '错误', dataIndex: 'error', key: 'error', width: 70 },
    { title: 'p50', dataIndex: 'p50_ms', key: 'p50', width: 90, render: (v: number | null) => formatMs(v) },
    { title: 'p95', dataIndex: 'p95_ms', key: 'p95', width: 90, render: (v: number | null) => formatMs(v) },
    { title: 'p99', dataIndex: 'p99_ms', key: 'p99', width: 90, render: (v: number | null) => formatMs(v) },
    { title: '平均返回字符', dataIndex: 'mean_response_chars', key: 'chars', width: 120, render: (v: number | null) => (v ? Math.round(v) : '-') },
  ];

  const slowColumns: ColumnsType<McpSearchPerformanceResponse['slow_calls'][number]> = [
    { title: '时间', dataIndex: 'timestamp', key: 'timestamp', width: 150, render: (v: string) => formatDateTime(v) },
    { title: '工具', dataIndex: 'tool_name', key: 'tool_name', render: (v: string) => <code style={monoStyle}>{v}</code> },
    { title: '结果', dataIndex: 'outcome', key: 'outcome', width: 90, render: (v: string) => <OutcomeTag outcome={v} /> },
    { title: '总耗时', dataIndex: 'duration_ms', key: 'duration_ms', width: 100, render: (v: number) => formatMs(v) },
    { title: '候选/返回', key: 'counts', width: 100, render: (_: unknown, r) => `${r.candidates_total ?? '-'} / ${r.returned ?? '-'}` },
    { title: '降级原因', dataIndex: 'degraded_reason', key: 'degraded_reason', ellipsis: true, render: (v: string | null) => v || '-' },
  ];

  const recentColumns: ColumnsType<McpAuditLog> = [
    { title: '时间', dataIndex: 'timestamp', key: 'timestamp', width: 150, render: (v: string) => formatDateTime(v) },
    { title: '调用者', key: 'caller', width: 120, render: (_: unknown, r) => r.key_name || r.key_id || '-' },
    { title: '工具', dataIndex: 'tool_name', key: 'tool_name', render: (v: string) => <code style={monoStyle}>{v}</code> },
    { title: '结果', dataIndex: 'outcome', key: 'outcome', width: 90, render: (v: string, r) => <OutcomeTag outcome={outcomeStatus(v, r.success)} /> },
    { title: '耗时', dataIndex: 'duration_ms', key: 'duration_ms', width: 90, render: (v: number) => formatMs(v) },
    { title: '返回规模', key: 'size', width: 120, render: (_: unknown, r) => `${r.returned_count ?? 0} 条 / ${r.response_chars ?? 0} 字符` },
  ];

  const phasesMap = searchPerf?.current?.phases;
  const phaseRows = useMemo(() => {
    const phases = phasesMap ?? {};
    return Object.entries(phases).map(([phase, value]) => ({ phase, ...value }));
  }, [phasesMap]);

  const phaseColumns: ColumnsType<(typeof phaseRows)[number]> = [
    { title: '阶段', dataIndex: 'phase', key: 'phase', render: (v: string) => <code style={monoStyle}>{v}</code> },
    { title: '样本', dataIndex: 'sample_count', key: 'sample_count', width: 80 },
    { title: 'p50', dataIndex: 'p50_ms', key: 'p50_ms', width: 100, render: (v: number | null) => formatMs(v) },
    { title: 'p95', dataIndex: 'p95_ms', key: 'p95_ms', width: 100, render: (v: number | null) => formatMs(v) },
  ];

  const degradedServices = overview?.metrics?.degraded_services ?? [];

  return (
    <div>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '16px', gap: '12px', flexWrap: 'wrap' }}>
        <div style={{ display: 'flex', gap: '8px' }}>
          {WINDOWS.map((w) => (
            <Button
              key={w.value}
              size="small"
              variant={windowId === w.value ? 'primary' : 'ghost'}
              onClick={() => setWindowId(w.value)}
            >
              {w.label}
            </Button>
          ))}
        </div>
        <Button
          size="small"
          variant="ghost"
          icon={<RefreshCw size={13} />}
          onClick={() => {
            void overviewQuery.refetch();
            void searchQuery.refetch();
            void recentQuery.refetch();
          }}
        >
          刷新
        </Button>
      </div>

      {degradedServices.length > 0 && (
        <div style={{ ...cardStyle, marginBottom: '16px', borderColor: 'var(--state-warning)', display: 'flex', gap: '8px', alignItems: 'center' }}>
          <AlertTriangle size={16} color="var(--state-warning)" />
          <span style={{ fontSize: 'var(--text-sm)' }}>
            指标采集降级：无法获取 {degradedServices.join('、')} 的 /metrics
          </span>
        </div>
      )}

      {overviewQuery.isLoading ? (
        <div style={{ display: 'flex', justifyContent: 'center', padding: '60px 0' }}><Spin /></div>
      ) : overviewQuery.isError ? (
        <Empty description="监控数据加载失败，请稍后重试" />
      ) : (
        <>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(170px, 1fr))', gap: '12px', marginBottom: '16px' }}>
            <MetricCard label="当前窗口调用" value={String(current?.total ?? 0)} sub={`前一窗口 ${previous?.total ?? 0}`} />
            <MetricCard label="成功率" value={formatPercent(current?.success_rate)} sub={`失败率 ${formatPercent(current?.error_rate)}`} tone="success" />
            <MetricCard label="降级比例" value={formatPercent(current?.degraded_rate)} sub={`降级 ${current?.degraded ?? 0} 次`} tone={(current?.degraded ?? 0) > 0 ? 'warning' : 'default'} />
            <MetricCard label="p50 耗时" value={formatMs(current?.p50_ms)} sub={`平均 ${formatMs(current?.mean_ms)}`} />
            <MetricCard label="p95 耗时" value={formatMs(current?.p95_ms)} sub={`p99 ${formatMs(current?.p99_ms)}`} />
            <MetricCard label="p99 耗时" value={formatMs(current?.p99_ms)} sub={`最大 ${formatMs(current?.max_ms)}`} />
            <MetricCard label="服务状态" value={overview?.service?.mcp_running ? '运行中' : '未运行'} sub={overview?.service ? `鉴权 ${overview.service.auth_enabled ? '已启用' : '关闭'} · ${overview.service.key_count} Key · 运行 ${Math.round((overview.service.uptime_seconds || 0) / 60)} 分钟` : ''} tone={overview?.service?.mcp_running ? 'success' : 'error'} />
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(360px, 1fr))', gap: '16px', marginBottom: '16px' }}>
            <SectionBox title="工具调用趋势">
              {(overview?.series?.length ?? 0) > 0 ? (
                <EChart option={callChartOption} height={230} ariaLabel="MCP 工具调用趋势" />
              ) : (
                <EmptyHint text="暂无趋势样本（采样器按分钟记录，重启后从零开始）" />
              )}
            </SectionBox>
            <SectionBox title="工具耗时分位（ms）">
              {(overview?.series?.length ?? 0) > 0 ? (
                <EChart option={latencyChartOption} height={230} ariaLabel="MCP 工具耗时趋势" />
              ) : (
                <EmptyHint text="暂无趋势样本" />
              )}
            </SectionBox>
          </div>

          <SectionBox title="按工具统计" style={{ marginBottom: '16px' }}>
            <Table
              rowKey="tool_name"
              size="small"
              columns={toolColumns}
              dataSource={overview?.by_tool ?? []}
              pagination={false}
              scroll={{ x: 900 }}
            />
          </SectionBox>

          <SectionBox title="检索性能" style={{ marginBottom: '16px' }}>
            {searchQuery.isLoading ? (
              <Spin />
            ) : (
              <>
                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(160px, 1fr))', gap: '12px', marginBottom: '16px' }}>
                  <MetricCard label="检索调用" value={String(searchPerf?.current?.overall?.total ?? 0)} sub={`前一窗口 ${searchPerf?.previous?.overall?.total ?? 0}`} />
                  <MetricCard label="p95 耗时" value={formatMs(searchPerf?.current?.overall?.p95_ms)} sub={`p50 ${formatMs(searchPerf?.current?.overall?.p50_ms)}`} />
                  <MetricCard label="降级调用" value={String(searchPerf?.current?.overall?.degraded ?? 0)} tone={(searchPerf?.current?.overall?.degraded ?? 0) > 0 ? 'warning' : 'default'} />
                  <MetricCard label="错误调用" value={String(searchPerf?.current?.overall?.error ?? 0)} tone={(searchPerf?.current?.overall?.error ?? 0) > 0 ? 'error' : 'default'} />
                  <MetricCard label="平均返回" value={String(searchPerf?.current?.overall?.mean_returned_count ?? 0)} sub={`${Math.round(searchPerf?.current?.overall?.mean_response_chars ?? 0)} 字符`} />
                </div>
                <h4 style={{ fontSize: 'var(--text-sm)', margin: '0 0 8px' }}>阶段耗时拆解</h4>
                <Table
                  rowKey="phase"
                  size="small"
                  columns={phaseColumns}
                  dataSource={phaseRows}
                  pagination={false}
                  style={{ marginBottom: '16px' }}
                />
                <h4 style={{ fontSize: 'var(--text-sm)', margin: '0 0 8px' }}>慢调用 Top</h4>
                <Table
                  rowKey={(r) => `${r.request_id}-${r.timestamp}`}
                  size="small"
                  columns={slowColumns}
                  dataSource={searchPerf?.slow_calls ?? []}
                  pagination={false}
                  expandable={{
                    expandedRowRender: (record) => (
                      <pre style={{ ...monoStyle, margin: 0, whiteSpace: 'pre-wrap' }}>
                        {JSON.stringify(
                          {
                            request_id: record.request_id,
                            trace_id: record.trace_id,
                            candidates_total: record.candidates_total,
                            returned: record.returned,
                            rerank_status: record.rerank_status,
                            degraded_reason: record.degraded_reason,
                            search_timing_ms: record.search_timing_ms,
                            error_code: record.error_code,
                            error_message: record.error_message,
                          },
                          null,
                          2,
                        )}
                      </pre>
                    ),
                  }}
                />
              </>
            )}
          </SectionBox>

          <SectionBox title="最近工具调用（15 秒自动刷新）">
            <Table
              rowKey="entry_id"
              size="small"
              columns={recentColumns}
              dataSource={recentQuery.data?.calls ?? []}
              pagination={false}
              loading={recentQuery.isLoading}
              scroll={{ x: 760 }}
            />
          </SectionBox>
        </>
      )}
    </div>
  );
}

/* ===================== 工具目录 ===================== */

function ToolsTab() {
  const [query, setQuery] = useState('');
  const { data, isLoading, isError } = useQuery({
    queryKey: ['mcp-tools'],
    queryFn: getMcpTools,
  });
  const { data: config } = useQuery({
    queryKey: ['mcp-config'],
    queryFn: getMcpConfig,
  });
  const tools = useMemo(() => data?.tools ?? [], [data]);
  const filtered = useMemo(() => {
    const keyword = query.trim().toLowerCase();
    if (!keyword) return tools;
    return tools.filter((tool) =>
      `${tool.name} ${tool.category_label} ${tool.description}`.toLowerCase().includes(keyword),
    );
  }, [tools, query]);

  const endpoint = useMemo(() => {
    const host = config?.mcp_host && config.mcp_host !== '0.0.0.0' ? config.mcp_host : window.location.hostname;
    const localPort = window.location.port === '28080' ? 29000 : (config?.mcp_port ?? 9000);
    return `${window.location.protocol}//${host}:${localPort}${config?.mcp_path ?? '/mcp'}`;
  }, [config]);

  const configSnippet = useMemo(
    () =>
      JSON.stringify(
        {
          mcpServers: {
            reqradar: {
              url: endpoint,
              headers: { Authorization: 'Bearer <YOUR_MCP_KEY>' },
            },
          },
        },
        null,
        2,
      ),
    [endpoint],
  );

  const copyText = async (text: string, label: string) => {
    try {
      await navigator.clipboard.writeText(text);
      message.success(`${label}已复制`);
    } catch {
      message.error('复制失败，请手动选择文本复制');
    }
  };

  const columns: ColumnsType<McpToolSpec> = [
    {
      title: '工具',
      dataIndex: 'name',
      key: 'name',
      width: 190,
      render: (name: string, record) => (
        <div>
          <code style={{ ...monoStyle, fontSize: 'var(--text-sm)' }}>{name}</code>
          {record.deprecated && (
            <StatusTag color="var(--color-text-tertiary)" bg="var(--bg-tertiary)" label="deprecated" size="small" />
          )}
        </div>
      ),
    },
    { title: '分类', dataIndex: 'category_label', key: 'category_label', width: 100 },
    { title: '说明', dataIndex: 'description', key: 'description' },
    {
      title: '角色',
      dataIndex: 'roles',
      key: 'roles',
      width: 110,
      render: (roles: string[]) => roles.join(' / '),
    },
    {
      title: 'Scope',
      dataIndex: 'scopes',
      key: 'scopes',
      width: 100,
      render: (scopes: string[]) => scopes.join(', '),
    },
    {
      title: '默认可见',
      key: 'visible',
      width: 90,
      render: (_: unknown, record) => (record.default_visible ? '是' : '否'),
    },
  ];

  return (
    <div>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(340px, 1fr))', gap: '16px', marginBottom: '16px' }}>
        <SectionBox title="接入指南">
          <div style={{ fontSize: 'var(--text-sm)', display: 'flex', flexDirection: 'column', gap: '8px' }}>
            <div>
              <strong>Endpoint：</strong>
              <code style={monoStyle}>{endpoint}</code>
            </div>
            <div>
              <strong>认证：</strong>
              <code style={monoStyle}>Authorization: Bearer &lt;MCP Key&gt;</code>
            </div>
            <div style={{ color: 'var(--color-text-secondary)' }}>
              Dev Key 默认仅开放读取工具；授予 write scope 后可使用 propose_knowledge / update_knowledge。
              PM/Admin 的审批、画像重建、向量重建和 Key 管理请使用 Web 页面。
            </div>
            <div style={{ display: 'flex', gap: '8px' }}>
              <Button size="small" variant="ghost" icon={<Copy size={12} />} onClick={() => void copyText(configSnippet, '客户端配置')}>
                复制客户端配置
              </Button>
            </div>
            <pre style={{ ...monoStyle, margin: '4px 0 0', padding: '10px', background: 'var(--color-bg)', borderRadius: 6, whiteSpace: 'pre-wrap' }}>
              {configSnippet}
            </pre>
          </div>
        </SectionBox>
        <SectionBox title="推荐 Dev 工作流">
          <ol style={{ margin: 0, paddingLeft: '18px', fontSize: 'var(--text-sm)', lineHeight: 1.9, color: 'var(--color-text-secondary)' }}>
            <li><code style={monoStyle}>get_project_info</code> 了解项目与索引状态</li>
            <li><code style={monoStyle}>search_knowledge</code> 检索需求 / 开发资产 / 项目上下文</li>
            <li><code style={monoStyle}>get_knowledge_context</code> 查看节点关联上下文</li>
            <li><code style={monoStyle}>analyze_impact_scope</code> 分析知识/代码影响范围</li>
            <li><code style={monoStyle}>propose_knowledge</code> / <code style={monoStyle}>update_knowledge</code> 提交候选</li>
            <li><code style={monoStyle}>get_submission</code> / <code style={monoStyle}>get_knowledge_batch</code> 查询审批状态</li>
            <li><code style={monoStyle}>list_sessions</code> / <code style={monoStyle}>get_evidence</code> / <code style={monoStyle}>read_report</code> 查看分析结果</li>
          </ol>
        </SectionBox>
      </div>

      <div style={{ display: 'flex', gap: '8px', marginBottom: '12px', alignItems: 'center' }}>
        <div style={{ position: 'relative', display: 'inline-flex', alignItems: 'center' }}>
          <Search size={14} style={{ position: 'absolute', left: '10px', color: 'var(--color-text-tertiary)', pointerEvents: 'none' }} />
          <input
            type="text"
            placeholder="搜索工具名、分类、说明…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            style={{ ...filterInputStyle, paddingLeft: '30px', minWidth: '260px' }}
          />
        </div>
        <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>
          共 {filtered.length} / {tools.length} 个工具
        </span>
      </div>

      {isLoading ? (
        <div style={{ display: 'flex', justifyContent: 'center', padding: '40px 0' }}><Spin /></div>
      ) : isError ? (
        <Empty description="工具目录加载失败" />
      ) : (
        <Table<McpToolSpec>
          rowKey="name"
          size="small"
          columns={columns}
          dataSource={filtered}
          pagination={{ pageSize: 20, size: 'small' }}
          expandable={{
            expandedRowRender: (record) => (
              <div style={{ display: 'grid', gap: '10px' }}>
                <div>
                  <strong style={{ fontSize: 'var(--text-xs)' }}>输入 Schema</strong>
                  <pre style={{ ...monoStyle, margin: '4px 0 0', whiteSpace: 'pre-wrap' }}>
                    {JSON.stringify(record.input_schema, null, 2)}
                  </pre>
                </div>
                <div>
                  <strong style={{ fontSize: 'var(--text-xs)' }}>输出规范</strong>
                  <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)' }}>{record.output_profile}</div>
                </div>
                {record.examples.length > 0 && (
                  <div>
                    <strong style={{ fontSize: 'var(--text-xs)' }}>示例</strong>
                    <pre style={{ ...monoStyle, margin: '4px 0 0', whiteSpace: 'pre-wrap' }}>
                      {JSON.stringify(record.examples, null, 2)}
                    </pre>
                  </div>
                )}
              </div>
            ),
          }}
        />
      )}
    </div>
  );
}

/* ===================== 访问密钥 ===================== */

function KeysTab() {
  const queryClient = useQueryClient();
  const [createModalOpen, setCreateModalOpen] = useState(false);
  const [newKeyName, setNewKeyName] = useState('');
  const [newKeyProjectId, setNewKeyProjectId] = useState('');
  const [newKeyRole, setNewKeyRole] = useState<'admin' | 'pm' | 'dev'>('dev');
  const [newKeyScopes, setNewKeyScopes] = useState<string[]>(['read']);
  const [createdKey, setCreatedKey] = useState<CreateMcpKeyResponse | null>(null);
  const [roleFilter, setRoleFilter] = useState('all');
  const [statusFilter, setStatusFilter] = useState('all');

  const { data, isLoading, isError } = useQuery({
    queryKey: ['mcp-keys'],
    queryFn: listMcpKeys,
  });
  const { data: projectsData } = useQuery({
    queryKey: ['projects', 'mcp-key-select'],
    queryFn: () => listProjects({ limit: 100 }),
  });
  const projects = projectsData?.items ?? [];
  const keys = useMemo(() => data?.keys ?? [], [data]);
  const filteredKeys = useMemo(
    () =>
      keys.filter((key) => {
        if (roleFilter !== 'all' && (key.role ?? '') !== roleFilter) return false;
        if (statusFilter === 'active' && !key.is_active) return false;
        if (statusFilter === 'revoked' && key.is_active) return false;
        return true;
      }),
    [keys, roleFilter, statusFilter],
  );

  const createMutation = useMutation({
    mutationFn: (payload: { name: string; projectId: string; role: 'admin' | 'pm' | 'dev'; scopes: string[] }) =>
      createMcpKey(payload.name, payload.projectId, payload.scopes, payload.role),
    onSuccess: (created) => {
      message.success('密钥创建成功');
      void queryClient.invalidateQueries({ queryKey: ['mcp-keys'] });
      setCreatedKey(created);
      setCreateModalOpen(false);
      setNewKeyName('');
      setNewKeyProjectId('');
      setNewKeyScopes(['read']);
      setNewKeyRole('dev');
    },
    onError: (err: unknown) => {
      const msg =
        (err as { response?: { data?: { detail?: string | { error?: { message?: string } } } } })?.response?.data?.detail;
      message.error(typeof msg === 'string' ? msg : msg?.error?.message || '密钥创建失败，请重试');
    },
  });

  const revokeMutation = useMutation({
    mutationFn: (keyId: string) => revokeMcpKey(keyId),
    onSuccess: () => {
      message.success('密钥已撤销');
      void queryClient.invalidateQueries({ queryKey: ['mcp-keys'] });
    },
    onError: () => message.error('撤销失败，请重试'),
  });

  const rotateMutation = useMutation({
    mutationFn: (keyId: string) => rotateMcpKey(keyId),
    onSuccess: (created) => {
      message.success('密钥已轮换，旧 Key 已撤销');
      void queryClient.invalidateQueries({ queryKey: ['mcp-keys'] });
      setCreatedKey(created);
    },
    onError: () => message.error('轮换失败，请重试'),
  });

  const handleRevoke = (key: McpKey) => {
    Modal.confirm({
      title: '撤销密钥',
      content: `确定要撤销密钥「${key.name}」吗？撤销后将无法恢复。`,
      okText: '撤销',
      okType: 'danger',
      cancelText: '取消',
      onOk: () => revokeMutation.mutate(key.key_id),
    });
  };

  const handleRotate = (key: McpKey) => {
    Modal.confirm({
      title: '轮换密钥',
      content: `将生成同权限新 Key 并立即撤销旧 Key「${key.name}」。新 Key 明文只展示一次。`,
      okText: '轮换',
      cancelText: '取消',
      onOk: () => rotateMutation.mutate(key.key_id),
    });
  };

  const endpoint = useMemo(() => {
    const host = window.location.hostname;
    const port = window.location.port === '28080' ? 29000 : 9000;
    return `${window.location.protocol}//${host}:${port}/mcp`;
  }, []);

  const clientConfig = createdKey
    ? JSON.stringify(
        {
          mcpServers: {
            reqradar: {
              url: endpoint,
              headers: { Authorization: `Bearer ${createdKey.raw_key}` },
            },
          },
        },
        null,
        2,
      )
    : '';

  const copyText = async (text: string, label: string) => {
    try {
      await navigator.clipboard.writeText(text);
      message.success(`${label}已复制`);
    } catch {
      message.error('复制失败，请手动选择文本复制');
    }
  };

  const columns: ColumnsType<McpKey> = [
    {
      title: '名称',
      dataIndex: 'name',
      key: 'name',
      render: (name: string) => (
        <span style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-primary)', fontWeight: 500 }}>{name}</span>
      ),
    },
    {
      title: '密钥前缀',
      dataIndex: 'key_prefix',
      key: 'key_prefix',
      render: (prefix: string) => (
        <span style={{ ...monoStyle, color: 'var(--color-text-tertiary)' }}>{prefix}…</span>
      ),
    },
    {
      title: '绑定项目',
      dataIndex: 'project_id',
      key: 'project_id',
      ellipsis: true,
      render: (pid: string | null | undefined) => (
        <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)' }}>
          {projects.find((p) => p.id === pid)?.name ?? pid ?? '-'}
        </span>
      ),
    },
    { title: '角色', dataIndex: 'role', key: 'role', width: 70 },
    { title: '权限范围', dataIndex: 'scopes', key: 'scopes', width: 130, render: (scopes?: string[]) => (scopes ?? []).join(', ') || '-' },
    {
      title: '调用统计',
      key: 'usage',
      width: 130,
      render: (_: unknown, key) => (
        <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)' }}>
          {key.call_count ?? 0} 次 / 失败 {key.error_count ?? 0}
        </span>
      ),
    },
    {
      title: '最后使用',
      dataIndex: 'last_used_at',
      key: 'last_used_at',
      width: 120,
      render: (t: string | null) => (
        <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>{formatTimeAgo(t)}</span>
      ),
    },
    {
      title: '状态',
      dataIndex: 'is_active',
      key: 'status',
      width: 90,
      render: (_: boolean, record) =>
        record.status === 'revoked' || record.revoked_at ? (
          <StatusTag color="var(--color-text-tertiary)" bg="var(--bg-tertiary)" label="已撤销" size="small" />
        ) : (
          <StatusTag color="var(--state-success)" bg="var(--state-success-bg)" label="活跃" size="small" />
        ),
    },
    {
      title: '操作',
      key: 'action',
      width: 160,
      render: (_: unknown, record) => (
        <div style={{ display: 'flex', gap: '6px' }}>
          <Button
            variant="ghost"
            size="small"
            icon={<RotateCw size={12} />}
            disabled={record.status === 'revoked' || rotateMutation.isPending}
            onClick={() => handleRotate(record)}
          >
            轮换
          </Button>
          <Button
            variant="danger"
            size="small"
            icon={<Ban size={12} />}
            disabled={record.status === 'revoked' || revokeMutation.isPending}
            onClick={() => handleRevoke(record)}
          >
            撤销
          </Button>
        </div>
      ),
    },
  ];

  const activeCount = keys.filter((k) => k.is_active).length;
  const revokedCount = keys.length - activeCount;

  const toggleScope = (scope: string) => {
    setNewKeyScopes((prev) => {
      if (scope === 'admin') return prev.includes('admin') ? prev.filter((s) => s !== 'admin') : [...prev, 'admin'];
      if (prev.includes(scope)) {
        const next = prev.filter((s) => s !== scope);
        return next.length ? next : ['read'];
      }
      return [...prev, scope];
    });
  };

  return (
    <div>
      <StatsRow
        stats={[
          { label: '总密钥数', value: keys.length, color: 'var(--color-text-primary)' },
          { label: '活跃数', value: activeCount, color: 'var(--state-success)' },
          { label: '撤销数', value: revokedCount, color: 'var(--color-text-tertiary)' },
        ]}
      />
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '12px', gap: '10px', flexWrap: 'wrap' }}>
        <div style={{ display: 'flex', gap: '8px' }}>
          <select value={roleFilter} onChange={(e) => setRoleFilter(e.target.value)} style={filterInputStyle}>
            <option value="all">全部角色</option>
            <option value="dev">dev</option>
            <option value="pm">pm</option>
            <option value="admin">admin</option>
          </select>
          <select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)} style={filterInputStyle}>
            <option value="all">全部状态</option>
            <option value="active">活跃</option>
            <option value="revoked">已撤销</option>
          </select>
        </div>
        <div style={{ display: 'flex', gap: '8px' }}>
          <Button
            variant="ghost"
            icon={<Download size={14} />}
            onClick={() => {
              const blob = new Blob([JSON.stringify({ keys }, null, 2)], { type: 'application/json' });
              const url = URL.createObjectURL(blob);
              const a = document.createElement('a');
              a.href = url;
              a.download = `mcp-keys-${Date.now()}.json`;
              a.click();
              URL.revokeObjectURL(url);
              message.success('已导出密钥元数据（不含明文）');
            }}
          >
            导出配置
          </Button>
          <Button variant="primary" icon={<Plus size={14} />} onClick={() => setCreateModalOpen(true)}>
            创建密钥
          </Button>
        </div>
      </div>
      <TableWrapper isLoading={isLoading} isError={isError} isEmpty={filteredKeys.length === 0}>
        <Table<McpKey>
          dataSource={filteredKeys}
          columns={columns}
          rowKey="key_id"
          size="small"
          scroll={{ x: 1100 }}
          pagination={{ pageSize: 10, size: 'small' }}
        />
      </TableWrapper>

      <Modal
        title="创建访问密钥"
        open={createModalOpen}
        onCancel={() => setCreateModalOpen(false)}
        onOk={() => {
          const name = newKeyName.trim();
          if (!name) return message.warning('请输入密钥名称');
          if (!newKeyProjectId) return message.warning('请选择绑定项目');
          createMutation.mutate({ name, projectId: newKeyProjectId, role: newKeyRole, scopes: newKeyScopes });
        }}
        okText="创建"
        cancelText="取消"
        confirmLoading={createMutation.isPending}
      >
        <div style={{ marginTop: 8, display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div>
            <label style={{ display: 'block', fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)', marginBottom: 6 }}>密钥名称</label>
            <Input placeholder="例如：开发 Agent" value={newKeyName} onChange={(e) => setNewKeyName(e.target.value)} maxLength={64} />
          </div>
          <div>
            <label style={{ display: 'block', fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)', marginBottom: 6 }}>
              绑定项目（Key 仅能访问该项目知识/会话）
            </label>
            <select value={newKeyProjectId} onChange={(e) => setNewKeyProjectId(e.target.value)} style={{ ...filterInputStyle, width: '100%' }}>
              <option value="">请选择项目</option>
              {projects.map((project) => (
                <option key={project.id} value={project.id}>{project.name}</option>
              ))}
            </select>
          </div>
          <div>
            <label style={{ display: 'block', fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)', marginBottom: 6 }}>角色</label>
            <select
              value={newKeyRole}
              onChange={(e) => {
                const role = e.target.value as 'admin' | 'pm' | 'dev';
                setNewKeyRole(role);
                if (role !== 'admin') setNewKeyScopes((prev) => prev.filter((s) => s !== 'admin'));
              }}
              style={{ ...filterInputStyle, width: '100%' }}
            >
              <option value="dev">dev（默认开发 Agent）</option>
              <option value="pm">pm（项目管理/自动化）</option>
              <option value="admin">admin（严格授权管理）</option>
            </select>
          </div>
          <div>
            <label style={{ display: 'block', fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)', marginBottom: 6 }}>
              权限范围（默认仅 read；提交开发资产需显式 write）
            </label>
            <div style={{ display: 'flex', gap: '12px' }}>
              {['read', 'write', 'admin'].map((scope) => {
                const disabled = scope === 'admin' && newKeyRole !== 'admin';
                return (
                  <label key={scope} style={{ display: 'inline-flex', gap: '6px', alignItems: 'center', fontSize: 'var(--text-sm)', opacity: disabled ? 0.4 : 1 }}>
                    <input
                      type="checkbox"
                      checked={newKeyScopes.includes(scope)}
                      disabled={disabled || (scope === 'read')}
                      onChange={() => toggleScope(scope)}
                    />
                    {scope}
                  </label>
                );
              })}
            </div>
          </div>
        </div>
      </Modal>

      <Modal
        title="密钥明文（仅展示一次）"
        open={createdKey !== null}
        onCancel={() => setCreatedKey(null)}
        footer={
          <Button variant="primary" onClick={() => setCreatedKey(null)}>
            我已保存
          </Button>
        }
      >
        {createdKey && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            <div style={{ fontSize: 'var(--text-xs)', color: 'var(--state-warning)' }}>
              请立即复制保存；关闭后无法再次查看明文。
            </div>
            <code style={{ ...monoStyle, padding: 12, background: 'var(--color-bg)', border: '1px solid var(--color-border)', borderRadius: 6 }}>
              {createdKey.raw_key}
            </code>
            <div style={{ display: 'flex', gap: 8 }}>
              <Button size="small" variant="ghost" icon={<Copy size={12} />} onClick={() => void copyText(createdKey.raw_key, '密钥')}>
                复制密钥
              </Button>
              <Button size="small" variant="ghost" icon={<Copy size={12} />} onClick={() => void copyText(clientConfig, '客户端配置')}>
                复制客户端配置
              </Button>
            </div>
            <pre style={{ ...monoStyle, margin: 0, padding: 10, background: 'var(--color-bg)', borderRadius: 6, whiteSpace: 'pre-wrap' }}>
              {clientConfig}
            </pre>
          </div>
        )}
      </Modal>
    </div>
  );
}

/* ===================== 调用日志 ===================== */

function AuditTab() {
  const [filters, setFilters] = useState({
    toolName: '',
    keyId: '',
    outcome: 'all',
    requestId: '',
    keyword: '',
  });
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);

  const params = useMemo(
    () => ({
      tool_name: filters.toolName.trim() || undefined,
      key_id: filters.keyId.trim() || undefined,
      outcome: filters.outcome === 'all' ? undefined : filters.outcome,
      request_id: filters.requestId.trim() || undefined,
      q: filters.keyword.trim() || undefined,
      limit: pageSize,
      offset: (page - 1) * pageSize,
    }),
    [filters, page, pageSize],
  );

  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ['mcp-audit', params],
    queryFn: () => getMcpAudit(params),
    refetchInterval: 30000,
  });
  const entries = data?.entries ?? [];

  const columns: ColumnsType<McpAuditLog> = [
    { title: '时间', dataIndex: 'timestamp', key: 'timestamp', width: 150, render: (t: string) => formatDateTime(t) },
    {
      title: '调用者',
      key: 'caller',
      width: 130,
      render: (_: unknown, record) => (
        <span style={{ ...monoStyle, color: 'var(--color-text-secondary)' }}>
          {record.key_name || record.key_id || '-'}
        </span>
      ),
    },
    { title: '工具', dataIndex: 'tool_name', key: 'tool_name', render: (name: string) => <code style={monoStyle}>{name}</code> },
    {
      title: '结果',
      key: 'outcome',
      width: 90,
      render: (_: unknown, record) => <OutcomeTag outcome={outcomeStatus(record.outcome, record.success)} />,
    },
    { title: '耗时', dataIndex: 'duration_ms', key: 'duration_ms', width: 90, render: (ms: number) => formatMs(ms) },
    {
      title: '返回规模',
      key: 'size',
      width: 120,
      render: (_: unknown, record) => `${record.returned_count ?? 0} 条 / ${record.response_chars ?? 0} 字符`,
    },
    {
      title: 'request_id',
      dataIndex: 'request_id',
      key: 'request_id',
      width: 150,
      ellipsis: true,
      render: (v: string) => <code style={monoStyle}>{v || '-'}</code>,
    },
  ];

  return (
    <div>
      <div style={{ display: 'flex', gap: '8px', marginBottom: '12px', flexWrap: 'wrap', alignItems: 'center' }}>
        <div style={{ position: 'relative', display: 'inline-flex', alignItems: 'center' }}>
          <Search size={14} style={{ position: 'absolute', left: '10px', color: 'var(--color-text-tertiary)', pointerEvents: 'none' }} />
          <input
            type="text"
            placeholder="关键词 / 结果摘要 / 错误"
            value={filters.keyword}
            onChange={(e) => { setFilters((f) => ({ ...f, keyword: e.target.value })); setPage(1); }}
            style={{ ...filterInputStyle, paddingLeft: '30px', minWidth: '220px' }}
          />
        </div>
        <input
          type="text"
          placeholder="工具名"
          value={filters.toolName}
          onChange={(e) => { setFilters((f) => ({ ...f, toolName: e.target.value })); setPage(1); }}
          style={filterInputStyle}
        />
        <input
          type="text"
          placeholder="Key ID"
          value={filters.keyId}
          onChange={(e) => { setFilters((f) => ({ ...f, keyId: e.target.value })); setPage(1); }}
          style={filterInputStyle}
        />
        <input
          type="text"
          placeholder="request_id"
          value={filters.requestId}
          onChange={(e) => { setFilters((f) => ({ ...f, requestId: e.target.value })); setPage(1); }}
          style={filterInputStyle}
        />
        <select
          value={filters.outcome}
          onChange={(e) => { setFilters((f) => ({ ...f, outcome: e.target.value })); setPage(1); }}
          style={filterInputStyle}
        >
          {OUTCOME_FILTERS.map((item) => (
            <option key={item.value} value={item.value}>{item.label}</option>
          ))}
        </select>
        <Button size="small" variant="ghost" icon={<RefreshCw size={13} />} onClick={() => void refetch()}>
          刷新
        </Button>
      </div>

      <TableWrapper isLoading={isLoading} isError={isError} isEmpty={entries.length === 0}>
        <Table<McpAuditLog>
          dataSource={entries}
          columns={columns}
          rowKey="entry_id"
          size="small"
          scroll={{ x: 1050 }}
          expandable={{
            expandedRowRender: (record) => (
              <div style={{ display: 'grid', gap: '8px' }}>
                <div style={{ display: 'flex', gap: '16px', flexWrap: 'wrap', fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)' }}>
                  <span>trace_id: <code style={monoStyle}>{record.trace_id || '-'}</code></span>
                  <span>project_id: <code style={monoStyle}>{record.project_id || '-'}</code></span>
                  <span>error_code: <code style={monoStyle}>{record.error_code || '-'}</code></span>
                  {record.degraded_reason && <span>degraded_reason: {record.degraded_reason}</span>}
                </div>
                <RowJson label="脱敏参数" value={record.sanitized_arguments} />
                {record.result_summary && <RowText label="结果摘要" value={record.result_summary} />}
                {record.error_message && <RowText label="错误信息" value={record.error_message} danger />}
                {record.detail && Object.keys(record.detail).length > 0 && <RowJson label="遥测详情" value={record.detail} />}
              </div>
            ),
          }}
          pagination={{
            current: page,
            pageSize,
            total: data?.total ?? 0,
            showSizeChanger: true,
            pageSizeOptions: [10, 20, 50],
            showTotal: (total) => `共 ${total} 条`,
            onChange: (nextPage, nextSize) => {
              setPage(nextPage);
              setPageSize(nextSize);
            },
          }}
        />
      </TableWrapper>
    </div>
  );
}

/* ===================== 通用子组件 ===================== */

function SectionBox({ title, children, style }: { title: string; children: ReactNode; style?: CSSProperties }) {
  return (
    <section style={{ ...cardStyle, ...style }}>
      <h3 style={{ fontSize: 'var(--text-base)', fontWeight: 600, margin: '0 0 12px', color: 'var(--color-text-primary)' }}>
        {title}
      </h3>
      {children}
    </section>
  );
}

function MetricCard({
  label,
  value,
  sub,
  tone = 'default',
}: {
  label: string;
  value: string;
  sub?: string;
  tone?: 'default' | 'success' | 'warning' | 'error';
}) {
  const color =
    tone === 'success'
      ? 'var(--state-success)'
      : tone === 'warning'
        ? 'var(--state-warning)'
        : tone === 'error'
          ? 'var(--state-error)'
          : 'var(--color-text-primary)';
  return (
    <div style={cardStyle}>
      <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)', marginBottom: '6px' }}>{label}</div>
      <div style={{ fontSize: 'var(--text-xl)', fontWeight: 600, color }}>{value}</div>
      {sub && <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)', marginTop: '4px' }}>{sub}</div>}
    </div>
  );
}

function OutcomeTag({ outcome }: { outcome: 'success' | 'degraded' | 'error' | string }) {
  if (outcome === 'degraded') {
    return <StatusTag color="var(--state-warning)" bg="var(--state-warning-bg)" label="降级" size="small" />;
  }
  if (outcome === 'error') {
    return <StatusTag color="var(--state-error)" bg="var(--state-error-bg)" label="失败" size="small" />;
  }
  return <StatusTag color="var(--state-success)" bg="var(--state-success-bg)" label="成功" size="small" />;
}

function EmptyHint({ text }: { text: string }) {
  return (
    <div style={{ padding: '28px 0', textAlign: 'center' }}>
      <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={text} />
    </div>
  );
}

function RowJson({ label, value }: { label: string; value: Record<string, unknown> }) {
  return (
    <div>
      <div style={{ fontSize: 'var(--text-xs)', fontWeight: 600, marginBottom: '4px' }}>{label}</div>
      <pre style={{ ...monoStyle, margin: 0, whiteSpace: 'pre-wrap' }}>{JSON.stringify(value, null, 2)}</pre>
    </div>
  );
}

function RowText({ label, value, danger }: { label: string; value: string; danger?: boolean }) {
  return (
    <div>
      <div style={{ fontSize: 'var(--text-xs)', fontWeight: 600, marginBottom: '4px' }}>{label}</div>
      <pre style={{ ...monoStyle, margin: 0, whiteSpace: 'pre-wrap', color: danger ? 'var(--state-error)' : undefined }}>
        {value}
      </pre>
    </div>
  );
}

function StatsRow({ stats }: { stats: { label: string; value: number; color: string }[] }) {
  return (
    <div style={{ display: 'grid', gridTemplateColumns: `repeat(${stats.length}, 1fr)`, gap: '16px', marginBottom: '20px' }}>
      {stats.map((s) => (
        <div key={s.label} style={cardStyle}>
          <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)', marginBottom: '6px' }}>{s.label}</div>
          <div style={{ fontSize: 'var(--text-2xl)', fontWeight: 600, color: s.color }}>{s.value}</div>
        </div>
      ))}
    </div>
  );
}

function TableWrapper({
  isLoading,
  isError,
  isEmpty,
  children,
}: {
  isLoading: boolean;
  isError: boolean;
  isEmpty: boolean;
  children: ReactNode;
}) {
  if (isLoading) {
    return <div style={{ display: 'flex', justifyContent: 'center', padding: '60px 0' }}><Spin /></div>;
  }
  if (isError) {
    return (
      <div style={{ ...cardStyle, padding: '40px 0' }}>
        <Empty description="数据加载失败，请稍后重试" />
      </div>
    );
  }
  if (isEmpty) {
    return (
      <div style={{ ...cardStyle, padding: '40px 0' }}>
        <Empty description="暂无数据" />
      </div>
    );
  }
  return <>{children}</>;
}
