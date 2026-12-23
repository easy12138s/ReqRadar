import { Link, useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Empty, Spin } from 'antd';
import { getPortfolio } from '@/api/cognition';
import type { PortfolioItem } from '@/api/cognition';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';
import { formatTimeAgo } from '@/utils/format';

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
  const { data, isLoading, isError } = useQuery({
    queryKey: ['projects-portfolio'],
    queryFn: () => getPortfolio({ limit: 100, offset: 0 }),
  });

  if (isLoading) {
    return (
      <div style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', height: '400px' }}>
        <Spin size="large" />
      </div>
    );
  }

  const items = data?.items ?? [];
  const summary = data?.summary;
  const indexIssue = items.filter((it) => ['failed', 'stale'].includes(it.index_status)).length;

  return (
    <div>
      <PageHeader
        title="项目"
        subtitle="项目组合与认知状态总览"
        actions={
          <Link to="/projects/new">
            <Button variant="accent" size="small">新建项目</Button>
          </Link>
        }
      />

      {isError ? (
        <div style={{ padding: '32px', textAlign: 'center', color: 'var(--color-text-tertiary)' }}>
          项目组合数据加载失败，请稍后重试
        </div>
      ) : (
        <>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))', gap: '12px', marginBottom: '16px' }}>
            <SummaryCard label="项目总量" value={summary?.total ?? items.length} />
            <SummaryCard label="已建立认知" value={summary?.ready ?? 0} />
            <SummaryCard label="需要关注" value={summary?.attention_required ?? 0} />
            <SummaryCard label="索引异常" value={indexIssue} />
          </div>

          {items.length === 0 ? (
            <div style={{ padding: '48px 0' }}>
              <Empty description="暂无项目，创建第一个项目开始建立认知">
                <Link to="/projects/new">
                  <Button variant="accent" size="small">新建项目</Button>
                </Link>
              </Empty>
            </div>
          ) : (
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(340px, 1fr))', gap: '16px' }}>
              {items.map((item) => {
                const dims = item.dimensions ?? item.cognition?.dimensions ?? [];
                const tags = techTags(item);
                return (
                  <div key={item.id} style={cardStyle}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', gap: '8px' }}>
                      <button
                        type="button"
                        onClick={() => navigate(`/projects/${item.id}`)}
                        style={{ border: 'none', background: 'transparent', padding: 0, cursor: 'pointer', fontSize: '16px', fontWeight: 600, textAlign: 'left' }}
                      >
                        {item.name}
                      </button>
                      <span style={{ fontSize: '12px', color: 'var(--color-text-tertiary)' }}>
                        {profileLabel(item)}
                      </span>
                    </div>
                    <p style={{ margin: '6px 0', fontSize: '13px', color: 'var(--color-text-secondary)' }}>
                      {item.description || '暂无业务描述'}
                    </p>
                    {tags.length > 0 && (
                      <div style={{ display: 'flex', flexWrap: 'wrap', gap: '4px', marginBottom: '8px' }}>
                        {tags.map((tag) => (
                          <span key={tag} style={pillStyle}>{tag}</span>
                        ))}
                      </div>
                    )}
                    <div style={{ fontSize: '12px', color: 'var(--color-text-tertiary)', display: 'flex', flexDirection: 'column', gap: '4px' }}>
                      <span>数据源：{item.source_type || '—'} · 索引：{item.index_status || '—'}</span>
                      <span>
                        模块 {displayCount(item.module_count)} · 需求 {displayCount(item.requirement_count)} · 知识 {displayCount(item.knowledge_total)}
                      </span>
                      <span>
                        待处理问题 {displayCount(item.attention_count ?? item.cognition?.attention_count)} · 待审 {displayCount(item.pending_reviews ?? item.cognition?.pending_reviews)}
                      </span>
                      <span>最近变化：{item.latest_change_at ? formatTimeAgo(item.latest_change_at) : '—'}</span>
                    </div>
                    <div aria-label="认知维度覆盖" style={{ display: 'flex', gap: '4px', margin: '10px 0' }}>
                      {dims.map((dim) => (
                        <span
                          key={dim.key}
                          title={`${dim.label}: ${dim.status}`}
                          style={{
                            width: '10px',
                            height: '10px',
                            borderRadius: '50%',
                            background:
                              dim.status === 'ready'
                                ? 'var(--state-success, #16A34A)'
                                : dim.status === 'stale' || dim.status === 'partial'
                                  ? 'var(--state-warning, #D97706)'
                                  : dim.status === 'conflict'
                                    ? 'var(--state-error, #DC2626)'
                                    : 'var(--color-border)',
                          }}
                        />
                      ))}
                    </div>
                    <div style={{ display: 'flex', gap: '10px', fontSize: '13px' }}>
                      <Link to={`/projects/${item.id}`} style={{ color: '#7C3AED' }}>进入工作空间</Link>
                      <Link to={`/projects/${item.id}/cognition/profile`} style={{ color: '#7C3AED' }}>查看画像</Link>
                      <Link to={`/projects/${item.id}/knowledge`} style={{ color: '#7C3AED' }}>知识库</Link>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </>
      )}
    </div>
  );
}

function SummaryCard({ label, value }: { label: string; value: number }) {
  return (
    <div style={cardStyle}>
      <div style={{ fontSize: '12px', color: 'var(--color-text-tertiary)' }}>{label}</div>
      <div style={{ fontSize: '22px', fontWeight: 600, marginTop: '4px' }}>{value}</div>
    </div>
  );
}

const cardStyle: React.CSSProperties = {
  background: 'var(--color-surface)',
  border: '1px solid var(--color-border)',
  borderRadius: '8px',
  padding: '16px',
};
const pillStyle: React.CSSProperties = {
  fontSize: '11px',
  padding: '2px 8px',
  borderRadius: '999px',
  background: 'var(--color-bg-secondary)',
  border: '1px solid var(--color-border-light)',
};
