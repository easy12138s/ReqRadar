import { useEffect, useMemo, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Checkbox, Modal, Table, message } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { Activity, AlertTriangle, CheckCircle2, Clock3, Copy, FileJson, KeyRound, Plus, RefreshCw, RotateCw, Search, Trash2, Wrench } from 'lucide-react';
import {
  createMcpKey,
  getMcpAudit,
  getMcpConfig,
  getMcpMonitorOverview,
  getMcpMonitorRecent,
  getMcpTools,
  listMcpKeys,
  revokeMcpKey,
  rotateMcpKey,
  type CreateMcpKeyResponse,
  type McpAuditLog,
  type McpKey,
  type McpToolSpec,
} from '@/api/mcp';
import { listProjects } from '@/api/projects';
import { extractErrorMessage } from '@/utils/errors';
import { formatDateTime, formatDurationMs, formatPercent, shortId } from '@/utils/format';
import Button from '@/components/ui/Button';
import StatusBadge from '@/components/ui/StatusBadge';
import EmptyState from '@/components/ui/EmptyState';
import ErrorState from '@/components/ui/ErrorState';
import Skeleton from '@/components/ui/Skeleton';
import FormField from '@/components/ui/FormField';
import ConfirmDialog from '@/components/ui/ConfirmDialog';
import JsonViewer from '@/components/ui/JsonViewer';

type TabKey = 'monitor' | 'tools' | 'keys' | 'audit';
const TABS: Array<{ key: TabKey; label: string; icon: React.ReactNode }> = [
  { key: 'monitor', label: '概览监控', icon: <Activity size={14} /> },
  { key: 'tools', label: '工具目录', icon: <Wrench size={14} /> },
  { key: 'keys', label: '访问密钥', icon: <KeyRound size={14} /> },
  { key: 'audit', label: '调用日志', icon: <FileJson size={14} /> },
];

function endpointFromConfig(config?: { mcp_host?: string; mcp_port?: number; mcp_path?: string; transport?: string }): string {
  if (!config) return `${window.location.origin}/mcp`;
  const host = config.mcp_host || window.location.hostname;
  const port = config.mcp_port ? `:${config.mcp_port}` : '';
  const path = config.mcp_path || '/mcp';
  return `${host}${port}${path.startsWith('/') ? path : `/${path}`}`;
}

export default function McpPage({ embedded = false }: { embedded?: boolean }) {
  const [searchParams, setSearchParams] = useSearchParams();
  const rawTab = searchParams.get('tab') as TabKey | null;
  const tab: TabKey = rawTab && TABS.some((t) => t.key === rawTab) ? rawTab : 'monitor';
  const setTab = (next: TabKey) => {
    const params = new URLSearchParams(searchParams);
    if (next === 'monitor') params.delete('tab');
    else params.set('tab', next);
    setSearchParams(params, { replace: true });
  };
  const configQuery = useQuery({ queryKey: ['mcp-config'], queryFn: getMcpConfig, retry: false });
  const endpoint = endpointFromConfig(configQuery.data);

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      {!embedded && (
        <div>
          <h1 style={{ margin: 0, fontSize: 'var(--page-title)', fontWeight: 600 }}>平台 MCP 管理</h1>
          <p className="rr-muted" style={{ marginTop: 4 }}>仅全局管理员可见：监控服务、工具目录、访问密钥与调用日志。</p>
        </div>
      )}
      {embedded && (
        <div>
          <h2 className="rr-section-title" style={{ marginBottom: 4 }}>平台 MCP 管理</h2>
          <p className="rr-muted">仅全局管理员可见：监控服务、工具目录、访问密钥与调用日志。</p>
        </div>
      )}

      <div className="rr-panel" style={{ padding: '10px 12px', display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
        <span className="rr-muted">服务端点</span>
        <code className="mono" style={{ background: 'var(--color-bg)', padding: '2px 6px', borderRadius: 4 }}>{endpoint}</code>
        <button type="button" className="rr-copy-btn" aria-label="复制 MCP 端点" onClick={() => { void navigator.clipboard?.writeText(endpoint); message.success('端点已复制'); }}><Copy size={12} /></button>
        <StatusBadge label={configQuery.data?.mcp_running ? '服务运行中' : '服务未运行'} tone={configQuery.data?.mcp_running ? 'success' : 'neutral'} dot />
        <span className="rr-muted" style={{ marginLeft: 'auto' }}>传输方式：{configQuery.data?.transport ?? '—'}</span>
      </div>

      <nav className="rr-tabs" role="tablist" aria-label="MCP 管理 Tab">
        {TABS.map((item) => (
          <button key={item.key} type="button" role="tab" aria-selected={tab === item.key} className={`rr-tab${tab === item.key ? ' active' : ''}`} onClick={() => setTab(item.key)}>
            {item.icon} {item.label}
          </button>
        ))}
      </nav>

      {tab === 'monitor' && <MonitorTab embedded={embedded} config={configQuery.data} />}
      {tab === 'tools' && <ToolsTab endpoint={endpoint} />}
      {tab === 'keys' && <KeysTab endpoint={endpoint} />}
      {tab === 'audit' && <AuditTab />}
    </div>
  );
}

function MonitorTab({ embedded, config }: { embedded: boolean; config?: { mcp_running?: boolean; mcp_port?: number; mcp_path?: string; transport?: string; key_count?: number; active_key_count?: number; tool_count?: number } }) {
  const [windowKey, setWindowKey] = useState('1h');
  const overviewQuery = useQuery({ queryKey: ['mcp-monitor-overview', windowKey], queryFn: () => getMcpMonitorOverview(windowKey), retry: false, refetchInterval: 30_000 });
  const recentQuery = useQuery({ queryKey: ['mcp-monitor-recent'], queryFn: () => getMcpMonitorRecent(8), retry: false });
  const overview = overviewQuery.data;
  const stats = overview?.current;

  const metricCards = [
    { label: '调用总数', value: stats?.total ?? '—', hint: '当前时间窗内 MCP 工具调用次数', icon: <Activity size={14} /> },
    { label: '成功率', value: stats?.success_rate != null ? formatPercent(stats.success_rate) : '—', hint: '成功调用占比', icon: <CheckCircle2 size={14} /> },
    { label: '延迟中位数（P50）', value: formatDurationMs(stats?.p50_ms), hint: '一半调用快于该耗时', icon: <Clock3 size={14} /> },
    { label: '95 分位延迟（P95）', value: formatDurationMs(stats?.p95_ms), hint: '95% 调用快于该耗时', icon: <Clock3 size={14} /> },
    { label: '降级调用', value: stats?.degraded ?? '—', hint: '返回降级结果但仍可用', icon: <AlertTriangle size={14} /> },
    { label: '失败调用', value: stats?.error ?? '—', hint: '返回错误的调用数', icon: <AlertTriangle size={14} /> },
  ];

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      <div className="rr-filter-bar">
        <div className="rr-toolbar">
          <span className="rr-field-label">时间窗</span>
          <div className="rr-segmented" role="group" aria-label="监控时间窗">
            {[['1h', '近 1 小时'], ['6h', '近 6 小时'], ['24h', '近 24 小时']].map(([key, label]) => (
              <button key={key} type="button" className={windowKey === key ? 'active' : ''} onClick={() => setWindowKey(key)}>{label}</button>
            ))}
          </div>
          {!embedded && config && (
            <span className="rr-muted">服务 {config.mcp_running ? '运行中' : '未运行'} · 活跃密钥 {config.active_key_count ?? 0} · 工具 {config.tool_count ?? '—'}</span>
          )}
          <Button variant="secondary" size="sm" icon={<RefreshCw size={13} />} loading={overviewQuery.isFetching} onClick={() => { void overviewQuery.refetch(); void recentQuery.refetch(); }} style={{ marginLeft: 'auto' }}>刷新</Button>
        </div>
      </div>

      {overviewQuery.isError ? (
        <div className="rr-panel"><ErrorState title="监控数据加载失败" description="暂时无法获取 MCP 监控指标，请稍后重试。" onRetry={() => void overviewQuery.refetch()} /></div>
      ) : (
        <>
          <div className="rr-metric-grid" style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(170px, 1fr))' }}>
            {metricCards.map((card) => (
              <div key={card.label} className="rr-panel">
                <div className="rr-metric-label" style={{ justifyContent: 'space-between' }}><span title={card.hint}>{card.label}</span><span style={{ color: 'var(--color-text-tertiary)' }}>{card.icon}</span></div>
                {overviewQuery.isLoading ? <span className="rr-skeleton" style={{ width: 64, height: 26, marginTop: 4 }} /> : <div className="rr-metric-value">{card.value}</div>}
                <div className="rr-metric-hint">{card.hint}</div>
              </div>
            ))}
          </div>

          <div className="rr-two-col">
            <div className="rr-panel rr-panel--flush">
              <div style={{ padding: '12px 16px', borderBottom: '1px solid var(--color-border)' }}><h3 className="rr-card-title">按工具统计</h3></div>
              {overviewQuery.isLoading ? <div style={{ padding: 16 }}><Skeleton rows={4} /></div> : (overview?.by_tool ?? []).length === 0 ? (
                <EmptyState compact title="暂无工具调用统计" description="时间窗内暂无 MCP 调用记录。" />
              ) : (
                <Table
                  dataSource={overview?.by_tool ?? []}
                  rowKey="tool_name"
                  size="small"
                  pagination={false}
                  scroll={{ x: 620 }}
                  columns={[
                    { title: '工具', dataIndex: 'tool_name', key: 'tool', render: (v: string) => <span className="mono">{v}</span> },
                    { title: '调用数', dataIndex: 'total', key: 'total', width: 86 },
                    { title: '成功率', key: 'rate', width: 86, render: (_: unknown, r: { success_rate?: number }) => formatPercent(r.success_rate) },
                    { title: 'P95 延迟', dataIndex: 'p95_ms', key: 'p95', width: 110, render: (v: number | null) => formatDurationMs(v) },
                  ]}
                />
              )}
            </div>
            <div className="rr-panel">
              <h3 className="rr-card-title" style={{ marginBottom: 10 }}>最近调用</h3>
              {recentQuery.isLoading ? <Skeleton rows={4} /> : recentQuery.isError ? (
                <ErrorState compact title="最近调用加载失败" onRetry={() => void recentQuery.refetch()} />
              ) : (recentQuery.data?.calls ?? []).length === 0 ? (
                <div className="rr-muted">暂无最近调用</div>
              ) : (
                <div>
                  {(recentQuery.data?.calls ?? []).map((call) => (
                    <div key={call.entry_id} className="rr-list-row">
                      <div className="rr-list-row-main">
                        <div className="mono rr-truncate" style={{ fontSize: 'var(--text-sm)' }}>{call.tool_name}</div>
                        <div className="rr-muted">{call.key_name || '未知密钥'} · {formatDateTime(call.timestamp)}</div>
                      </div>
                      <StatusBadge label={call.outcome === 'success' ? '成功' : call.outcome === 'degraded' ? '降级' : '失败'} tone={call.outcome === 'success' ? 'success' : call.outcome === 'degraded' ? 'warning' : 'error'} size="small" />
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        </>
      )}
    </div>
  );
}

function ToolsTab({ endpoint }: { endpoint: string }) {
  const [keyword, setKeyword] = useState('');
  const toolsQuery = useQuery({ queryKey: ['mcp-tools'], queryFn: getMcpTools, retry: false });
  const filtered = useMemo(() => {
    const kw = keyword.trim().toLowerCase();
    return (toolsQuery.data?.tools ?? []).filter((t) => !kw || `${t.name} ${t.category_label} ${t.description}`.toLowerCase().includes(kw));
  }, [toolsQuery.data, keyword]);

  const columns: ColumnsType<McpToolSpec> = [
    { title: '工具', dataIndex: 'name', key: 'name', width: 190, render: (v: string) => <span className="mono" style={{ fontWeight: 500 }}>{v}</span> },
    { title: '分类', dataIndex: 'category_label', key: 'category', width: 110, render: (v: string, r) => <StatusBadge label={v || r.category} tone="info" size="small" /> },
    { title: '说明', dataIndex: 'description', key: 'description', width: 320, render: (v: string) => <span style={{ lineHeight: 1.5 }}>{v}</span> },
    { title: '允许角色', dataIndex: 'roles', key: 'roles', width: 120, render: (roles: string[]) => (roles ?? []).map((r) => <StatusBadge key={r} label={r === 'admin' ? '管理员' : r === 'pm' ? 'PM' : r === 'dev' ? '开发' : r} tone="neutral" size="small" />) },
    { title: '权限范围（Scope）', dataIndex: 'scopes', key: 'scopes', width: 130, render: (s: string[]) => <span className="mono">{s?.join(', ') || '—'}</span> },
    { title: '默认可见', dataIndex: 'default_visible', key: 'visible', width: 90, render: (v: boolean) => <StatusBadge label={v ? '是' : '否'} tone={v ? 'success' : 'neutral'} size="small" /> },
  ];

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <div className="rr-filter-bar">
        <div className="rr-toolbar">
          <div style={{ position: 'relative', flex: '1 1 260px', maxWidth: 420 }}>
            <Search size={15} style={{ position: 'absolute', left: 10, top: '50%', transform: 'translateY(-50%)', color: 'var(--color-text-tertiary)' }} />
            <input className="knowledge-input" style={{ width: '100%', paddingLeft: 32 }} placeholder="搜索工具名称、分类或说明…" value={keyword} onChange={(e) => setKeyword(e.target.value)} aria-label="搜索 MCP 工具" />
          </div>
          <span className="rr-muted">共 {filtered.length} 个工具 · 端点 {endpoint}</span>
          {keyword && <Button variant="secondary" size="sm" onClick={() => setKeyword('')}>清除搜索</Button>}
        </div>
      </div>
      <div className="rr-panel rr-panel--flush">
        {toolsQuery.isLoading ? <div style={{ padding: 16 }}><Skeleton variant="table" rows={8} /></div> : toolsQuery.isError ? (
          <ErrorState title="工具目录加载失败" onRetry={() => void toolsQuery.refetch()} />
        ) : filtered.length === 0 ? (
          <EmptyState icon={<Wrench size={22} />} title={keyword ? '没有匹配的工具' : '暂无 MCP 工具'} description={keyword ? '可清除搜索查看全部工具。' : 'MCP 服务启动后会在此展示工具清单。'} actions={keyword ? <Button variant="secondary" size="sm" onClick={() => setKeyword('')}>清除搜索</Button> : undefined} />
        ) : (
          <Table<McpToolSpec> dataSource={filtered} columns={columns} rowKey="name" size="small" scroll={{ x: 1120 }} pagination={{ pageSize: 20, showSizeChanger: false, showTotal: (t) => `共 ${t} 个工具` }} />
        )}
      </div>
    </div>
  );
}

function KeysTab({ endpoint }: { endpoint: string }) {
  const queryClient = useQueryClient();
  const [keyword, setKeyword] = useState('');
  const [roleFilter, setRoleFilter] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [createOpen, setCreateOpen] = useState(false);
  const [createdKey, setCreatedKey] = useState<CreateMcpKeyResponse | null>(null);
  const [form, setForm] = useState({ name: '', projectId: '', scopes: ['read'] as string[], role: 'dev' as 'dev' | 'pm' | 'admin' });
  const [formError, setFormError] = useState('');
  const [revokeTarget, setRevokeTarget] = useState<McpKey | null>(null);
  const [rotateTarget, setRotateTarget] = useState<McpKey | null>(null);

  const keysQuery = useQuery({ queryKey: ['mcp-keys'], queryFn: listMcpKeys, retry: false });
  const projectsQuery = useQuery({ queryKey: ['projects'], queryFn: () => listProjects({ limit: 100 }), retry: false });
  const keys = keysQuery.data?.keys ?? [];
  const filtered = keys.filter((k) => {
    if (roleFilter && k.role !== roleFilter) return false;
    if (statusFilter && k.status !== statusFilter) return false;
    if (keyword.trim()) {
      const kw = keyword.trim().toLowerCase();
      if (!`${k.name} ${k.key_prefix} ${k.project_id ?? ''}`.toLowerCase().includes(kw)) return false;
    }
    return true;
  });

  const createMutation = useMutation({
    mutationFn: () => createMcpKey(form.name.trim(), form.projectId, form.scopes, form.role),
    onSuccess: (res) => {
      setCreateOpen(false);
      setCreatedKey(res);
      setForm({ name: '', projectId: '', scopes: ['read'], role: 'dev' });
      void queryClient.invalidateQueries({ queryKey: ['mcp-keys'] });
    },
    onError: (err) => setFormError(extractErrorMessage(err, '创建密钥失败')),
  });
  const revokeMutation = useMutation({
    mutationFn: (id: string) => revokeMcpKey(id),
    onSuccess: () => { message.success('密钥已撤销'); setRevokeTarget(null); void queryClient.invalidateQueries({ queryKey: ['mcp-keys'] }); },
    onError: (err) => message.error(extractErrorMessage(err, '撤销密钥失败')),
  });
  const rotateMutation = useMutation({
    mutationFn: (id: string) => rotateMcpKey(id),
    onSuccess: (res) => { setRotateTarget(null); setCreatedKey(res); void queryClient.invalidateQueries({ queryKey: ['mcp-keys'] }); message.success('密钥已轮换，请保存新密钥'); },
    onError: (err) => message.error(extractErrorMessage(err, '轮换密钥失败')),
  });

  const handleExport = () => {
    const payload = {
      endpoint,
      transport: 'streamable-http',
      keys: keys.filter((k) => k.status === 'active').map((k) => ({ key_id: k.key_id, name: k.name, key_prefix: k.key_prefix, project_id: k.project_id, role: k.role, scopes: k.scopes })),
    };
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'reqradar-mcp-config.json';
    a.click();
    URL.revokeObjectURL(url);
  };

  const columns: ColumnsType<McpKey> = [
    {
      title: '名称',
      dataIndex: 'name',
      key: 'name',
      width: 190,
      render: (v: string, r) => (
        <div>
          <div style={{ fontWeight: 500 }}>{v}</div>
          <div className="rr-muted mono">{r.key_prefix}…</div>
        </div>
      ),
    },
    { title: '绑定项目', dataIndex: 'project_id', key: 'project', width: 170, render: (v: string | null) => <span title={v ?? ''}>{v ? shortId(v, 12) : '—'}</span> },
    { title: '角色', dataIndex: 'role', key: 'role', width: 88, render: (v: string) => <StatusBadge label={v === 'admin' ? '管理员' : v === 'pm' ? 'PM' : v === 'dev' ? '开发' : v ?? '—'} tone={v === 'admin' ? 'warning' : 'neutral'} size="small" /> },
    { title: '权限范围', dataIndex: 'scopes', key: 'scopes', width: 130, render: (v: string[]) => <span className="mono">{v?.join(', ') || '—'}</span> },
    { title: '状态', key: 'status', width: 96, render: (_: unknown, r) => <StatusBadge label={r.status === 'active' ? '有效' : r.status === 'revoked' ? '已撤销' : r.status} tone={r.status === 'active' ? 'success' : 'neutral'} size="small" /> },
    { title: '最近使用', dataIndex: 'last_used_at', key: 'last_used', width: 144, render: (v: string | null) => <span className="rr-muted">{v ? formatDateTime(v) : '从未使用'}</span> },
    { title: '调用 / 失败', key: 'calls', width: 110, render: (_: unknown, r) => <span className="mono">{r.call_count ?? 0} / {r.error_count ?? 0}</span> },
    {
      title: '操作',
      key: 'actions',
      width: 190,
      render: (_: unknown, r) => r.status === 'revoked' ? <span className="rr-muted">已撤销</span> : (
        <div className="rr-inline-actions">
          <Button variant="ghost" size="sm" icon={<RotateCw size={12} />} onClick={() => setRotateTarget(r)}>轮换</Button>
          <Button variant="danger" size="sm" icon={<Trash2 size={12} />} onClick={() => setRevokeTarget(r)}>撤销</Button>
        </div>
      ),
    },
  ];

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <div className="rr-filter-bar">
        <div className="rr-toolbar">
          <div style={{ position: 'relative', flex: '1 1 220px', maxWidth: 360 }}>
            <Search size={15} style={{ position: 'absolute', left: 10, top: '50%', transform: 'translateY(-50%)', color: 'var(--color-text-tertiary)' }} />
            <input className="knowledge-input" style={{ width: '100%', paddingLeft: 32 }} placeholder="搜索密钥名称、前缀或项目…" value={keyword} onChange={(e) => setKeyword(e.target.value)} aria-label="搜索访问密钥" />
          </div>
          <select className="knowledge-select" value={roleFilter} onChange={(e) => setRoleFilter(e.target.value)} aria-label="按角色筛选">
            <option value="">全部角色</option><option value="dev">开发</option><option value="pm">PM</option><option value="admin">管理员</option>
          </select>
          <select className="knowledge-select" value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)} aria-label="按状态筛选">
            <option value="">全部状态</option><option value="active">有效</option><option value="revoked">已撤销</option>
          </select>
          <div style={{ marginLeft: 'auto', display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <Button variant="secondary" size="sm" icon={<FileJson size={13} />} onClick={handleExport}>导出配置</Button>
            <Button variant="primary" size="sm" icon={<Plus size={13} />} onClick={() => { setFormError(''); setCreateOpen(true); }}>创建密钥</Button>
          </div>
        </div>
      </div>

      <div className="rr-panel rr-panel--flush">
        {keysQuery.isLoading ? <div style={{ padding: 16 }}><Skeleton variant="table" rows={8} /></div> : keysQuery.isError ? (
          <ErrorState title="访问密钥加载失败" onRetry={() => void keysQuery.refetch()} />
        ) : filtered.length === 0 ? (
          <EmptyState icon={<KeyRound size={22} />} title={keys.length === 0 ? '暂无访问密钥' : '没有符合筛选条件的密钥'} description={keys.length === 0 ? '创建密钥后，Agent 可通过 MCP 访问项目上下文。' : '可清除筛选或搜索条件查看全部密钥。'} actions={keys.length > 0 ? <Button variant="secondary" size="sm" onClick={() => { setKeyword(''); setRoleFilter(''); setStatusFilter(''); }}>清除筛选</Button> : undefined} />
        ) : (
          <Table<McpKey> dataSource={filtered} columns={columns} rowKey="key_id" size="small" scroll={{ x: 1140 }} pagination={{ pageSize: 20, showSizeChanger: false, showTotal: (t) => `共 ${t} 把密钥` }} />
        )}
      </div>

      <Modal open={createOpen} title="创建访问密钥" okText="创建" cancelText="取消" confirmLoading={createMutation.isPending} onCancel={() => setCreateOpen(false)} onOk={() => {
        if (!form.name.trim()) { setFormError('请填写密钥名称'); return; }
        if (!form.projectId) { setFormError('请选择绑定项目'); return; }
        if (form.scopes.length === 0) { setFormError('至少选择一项权限范围'); return; }
        setFormError('');
        createMutation.mutate();
      }}>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          {formError && <div className="rr-banner error" role="alert">{formError}</div>}
          <FormField label="密钥名称" required htmlFor="mcp-key-name">
            <input id="mcp-key-name" className="knowledge-input" value={form.name} onChange={(e) => setForm((f) => ({ ...f, name: e.target.value }))} placeholder="如：opencode-local" />
          </FormField>
          <FormField label="绑定项目" required htmlFor="mcp-key-project">
            <select id="mcp-key-project" className="knowledge-select" style={{ width: '100%' }} value={form.projectId} onChange={(e) => setForm((f) => ({ ...f, projectId: e.target.value }))}>
              <option value="">请选择项目</option>
              {(projectsQuery.data?.items ?? []).map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
            </select>
          </FormField>
          <FormField label="访问角色" htmlFor="mcp-key-role">
            <select id="mcp-key-role" className="knowledge-select" style={{ width: '100%' }} value={form.role} onChange={(e) => setForm((f) => ({ ...f, role: e.target.value as 'dev' | 'pm' | 'admin' }))}>
              <option value="dev">开发（dev）</option><option value="pm">PM（pm）</option><option value="admin">管理员（admin）</option>
            </select>
          </FormField>
          <div className="rr-field">
            <span className="rr-field-label">权限范围（Scope）</span>
            <div style={{ display: 'flex', gap: 16 }}>
              {[['read', '读取项目上下文'], ['write', '写入 / 提交候选']].map(([val, label]) => (
                <Checkbox key={val} checked={form.scopes.includes(val)} onChange={(e) => setForm((f) => ({ ...f, scopes: e.target.checked ? [...f.scopes, val] : f.scopes.filter((s) => s !== val) }))}>{label}</Checkbox>
              ))}
            </div>
          </div>
        </div>
      </Modal>

      <Modal open={!!createdKey} title="请立即保存访问密钥" footer={<Button variant="primary" onClick={() => setCreatedKey(null)}>我已保存密钥</Button>} onCancel={() => setCreatedKey(null)} maskClosable={false} closable={false}>
        {createdKey && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            <div className="rr-banner warning"><AlertTriangle size={15} /> 原始密钥只展示这一次，关闭后无法再次查看，请复制并妥善保存。</div>
            <div style={{ display: 'flex', gap: 8, alignItems: 'center', padding: 10, border: '1px solid var(--color-border)', borderRadius: 'var(--radius-md)', background: 'var(--color-bg)' }}>
              <code className="mono" style={{ flex: 1, wordBreak: 'break-all' }}>{createdKey.raw_key}</code>
              <Button variant="secondary" size="sm" icon={<Copy size={13} />} onClick={() => { void navigator.clipboard?.writeText(createdKey.raw_key); message.success('密钥已复制'); }}>复制</Button>
            </div>
            <div className="rr-muted">密钥名称：{createdKey.name} · 角色：{createdKey.role ?? '—'} · 权限：{createdKey.scopes?.join(', ')}</div>
          </div>
        )}
      </Modal>

      <ConfirmDialog open={!!revokeTarget} title={`撤销密钥「${revokeTarget?.name ?? ''}」？`} description="撤销后使用该密钥的 Agent 将立即无法访问 MCP 服务。" impact="撤销不可恢复，如需恢复访问请创建新密钥。" confirmText="确认撤销" danger loading={revokeMutation.isPending} onCancel={() => setRevokeTarget(null)} onConfirm={() => { if (revokeTarget) revokeMutation.mutate(revokeTarget.key_id); }} />
      <ConfirmDialog open={!!rotateTarget} title={`轮换密钥「${rotateTarget?.name ?? ''}」？`} description="轮换会生成新的原始密钥，旧密钥立即失效。" impact="请准备好保存新密钥。" confirmText="确认轮换" loading={rotateMutation.isPending} onCancel={() => setRotateTarget(null)} onConfirm={() => { if (rotateTarget) rotateMutation.mutate(rotateTarget.key_id); }} />
    </div>
  );
}

function AuditTab() {
  const [keyword, setKeyword] = useState('');
  const [debounced, setDebounced] = useState('');
  const [outcome, setOutcome] = useState('');
  const [page, setPage] = useState(1);
  const [detail, setDetail] = useState<McpAuditLog | null>(null);
  useEffect(() => {
    const timer = window.setTimeout(() => { setDebounced(keyword.trim()); setPage(1); }, 300);
    return () => window.clearTimeout(timer);
  }, [keyword]);
  const limit = 20;
  const auditQuery = useQuery({
    queryKey: ['mcp-audit', debounced, outcome, page],
    queryFn: () => getMcpAudit({ q: debounced || undefined, outcome: outcome || undefined, limit, offset: (page - 1) * limit }),
    retry: false,
    placeholderData: (prev) => prev,
  });
  const entries = auditQuery.data?.entries ?? [];
  const total = auditQuery.data?.total ?? 0;
  const hasFilter = Boolean(keyword || debounced || outcome);

  const columns: ColumnsType<McpAuditLog> = [
    { title: '时间', dataIndex: 'timestamp', key: 'time', width: 144, render: (v: string) => <span style={{ whiteSpace: 'nowrap', fontSize: 'var(--text-xs)' }}>{formatDateTime(v)}</span> },
    { title: '工具', dataIndex: 'tool_name', key: 'tool', width: 160, render: (v: string) => <span className="mono">{v}</span> },
    { title: '结果', key: 'outcome', width: 88, render: (_: unknown, r) => <StatusBadge label={r.outcome === 'success' ? '成功' : r.outcome === 'degraded' ? '降级' : '失败'} tone={r.outcome === 'success' ? 'success' : r.outcome === 'degraded' ? 'warning' : 'error'} size="small" /> },
    { title: '耗时', dataIndex: 'duration_ms', key: 'duration', width: 88, render: (v: number) => formatDurationMs(v) },
    { title: '密钥', dataIndex: 'key_name', key: 'key', width: 130, render: (v: string) => <span title={v}>{v || '—'}</span> },
    { title: '请求 ID', dataIndex: 'request_id', key: 'request_id', width: 120, render: (v?: string) => <span className="mono" title={v}>{v ? shortId(v, 10) : '—'}</span> },
    { title: '结果摘要', dataIndex: 'result_summary', key: 'summary', width: 220, render: (v: string, r) => <span title={v}>{r.error_message ? <span style={{ color: 'var(--state-error)' }}>{r.error_message}</span> : v}</span> },
    { title: '', key: 'detail', width: 70, render: (_: unknown, r) => <Button variant="ghost" size="sm" onClick={() => setDetail(r)}>详情</Button> },
  ];

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <div className="rr-filter-bar">
        <div className="rr-toolbar">
          <div style={{ position: 'relative', flex: '1 1 240px', maxWidth: 380 }}>
            <Search size={15} style={{ position: 'absolute', left: 10, top: '50%', transform: 'translateY(-50%)', color: 'var(--color-text-tertiary)' }} />
            <input className="knowledge-input" style={{ width: '100%', paddingLeft: 32 }} placeholder="搜索工具名、请求 ID、错误信息…" value={keyword} onChange={(e) => setKeyword(e.target.value)} aria-label="搜索调用日志" />
          </div>
          <select className="knowledge-select" value={outcome} onChange={(e) => { setOutcome(e.target.value); setPage(1); }} aria-label="按调用结果筛选">
            <option value="">全部结果</option><option value="success">成功</option><option value="degraded">降级</option><option value="error">失败</option>
          </select>
          {hasFilter && <Button variant="secondary" size="sm" onClick={() => { setKeyword(''); setDebounced(''); setOutcome(''); setPage(1); }}>清除筛选</Button>}
          <span className="rr-muted" style={{ marginLeft: 'auto' }}>共 {total} 条调用记录</span>
        </div>
      </div>
      <div className="rr-panel rr-panel--flush">
        {auditQuery.isLoading ? <div style={{ padding: 16 }}><Skeleton variant="table" rows={8} /></div> : auditQuery.isError ? (
          <ErrorState title="调用日志加载失败" onRetry={() => void auditQuery.refetch()} />
        ) : entries.length === 0 ? (
          <EmptyState icon={<FileJson size={22} />} title={hasFilter ? '没有符合筛选条件的日志' : '暂无调用日志'} description={hasFilter ? '可清除筛选查看全部日志。' : 'Agent 调用 MCP 工具后，日志会显示在这里。'} actions={hasFilter ? <Button variant="secondary" size="sm" onClick={() => { setKeyword(''); setOutcome(''); }}>清除筛选</Button> : undefined} />
        ) : (
          <Table<McpAuditLog> dataSource={entries} columns={columns} rowKey="entry_id" size="small" scroll={{ x: 1100 }} pagination={{ pageSize: limit, current: page, total, showSizeChanger: false, onChange: setPage, showTotal: (t) => `共 ${t} 条` }} />
        )}
      </div>
      <Modal open={!!detail} title="调用详情" footer={null} onCancel={() => setDetail(null)} width={680}>
        {detail && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            <div className="rr-definition" style={{ gridTemplateColumns: '100px minmax(0,1fr)' }}>
              <dt>工具</dt><dd className="mono">{detail.tool_name}</dd>
              <dt>时间</dt><dd>{formatDateTime(detail.timestamp)}</dd>
              <dt>耗时</dt><dd>{formatDurationMs(detail.duration_ms)}</dd>
              <dt>结果</dt><dd>{detail.outcome === 'success' ? '成功' : detail.outcome === 'degraded' ? '降级' : '失败'}</dd>
              <dt>请求 ID</dt><dd className="mono">{detail.request_id || '—'}</dd>
              <dt>密钥</dt><dd>{detail.key_name || '—'}</dd>
              <dt>摘要</dt><dd>{detail.result_summary || detail.error_message || '—'}</dd>
            </div>
            {detail.error_message && <div className="rr-banner error">{detail.error_message}</div>}
            {detail.degraded_reason && <div className="rr-banner warning">降级原因：{detail.degraded_reason}</div>}
            <JsonViewer value={{ arguments: detail.sanitized_arguments, error_code: detail.error_code, response_chars: detail.response_chars, returned_count: detail.returned_count }} summary="查看请求参数与返回摘要" defaultOpen maxLines={12} />
          </div>
        )}
      </Modal>
    </div>
  );
}
