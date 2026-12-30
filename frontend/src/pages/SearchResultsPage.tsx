import { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { keepPreviousData } from '@tanstack/react-query';
import { AlertTriangle, ChevronLeft, ChevronRight, Search } from 'lucide-react';
import { globalSearch } from '@/api/search';
import { sessionStatusConfig } from '@/constants/statusMappings';
import type { SessionStatus } from '@/types';
import { formatDateTime, formatTimeAgo, formatDurationMs, sanitizeDisplayText, summarizeValue } from '@/utils/format';
import { getKnowledgeTypeLabel } from '@/utils/knowledgeFormat';
import { useSearchParams } from 'react-router-dom';
import PageHeader from '@/components/ui/PageHeader';
import StatusBadge from '@/components/ui/StatusBadge';
import Button from '@/components/ui/Button';
import EmptyState from '@/components/ui/EmptyState';
import ErrorState from '@/components/ui/ErrorState';
import Skeleton from '@/components/ui/Skeleton';

type TypeFilter = 'all' | 'project' | 'requirement' | 'knowledge' | 'session';
const PAGE_SIZE = 20;

const TYPE_LABELS: Record<TypeFilter, string> = {
  all: '全部',
  project: '项目',
  requirement: '需求',
  knowledge: '知识',
  session: '会话',
};

interface ResultRow {
  key: string;
  group: 'project' | 'requirement' | 'knowledge' | 'session';
  title: string;
  summary?: string;
  projectName?: string;
  time?: string | null;
  status?: string;
  to: string;
  typeLabel: string;
  searchText: string;
}

export default function SearchResultsPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const keyword = (searchParams.get('q') ?? '').trim();
  const typeParam = searchParams.get('type') as TypeFilter | null;
  const typeFilter: TypeFilter = typeParam && typeParam in TYPE_LABELS ? typeParam : 'all';
  const projectFilter = searchParams.get('project') ?? '';
  const page = Math.max(1, Number.parseInt(searchParams.get('page') ?? '1', 10) || 1);
  const [input, setInput] = useState(keyword);
  const [elapsedMs, setElapsedMs] = useState<number | null>(null);

  useEffect(() => { setInput(keyword); }, [keyword]);

  const query = useQuery({
    queryKey: ['global-search-page', keyword],
    queryFn: async () => {
      const startedAt = performance.now();
      const result = await globalSearch({ q: keyword, limit: 50 });
      setElapsedMs(Math.round(performance.now() - startedAt));
      return result;
    },
    enabled: !!keyword,
    placeholderData: keepPreviousData,
    retry: false,
  });

  const data = query.data;
  const rows = useMemo<ResultRow[]>(() => {
    if (!data) return [];
    const result: ResultRow[] = [];
    (data.projects ?? []).forEach((p) => result.push({
      key: `p-${p.id}`,
      group: 'project',
      title: sanitizeDisplayText(p.name),
      summary: sanitizeDisplayText(p.description) || '暂无描述',
      time: p.updated_at,
      typeLabel: '项目',
      to: `/projects/${p.id}`,
      searchText: `${p.name} ${p.description ?? ''}`.toLowerCase(),
    }));
    (data.sessions ?? []).forEach((s) => result.push({
      key: `s-${s.session_id}`,
      group: 'session',
      title: sanitizeDisplayText(s.requirement_text) || '未命名会话',
      summary: formatTimeAgo(s.created_at),
      projectName: sanitizeDisplayText(s.project_name) || undefined,
      time: s.created_at,
      status: s.status,
      typeLabel: '会话',
      to: `/sessions/${s.session_id}`,
      searchText: `${s.session_id} ${s.requirement_text ?? ''}`.toLowerCase(),
    }));
    (data.knowledge ?? []).forEach((k) => {
      const isReq = String(k.knowledge_type ?? k.node_type) === 'Requirement';
      const title = sanitizeDisplayText(k.title || k.topic) || '未命名知识';
      result.push({
        key: `k-${k.project_id}-${k.knowledge_id}`,
        group: isReq ? 'requirement' : 'knowledge',
        title,
        summary: sanitizeDisplayText(k.content_preview || summarizeValue(k.content, 150)),
        projectName: sanitizeDisplayText(k.project_name) || undefined,
        time: k.updated_at ?? null,
        status: k.freshness,
        typeLabel: getKnowledgeTypeLabel(k.knowledge_type ?? k.node_type),
        to: k.project_id ? `/projects/${k.project_id}/cognition/nodes/${k.knowledge_id}` : '/projects',
        searchText: `${title} ${k.content ?? ''} ${k.project_name ?? ''}`.toLowerCase(),
      });
    });
    return result;
  }, [data]);

  const counts = useMemo(() => {
    const c: Record<TypeFilter, number> = { all: rows.length, project: 0, requirement: 0, knowledge: 0, session: 0 };
    for (const row of rows) c[row.group] += 1;
    return c;
  }, [rows]);

  const projectOptions = useMemo(() => {
    const ids = new Map<string, string>();
    (data?.projects ?? []).forEach((p) => ids.set(p.id, sanitizeDisplayText(p.name) || '未命名项目'));
    (data?.knowledge ?? []).forEach((k) => {
      if (k.project_id) ids.set(k.project_id, sanitizeDisplayText(k.project_name) || ids.get(k.project_id) || '未知项目');
    });
    (data?.sessions ?? []).forEach((s) => {
      if (s.project_id) ids.set(s.project_id, sanitizeDisplayText(s.project_name) || ids.get(s.project_id) || '未知项目');
    });
    return Array.from(ids.entries()).map(([id, name]) => ({ id, name: name || '未知项目' }));
  }, [data]);

  const filtered = useMemo(
    () => rows.filter((row) => {
      if (typeFilter !== 'all' && row.group !== typeFilter) return false;
      if (projectFilter) {
        const tokens = [row.projectName, (data?.projects ?? []).find((p) => `/projects/${p.id}` === row.to)?.id, (data?.knowledge ?? []).find((k) => row.key.startsWith(`k-${k.project_id}-`))?.project_id, (data?.sessions ?? []).find((s) => row.key === `s-${s.session_id}`)?.project_id].filter(Boolean);
        if (!tokens.includes(projectFilter)) return false;
      }
      return true;
    }),
    [rows, typeFilter, projectFilter, data],
  );
  const totalPages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
  const safePage = Math.min(page, totalPages);
  const paged = filtered.slice((safePage - 1) * PAGE_SIZE, safePage * PAGE_SIZE);

  const updateParam = (key: string, value: string, resetPage = true) => {
    const next = new URLSearchParams(searchParams);
    if (!value || (key === 'type' && value === 'all')) next.delete(key);
    else next.set(key, value);
    if (resetPage) next.delete('page');
    setSearchParams(next, { replace: true });
  };

  const submitSearch = () => {
    const q = input.trim();
    if (!q) return;
    const next = new URLSearchParams(searchParams);
    next.set('q', q);
    next.delete('page');
    setSearchParams(next, { replace: true });
  };

  return (
    <div className="rr-page rr-page--workspace">
      <PageHeader title="全局搜索" subtitle="顶栏搜索图标或 Ctrl/⌘ + K 打开命令面板；本页保留完整结果与项目、类型筛选。" />

      <div className="rr-filter-bar" role="search">
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          <div style={{ position: 'relative', flex: '1 1 320px' }}>
            <Search size={16} style={{ position: 'absolute', left: 11, top: '50%', transform: 'translateY(-50%)', color: 'var(--color-text-tertiary)' }} />
            <input
              type="search"
              aria-label="搜索关键词"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => { if (e.key === 'Enter') submitSearch(); }}
              placeholder="输入项目、需求、知识或会话关键词…"
              className="knowledge-input"
              style={{ width: '100%', height: 38, paddingLeft: 34, fontSize: 'var(--text-base)' }}
            />
          </div>
          <select
            className="knowledge-select"
            aria-label="按项目筛选"
            value={projectFilter}
            onChange={(e) => updateParam('project', e.target.value)}
            style={{ height: 38, minWidth: 140 }}
          >
            <option value="">全部项目</option>
            {projectOptions.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
          <Button variant="primary" onClick={submitSearch}>搜索</Button>
        </div>
        <div className="rr-chip-row" role="tablist" aria-label="结果类型筛选">
          {(Object.keys(TYPE_LABELS) as TypeFilter[]).map((key) => (
            <button
              key={key}
              type="button"
              role="tab"
              aria-selected={typeFilter === key}
              className={`knowledge-stat-pill clickable${typeFilter === key ? ' active' : ''}`}
              style={typeFilter === key ? { borderColor: 'var(--rr-accent-border)', background: 'var(--rr-accent-bg)', color: 'var(--rr-accent)' } : undefined}
              onClick={() => updateParam('type', key)}
            >
              {TYPE_LABELS[key]} {counts[key]}
            </button>
          ))}
          <span className="rr-muted" style={{ marginLeft: 'auto' }}>
            {data && !query.isFetching ? `共 ${filtered.length} 条${elapsedMs != null ? ` · ${formatDurationMs(elapsedMs)}` : ''}` : ''}
            {filtered.length >= 50 ? ' · 已显示前 50 条（接口上限）' : ''}
          </span>
        </div>
      </div>

      {data?.degraded && (
        <div className="rr-banner warning" role="status">
          <AlertTriangle size={15} />
          <span>部分项目的知识检索未完成{data.degraded_reason ? `：${data.degraded_reason}` : ''}，当前结果可能不完整。</span>
        </div>
      )}

      {!keyword ? (
        <div className="rr-panel">
          <EmptyState icon={<Search size={22} />} title="输入关键词开始搜索" description="支持跨项目搜索项目、需求、知识资产与分析会话。" />
        </div>
      ) : query.isLoading ? (
        <div className="rr-panel" aria-busy="true">
          <div style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-tertiary)', marginBottom: 12 }}>正在搜索「{keyword}」…</div>
          <Skeleton rows={6} />
        </div>
      ) : query.isError ? (
        <div className="rr-panel">
          <ErrorState
            title="搜索失败"
            description={`无法完成对「${keyword}」的搜索，请检查网络或稍后重试。`}
            onRetry={() => void query.refetch()}
          />
        </div>
      ) : filtered.length === 0 ? (
        <div className="rr-panel">
          <EmptyState
            icon={<Search size={22} />}
            title={rows.length === 0 ? `未找到与「${keyword}」匹配的结果` : '当前筛选条件下无匹配结果'}
            description={rows.length === 0 ? '可以尝试更换关键词，或检查关键词是否有错别字。' : '已保留搜索关键词，可清除类型或项目筛选查看全部结果。'}
            actions={(typeFilter !== 'all' || projectFilter) ? <Button variant="secondary" onClick={() => { const next = new URLSearchParams(searchParams); next.delete('type'); next.delete('project'); next.delete('page'); setSearchParams(next, { replace: true }); }}>清除筛选</Button> : undefined}
          />
        </div>
      ) : (
        <div className="rr-panel rr-panel--flush">
          <div style={{ padding: '12px 16px', borderBottom: '1px solid var(--color-border)', display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
            <strong style={{ fontSize: 'var(--text-sm)' }}>搜索结果</strong>
            <span className="rr-muted">第 {safePage}/{totalPages} 页 · 每页 {PAGE_SIZE} 条</span>
          </div>
          <div>
            {paged.map((row) => (
              <Link key={row.key} to={row.to} className="rr-list-row" style={{ padding: '12px 16px', textDecoration: 'none', color: 'inherit', alignItems: 'flex-start' }}>
                <div className="rr-list-row-main">
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                    <StatusBadge label={row.typeLabel} tone={row.group === 'project' ? 'info' : row.group === 'session' ? 'accent' : row.group === 'requirement' ? 'warning' : 'success'} size="small" />
                    <span style={{ fontSize: 'var(--text-base)', fontWeight: 500, color: 'var(--color-text-primary)' }}>{row.title}</span>
                    {row.status && row.group === 'session' && (
                      <StatusBadge label={sessionStatusConfig[row.status as SessionStatus]?.label ?? row.status} tone={sessionStatusConfig[row.status as SessionStatus]?.tone ?? 'neutral'} size="small" />
                    )}
                  </div>
                  {row.summary && <div className="rr-clamp-2" style={{ marginTop: 5, fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)', lineHeight: 1.55 }}>{row.summary}</div>}
                  <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 5, fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>
                    {row.projectName && <span>{row.projectName}</span>}
                    {row.time && <span title={formatDateTime(row.time)}>{formatTimeAgo(row.time)}</span>}
                  </div>
                </div>
                <span style={{ color: 'var(--rr-accent)', fontSize: 'var(--text-xs)', flexShrink: 0, marginTop: 4 }}>打开 →</span>
              </Link>
            ))}
          </div>
        </div>
      )}

      {filtered.length > PAGE_SIZE && (
        <div className="knowledge-pagination">
          <button type="button" className="knowledge-page-btn" disabled={safePage <= 1} onClick={() => updateParam('page', String(safePage - 1), false)}><ChevronLeft size={14} /> 上一页</button>
          <span className="knowledge-page-info">第 {safePage} / {totalPages} 页</span>
          <button type="button" className="knowledge-page-btn" disabled={safePage >= totalPages} onClick={() => updateParam('page', String(safePage + 1), false)}>下一页 <ChevronRight size={14} /></button>
        </div>
      )}
    </div>
  );
}
