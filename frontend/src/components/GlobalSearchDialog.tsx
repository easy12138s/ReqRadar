import { useEffect, useMemo, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { ArrowRight, Clock3, Search } from 'lucide-react';
import { globalSearch, type GlobalSearchKnowledge } from '@/api/search';
import { formatTimeAgo, sanitizeDisplayText } from '@/utils/format';
import { getKnowledgeTypeLabel } from '@/utils/knowledgeFormat';
import { readRecentVisits, type RecentVisit } from '@/utils/recentVisits';

export type SearchScope = 'all' | 'project' | 'requirement' | 'knowledge' | 'page';

interface ResultRow {
  key: string;
  groupKey: 'recent' | 'project' | 'requirement' | 'knowledge' | 'page' | 'session';
  groupLabel: string;
  label: string;
  sub?: string;
  to: string;
}

interface PageEntry {
  label: string;
  to: string;
  keywords: string;
  adminOnly?: boolean;
}

const SCOPE_OPTIONS: Array<{ value: SearchScope; label: string }> = [
  { value: 'all', label: '全部' },
  { value: 'project', label: '项目' },
  { value: 'requirement', label: '需求' },
  { value: 'knowledge', label: '知识' },
  { value: 'page', label: '页面' },
];

const GLOBAL_PAGES: PageEntry[] = [
  { label: '工作台', to: '/dashboard', keywords: '工作台 dashboard 首页' },
  { label: '项目列表', to: '/projects', keywords: '项目 projects 项目列表' },
  { label: '新建项目', to: '/projects/new', keywords: '新建项目 create project' },
  { label: '需求库', to: '/requirements', keywords: '需求库 requirements 需求' },
  { label: '分析中心', to: '/analysis', keywords: '分析中心 analysis 分析 会话' },
  { label: '系统设置', to: '/settings/general', keywords: '系统设置 settings 基础配置', adminOnly: true },
  { label: '模型配置', to: '/settings/models', keywords: '模型 model provider 供应商 连接 凭据 能力 定价 llm', adminOnly: true },
  { label: 'Agent 配置', to: '/settings/agents', keywords: 'agent 智能体 profile 模型策略 预算 重试 工具白名单 版本', adminOnly: true },
  { label: '执行观测', to: '/settings/observability', keywords: '观测 调用记录 成本 聚合 csv 导出', adminOnly: true },
  { label: '平台与 Agent 集成', to: '/settings/integrations', keywords: '平台 集成 mcp agent', adminOnly: true },
  { label: '系统运维', to: '/settings/ops', keywords: '系统运维 ops outbox 向量', adminOnly: true },
  { label: '审计与安全', to: '/settings/audit', keywords: '审计 安全 audit', adminOnly: true },
];

function buildPageEntries(admin: boolean, projectId: string | null): PageEntry[] {
  const entries: PageEntry[] = GLOBAL_PAGES.filter((p) => !p.adminOnly || admin);
  if (projectId && projectId !== 'new') {
    entries.push(
      { label: '项目总览', to: `/projects/${projectId}`, keywords: '项目总览 overview' },
      { label: '认知', to: `/projects/${projectId}/cognition`, keywords: '认知 cognition 全景' },
      { label: '结构与关系', to: `/projects/${projectId}/cognition/structure`, keywords: '结构与关系 模块 代码 图谱' },
      { label: '知识', to: `/projects/${projectId}/cognition/knowledge`, keywords: '知识 knowledge 待审批' },
      { label: '历史', to: `/projects/${projectId}/cognition/history`, keywords: '历史 history 演进 变更记录' },
      { label: '数据源', to: `/projects/${projectId}/sources`, keywords: '数据源 sources 构建' },
      { label: '项目设置', to: `/projects/${projectId}/settings/general`, keywords: '项目设置 settings' },
      { label: '评测与验证', to: `/projects/${projectId}/evaluation`, keywords: '评测 验证 evaluation' },
    );
  }
  return entries;
}

function matchesQuery(text: string, query: string): boolean {
  return text.toLowerCase().includes(query.toLowerCase());
}

function recentRows(visits: RecentVisit[]): ResultRow[] {
  const labelCounts = new Map<string, number>();
  for (const visit of visits) labelCounts.set(visit.label, (labelCounts.get(visit.label) ?? 0) + 1);
  return visits.map((visit, idx) => {
    let label = visit.label;
    if ((labelCounts.get(label) ?? 0) > 1) {
      const lastSegment = visit.path.split(/[?#]/)[0].split('/').filter(Boolean).pop() ?? '';
      const suffix = lastSegment.slice(0, 8) || String(idx + 1);
      label = `${label} · ${suffix}`;
    }
    return {
      key: `recent-${visit.path}-${idx}`,
      groupKey: 'recent',
      groupLabel: '最近访问',
      label,
      sub: visit.path,
      to: visit.path,
    };
  });
}

function pageRows(entries: PageEntry[], groupLabel: string): ResultRow[] {
  return entries.map((page) => ({
    key: `page-${page.to}-${page.label}`,
    groupKey: 'page',
    groupLabel,
    label: page.label,
    sub: page.to,
    to: page.to,
  }));
}

function knowledgeToRow(k: GlobalSearchKnowledge, kind: 'requirement' | 'knowledge'): ResultRow {
  const title = sanitizeDisplayText(k.title || k.topic) || '未命名知识';
  return {
    key: `${kind}-${k.project_id}-${k.knowledge_id}`,
    groupKey: kind,
    groupLabel: kind === 'requirement' ? '需求' : '知识条目',
    label: title,
    sub: `${sanitizeDisplayText(k.project_name) || '知识'} · ${kind === 'requirement' ? '需求' : getKnowledgeTypeLabel(k.knowledge_type ?? k.node_type)}`,
    to: k.project_id ? `/projects/${k.project_id}/cognition/nodes/${k.knowledge_id}` : '/projects',
  };
}

/** 全局搜索命令面板：独立组件，支持范围切换、最近访问、键盘选择与跳转。 */
export default function GlobalSearchDialog({
  open,
  onClose,
  admin = false,
}: {
  open: boolean;
  onClose: () => void;
  admin?: boolean;
}) {
  const navigate = useNavigate();
  const location = useLocation();
  const inputRef = useRef<HTMLInputElement>(null);
  const [query, setQuery] = useState('');
  const [debounced, setDebounced] = useState('');
  const [scope, setScope] = useState<SearchScope>('all');
  const [activeIndex, setActiveIndex] = useState(-1);

  const projectId = useMemo(() => {
    const match = /^\/projects\/([^/]+)/.exec(location.pathname);
    return match && match[1] !== 'new' ? match[1] : null;
  }, [location.pathname]);

  useEffect(() => {
    if (!open) return;
    setQuery('');
    setDebounced('');
    setScope('all');
    setActiveIndex(0);
    window.setTimeout(() => inputRef.current?.focus(), 0);
  }, [open]);

  useEffect(() => {
    const timer = window.setTimeout(() => setDebounced(query.trim()), 200);
    return () => window.clearTimeout(timer);
  }, [query]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        onClose();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  const kw = debounced;
  const { data, isFetching, isError } = useQuery({
    queryKey: ['global-search', 'dialog', kw],
    queryFn: () => globalSearch({ q: kw, limit: 8 }),
    enabled: open && kw.length > 0,
    staleTime: 10_000,
    retry: false,
  });

  const rawQuery = query.trim();
  const hasQuery = rawQuery.length > 0;
  const searching = hasQuery && (kw !== rawQuery || isFetching);

  const rows = useMemo<ResultRow[]>(() => {
    const pages = buildPageEntries(admin, projectId);
    if (!rawQuery) {
      if (scope === 'all' || scope === 'page') {
        const commonPages = pageRows(pages.filter((p) => p.to === '/dashboard' || p.to === '/projects' || p.to === '/requirements' || p.to === '/analysis' || p.to === '/settings/general' || p.to.startsWith(`/projects/${projectId}/`)).slice(0, 6), '常用入口');
        return scope === 'all' ? [...recentRows(readRecentVisits().slice(0, 5)), ...commonPages] : commonPages;
      }
      if (scope === 'project') {
        return recentRows(readRecentVisits().filter((v) => v.path.startsWith('/projects')).slice(0, 5));
      }
      return [];
    }
    if (kw !== rawQuery) return [];

    const result: ResultRow[] = [];
    if (scope === 'all') {
      const matchedRecent = readRecentVisits().filter((v) => matchesQuery(`${v.label} ${v.path}`, kw));
      result.push(...recentRows(matchedRecent.slice(0, 3)));
    }
    if ((scope === 'all' || scope === 'project') && data?.projects) {
      for (const p of data.projects.slice(0, 8)) {
        result.push({
          key: `project-${p.id}`,
          groupKey: 'project',
          groupLabel: '项目',
          label: sanitizeDisplayText(p.name) || '未命名项目',
          sub: sanitizeDisplayText(p.description) || '项目',
          to: `/projects/${p.id}`,
        });
      }
    }
    const knowledgeItems = data?.knowledge ?? [];
    if (scope === 'all' || scope === 'requirement') {
      for (const k of knowledgeItems.filter((item) => String(item.knowledge_type ?? item.node_type) === 'Requirement').slice(0, 8)) {
        result.push(knowledgeToRow(k, 'requirement'));
      }
    }
    if (scope === 'all' || scope === 'knowledge') {
      for (const k of knowledgeItems.filter((item) => String(item.knowledge_type ?? item.node_type) !== 'Requirement').slice(0, 8)) {
        result.push(knowledgeToRow(k, 'knowledge'));
      }
    }
    if (scope === 'all' || scope === 'page') {
      const matchedPages = pages.filter((p) => matchesQuery(`${p.label} ${p.keywords} ${p.to}`, kw));
      result.push(...pageRows(matchedPages.slice(0, 8), '页面'));
    }
    if (scope === 'all' && data?.sessions) {
      for (const s of data.sessions.slice(0, 5)) {
        result.push({
          key: `session-${s.session_id}`,
          groupKey: 'session',
          groupLabel: '分析会话',
          label: sanitizeDisplayText(s.requirement_text) || '未命名会话',
          sub: sanitizeDisplayText(s.project_name) || formatTimeAgo(s.created_at),
          to: `/sessions/${s.session_id}`,
        });
      }
    }
    return result;
  }, [admin, data, kw, projectId, rawQuery, scope]);

  useEffect(() => {
    setActiveIndex(rows.length > 0 ? 0 : -1);
  }, [kw, scope, open, rows.length]);

  if (!open) return null;

  const choose = (row: ResultRow) => {
    onClose();
    navigate(row.to);
  };

  const submitFallback = () => {
    if (!rawQuery) return;
    onClose();
    navigate(`/search?q=${encodeURIComponent(rawQuery)}`);
  };

  const move = (delta: number) => {
    if (rows.length === 0) return;
    setActiveIndex((idx) => (idx < 0 ? (delta > 0 ? 0 : rows.length - 1) : (idx + delta + rows.length) % rows.length));
  };

  let lastGroup = '';
  const defaultMode = !hasQuery;
  const scopeLabel = SCOPE_OPTIONS.find((opt) => opt.value === scope)?.label ?? '内容';

  return (
    <div
      className="search-dialog-backdrop"
      onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}
    >
      <div className="search-dialog" role="dialog" aria-modal="true" aria-label="全局搜索">
        <div className="search-dialog-input-row">
          <Search size={18} className="search-dialog-input-icon" aria-hidden />
          <input
            ref={inputRef}
            type="text"
            role="combobox"
            aria-expanded="true"
            aria-controls="global-search-dialog-results"
            aria-autocomplete="list"
            aria-label="全局搜索"
            placeholder="搜索项目、需求、知识、页面…"
            value={query}
            onChange={(e) => { setQuery(e.target.value); setActiveIndex(0); }}
            onKeyDown={(e) => {
              if (e.key === 'Escape') { e.preventDefault(); onClose(); return; }
              if (e.key === 'ArrowDown') { e.preventDefault(); move(1); return; }
              if (e.key === 'ArrowUp') { e.preventDefault(); move(-1); return; }
              if (e.key === 'Enter') {
                e.preventDefault();
                if (activeIndex >= 0 && rows[activeIndex]) choose(rows[activeIndex]);
                else submitFallback();
              }
            }}
            className="search-dialog-input"
          />
          <span className="search-dialog-kbd">Esc</span>
        </div>

        <div className="search-dialog-scopes" role="tablist" aria-label="搜索范围">
          {SCOPE_OPTIONS.map((opt) => (
            <button
              key={opt.value}
              type="button"
              role="tab"
              aria-selected={scope === opt.value}
              className={`search-dialog-scope${scope === opt.value ? ' active' : ''}`}
              onClick={() => { setScope(opt.value); setActiveIndex(0); }}
            >
              {opt.label}
            </button>
          ))}
        </div>

        <div className="search-dialog-results" id="global-search-dialog-results" role="listbox" aria-label="搜索结果">
          {hasQuery && searching && rows.length === 0 ? (
            <div className="search-dialog-state">搜索中…</div>
          ) : hasQuery && isError ? (
            <div className="search-dialog-state" style={{ color: 'var(--state-error)' }}>搜索失败，可稍后重试或按 Enter 查看搜索结果页</div>
          ) : rows.length === 0 ? (
            <div className="search-dialog-state">
              {hasQuery
                ? `未找到与「${rawQuery}」匹配的结果，按 Enter 打开全局搜索结果页`
                : `输入关键词搜索${scopeLabel}，或切换到「全部」查看最近访问与常用入口`}
            </div>
          ) : (
            <>
              {defaultMode && readRecentVisits().length === 0 && (
                <div className="search-dialog-group">最近访问</div>
              )}
              {rows.map((row, idx) => {
                const showGroup = row.groupLabel !== lastGroup;
                lastGroup = row.groupLabel;
                const selected = activeIndex === idx;
                return (
                  <div key={row.key}>
                    {showGroup && <div className="search-dialog-group">{row.groupLabel}</div>}
                    <button
                      type="button"
                      role="option"
                      aria-selected={selected}
                      className={`search-dialog-item${selected ? ' active' : ''}`}
                      onMouseEnter={() => setActiveIndex(idx)}
                      onMouseDown={(e) => e.preventDefault()}
                      onClick={() => choose(row)}
                    >
                      <span className="search-dialog-item-icon" aria-hidden>
                        {row.groupKey === 'recent' ? <Clock3 size={14} /> : row.groupKey === 'page' ? <ArrowRight size={14} /> : null}
                      </span>
                      <span className="search-dialog-item-main">
                        <span className="search-dialog-item-label">{row.label}</span>
                        {row.sub && <span className="search-dialog-item-sub">{row.sub}</span>}
                      </span>
                      {row.groupKey !== 'recent' && <span className="search-dialog-item-kind">{row.groupLabel}</span>}
                    </button>
                  </div>
                );
              })}
            </>
          )}
        </div>

        <div className="search-dialog-footer">
          <span><kbd>↑</kbd><kbd>↓</kbd> 选择</span>
          <span><kbd>Enter</kbd> 打开</span>
          {hasQuery && <span><kbd>Enter</kbd> 无选中时查看全部结果</span>}
          <span style={{ marginLeft: 'auto' }}><kbd>Ctrl</kbd>/<kbd>⌘</kbd> + <kbd>K</kbd> 打开</span>
        </div>
      </div>
    </div>
  );
}
