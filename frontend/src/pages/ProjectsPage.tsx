import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Dropdown, message } from 'antd';
import { BookOpen, FolderKanban, MoreHorizontal, Plus, Settings, Sparkles } from 'lucide-react';
import { getPortfolio } from '@/api/cognition';
import type { PortfolioItem } from '@/api/cognition';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';
import StatusBadge from '@/components/ui/StatusBadge';
import EmptyState from '@/components/ui/EmptyState';
import ErrorState from '@/components/ui/ErrorState';
import Skeleton from '@/components/ui/Skeleton';
import IconButton from '@/components/ui/IconButton';
import { formatTimeAgo } from '@/utils/format';
import { dimensionLabels, dimensionToneMap, indexStatusConfig, projectStatusConfig, sourceTypeConfig } from '@/constants/statusMappings';
import { hasAnyProjectWrite, getProjectCapabilities } from '@/utils/projectCapabilities';
import { useAuth } from '@/context/AuthContext';

function techTags(item: PortfolioItem): string[] {
  const raw = item.tech_stack;
  if (!raw) return [];
  if (Array.isArray(raw)) return raw.map(String).slice(0, 6);
  if (typeof raw === 'object') {
    return Object.values(raw as Record<string, unknown>)
      .flatMap((value) => (Array.isArray(value) ? value.map(String) : []))
      .slice(0, 6);
  }
  return [];
}

function displayCount(value: unknown): string {
  return typeof value === 'number' && !Number.isNaN(value) ? String(value) : '—';
}

function profileLabel(item: PortfolioItem): string {
  const status = item.profile_status;
  if (status === 'present' || item.profile_present) return '已有画像';
  if (status === 'pending') return '待确认';
  return '无画像';
}

export default function ProjectsPage() {
  const navigate = useNavigate();
  const { user } = useAuth();
  const [searchParams] = useSearchParams();
  const attentionOnly = searchParams.get('attention') === '1';
  const canCreate = hasAnyProjectWrite(user);
  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ['projects-portfolio'],
    queryFn: () => getPortfolio({ limit: 100, offset: 0 }),
  });

  const items = data?.items ?? [];
  const filtered = attentionOnly ? items.filter((item) => (item.attention_count ?? item.cognition?.attention_count ?? 0) > 0) : items;
  const summary = data?.summary;
  const indexIssue = items.filter((it) => ['failed', 'stale'].includes(it.index_status)).length;

  return (
    <div className="rr-page rr-page--workspace">
      <PageHeader
        title="项目"
        subtitle="发现项目、判断认知状态，并进入项目工作空间。"
        actions={canCreate ? <Link to="/projects/new"><Button variant="primary" icon={<Plus size={14} />}>新建项目</Button></Link> : undefined}
      />

      {isLoading ? (
        <Skeleton variant="cards" rows={4} />
      ) : isError ? (
        <ErrorState
          title="项目组合数据加载失败"
          description="暂时无法获取项目列表，请检查网络后重试。"
          onRetry={() => void refetch()}
        />
      ) : (
        <>
          <div className="rr-panel" style={{ display: 'flex', alignItems: 'center', gap: 16, flexWrap: 'wrap', padding: '12px 16px' }}>
            <span style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)' }}>
              共 <strong>{summary?.total ?? items.length}</strong> 个项目
              <span style={{ margin: '0 8px', color: 'var(--color-border)' }}>·</span>
              已建立认知 <strong>{summary?.ready ?? 0}</strong>
              <span style={{ margin: '0 8px', color: 'var(--color-border)' }}>·</span>
              <span style={{ color: (summary?.attention_required ?? 0) > 0 ? 'var(--state-warning)' : undefined }}>需要关注 <strong>{summary?.attention_required ?? 0}</strong></span>
              <span style={{ margin: '0 8px', color: 'var(--color-border)' }}>·</span>
              索引异常 <strong>{indexIssue}</strong>
            </span>
            {attentionOnly && <StatusBadge label="仅看需要关注的项目" tone="warning" />}
            {attentionOnly && <Link to="/projects" style={{ fontSize: 'var(--text-xs)' }}>清除筛选</Link>}
            <span style={{ marginLeft: 'auto', fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>
              维度状态：<span style={{ color: 'var(--state-success)' }}>就绪</span> / <span style={{ color: 'var(--state-warning)' }}>部分就绪</span> / <span style={{ color: 'var(--color-text-tertiary)' }}>空</span> / <span style={{ color: 'var(--state-error)' }}>冲突</span>
            </span>
          </div>

          {filtered.length === 0 ? (
            <div className="rr-panel">
              <EmptyState
                icon={<FolderKanban size={22} />}
                title={items.length === 0 ? '暂无项目' : '暂无符合筛选条件的项目'}
                description={items.length === 0 ? '创建第一个项目，接入资料并建立项目认知。' : '清除筛选可查看全部项目。'}
                actions={items.length === 0 && canCreate ? <Link to="/projects/new"><Button variant="primary" icon={<Plus size={14} />}>新建项目</Button></Link> : <Link to="/projects"><Button variant="secondary">查看全部项目</Button></Link>}
              />
            </div>
          ) : (
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(340px, 1fr))', gap: 16 }}>
              {filtered.map((item) => {
                const dims = item.dimensions ?? item.cognition?.dimensions ?? [];
                const tags = techTags(item);
                const readyDims = item.dimensions_ready ?? item.cognition?.dimensions_ready ?? dims.filter((d) => d.status === 'ready').length;
                const pStatus = projectStatusConfig[item.status] ?? { label: item.status || '未知', tone: 'neutral' as const };
                const iStatus = indexStatusConfig[item.index_status] ?? { label: item.index_status || '未知', tone: 'neutral' as const };
                const sType = item.source_type ? sourceTypeConfig[item.source_type] ?? { label: item.source_type, tone: 'neutral' as const } : null;
                const attentionCount = item.attention_count ?? item.cognition?.attention_count ?? 0;
                const pending = item.pending_reviews ?? item.cognition?.pending_reviews ?? 0;
                const caps = getProjectCapabilities(user, item.id);
                const moreItems = [
                  { key: 'cognition', icon: <BookOpen size={14} />, label: '项目认知', onClick: () => navigate(`/projects/${item.id}/cognition`) },
                  { key: 'knowledge', icon: <Sparkles size={14} />, label: '知识资产', onClick: () => navigate(`/projects/${item.id}/cognition/knowledge`) },
                  ...(caps.canManage ? [{ key: 'settings', icon: <Settings size={14} />, label: '项目设置', onClick: () => navigate(`/projects/${item.id}/settings/general`) }] : []),
                  { key: 'copy', label: '复制项目链接', onClick: () => { void navigator.clipboard?.writeText(`${window.location.origin}${import.meta.env.BASE_URL}projects/${item.id}`); message.success('项目链接已复制'); } },
                ];
                return (
                  <article key={item.id} className="rr-panel rr-card--interactive" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                    <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: 8 }}>
                      <div style={{ minWidth: 0 }}>
                        <Link to={`/projects/${item.id}`} style={{ fontSize: 16, fontWeight: 600, color: 'var(--color-text-primary)', display: 'block', lineHeight: 1.4 }}>
                          {item.name}
                        </Link>
                        <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginTop: 6 }}>
                          <StatusBadge label={pStatus.label} tone={pStatus.tone} size="small" dot />
                          <StatusBadge label={iStatus.label} tone={iStatus.tone} size="small" />
                          {sType && <StatusBadge label={sType.label} tone={sType.tone} size="small" />}
                          <StatusBadge label={profileLabel(item)} tone={item.profile_present ? 'success' : 'neutral'} size="small" />
                        </div>
                      </div>
                      <Dropdown menu={{ items: moreItems }} trigger={['click']} placement="bottomRight">
                        <span><IconButton label={`更多操作：${item.name}`} size={28}><MoreHorizontal size={15} /></IconButton></span>
                      </Dropdown>
                    </div>
                    <p className="rr-clamp-2" style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)', lineHeight: 1.6, minHeight: 42 }} title={item.description ?? undefined}>
                      {item.description || '暂无业务描述'}
                    </p>
                    {tags.length > 0 && (
                      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
                        {tags.map((tag) => (
                          <span key={tag} style={{ fontSize: 'var(--text-xs)', padding: '1px 7px', borderRadius: 999, background: 'var(--color-bg-secondary)', color: 'var(--color-text-secondary)' }}>{tag}</span>
                        ))}
                      </div>
                    )}
                    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, minmax(0, 1fr))', gap: 8, padding: '8px 0', borderTop: '1px solid var(--color-divider)', borderBottom: '1px solid var(--color-divider)' }}>
                      <div><div className="rr-muted">模块</div><strong>{displayCount(item.module_count)}</strong></div>
                      <div><div className="rr-muted">需求</div><strong>{displayCount(item.requirement_count)}</strong></div>
                      <div><div className="rr-muted">知识</div><strong>{displayCount(item.knowledge_total)}</strong></div>
                    </div>
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
                      <div aria-label="认知维度覆盖" style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                        <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)', marginRight: 2 }}>认知 {readyDims}/{dims.length || 7}</span>
                        {dims.map((dim) => {
                          const tone = dimensionToneMap[dim.status] ?? { label: dim.status, tone: 'neutral' as const };
                          return (
                            <span
                              key={dim.key}
                              tabIndex={0}
                              aria-label={`${dimensionLabels[dim.key] ?? dim.label}：${tone.label}`}
                              title={`${dimensionLabels[dim.key] ?? dim.label}：${tone.label}`}
                              style={{ width: 8, height: 8, borderRadius: '50%', background: `var(--state-${tone.tone === 'neutral' ? 'neutral' : tone.tone})`, display: 'inline-block' }}
                            />
                          );
                        })}
                      </div>
                      <span style={{ fontSize: 'var(--text-xs)', color: attentionCount > 0 ? 'var(--state-warning)' : 'var(--color-text-tertiary)' }}>
                        待审 {displayCount(pending)} · 关注 {displayCount(attentionCount)}
                      </span>
                    </div>
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, marginTop: 2 }}>
                      <span className="rr-muted" title={item.latest_change_at ? undefined : '暂无变更'}>最近变化：{item.latest_change_at ? formatTimeAgo(item.latest_change_at) : '—'}</span>
                      <Link to={`/projects/${item.id}`} style={{ display: 'inline-flex', alignItems: 'center', gap: 4, fontSize: 'var(--text-sm)', fontWeight: 500 }}>
                        进入工作空间 →
                      </Link>
                    </div>
                  </article>
                );
              })}
            </div>
          )}
        </>
      )}
    </div>
  );
}
