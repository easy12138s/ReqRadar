import { useState, useMemo } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Table, Spin, Empty } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { Search } from 'lucide-react';
import { listSessions } from '@/api/sessions';
import { sessionStatusConfig } from '@/constants/statusMappings';
import type { SessionResponse, SessionStatus } from '@/types';
import { formatTimeAgo } from '@/utils/format';
import PageHeader from '@/components/ui/PageHeader';
import StatusTag from '@/components/ui/StatusTag';
import Button from '@/components/ui/Button';

/**
 * 分析会话列表页
 * 路由：/sessions
 * 拉取最近 100 条会话，支持按状态/关键词在客户端过滤，行点击进入详情
 */
export default function SessionListPage({ projectId }: { projectId?: string }) {
  const navigate = useNavigate();
  const params = useParams<{ projectId?: string }>();
  const effectiveProjectId = projectId ?? params.projectId;
  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState<SessionStatus | ''>('');

  const { data, isLoading } = useQuery({
    queryKey: ['sessions', effectiveProjectId ?? 'all'],
    queryFn: () =>
      listSessions({
        limit: 100,
        ...(effectiveProjectId ? { project_id: effectiveProjectId } : {}),
      }),
  });

  const allSessions = useMemo(() => data?.sessions ?? [], [data]);

  // 客户端过滤：状态 + 关键词（匹配 session_id 与 requirement_text）
  const filteredSessions = useMemo(() => {
    const keyword = search.trim().toLowerCase();
    return allSessions.filter((s) => {
      if (statusFilter && s.status !== statusFilter) return false;
      if (keyword) {
        const haystack = `${s.session_id} ${s.requirement_text ?? ''}`.toLowerCase();
        if (!haystack.includes(keyword)) return false;
      }
      return true;
    });
  }, [allSessions, search, statusFilter]);

  const columns: ColumnsType<SessionResponse> = [
    {
      title: '需求摘要',
      dataIndex: 'requirement_text',
      key: 'requirement_text',
      ellipsis: true,
      render: (text: string | null) => (
        <span style={{ color: 'var(--color-text-primary)' }}>
          {text ? (text.length > 60 ? `${text.slice(0, 60)}...` : text) : '未命名会话'}
        </span>
      ),
    },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      width: 110,
      render: (status: SessionStatus) => {
        const cfg = sessionStatusConfig[status];
        return <StatusTag color={cfg.color} bg={cfg.bg} label={cfg.label} size="small" />;
      },
    },
    {
      title: '推理步骤',
      dataIndex: 'total_reasoning_steps',
      key: 'total_reasoning_steps',
      width: 100,
      sorter: (a, b) => a.total_reasoning_steps - b.total_reasoning_steps,
      render: (n: number) => (
        <span style={{ fontFamily: 'var(--font-mono)', color: 'var(--color-text-secondary)' }}>{n}</span>
      ),
    },
    {
      title: '检查点版本',
      dataIndex: 'last_checkpoint_version',
      key: 'last_checkpoint_version',
      width: 110,
      sorter: (a, b) => a.last_checkpoint_version - b.last_checkpoint_version,
      render: (v: number) => (
        <span style={{ fontFamily: 'var(--font-mono)', color: 'var(--color-text-secondary)' }}>v{v}</span>
      ),
    },
    {
      title: '创建时间',
      dataIndex: 'created_at',
      key: 'created_at',
      width: 120,
      sorter: (a, b) => new Date(a.created_at).getTime() - new Date(b.created_at).getTime(),
      render: (t: string) => (
        <span style={{ color: 'var(--color-text-tertiary)', fontSize: 'var(--text-xs)' }}>{formatTimeAgo(t)}</span>
      ),
    },
    {
      title: '操作',
      key: 'action',
      width: 90,
      render: (_: unknown, record: SessionResponse) => (
        // 阻止事件冒泡，避免触发整行点击跳转
        <Button
          variant="ghost"
          size="small"
          onClick={(e) => {
            e.stopPropagation();
            navigate(`/sessions/${record.session_id}`);
          }}
        >
          详情
        </Button>
      ),
    },
  ];

  if (isLoading) {
    return (
      <div style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', height: '400px' }}>
        <Spin size="large" />
      </div>
    );
  }

  return (
    <div>
      <PageHeader
        title={effectiveProjectId ? '项目分析' : '分析中心'}
        subtitle={effectiveProjectId ? '查看当前项目的分析会话与结果' : '跨项目查看与管理需求评估会话'}
        actions={
          effectiveProjectId ? (
            <Button
              variant="accent"
              size="small"
              onClick={() => navigate(`/analysis/new?projectId=${effectiveProjectId}`)}
            >
              新建分析
            </Button>
          ) : undefined
        }
      />

      {/* 过滤栏：状态 select + 搜索框 */}
      <div style={filterBarStyle}>
        <div style={{ display: 'flex', alignItems: 'center', gap: '12px' }}>
          <select
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value as SessionStatus | '')}
            style={filterSelectStyle}
          >
            <option value="">全部状态</option>
            {(Object.entries(sessionStatusConfig) as [SessionStatus, { label: string }][]).map(([key, cfg]) => (
              <option key={key} value={key}>{cfg.label}</option>
            ))}
          </select>
          <div style={{ position: 'relative', flex: 1, minWidth: 0 }}>
            <Search
              size={16}
              style={{
                position: 'absolute',
                left: '10px',
                top: '50%',
                transform: 'translateY(-50%)',
                color: 'var(--color-text-tertiary)',
                pointerEvents: 'none',
              }}
            />
            <input
              type="text"
              placeholder="搜索需求摘要..."
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              style={searchInputStyle}
              onFocus={(e) => { e.currentTarget.style.borderColor = 'var(--rr-accent)'; }}
              onBlur={(e) => { e.currentTarget.style.borderColor = 'var(--color-border)'; }}
            />
          </div>
        </div>
      </div>

      {/* 会话表格（antd Table，样式已被全局 CSS 覆盖） */}
      <div style={tableBoxStyle}>
        {filteredSessions.length === 0 ? (
          <div style={{ padding: '48px 0' }}>
            <Empty description="暂无会话" />
          </div>
        ) : (
          <Table<SessionResponse>
            dataSource={filteredSessions}
            columns={columns}
            rowKey="session_id"
            size="small"
            pagination={{ pageSize: 20, showSizeChanger: false }}
            onRow={(record) => ({
              onClick: () => navigate(`/sessions/${record.session_id}`),
              style: { cursor: 'pointer' },
            })}
          />
        )}
      </div>
    </div>
  );
}

/* ===================== 共享样式 ===================== */

const filterBarStyle = {
  background: 'var(--color-surface)',
  border: '1px solid var(--color-border)',
  borderRadius: 'var(--radius-lg)',
  padding: '16px',
  marginBottom: '20px',
} as const;

const filterSelectStyle = {
  height: '32px',
  padding: '0 28px 0 10px',
  fontSize: 'var(--text-xs)',
  fontFamily: 'inherit',
  background: 'var(--color-bg)',
  border: '1px solid var(--color-border)',
  borderRadius: 'var(--radius-sm)',
  outline: 'none',
  color: 'var(--color-text-primary)',
  cursor: 'pointer',
  appearance: 'none',
  flexShrink: 0,
} as const;

const searchInputStyle = {
  width: '100%',
  height: '36px',
  padding: '0 12px 0 34px',
  fontSize: 'var(--text-sm)',
  fontFamily: 'inherit',
  background: 'var(--color-bg)',
  border: '1px solid var(--color-border)',
  borderRadius: 'var(--radius-md)',
  outline: 'none',
  color: 'var(--color-text-primary)',
  boxSizing: 'border-box',
  transition: 'border-color var(--transition-fast)',
} as const;

const tableBoxStyle = {
  background: 'var(--color-surface)',
  border: '1px solid var(--color-border)',
  borderRadius: 'var(--radius-lg)',
  overflow: 'hidden',
} as const;
