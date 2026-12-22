import { useState, type ReactNode } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Table, Empty } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { Plus, Sparkles, BookMarked, GitBranch, FileCheck, AlertTriangle, ChevronRight } from 'lucide-react';
import { listSessions } from '@/api/sessions';
import { getRecentKnowledge, getHotTopics } from '@/api/knowledge';
import type { SessionResponse, SessionStatus } from '@/types';
import { sessionStatusConfig } from '@/constants/statusMappings';
import { formatTimeAgo, truncateId, formatNumber } from '@/utils/format';
import StatCard from '@/components/ui/StatCard';
import StatusTag from '@/components/ui/StatusTag';
import Button from '@/components/ui/Button';

/** 知识类型 → 图标/配色/中文标签 映射（Dashboard 卡片用） */
interface KnowledgeTypeStyle {
  icon: ReactNode;
  iconBg: string;
  iconColor: string;
  label: string;
}

const knowledgeTypeConfig: Record<string, KnowledgeTypeStyle> = {
  ProjectProfile: { icon: <Sparkles size={14} />, iconBg: '#F0F9FF', iconColor: '#0EA5E9', label: '项目画像' },
  Glossary: { icon: <BookMarked size={14} />, iconBg: '#FAF5FF', iconColor: '#7C3AED', label: '术语' },
  Decision: { icon: <GitBranch size={14} />, iconBg: '#EFF6FF', iconColor: '#2563EB', label: '决策' },
  Constraint: { icon: <FileCheck size={14} />, iconBg: '#F0FDF4', iconColor: '#16A34A', label: '规范' },
  Risk: { icon: <AlertTriangle size={14} />, iconBg: '#FEF2F2', iconColor: '#DC2626', label: '风险' },
  Requirement: { icon: <FileCheck size={14} />, iconBg: '#EFF6FF', iconColor: '#2563EB', label: '需求' },
  ModuleProfile: { icon: <BookMarked size={14} />, iconBg: '#FFF7ED', iconColor: '#EA580C', label: '模块' },
  Incident: { icon: <AlertTriangle size={14} />, iconBg: '#FEF2F2', iconColor: '#DC2626', label: '事件' },
  CodeSnippet: { icon: <FileCheck size={14} />, iconBg: '#EFF6FF', iconColor: '#2563EB', label: '代码' },
  Solution: { icon: <Sparkles size={14} />, iconBg: '#ECFDF5', iconColor: '#059669', label: '方案' },
  DesignIntent: { icon: <Sparkles size={14} />, iconBg: '#FAF5FF', iconColor: '#9333EA', label: '设计意图' },
  Pitfall: { icon: <AlertTriangle size={14} />, iconBg: '#FFF7ED', iconColor: '#EA580C', label: '踩坑' },
  // 兼容旧类型别名
  glossary: { icon: <BookMarked size={14} />, iconBg: '#FAF5FF', iconColor: '#7C3AED', label: '术语' },
  decision: { icon: <GitBranch size={14} />, iconBg: '#EFF6FF', iconColor: '#2563EB', label: '决策' },
  constraint: { icon: <FileCheck size={14} />, iconBg: '#F0FDF4', iconColor: '#16A34A', label: '规范' },
  risk: { icon: <AlertTriangle size={14} />, iconBg: '#FEF2F2', iconColor: '#DC2626', label: '风险' },
  requirement: { icon: <FileCheck size={14} />, iconBg: '#EFF6FF', iconColor: '#2563EB', label: '需求' },
  module_profile: { icon: <BookMarked size={14} />, iconBg: '#FFF7ED', iconColor: '#EA580C', label: '模块' },
  incident: { icon: <AlertTriangle size={14} />, iconBg: '#FEF2F2', iconColor: '#DC2626', label: '事件' },
  pattern: { icon: <Sparkles size={14} />, iconBg: '#F5F3FF', iconColor: '#7C3AED', label: '模式' },
};

const defaultKnowledgeStyle: KnowledgeTypeStyle = {
  icon: <BookMarked size={14} />,
  iconBg: '#F2F2F2',
  iconColor: '#555555',
  label: '知识',
};

/** 从 payload 中提取展示标题（各知识类型 payload 结构不一，按常见字段降级匹配） */
function extractKnowledgeTitle(payload: Record<string, unknown> | undefined): string {
  if (!payload || typeof payload !== 'object') return '';
  const candidates = ['title', 'name', 'term', 'summary', 'description', 'content'];
  for (const key of candidates) {
    const val = payload[key];
    if (typeof val === 'string' && val.trim()) return val.trim();
  }
  return '';
}

export default function DashboardPage() {
  const navigate = useNavigate();
  const [page, setPage] = useState(1);
  const pageSize = 10;

  const { data, isLoading } = useQuery({
    queryKey: ['sessions', 'dashboard'],
    queryFn: () => listSessions({ limit: 50 }),
    refetchInterval: 10_000,
  });

  const sessions = data?.sessions ?? [];
  const runningCount = sessions.filter((s) => s.status === 'RUNNING').length;
  const completedCount = sessions.filter((s) => s.status === 'COMPLETED').length;
  const totalReasoningSteps = sessions.reduce((sum, s) => sum + s.total_reasoning_steps, 0);

  const columns: ColumnsType<SessionResponse> = [
    {
      title: 'Session ID',
      dataIndex: 'session_id',
      key: 'session_id',
      width: 120,
      render: (id: string) => (
        <span style={{ fontFamily: 'var(--font-mono)', fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>
          {truncateId(id)}
        </span>
      ),
    },
    {
      title: '需求摘要',
      dataIndex: 'requirement_text',
      key: 'requirement_text',
      ellipsis: true,
      render: (text: string | null) => (
        <span style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-primary)' }}>
          {text ? (text.length > 60 ? `${text.slice(0, 60)}...` : text) : '—'}
        </span>
      ),
    },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      width: 100,
      render: (status: SessionStatus) => {
        const cfg = sessionStatusConfig[status];
        return <StatusTag color={cfg.color} bg={cfg.bg} label={cfg.label} size="small" />;
      },
    },
    {
      title: '推理步骤',
      dataIndex: 'total_reasoning_steps',
      key: 'steps',
      width: 90,
      render: (steps: number) => (
        <span style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)' }}>{steps}</span>
      ),
    },
    {
      title: '时间',
      dataIndex: 'created_at',
      key: 'created_at',
      width: 120,
      render: (t: string) => (
        <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>{formatTimeAgo(t)}</span>
      ),
    },
  ];

  return (
    <div>
      {/* 页头 */}
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: '24px' }}>
        <div style={{ minWidth: 0 }}>
          <h1 style={{ fontSize: 'var(--text-xl)', fontWeight: 600, color: 'var(--color-text-primary)', margin: '0 0 4px 0' }}>
            工作台
          </h1>
          <p style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-tertiary)', margin: 0 }}>
            你的需求分析概览
          </p>
        </div>
        <Button variant="primary" icon={<Plus size={16} />} onClick={() => navigate('/analysis/new')}>
          新建分析
        </Button>
      </div>

      {/* 统计卡行 */}
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(4, 1fr)', gap: '16px', marginBottom: '20px' }}>
        <StatCard label="进行中" value={runningCount} accentColor="#7C3AED" onClick={() => navigate('/sessions')} />
        <StatCard label="已完成" value={completedCount} accentColor="#16A34A" />
        <StatCard label="总会话数" value={sessions.length} accentColor="#2563EB" />
        <StatCard label="AI 推理步数" value={formatNumber(totalReasoningSteps)} accentColor="#7C3AED" />
      </div>

      {/* AI 洞察卡 */}
      <div
        style={{
          background: 'var(--color-surface)',
          border: '1px solid var(--color-border)',
          borderLeft: '3px solid rgba(124, 58, 237, 0.3)',
          borderRadius: 'var(--radius-md)',
          padding: '16px 20px',
          marginBottom: '20px',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: '6px', marginBottom: '12px' }}>
          <Sparkles size={14} style={{ color: '#7C3AED', flexShrink: 0 }} />
          <span
            style={{
              fontSize: 'var(--text-xs)',
              textTransform: 'uppercase',
              letterSpacing: 'var(--tracking-wide)',
              color: 'var(--color-text-tertiary)',
              fontWeight: 500,
            }}
          >
            会话洞察
          </span>
          <span style={{ fontSize: 11, color: 'var(--color-text-quaternary)' }}>基于最近会话数据实时统计</span>
        </div>
        <p style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)', lineHeight: 1.625, margin: '0 0 12px 0' }}>
          {sessions.length === 0
            ? '暂无会话数据。点击"新建分析"开始一次 AI 需求分析。'
            : (() => {
                const failedCount = sessions.filter((s) => s.status === 'FAILED' || s.status === 'ABORTED').length;
                const latest = sessions[0];
                const latestTitle = latest?.requirement_text ? latest.requirement_text.slice(0, 40) : '未命名会话';
                const latestStatus = latest ? (sessionStatusConfig[latest.status]?.label ?? latest.status) : '-';
                return `最近 ${sessions.length} 个会话：已完成 ${completedCount} 个，进行中 ${runningCount} 个，失败 ${failedCount} 个；最新会话「${latestTitle}」当前状态为${latestStatus}（${latest?.total_reasoning_steps ?? 0} 步推理）。`;
              })()}
        </p>
      </div>

      {/* 最近会话表格 */}
      <div
        style={{
          background: 'var(--color-surface)',
          border: '1px solid var(--color-border)',
          borderRadius: 'var(--radius-md)',
          marginBottom: '20px',
        }}
      >
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            padding: '16px 20px 0 20px',
          }}
        >
          <h2 style={{ fontSize: 'var(--text-base)', fontWeight: 600, color: 'var(--color-text-primary)', margin: 0 }}>
            最近分析
          </h2>
          <button
            onClick={() => navigate('/sessions')}
            style={{
              fontSize: 'var(--text-sm)',
              color: '#7C3AED',
              background: 'transparent',
              border: 'none',
              cursor: 'pointer',
              fontWeight: 500,
              display: 'flex',
              alignItems: 'center',
              gap: '4px',
            }}
          >
            查看全部
            <ChevronRight size={14} />
          </button>
        </div>
        <div style={{ padding: '12px 20px 16px 20px' }}>
          {sessions.length === 0 && !isLoading ? (
            <Empty description="暂无会话，点击上方按钮创建" style={{ padding: '40px 0' }} />
          ) : (
            <Table<SessionResponse>
              dataSource={sessions}
              columns={columns}
              rowKey="session_id"
              loading={isLoading}
              pagination={{ current: page, pageSize, total: sessions.length, onChange: setPage, size: 'small' }}
              size="small"
              onRow={(record) => ({
                onClick: () => navigate(`/sessions/${record.session_id}`),
                style: { cursor: 'pointer' },
              })}
            />
          )}
        </div>
      </div>

      {/* 底部双列：知识更新 + 热门领域 */}
      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '16px' }}>
        <KnowledgeUpdatesCard />
        <HotTopicsCard />
      </div>
    </div>
  );
}

/** 最近知识更新卡片（接入 /api/v2/knowledge/recent） */
function KnowledgeUpdatesCard() {
  const { data, isLoading } = useQuery({
    queryKey: ['knowledge', 'recent'],
    queryFn: () => getRecentKnowledge(4),
    refetchInterval: 60_000,
  });

  // 查询失败或加载中均降级为空数组，UI 显示空状态而非报错
  const items = data ?? [];

  return (
    <div
      style={{
        background: 'var(--color-surface)',
        border: '1px solid var(--color-border)',
        borderRadius: 'var(--radius-md)',
        padding: '16px 20px',
      }}
    >
      <h3 style={{ fontSize: 'var(--text-base)', fontWeight: 600, color: 'var(--color-text-primary)', margin: '0 0 12px 0' }}>
        最近知识更新
      </h3>
      <div>
        {!isLoading && items.length === 0 ? (
          <Empty description="暂无知识更新" style={{ padding: '20px 0' }} />
        ) : (
          items.map((item, i) => {
            const cfg = knowledgeTypeConfig[item.knowledge_type] ?? defaultKnowledgeStyle;
            const title = extractKnowledgeTitle(item.payload);
            return (
              <div
                key={item.id}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: '10px',
                  padding: '8px 0',
                  borderBottom: i < items.length - 1 ? '1px solid var(--color-divider)' : 'none',
                }}
              >
                <div
                  style={{
                    width: '28px',
                    height: '28px',
                    minWidth: '28px',
                    borderRadius: 'var(--radius-sm)',
                    background: cfg.iconBg,
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    color: cfg.iconColor,
                  }}
                >
                  {cfg.icon}
                </div>
                <div style={{ minWidth: 0, flex: 1 }}>
                  <div
                    style={{
                      fontSize: 'var(--text-sm)',
                      color: 'var(--color-text-primary)',
                      overflow: 'hidden',
                      textOverflow: 'ellipsis',
                      whiteSpace: 'nowrap',
                    }}
                  >
                    {title ? `${cfg.label}: ${title}` : cfg.label}
                  </div>
                  <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>
                    {formatTimeAgo(item.updated_at)}
                  </div>
                </div>
              </div>
            );
          })
        )}
      </div>
    </div>
  );
}

/** 热门领域标签云（接入 /api/v2/knowledge/topics） */
function HotTopicsCard() {
  const { data, isLoading } = useQuery({
    queryKey: ['knowledge', 'topics'],
    queryFn: () => getHotTopics(10),
    refetchInterval: 60_000,
  });

  // 查询失败或加载中均降级为空数组，UI 显示空状态而非报错
  const tags = data ?? [];
  const [hoveredIndex, setHoveredIndex] = useState<number | null>(null);

  return (
    <div
      style={{
        background: 'var(--color-surface)',
        border: '1px solid var(--color-border)',
        borderRadius: 'var(--radius-md)',
        padding: '16px 20px',
      }}
    >
      <h3 style={{ fontSize: 'var(--text-base)', fontWeight: 600, color: 'var(--color-text-primary)', margin: '0 0 12px 0' }}>
        热门领域
      </h3>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: '8px' }}>
        {!isLoading && tags.length === 0 ? (
          <Empty description="暂无热门领域" style={{ padding: '20px 0', width: '100%' }} />
        ) : (
          tags.map((tag, i) => {
            const label = knowledgeTypeConfig[tag.topic]?.label ?? tag.topic;
            return (
              <span
                key={tag.topic}
                onMouseEnter={() => setHoveredIndex(i)}
                onMouseLeave={() => setHoveredIndex(null)}
                style={{
                  display: 'inline-flex',
                  alignItems: 'center',
                  padding: '4px 12px',
                  borderRadius: '9999px',
                  fontSize: 'var(--text-xs)',
                  fontWeight: 500,
                  whiteSpace: 'nowrap',
                  background: hoveredIndex === i ? '#E2E2E2' : '#F2F2F2',
                  color: hoveredIndex === i ? '#333333' : '#555555',
                  transition: 'background var(--transition-fast), color var(--transition-fast)',
                  cursor: 'default',
                }}
              >
                {label} · {tag.count}
              </span>
            );
          })
        )}
      </div>
    </div>
  );
}
