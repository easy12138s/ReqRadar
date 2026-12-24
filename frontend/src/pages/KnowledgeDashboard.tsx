import { useEffect, useMemo, useState } from 'react';
import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { Empty, Spin } from 'antd';
import { useParams, useSearchParams } from 'react-router-dom';
import { AlertTriangle, ChevronLeft, ChevronRight, RotateCcw, Search, Sparkles } from 'lucide-react';
import { getProjectKnowledge, queryKnowledge } from '@/api/knowledge';
import type { KnowledgeEntry, FreshnessStatus, KnowledgeType } from '@/types/knowledge';
import { freshnessConfig, knowledgeTypeConfig } from '@/constants/statusMappings';
import { formatConfidence, formatTimeAgo } from '@/utils/format';
import { getKnowledgeTypeLabel, formatScore } from '@/utils/knowledgeFormat';
import NodeDetailDrawer from '@/components/knowledge/NodeDetailDrawer';
import Button from '@/components/ui/Button';
import StatusTag from '@/components/ui/StatusTag';

function summarizeContent(content: string, max = 160): string {
  if (!content) return '';
  const clean = content.replace(/\s+/g, ' ').trim();
  return clean.length > max ? `${clean.slice(0, max)}...` : clean;
}

export const KNOWLEDGE_PAGE_SIZE = 24;

export function KnowledgeCard({
  entry,
  searchActive,
  onOpen,
}: {
  entry: KnowledgeEntry;
  searchActive: boolean;
  onOpen: (entry: KnowledgeEntry) => void;
}) {
  const typeCfg = knowledgeTypeConfig[entry.knowledge_type] ?? {
    color: '#6B7280',
    label: getKnowledgeTypeLabel(entry.knowledge_type),
  };
  const freshCfg = freshnessConfig[entry.freshness] ?? freshnessConfig.active;
  const confidencePct = Math.round((entry.confidence ?? 0) * 100);
  const preview = entry.content_preview || summarizeContent(entry.content);
  const scoreText =
    entry.rank_score != null
      ? `${entry.rank_score_kind === 'rerank' ? '重排' : '融合'} ${formatScore(entry.rank_score)}`
      : entry.score != null
        ? `相关度 ${formatScore(entry.score)}`
        : null;

  return (
    <div
      role="button"
      tabIndex={0}
      className="knowledge-entry-card"
      onClick={() => onOpen(entry)}
      onKeyDown={(e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          onOpen(entry);
        }
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
          <StatusTag
            color={typeCfg.color}
            bg={`${typeCfg.color}1A`}
            label={typeCfg.label}
            size="small"
          />
          {searchActive && scoreText && (
            <span
              style={{
                fontSize: 10,
                color: 'var(--rr-accent)',
                background: 'var(--rr-accent-bg)',
                border: '1px solid var(--rr-accent-border)',
                borderRadius: 9999,
                padding: '1px 6px',
                whiteSpace: 'nowrap',
              }}
            >
              {scoreText}
            </span>
          )}
        </div>
        <span
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            gap: 4,
            fontSize: 'var(--text-xs)',
            color: freshCfg.color,
            flexShrink: 0,
          }}
          title={`新鲜度：${freshCfg.label}`}
        >
          <span style={{ width: 6, height: 6, borderRadius: '50%', background: freshCfg.color }} />
          {freshCfg.label}
        </span>
      </div>

      <div>
        <h3
          style={{
            fontSize: 'var(--text-sm)',
            fontWeight: 600,
            color: 'var(--color-text-primary)',
            margin: '0 0 6px 0',
            lineHeight: 'var(--leading-snug)',
            wordBreak: 'break-word',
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
            minHeight: 34,
          }}
        >
          {preview || '暂无正文摘要'}
        </p>
      </div>

      {entry.tags && entry.tags.length > 0 && (
        <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap' }}>
          {entry.tags.slice(0, 3).map((tag) => (
            <span
              key={tag}
              style={{
                fontSize: 10,
                color: 'var(--color-text-tertiary)',
                background: 'var(--color-bg)',
                borderRadius: 4,
                padding: '1px 6px',
              }}
            >
              #{tag}
            </span>
          ))}
          {entry.tags.length > 3 && (
            <span style={{ fontSize: 10, color: 'var(--color-text-quaternary)' }}>+{entry.tags.length - 3}</span>
          )}
        </div>
      )}

      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginTop: 'auto', gap: 8 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
          <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)', whiteSpace: 'nowrap' }}>
            置信度 {formatConfidence(entry.confidence)}
          </span>
          <div
            style={{
              width: 44,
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
              }}
            />
          </div>
          <span
            title={entry.vector_ready ? '向量已就绪' : '向量未生成'}
            style={{
              width: 6,
              height: 6,
              borderRadius: '50%',
              background: entry.vector_ready ? 'var(--state-success)' : 'var(--color-text-quaternary)',
              flexShrink: 0,
            }}
          />
        </div>
        {(entry.updated_at || entry.created_at) && (
          <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-quaternary)', whiteSpace: 'nowrap' }}>
            {formatTimeAgo(entry.updated_at || entry.created_at)}
          </span>
        )}
      </div>
    </div>
  );
}

export default function KnowledgeDashboard() {
  const { projectId = '' } = useParams<{ projectId: string }>();
  const [searchParams] = useSearchParams();
  const [search, setSearch] = useState('');
  const [debouncedQuery, setDebouncedQuery] = useState('');
  const [typeFilter, setTypeFilter] = useState<KnowledgeType | ''>('');
  const [freshFilter, setFreshFilter] = useState<FreshnessStatus | ''>('');
  const [page, setPage] = useState(1);
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(() => searchParams.get('node'));

  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedQuery(search.trim()), 320);
    return () => window.clearTimeout(timer);
  }, [search]);

  useEffect(() => {
    const nodeFromQuery = searchParams.get('node');
    if (nodeFromQuery) setSelectedNodeId(nodeFromQuery);
  }, [searchParams]);

  useEffect(() => {
    setPage(1);
  }, [typeFilter, freshFilter, debouncedQuery]);

  const searchActive = debouncedQuery.length > 0;

  const listQuery = useQuery({
    queryKey: ['knowledge', projectId, typeFilter, freshFilter, page],
    queryFn: () =>
      getProjectKnowledge(projectId, {
        types: typeFilter || undefined,
        freshness: freshFilter || undefined,
        limit: KNOWLEDGE_PAGE_SIZE,
        offset: (page - 1) * KNOWLEDGE_PAGE_SIZE,
      }),
    enabled: !!projectId,
    placeholderData: keepPreviousData,
  });

  const searchQuery = useQuery({
    queryKey: ['knowledge-search', projectId, debouncedQuery, typeFilter, freshFilter],
    queryFn: () =>
      queryKnowledge({
        project_id: projectId,
        query: debouncedQuery,
        knowledge_types: typeFilter ? [typeFilter] : undefined,
        freshness: freshFilter || undefined,
        top_k: 50,
      }),
    enabled: !!projectId && searchActive,
    placeholderData: keepPreviousData,
  });

  const allItems = useMemo(() => listQuery.data?.items ?? [], [listQuery.data]);

  const filteredItems = useMemo(() => {
    if (searchActive) return searchQuery.data?.items ?? [];
    return allItems;
  }, [allItems, searchActive, searchQuery.data]);

  const totalCount = listQuery.data?.total ?? allItems.length;
  const totalPages = Math.max(1, Math.ceil(totalCount / KNOWLEDGE_PAGE_SIZE));

  const stats = useMemo(() => {
    const summary = listQuery.data?.freshness_summary ?? {};
    const fallbackCount = (f: FreshnessStatus) => allItems.filter((e) => e.freshness === f).length;
    const countBy = (f: FreshnessStatus) =>
      typeof summary[f] === 'number' ? summary[f] : fallbackCount(f);
    return {
      total: totalCount,
      active: countBy('active'),
      superseded: countBy('superseded'),
      deprecated: countBy('deprecated'),
      stale: countBy('stale'),
      conflicted: countBy('conflicted'),
    };
  }, [allItems, listQuery.data?.freshness_summary, totalCount]);

  const hasClientFilter = Boolean(typeFilter || freshFilter || search);
  const clearFilters = () => {
    setSearch('');
    setDebouncedQuery('');
    setTypeFilter('');
    setFreshFilter('');
  };

  const loading = !searchActive ? listQuery.isLoading : searchQuery.isLoading && !searchQuery.data;
  const searching = searchActive && searchQuery.isFetching;

  if (loading) {
    return (
      <div style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', height: 320 }}>
        <Spin size="large" />
      </div>
    );
  }

  return (
    <div>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginBottom: 16 }}>
        <button
          type="button"
          className={`knowledge-stat-pill clickable${freshFilter === '' ? ' active' : ''}`}
          onClick={() => setFreshFilter('')}
        >
          <span style={{ width: 6, height: 6, borderRadius: '50%', background: 'var(--color-text-secondary)' }} />
          共 {stats.total} 条
        </button>
        {(['active', 'superseded', 'deprecated', 'stale', 'conflicted'] as FreshnessStatus[]).map((key) => {
          const cfg = freshnessConfig[key];
          const count = stats[key];
          return (
            <button
              key={key}
              type="button"
              className={`knowledge-stat-pill clickable${freshFilter === key ? ' active' : ''}`}
              onClick={() => setFreshFilter(freshFilter === key ? '' : key)}
            >
              <span style={{ width: 6, height: 6, borderRadius: '50%', background: cfg.color }} />
              {cfg.label} {count}
            </button>
          );
        })}
      </div>

      <div className="knowledge-toolbar">
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <div style={{ position: 'relative', flex: '1 1 260px', maxWidth: 420 }}>
            {searching ? (
              <span style={{ position: 'absolute', left: 10, top: '50%', transform: 'translateY(-50%)', display: 'inline-flex' }}>
                <Spin size="small" />
              </span>
            ) : (
              <Search
                size={15}
                style={{
                  position: 'absolute',
                  left: 10,
                  top: '50%',
                  transform: 'translateY(-50%)',
                  color: 'var(--color-text-tertiary)',
                  pointerEvents: 'none',
                }}
              />
            )}
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="搜索知识标题或内容（语义 + 全文 + 精确）..."
              className="knowledge-input"
              style={{ width: '100%', paddingLeft: 32 }}
              aria-label="搜索知识条目"
            />
          </div>
          <select
            value={typeFilter}
            onChange={(e) => setTypeFilter(e.target.value as KnowledgeType | '')}
            className="knowledge-select"
            aria-label="知识类型"
          >
            <option value="">全部类型</option>
            {(Object.entries(knowledgeTypeConfig) as [KnowledgeType, { color: string; label: string }][]).map(([key, cfg]) => (
              <option key={key} value={key}>
                {cfg.label}
              </option>
            ))}
          </select>
          <select
            value={freshFilter}
            onChange={(e) => setFreshFilter(e.target.value as FreshnessStatus | '')}
            className="knowledge-select"
            aria-label="新鲜度"
          >
            <option value="">全部状态</option>
            {(Object.entries(freshnessConfig) as [FreshnessStatus, { label: string }][]).map(([key, cfg]) => (
              <option key={key} value={key}>
                {cfg.label}
              </option>
            ))}
          </select>
          {hasClientFilter && (
            <Button variant="ghost" size="small" icon={<RotateCcw size={13} />} onClick={clearFilters}>
              清除筛选
            </Button>
          )}
          <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>
            {searchActive
              ? `找到 ${filteredItems.length} 条相关结果`
              : totalCount > 0
                ? `第 ${(page - 1) * KNOWLEDGE_PAGE_SIZE + 1}-${Math.min(page * KNOWLEDGE_PAGE_SIZE, totalCount)} 条 / 共 ${totalCount} 条`
                : '共 0 条'}
          </span>
        </div>
        {searchActive && (
          <div style={{ marginTop: 8, display: 'flex', alignItems: 'center', gap: 6, fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>
            <Sparkles size={12} color="var(--rr-accent)" />
            已启用混合检索：按融合排序 rank_score 展示，不按原始 score 重排
          </div>
        )}
      </div>

      {searchActive && searchQuery.data?.degraded && (
        <div className="knowledge-banner warning" style={{ marginBottom: 16 }}>
          <AlertTriangle size={15} style={{ flexShrink: 0 }} />
          <span>
            语义检索已降级{searchQuery.data.degraded_reason ? `：${searchQuery.data.degraded_reason}` : '，当前仅使用可用引擎结果'}。
          </span>
        </div>
      )}

      {filteredItems.length === 0 ? (
        <div className="knowledge-panel" style={{ padding: '56px 0' }}>
          <Empty description={searchActive ? `没有找到与“${debouncedQuery}”相关的知识` : '暂无符合条件的知识条目'}>
            {hasClientFilter && (
              <Button variant="primary" onClick={clearFilters}>
                清除筛选
              </Button>
            )}
          </Empty>
        </div>
      ) : (
        <div className="knowledge-entry-grid">
          {filteredItems.map((entry) => (
            <KnowledgeCard
              key={entry.knowledge_id}
              entry={entry}
              searchActive={searchActive}
              onOpen={(item) => setSelectedNodeId(item.knowledge_id)}
            />
          ))}
        </div>
      )}

      {!searchActive && totalPages > 1 && (
        <div className="knowledge-pagination">
          <button
            type="button"
            className="knowledge-page-btn"
            disabled={page <= 1}
            onClick={() => setPage((p) => Math.max(1, p - 1))}
            aria-label="上一页"
          >
            <ChevronLeft size={14} />
            上一页
          </button>
          <span className="knowledge-page-info">
            第 {page} / {totalPages} 页
          </span>
          <button
            type="button"
            className="knowledge-page-btn"
            disabled={page >= totalPages}
            onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
            aria-label="下一页"
          >
            下一页
            <ChevronRight size={14} />
          </button>
        </div>
      )}

      <div className="knowledge-hint-bar" style={{ marginTop: 16 }}>
        <Sparkles size={15} style={{ color: 'var(--rr-accent)', flexShrink: 0 }} />
        <span style={{ flex: 1 }}>
          点击知识卡片可查看完整正文、属性、来源、关联关系与变更历史；知识条目的验证/废弃在详情抽屉中完成。
        </span>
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
