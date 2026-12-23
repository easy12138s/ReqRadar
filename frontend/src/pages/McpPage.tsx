import { useMemo, useState } from 'react';
import type { CSSProperties, ReactNode } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { Table, Empty, Spin, Modal, Input, message } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { Plus, Download, Ban, Search } from 'lucide-react';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';
import StatusTag from '@/components/ui/StatusTag';
import PulseDot from '@/components/ui/PulseDot';
import {
  listMcpKeys,
  createMcpKey,
  revokeMcpKey,
  getMcpAudit,
  getMcpConfig,
} from '@/api/mcp';
import type { McpKey, McpAuditLog } from '@/api/mcp';
import { listProjects } from '@/api/projects';
import { formatDateTime, formatTimeAgo } from '@/utils/format';

type TabId = 'keys' | 'audit';

const AUDIT_STATUS_FILTERS = [
  { value: 'all', label: '全部状态' },
  { value: 'success', label: '成功' },
  { value: 'failed', label: '失败' },
];

// 共享筛选控件样式：与设计系统变量对齐
const filterInputStyle: CSSProperties = {
  height: '32px',
  padding: '0 10px',
  fontSize: 'var(--text-sm)',
  color: 'var(--color-text-primary)',
  background: 'var(--color-surface)',
  border: '1px solid var(--color-border)',
  borderRadius: 'var(--radius-sm)',
  outline: 'none',
  minWidth: '160px',
};

export default function McpPage() {
  const [activeTab, setActiveTab] = useState<TabId>('keys');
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
        subtitle="管理 MCP 访问密钥与调用审计"
        back
        backTo="/settings"
        actions={
          <span style={{ display: 'inline-flex', alignItems: 'center', gap: '6px' }}>
            <PulseDot color={mcpRunning ? 'var(--state-success)' : 'var(--state-error)'} size={8} />
            <StatusTag
              color={mcpRunning ? 'var(--state-success)' : 'var(--state-error)'}
              bg={mcpRunning ? 'var(--state-success-bg)' : 'var(--state-error-bg)'}
              label={!mcpKnown ? 'MCP 状态加载中' : mcpRunning ? 'MCP Server 运行中' : 'MCP Server 未运行'}
              size="small"
            />
          </span>
        }
      />
      <TabBar active={activeTab} onChange={setActiveTab} />
      <div style={{ marginTop: '20px' }}>
        {activeTab === 'keys' && <KeysTab />}
        {activeTab === 'audit' && <AuditTab />}
      </div>
    </div>
  );
}

/** Tab 栏：本地 state 管理选中项 */
function TabBar({ active, onChange }: { active: TabId; onChange: (id: TabId) => void }) {
  const tabs: { id: TabId; label: string }[] = [
    { id: 'keys', label: '访问密钥' },
    { id: 'audit', label: '调用日志' },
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
              padding: '8px 16px',
              fontSize: 'var(--text-sm)',
              fontWeight: isActive ? 600 : 500,
              color: isActive ? 'var(--color-text-primary)' : 'var(--color-text-tertiary)',
              background: 'transparent',
              border: 'none',
              borderBottom: isActive ? '2px solid var(--color-primary)' : '2px solid transparent',
              cursor: 'pointer',
              transition: 'all var(--transition-fast)',
              marginBottom: '-1px',
            }}
          >
            {tab.label}
          </button>
        );
      })}
    </div>
  );
}

// ── 访问密钥 Tab ──────────────────────────────────────────

function KeysTab() {
  const queryClient = useQueryClient();
  const [createModalOpen, setCreateModalOpen] = useState(false);
  const [newKeyName, setNewKeyName] = useState('');
  const [newKeyProjectId, setNewKeyProjectId] = useState('');
  const [newKeyRole, setNewKeyRole] = useState<'admin' | 'pm' | 'dev'>('pm');
  const [newKeyScopes, setNewKeyScopes] = useState<string[]>(['read']);
  const [createdKey, setCreatedKey] = useState<string | null>(null);

  const { data, isLoading, isError } = useQuery({
    queryKey: ['mcp-keys'],
    queryFn: listMcpKeys,
  });
  const { data: projectsData } = useQuery({
    queryKey: ['projects', 'mcp-key-select'],
    queryFn: () => listProjects({ limit: 100 }),
  });
  const projects = projectsData?.items ?? [];

  const keys = data?.keys ?? [];

  const createMutation = useMutation({
    mutationFn: (payload: { name: string; projectId: string; role: 'admin' | 'pm' | 'dev'; scopes: string[] }) =>
      createMcpKey(payload.name, payload.projectId, payload.scopes, payload.role),
    onSuccess: (created) => {
      message.success('密钥创建成功');
      void queryClient.invalidateQueries({ queryKey: ['mcp-keys'] });
      // 创建成功后一次性展示完整密钥（后端仅返回一次 raw_key）
      setCreatedKey(created.raw_key);
      setCreateModalOpen(false);
      setNewKeyName('');
      setNewKeyProjectId('');
      setNewKeyScopes(['read']);
      setNewKeyRole('pm');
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
    onError: () => {
      message.error('撤销失败，请重试');
    },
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

  const handleCopyCreated = async () => {
    if (!createdKey) return;
    try {
      await navigator.clipboard.writeText(createdKey);
      message.success('密钥已复制');
    } catch {
      message.error('复制失败，请手动选择密钥文本复制');
    }
  };

  const handleExport = () => {
    // 导出当前密钥列表为 JSON 文件（不含完整密钥，仅元数据）
    try {
      const blob = new Blob([JSON.stringify({ keys }, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `mcp-keys-${Date.now()}.json`;
      a.click();
      URL.revokeObjectURL(url);
      message.success('配置已导出');
    } catch {
      message.error('导出失败');
    }
  };

  const handleCreate = () => {
    const name = newKeyName.trim();
    if (!name) {
      message.warning('请输入密钥名称');
      return;
    }
    if (!newKeyProjectId) {
      message.warning('请选择绑定项目');
      return;
    }
    createMutation.mutate({
      name,
      projectId: newKeyProjectId,
      role: newKeyRole,
      scopes: newKeyScopes,
    });
  };

  // 统计：活跃 = status 为 active 且未撤销；撤销 = status 为 revoked 或 revoked_at 非空
  const isRevoked = (k: McpKey) => k.status === 'revoked' || !!k.revoked_at;
  const activeCount = keys.filter((k) => !isRevoked(k)).length;
  const revokedCount = keys.filter((k) => isRevoked(k)).length;

  const columns: ColumnsType<McpKey> = [
    {
      title: '名称',
      dataIndex: 'name',
      key: 'name',
      render: (name: string) => (
        <span style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-primary)', fontWeight: 500 }}>
          {name}
        </span>
      ),
    },
    {
      title: '密钥前缀',
      dataIndex: 'key_prefix',
      key: 'key_prefix',
      render: (prefix: string) => (
        <span style={{ fontFamily: 'var(--font-mono)', fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>
          {prefix}…
        </span>
      ),
    },
    {
      title: '绑定项目',
      dataIndex: 'project_id',
      key: 'project_id',
      ellipsis: true,
      render: (pid: string | null | undefined) => {
        const project = projects.find((p) => p.id === pid);
        return (
          <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)' }}>
            {project?.name ?? pid ?? '-'}
          </span>
        );
      },
    },
    {
      title: '角色',
      dataIndex: 'role',
      key: 'role',
      width: 80,
      render: (role: string | undefined) => (
        <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)' }}>
          {role ?? '-'}
        </span>
      ),
    },
    {
      title: '权限范围',
      dataIndex: 'scopes',
      key: 'scopes',
      width: 120,
      render: (scopes: string[] | undefined) => (
        <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>
          {(scopes ?? []).join(', ') || '-'}
        </span>
      ),
    },
    {
      title: '创建时间',
      dataIndex: 'created_at',
      key: 'created_at',
      width: 160,
      render: (t: string) => (
        <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>
          {formatDateTime(t)}
        </span>
      ),
    },
    {
      title: '最后使用',
      dataIndex: 'last_used_at',
      key: 'last_used_at',
      width: 140,
      render: (t: string | null) => (
        <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>
          {formatTimeAgo(t)}
        </span>
      ),
    },
    {
      title: '状态',
      dataIndex: 'is_active',
      key: 'status',
      width: 100,
      render: (_: boolean, record: McpKey) => {
        if (isRevoked(record)) {
          return <StatusTag color="var(--color-text-tertiary)" bg="var(--color-bg-tertiary)" label="已撤销" size="small" />;
        }
        return <StatusTag color="var(--state-success)" bg="var(--state-success-bg)" label="活跃" size="small" />;
      },
    },
    {
      title: '操作',
      key: 'action',
      width: 100,
      render: (_: unknown, record: McpKey) => (
        <Button
          variant="danger"
          size="small"
          icon={<Ban size={12} />}
          disabled={isRevoked(record) || revokeMutation.isPending}
          onClick={() => handleRevoke(record)}
        >
          撤销
        </Button>
      ),
    },
  ];

  return (
    <div>
      <StatsRow stats={[
        { label: '总密钥数', value: keys.length, color: 'var(--color-text-primary)' },
        { label: '活跃数', value: activeCount, color: 'var(--state-success)' },
        { label: '撤销数', value: revokedCount, color: 'var(--color-text-tertiary)' },
      ]} />
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '12px' }}>
        <h3 style={{ fontSize: 'var(--text-base)', fontWeight: 600, color: 'var(--color-text-primary)', margin: 0 }}>
          密钥列表
        </h3>
        <div style={{ display: 'flex', gap: '8px' }}>
          <Button variant="ghost" icon={<Download size={14} />} onClick={handleExport}>导出配置</Button>
          <Button variant="primary" icon={<Plus size={14} />} onClick={() => setCreateModalOpen(true)}>创建密钥</Button>
        </div>
      </div>
      <TableWrapper isLoading={isLoading} isError={isError} isEmpty={keys.length === 0}>
        <Table<McpKey>
          dataSource={keys}
          columns={columns}
          rowKey="key_id"
          size="small"
          pagination={{ pageSize: 10, size: 'small' }}
        />
      </TableWrapper>
      <Modal
        title="创建访问密钥"
        open={createModalOpen}
        onCancel={() => {
          setCreateModalOpen(false);
          setNewKeyName('');
          setNewKeyProjectId('');
          setNewKeyScopes(['read']);
          setNewKeyRole('pm');
        }}
        onOk={handleCreate}
        okText="创建"
        cancelText="取消"
        confirmLoading={createMutation.isPending}
      >
        <div style={{ marginTop: 8, display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div>
            <label style={{ display: 'block', fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)', marginBottom: 6 }}>
              密钥名称
            </label>
            <Input
              placeholder="例如：CI 流水线"
              value={newKeyName}
              onChange={(e) => setNewKeyName(e.target.value)}
              onPressEnter={handleCreate}
              maxLength={64}
            />
          </div>
          <div>
            <label style={{ display: 'block', fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)', marginBottom: 6 }}>
              绑定项目（Key 仅能访问该项目知识/会话）
            </label>
            <select
              value={newKeyProjectId}
              onChange={(e) => setNewKeyProjectId(e.target.value)}
              style={{ ...filterInputStyle, width: '100%' }}
            >
              <option value="">请选择项目</option>
              {projects.map((p) => (
                <option key={p.id} value={p.id}>{p.name}</option>
              ))}
            </select>
          </div>
          <div style={{ display: 'flex', gap: 12 }}>
            <div style={{ flex: 1 }}>
              <label style={{ display: 'block', fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)', marginBottom: 6 }}>
                角色
              </label>
              <select
                value={newKeyRole}
                onChange={(e) => {
                  const role = e.target.value as 'admin' | 'pm' | 'dev';
                  setNewKeyRole(role);
                  if (role !== 'admin' && newKeyScopes.includes('admin')) {
                    setNewKeyScopes(['read', 'write']);
                  }
                }}
                style={{ ...filterInputStyle, width: '100%' }}
              >
                <option value="pm">pm（可检索/提交候选）</option>
                <option value="dev">dev（开发资产/候选）</option>
                <option value="admin">admin（管理/审批工具）</option>
              </select>
            </div>
            <div style={{ flex: 1 }}>
              <label style={{ display: 'block', fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)', marginBottom: 6 }}>
                权限范围
              </label>
              <select
                value={
                  newKeyScopes.includes('admin')
                    ? 'admin'
                    : newKeyScopes.includes('write')
                      ? 'write'
                      : 'read'
                }
                onChange={(e) => {
                  const scope = e.target.value;
                  if (scope === 'admin') {
                    setNewKeyRole('admin');
                    setNewKeyScopes(['read', 'write', 'admin']);
                  } else if (scope === 'write') {
                    setNewKeyScopes(['read', 'write']);
                  } else {
                    setNewKeyScopes(['read']);
                  }
                }}
                style={{ ...filterInputStyle, width: '100%' }}
              >
                <option value="read">只读（read）</option>
                <option value="write">读写（read + write）</option>
                <option value="admin">管理（read + write + admin）</option>
              </select>
            </div>
          </div>
        </div>
      </Modal>
      <Modal
        title="密钥已创建"
        open={createdKey !== null}
        onCancel={() => setCreatedKey(null)}
        footer={[
          <Button key="copy" variant="primary" onClick={() => { void handleCopyCreated(); }}>
            复制密钥
          </Button>,
          <Button key="close" variant="ghost" onClick={() => setCreatedKey(null)}>
            我已保存
          </Button>,
        ]}
      >
        <p style={{ marginBottom: 8 }}>请妥善保存以下密钥，关闭后将无法再次查看：</p>
        <code
          style={{
            display: 'block',
            padding: 10,
            background: 'var(--color-bg)',
            border: '1px solid var(--color-border)',
            borderRadius: 4,
            fontFamily: 'var(--font-mono)',
            fontSize: 12,
            wordBreak: 'break-all',
            userSelect: 'all',
          }}
        >
          {createdKey}
        </code>
      </Modal>
    </div>
  );
}

// ── 调用日志 Tab ──────────────────────────────────────────

function AuditTab() {
  const [search, setSearch] = useState('');
  const [toolFilter, setToolFilter] = useState('all');
  const [statusFilter, setStatusFilter] = useState('all');

  const { data, isLoading, isError } = useQuery({
    queryKey: ['mcp-audit'],
    queryFn: () => getMcpAudit({ limit: 200 }),
  });

  // 用 useMemo 稳定 logs 引用，避免 ?? [] 每次渲染产生新数组导致下游 useMemo 失效
  const logs = useMemo(() => data?.entries ?? [], [data]);

  // 工具下拉选项从数据中动态聚合，避免硬编码
  const toolOptions = useMemo(() => {
    const set = new Set<string>();
    logs.forEach((l) => set.add(l.tool_name));
    return Array.from(set).sort();
  }, [logs]);

  // 客户端过滤：搜索匹配工具名/结果摘要，叠加工具与状态筛选
  const filteredLogs = useMemo(() => {
    const keyword = search.trim().toLowerCase();
    return logs.filter((l) => {
      if (toolFilter !== 'all' && l.tool_name !== toolFilter) return false;
      if (statusFilter === 'success' && !l.success) return false;
      if (statusFilter === 'failed' && l.success) return false;
      if (keyword) {
        const haystack = `${l.tool_name} ${l.result_summary} ${l.error_message ?? ''}`.toLowerCase();
        if (!haystack.includes(keyword)) return false;
      }
      return true;
    });
  }, [logs, search, toolFilter, statusFilter]);

  const columns: ColumnsType<McpAuditLog> = [
    {
      title: '时间',
      dataIndex: 'timestamp',
      key: 'timestamp',
      width: 160,
      render: (t: string) => (
        <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>
          {formatDateTime(t)}
        </span>
      ),
    },
    {
      title: '调用者',
      key: 'caller',
      width: 140,
      render: (_: unknown, record: McpAuditLog) => (
        <span style={{ fontFamily: 'var(--font-mono)', fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)' }}>
          {record.key_name || (record.key_id ? record.key_id : '匿名')}
        </span>
      ),
    },
    {
      title: '工具',
      dataIndex: 'tool_name',
      key: 'tool_name',
      render: (name: string) => (
        <span style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-primary)', fontFamily: 'var(--font-mono)' }}>
          {name}
        </span>
      ),
    },
    {
      title: '状态码',
      dataIndex: 'success',
      key: 'status',
      width: 100,
      // 后端仅返回 success 布尔，权限拒绝与执行失败统一标为失败（详情见 error_message）
      render: (success: boolean) => (
        <StatusTag
          color={success ? 'var(--state-success)' : 'var(--state-error)'}
          bg={success ? 'var(--state-success-bg)' : 'var(--state-error-bg)'}
          label={success ? '成功' : '失败'}
          size="small"
        />
      ),
    },
    {
      title: '响应时间',
      dataIndex: 'duration_ms',
      key: 'duration_ms',
      width: 120,
      render: (ms: number) => (
        <span style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)' }}>
          {ms} ms
        </span>
      ),
    },
  ];

  return (
    <div>
      <div style={{ display: 'flex', gap: '8px', marginBottom: '16px', flexWrap: 'wrap' }}>
        <div style={{ position: 'relative', display: 'inline-flex', alignItems: 'center' }}>
          <Search size={14} style={{ position: 'absolute', left: '10px', color: 'var(--color-text-tertiary)', pointerEvents: 'none' }} />
          <input
            type="text"
            placeholder="搜索工具名或结果…"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            style={{ ...filterInputStyle, paddingLeft: '30px' }}
          />
        </div>
        <select value={toolFilter} onChange={(e) => setToolFilter(e.target.value)} style={filterInputStyle}>
          <option value="all">全部工具</option>
          {toolOptions.map((t) => (
            <option key={t} value={t}>{t}</option>
          ))}
        </select>
        <select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)} style={filterInputStyle}>
          {AUDIT_STATUS_FILTERS.map((s) => (
            <option key={s.value} value={s.value}>{s.label}</option>
          ))}
        </select>
      </div>
      <TableWrapper isLoading={isLoading} isError={isError} isEmpty={filteredLogs.length === 0}>
        <Table<McpAuditLog>
          dataSource={filteredLogs}
          columns={columns}
          rowKey="entry_id"
          size="small"
          pagination={{ pageSize: 15, size: 'small' }}
        />
      </TableWrapper>
    </div>
  );
}

// ── 通用子组件 ──────────────────────────────────────────

/** 统计行：多个指标横向排列 */
function StatsRow({ stats }: { stats: { label: string; value: number; color: string }[] }) {
  return (
    <div style={{ display: 'grid', gridTemplateColumns: `repeat(${stats.length}, 1fr)`, gap: '16px', marginBottom: '20px' }}>
      {stats.map((s) => (
        <div
          key={s.label}
          style={{
            background: 'var(--color-surface)',
            border: '1px solid var(--color-border)',
            borderRadius: 'var(--radius-md)',
            padding: '16px 20px',
          }}
        >
          <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)', textTransform: 'uppercase', letterSpacing: 'var(--tracking-wide)', marginBottom: '6px' }}>
            {s.label}
          </div>
          <div style={{ fontSize: 'var(--text-2xl)', fontWeight: 600, color: s.color }}>
            {s.value}
          </div>
        </div>
      ))}
    </div>
  );
}

/** 表格容器：统一处理加载中 / 错误 / 空状态，避免数据加载失败导致页面崩溃 */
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
      <div style={{ background: 'var(--color-surface)', border: '1px solid var(--color-border)', borderRadius: 'var(--radius-md)', padding: '40px 0' }}>
        <Empty description="数据加载失败，请稍后重试" />
      </div>
    );
  }
  if (isEmpty) {
    return (
      <div style={{ background: 'var(--color-surface)', border: '1px solid var(--color-border)', borderRadius: 'var(--radius-md)', padding: '40px 0' }}>
        <Empty description="暂无数据" />
      </div>
    );
  }
  return <>{children}</>;
}
