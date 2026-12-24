import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useNavigate, useParams } from 'react-router-dom';
import { Empty, Spin } from 'antd';
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  BookOpen,
  Clock3,
  GitBranch,
  ListChecks,
  Network,
  Sparkles,
  TrendingUp,
} from 'lucide-react';
import type { ReactNode } from 'react';
import { getKnowledgeOverview } from '@/api/knowledge';
import type { KnowledgeAuditItem } from '@/types/knowledge';
import { DonutChart, HorizontalBarChart, VerticalBarChart } from '@/components/knowledge/KnowledgeCharts';
import NodeDetailDrawer from '@/components/knowledge/NodeDetailDrawer';
import { freshnessConfig, knowledgeTypeConfig } from '@/constants/statusMappings';
import {
  auditItemSummary,
  getAuditActionLabel,
  getEdgeTypeColor,
  getEdgeTypeLabel,
  getKnowledgeTypeLabel,
} from '@/utils/knowledgeFormat';
import { formatNumber, formatTimeAgo } from '@/utils/format';
import Button from '@/components/ui/Button';

interface MetricCardProps {
  icon: ReactNode;
  label: string;
  value: string | number;
  sub?: string;
  tone?: 'default' | 'accent' | 'success' | 'warning' | 'error' | 'info';
  onClick?: () => void;
}

const TONE_MAP: Record<string, { color: string; bg: string }> = {
  default: { color: '#111111', bg: '#F2F2F2' },
  accent: { color: '#7C3AED', bg: '#FAF5FF' },
  success: { color: '#16A34A', bg: '#F0FDF4' },
  warning: { color: '#CA8A04', bg: '#FEFCE8' },
  error: { color: '#DC2626', bg: '#FEF2F2' },
  info: { color: '#2563EB', bg: '#EFF6FF' },
};

function MetricCard({ icon, label, value, sub, tone = 'default', onClick }: MetricCardProps) {
  const colors = TONE_MAP[tone] ?? TONE_MAP.default;
  return (
    <button
      type="button"
      className={`kpi-card${onClick ? ' clickable' : ''}`}
      onClick={onClick}
      disabled={!onClick}
      style={{ textAlign: 'left', fontFamily: 'inherit' }}
    >
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 12 }}>
        <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)', fontWeight: 500 }}>{label}</span>
        <span
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            justifyContent: 'center',
            width: 28,
            height: 28,
            borderRadius: 8,
            color: colors.color,
            background: colors.bg,
            flexShrink: 0,
          }}
        >
          {icon}
        </span>
      </div>
      <div style={{ display: 'flex', alignItems: 'baseline', gap: 6 }}>
        <span style={{ fontSize: 24, fontWeight: 650, color: 'var(--color-text-primary)', lineHeight: 1.15, letterSpacing: '-0.01em' }}>
          {value}
        </span>
      </div>
      {sub && (
        <div style={{ marginTop: 6, fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)', lineHeight: 1.4 }}>
          {sub}
        </div>
      )}
    </button>
  );
}

function ChartCard({ title, extra, children }: { title: string; extra?: ReactNode; children: ReactNode }) {
  return (
    <div className="knowledge-panel">
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 12 }}>
        <h3 style={{ margin: 0, fontSize: 'var(--text-base)', fontWeight: 600, color: 'var(--color-text-primary)' }}>{title}</h3>
        {extra}
      </div>
      {children}
    </div>
  );
}

export default function KnowledgeOverviewPage() {
  const { projectId = '' } = useParams<{ projectId: string }>();
  const navigate = useNavigate();
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);

  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ['knowledge-overview', projectId],
    queryFn: () => getKnowledgeOverview(projectId),
    enabled: !!projectId,
  });

  const typeData = useMemo(() => {
    if (!data) return [];
    return Object.entries(data.nodes.by_type)
      .map(([type, value]) => ({
        name: getKnowledgeTypeLabel(type),
        value,
        color: knowledgeTypeConfig[type as keyof typeof knowledgeTypeConfig]?.color ?? '#6B7280',
      }))
      .sort((a, b) => b.value - a.value);
  }, [data]);

  const freshnessData = useMemo(() => {
    if (!data) return [];
    const order = ['active', 'stale', 'conflicted', 'superseded', 'deprecated'] as const;
    return order
      .map((key) => ({
        name: freshnessConfig[key].label,
        value: data.nodes.by_freshness[key] ?? 0,
        color: freshnessConfig[key].color,
      }))
      .filter((item) => item.value > 0);
  }, [data]);

  const edgeData = useMemo(() => {
    if (!data) return [];
    return Object.entries(data.edges.by_type)
      .map(([type, value]) => ({
        name: getEdgeTypeLabel(type),
        value,
        color: getEdgeTypeColor(type),
      }))
      .sort((a, b) => b.value - a.value);
  }, [data]);

  const qualityData = useMemo(() => {
    if (!data) return [];
    return [
      { name: '孤儿节点', value: data.quality.orphan_nodes, color: '#DC2626' },
      { name: '重复分组', value: data.quality.duplicate_groups_count, color: '#CA8A04' },
      { name: '重复节点', value: data.quality.duplicate_node_count, color: '#EA580C' },
      { name: '连通分量', value: data.quality.connected_components, color: '#2563EB' },
    ];
  }, [data]);

  const moduleData = useMemo(() => {
    if (!data) return [];
    return Object.entries(data.nodes.by_module)
      .map(([name, value]) => ({ name, value, color: '#7C3AED' }))
      .sort((a, b) => b.value - a.value)
      .slice(0, 8);
  }, [data]);

  if (isLoading) {
    return (
      <div style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', minHeight: 320 }}>
        <Spin size="large" />
      </div>
    );
  }

  if (isError || !data) {
    return (
      <div className="knowledge-panel" style={{ padding: '48px 0' }}>
        <Empty description="加载知识总览失败">
          <Button variant="primary" onClick={() => void refetch()}>
            重试
          </Button>
        </Empty>
      </div>
    );
  }

  const embedding = data.health.embedding;
  const activeCount = data.nodes.by_freshness.active ?? 0;
  const supersededCount = data.nodes.by_freshness.superseded ?? 0;
  const reviewCount = (data.nodes.by_freshness.stale ?? 0) + (data.nodes.by_freshness.conflicted ?? 0);
  const embeddingPct = Math.round((data.embeddings.ready_ratio ?? 0) * 100);
  const embeddingUnavailable = embedding.ok === false;
  const healthy = data.quality.orphan_nodes === 0 && data.quality.duplicate_groups_count === 0;

  const handleAuditClick = (item: KnowledgeAuditItem) => {
    if (item.target_type === 'node' && item.target_id) {
      setSelectedNodeId(item.target_id);
    }
  };

  const advices: string[] = [];
  if (embeddingUnavailable) advices.push('Embedding 服务不可达，请前往运维检查');
  if (data.pending.batches > 0) advices.push(`有 ${data.pending.batches} 个待审批批次待处理`);
  if (data.embeddings.missing > 0) advices.push(`${data.embeddings.missing} 条知识缺少向量，可前往运维重建`);
  if (data.quality.orphan_nodes > 0) {
    advices.push(`${data.quality.orphan_nodes} 个孤儿节点尚未建立关系，可补充关联或归档`);
  }
  if (data.quality.duplicate_groups_count > 0) {
    advices.push(`${data.quality.duplicate_groups_count} 组重复标题节点，建议核对合并或废弃`);
  }
  if (advices.length === 0) advices.push('知识库状态良好，无待治理项');

  return (
    <div>
      {embeddingUnavailable && (
        <div className="knowledge-banner warning" style={{ marginBottom: 16 }}>
          <AlertTriangle size={15} style={{ flexShrink: 0 }} />
          <span style={{ flex: 1 }}>
            Embedding 服务当前不可达，语义检索与向量补全可能降级；请检查 embedding 服务状态。
          </span>
          <button
            type="button"
            className="knowledge-link-btn"
            onClick={() => navigate(`/projects/${projectId}/knowledge/quality`)}
          >
            前往运维 <ArrowRight size={12} />
          </button>
        </div>
      )}

      <div className="kpi-grid">
        <MetricCard
          icon={<BookOpen size={15} />}
          label="知识总数"
          value={formatNumber(data.nodes.total)}
          sub={`已归档 ${formatNumber(data.nodes.archived)} 条`}
          tone="default"
          onClick={() => navigate(`/projects/${projectId}/knowledge/assets`)}
        />
        <MetricCard
          icon={<Sparkles size={15} />}
          label="活跃知识"
          value={formatNumber(activeCount)}
          sub={`已替代 ${supersededCount} · 待审查 ${reviewCount}`}
          tone="success"
          onClick={() => navigate(`/projects/${projectId}/knowledge/assets`)}
        />
        <MetricCard
          icon={<ListChecks size={15} />}
          label="待审批次"
          value={formatNumber(data.pending.batches)}
          sub={
            data.pending.batches > 0
              ? Object.entries(data.pending.by_batch_type)
                  .map(([type, count]) => `${type === 'sync_requirement' ? '需求同步' : type === 'submit_knowledge' ? '知识提交' : type} ${count}`)
                  .join(' · ')
              : '当前无待审候选'
          }
          tone={data.pending.batches > 0 ? 'warning' : 'default'}
          onClick={() => navigate(`/projects/${projectId}/knowledge/pending`)}
        />
        <MetricCard
          icon={<GitBranch size={15} />}
          label="图谱关系"
          value={formatNumber(data.edges.total)}
          sub={`${Object.keys(data.edges.by_type).length} 种关系类型`}
          tone="info"
          onClick={() => navigate(`/projects/${projectId}/cognition/graph`)}
        />
        <MetricCard
          icon={<Network size={15} />}
          label="向量就绪"
          value={`${embeddingPct}%`}
          sub={`${formatNumber(data.embeddings.ready)} / ${formatNumber(data.embeddings.total)} 条${data.embeddings.missing > 0 ? ` · 缺失 ${data.embeddings.missing}` : ''}`}
          tone={data.embeddings.missing > 0 ? 'warning' : 'accent'}
          onClick={() => navigate(`/projects/${projectId}/knowledge/quality`)}
        />
        <MetricCard
          icon={healthy ? <Activity size={15} /> : <AlertTriangle size={15} />}
          label="图谱质量"
          value={data.quality.orphan_nodes}
          sub={`孤儿节点 · 重复分组 ${data.quality.duplicate_groups_count} · 连通分量 ${data.quality.connected_components}`}
          tone={healthy ? 'success' : 'error'}
          onClick={() => navigate(`/projects/${projectId}/knowledge/quality`)}
        />
      </div>

      <div className="knowledge-grid-2">
        <ChartCard
          title="节点类型分布"
          extra={
            <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-quaternary)' }}>
              {Object.keys(data.nodes.by_type).length} 种类型
            </span>
          }
        >
          <DonutChart data={typeData} centerLabel="知识节点" height={250} />
        </ChartCard>
        <ChartCard title="新鲜度状态">
          <VerticalBarChart data={freshnessData} height={250} valueSuffix=" 条" />
        </ChartCard>
        <ChartCard
          title="关系类型分布"
          extra={
            <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-quaternary)' }}>
              共 {data.edges.total} 条关系
            </span>
          }
        >
          <HorizontalBarChart data={edgeData} height={250} valueSuffix=" 条" />
        </ChartCard>
        <ChartCard
          title="图谱质量"
          extra={
            <span
              style={{
                fontSize: 'var(--text-xs)',
                color: healthy ? 'var(--state-success)' : 'var(--state-warning)',
              }}
            >
              {healthy ? '状态良好' : '建议治理'}
            </span>
          }
        >
          <HorizontalBarChart data={qualityData} height={250} />
        </ChartCard>
      </div>

      <div className="knowledge-grid-2" style={{ marginTop: 16 }}>
        <ChartCard
          title="模块分布"
          extra={
            <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-quaternary)' }}>
              Top {moduleData.length || 0}
            </span>
          }
        >
          {moduleData.length > 0 ? (
            <HorizontalBarChart data={moduleData} height={240} valueSuffix=" 条" />
          ) : (
            <div style={{ height: 240, display: 'flex', alignItems: 'center', justifyContent: 'center', color: 'var(--color-text-quaternary)', fontSize: 'var(--text-xs)' }}>
              暂无模块属性数据
            </div>
          )}
        </ChartCard>

        <ChartCard
          title="最近变更"
          extra={
            <button
              type="button"
              className="knowledge-link-btn"
              onClick={() => navigate(`/projects/${projectId}/knowledge/audit`)}
            >
              查看全部 <ArrowRight size={12} />
            </button>
          }
        >
          {data.recent_changes.length === 0 ? (
            <div style={{ height: 220, display: 'flex', alignItems: 'center', justifyContent: 'center', color: 'var(--color-text-quaternary)', fontSize: 'var(--text-xs)' }}>
              暂无知识变更记录
            </div>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column' }}>
              {data.recent_changes.slice(0, 7).map((item, index) => {
                const clickable = item.target_type === 'node' && !!item.target_id;
                return (
                  <div
                    key={item.id}
                    role={clickable ? 'button' : undefined}
                    tabIndex={clickable ? 0 : undefined}
                    onClick={() => clickable && handleAuditClick(item)}
                    onKeyDown={(e) => {
                      if (clickable && (e.key === 'Enter' || e.key === ' ')) {
                        e.preventDefault();
                        handleAuditClick(item);
                      }
                    }}
                    className={`knowledge-audit-row${clickable ? ' clickable' : ''}`}
                    style={{ borderTop: index === 0 ? 'none' : '1px solid var(--color-divider)' }}
                  >
                    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, flexShrink: 0 }}>
                      <Clock3 size={12} color="var(--color-text-quaternary)" />
                      <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)', fontWeight: 500 }}>
                        {getAuditActionLabel(item.action)}
                      </span>
                    </span>
                    <span
                      style={{
                        flex: 1,
                        minWidth: 0,
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                        whiteSpace: 'nowrap',
                        fontSize: 'var(--text-xs)',
                        color: 'var(--color-text-tertiary)',
                      }}
                    >
                      {auditItemSummary(item)}
                    </span>
                    <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-quaternary)', flexShrink: 0 }}>
                      {formatTimeAgo(item.created_at)}
                    </span>
                  </div>
                );
              })}
            </div>
          )}
        </ChartCard>
      </div>

      <div className="knowledge-hint-bar" style={{ marginTop: 16 }}>
        <TrendingUp size={15} style={{ color: 'var(--rr-accent)', flexShrink: 0 }} />
        <span style={{ flex: 1 }}>
          AI 健康建议：{advices.join('；')}。
        </span>
        {data.quality.orphan_nodes > 0 && (
          <button
            type="button"
            className="knowledge-link-btn"
            onClick={() => navigate(`/projects/${projectId}/knowledge/quality`)}
          >
            前往运维 <ArrowRight size={12} />
          </button>
        )}
      </div>

      <NodeDetailDrawer
        projectId={projectId}
        nodeId={selectedNodeId}
        open={selectedNodeId !== null}
        onClose={() => setSelectedNodeId(null)}
        onSelectNode={(id) => setSelectedNodeId(id)}
      />
    </div>
  );
}
