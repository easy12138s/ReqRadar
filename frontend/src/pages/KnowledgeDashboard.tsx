import { useState, useMemo } from 'react';
import { useParams } from 'react-router-dom';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { Spin, Empty, message } from 'antd';
import { Search, Sparkles } from 'lucide-react';
import { getProjectKnowledge, rebuildProjectKnowledge } from '@/api/knowledge';
import { knowledgeTypeConfig, freshnessConfig } from '@/constants/statusMappings';
import type { KnowledgeType, FreshnessStatus, KnowledgeEntry } from '@/types';
import { formatTimeAgo, formatConfidence } from '@/utils/format';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';

/* ===================== 辅助函数 ===================== */

/**
 * 将 #RRGGBB 颜色附加 10% 透明度，生成类型徽章的浅色背景
 * knowledgeTypeConfig 仅提供 color，背景需据此派生以保持色调一致
 */
function tintBackground(color: string): string {
  return `${color}1A`;
}

/** 截取内容摘要，最长 120 字符 */
function summarizeContent(content: string): string {
  if (!content) return '';
  return content.length > 120 ? `${content.slice(0, 120)}...` : content;
}

/* ===================== 统计药丸 ===================== */

interface StatPillProps {
  label: string;
  count: number;
  dotColor: string;
  suffix?: string;
}

function StatPill({ label, count, dotColor, suffix }: StatPillProps) {
  return (
    <span
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        gap: '6px',
        fontSize: 'var(--text-xs)',
        color: 'var(--color-text-secondary)',
        padding: '4px 10px',
        background: 'var(--color-surface)',
        border: '1px solid var(--color-border-light)',
        borderRadius: '9999px',
        whiteSpace: 'nowrap',
        lineHeight: 1.5,
      }}
    >
      <span
        style={{
          width: 6,
          height: 6,
          borderRadius: '50%',
          background: dotColor,
          flexShrink: 0,
        }}
      />
      {label} {count}{suffix}
    </span>
  );
}

/* ===================== 知识卡片 ===================== */

function KnowledgeCard({ entry }: { entry: KnowledgeEntry }) {
  const typeCfg = knowledgeTypeConfig[entry.knowledge_type] ?? {
    color: '#6B7280',
    label: entry.node_type ?? entry.knowledge_type ?? '知识',
  };
  const freshCfg = freshnessConfig[entry.freshness] ?? freshnessConfig.active;
  const confidencePct = Math.round(entry.confidence * 100);

  return (
    <div
      style={{
        background: 'var(--color-surface)',
        border: '1px solid var(--color-border)',
        borderRadius: 'var(--radius-lg)',
        padding: '16px',
        display: 'flex',
        flexDirection: 'column',
        gap: '10px',
        transition: 'border-color var(--transition-fast), box-shadow var(--transition-fast)',
      }}
    >
      {/* 类型徽章 + 新鲜度指示器 */}
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
        <span
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            fontSize: 'var(--text-xs)',
            fontWeight: 'var(--weight-medium)',
            padding: '2px 8px',
            borderRadius: 'var(--radius-xs)',
            color: typeCfg.color,
            background: tintBackground(typeCfg.color),
            whiteSpace: 'nowrap',
            lineHeight: 1.6,
          }}
        >
          {typeCfg.label}
        </span>
        <span
          title={freshCfg.label}
          style={{
            width: 8,
            height: 8,
            borderRadius: '50%',
            background: freshCfg.color,
            flexShrink: 0,
          }}
        />
      </div>

      {/* 标题 + 内容摘要 */}
      <div>
        <h3
          style={{
            fontSize: 'var(--text-sm)',
            fontWeight: 'var(--weight-medium)',
            color: 'var(--color-text-primary)',
            margin: '0 0 6px 0',
            lineHeight: 'var(--leading-snug)',
          }}
        >
          {entry.topic}
        </h3>
        <p
          style={{
            fontSize: 'var(--text-xs)',
            color: 'var(--color-text-tertiary)',
            margin: 0,
            lineHeight: 'var(--leading-relaxed)',
            overflow: 'hidden',
            display: '-webkit-box',
            WebkitLineClamp: 2,
            WebkitBoxOrient: 'vertical',
          }}
        >
          {summarizeContent(entry.content)}
        </p>
      </div>

      {/* 置信度进度条 + 更新时间 */}
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginTop: 'auto' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
          <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-quaternary)', whiteSpace: 'nowrap' }}>
            置信度 {formatConfidence(entry.confidence)}
          </span>
          <div
            style={{
              width: 48,
              height: 4,
              background: 'var(--color-bg-tertiary)',
              borderRadius: 2,
              overflow: 'hidden',
              flexShrink: 0,
            }}
          >
            <div
              style={{
                height: '100%',
                width: `${confidencePct}%`,
                background: freshCfg.color,
                borderRadius: 2,
                transition: 'width var(--transition-normal)',
              }}
            />
          </div>
        </div>
        <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-quaternary)', whiteSpace: 'nowrap' }}>
          {formatTimeAgo(entry.updated_at)}
        </span>
      </div>
    </div>
  );
}

/* ===================== 主组件 ===================== */

/**
 * 知识库浏览页
 * 路由：/knowledge/:projectId
 * 展示项目知识条目，支持按类型/新鲜度/关键词在客户端过滤
 */
export default function KnowledgeDashboard() {
  const { projectId: projectIdParam } = useParams<{ projectId: string }>();
  // 路由 /knowledge/:projectId；当参数缺失时兜底使用 "default"
  const projectId = projectIdParam ?? 'default';

  const queryClient = useQueryClient();
  const [search, setSearch] = useState('');
  const [typeFilter, setTypeFilter] = useState<KnowledgeType | ''>('');
  const [freshFilter, setFreshFilter] = useState<FreshnessStatus | ''>('');

  const { data, isLoading } = useQuery({
    queryKey: ['knowledge', projectId],
    queryFn: () => getProjectKnowledge(projectId),
  });

  const rebuildMutation = useMutation({
    mutationFn: () => rebuildProjectKnowledge(projectId),
    onSuccess: (res) => {
      message.success(
        res.pending
          ? `知识候选已提交审批：${res.pending} 条（批次 ${res.batch_id ?? '-'}）`
          : `知识库重建完成：新增 ${res.created} 条（当前共 ${res.total} 条）`,
      );
      void queryClient.invalidateQueries({ queryKey: ['knowledge', projectId] });
      void queryClient.invalidateQueries({ queryKey: ['projects'] });
    },
    onError: (err: unknown) => {
      const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
      message.error(typeof detail === 'string' ? detail : '知识库重建失败，请稍后重试');
    },
  });

  const allItems = data?.items ?? [];

  // 客户端过滤：类型 + 新鲜度 + 关键词（匹配 topic 与 content）
  const filteredItems = useMemo(() => {
    const keyword = search.trim().toLowerCase();
    return allItems.filter((entry) => {
      if (typeFilter && entry.knowledge_type !== typeFilter) return false;
      if (freshFilter && entry.freshness !== freshFilter) return false;
      if (keyword) {
        const haystack = `${entry.topic} ${entry.content}`.toLowerCase();
        if (!haystack.includes(keyword)) return false;
      }
      return true;
    });
  }, [allItems, search, typeFilter, freshFilter]);

  // 统计基于全量数据，避免过滤后计数失真
  const stats = useMemo(() => {
    const countBy = (f: FreshnessStatus) => allItems.filter((e) => e.freshness === f).length;
    return {
      total: allItems.length,
      active: countBy('active'),
      superseded: countBy('superseded'),
      deprecated: countBy('deprecated'),
      stale: countBy('stale'),
      conflicted: countBy('conflicted'),
    };
  }, [allItems]);

  if (isLoading) {
    return (
      <div style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', height: '400px' }}>
        <Spin size="large" />
      </div>
    );
  }

  const reviewableCount = stats.stale + stats.conflicted;
  const handleReview = () => {
    setTypeFilter('');
    setFreshFilter('stale');
  };

  return (
    <div>
      <PageHeader
        title="知识库"
        subtitle={`项目 ${projectId}`}
        actions={
          <Button
            variant="accent"
            size="small"
            icon={<Sparkles size={14} />}
            disabled={rebuildMutation.isPending}
            onClick={() => rebuildMutation.mutate()}
          >
            {rebuildMutation.isPending ? '重建中...' : 'AI 重建'}
          </Button>
        }
      />

      {/* 统计药丸栏 */}
      <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap', marginBottom: '16px' }}>
        <StatPill label="共" count={stats.total} dotColor="var(--color-text-secondary)" suffix=" 条" />
        <StatPill label="活跃" count={stats.active} dotColor={freshnessConfig.active.color} />
        <StatPill label="已替代" count={stats.superseded} dotColor={freshnessConfig.superseded.color} />
        <StatPill label="已废弃" count={stats.deprecated} dotColor={freshnessConfig.deprecated.color} />
        <StatPill label="过期" count={stats.stale} dotColor={freshnessConfig.stale.color} />
        <StatPill label="冲突" count={stats.conflicted} dotColor={freshnessConfig.conflicted.color} />
      </div>

      {/* 过滤栏 */}
      <div style={filterBarStyle}>
        <div style={{ display: 'flex', alignItems: 'center', gap: '12px' }}>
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
              placeholder="搜索知识条目..."
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              style={searchInputStyle}
              onFocus={(e) => { e.currentTarget.style.borderColor = 'var(--rr-accent)'; }}
              onBlur={(e) => { e.currentTarget.style.borderColor = 'var(--color-border)'; }}
            />
          </div>
          <select
            value={typeFilter}
            onChange={(e) => setTypeFilter(e.target.value as KnowledgeType | '')}
            style={filterSelectStyle}
          >
            <option value="">全部类型</option>
            {(Object.entries(knowledgeTypeConfig) as [KnowledgeType, { color: string; label: string }][]).map(([key, cfg]) => (
              <option key={key} value={key}>{cfg.label}</option>
            ))}
          </select>
          <select
            value={freshFilter}
            onChange={(e) => setFreshFilter(e.target.value as FreshnessStatus | '')}
            style={filterSelectStyle}
          >
            <option value="">全部状态</option>
            {(Object.entries(freshnessConfig) as [FreshnessStatus, { color: string; label: string }][]).map(([key, cfg]) => (
              <option key={key} value={key}>{cfg.label}</option>
            ))}
          </select>
        </div>
      </div>

      {/* 知识卡片网格（2 列） */}
      {filteredItems.length === 0 ? (
        <div style={emptyBoxStyle}>
          <Empty description="暂无知识条目" />
        </div>
      ) : (
        <div style={entryGridStyle}>
          {filteredItems.map((entry) => (
            <KnowledgeCard key={entry.knowledge_id} entry={entry} />
          ))}
        </div>
      )}

      {/* AI 建议条 */}
      <div style={aiSuggestionStyle}>
        <Sparkles size={16} style={{ color: 'var(--rr-accent)', flexShrink: 0 }} />
        <span style={{ flex: 1, minWidth: 0 }}>
          {reviewableCount > 0
            ? `AI 建议: 发现 ${reviewableCount} 条知识条目已过期或存在冲突，建议审查更新`
            : 'AI 建议: 知识库状态良好，无过期或冲突条目'}
        </span>
        {reviewableCount > 0 && (
          <Button variant="ghost" size="small" onClick={handleReview}>
            批量审查
          </Button>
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

const entryGridStyle = {
  display: 'grid',
  gridTemplateColumns: 'repeat(2, 1fr)',
  gap: '16px',
  marginBottom: '20px',
} as const;

const emptyBoxStyle = {
  background: 'var(--color-surface)',
  border: '1px solid var(--color-border)',
  borderRadius: 'var(--radius-lg)',
  padding: '48px 0',
  marginBottom: '20px',
} as const;

const aiSuggestionStyle = {
  background: 'var(--color-surface)',
  border: '1px dashed var(--color-border)',
  borderRadius: 'var(--radius-lg)',
  padding: '14px 18px',
  display: 'flex',
  alignItems: 'center',
  gap: '10px',
  fontSize: 'var(--text-sm)',
  color: 'var(--color-text-secondary)',
} as const;
