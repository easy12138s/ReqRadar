import { Link, useNavigate, useParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Empty, Spin, Tag } from 'antd';
import { Activity, ArrowRight, BookOpen, GitBranch, ShieldAlert } from 'lucide-react';
import { getCognition } from '@/api/cognition';
import { getKnowledgeOverview } from '@/api/knowledge';
import { listSessions } from '@/api/sessions';
import { sessionStatusConfig } from '@/constants/statusMappings';
import type { SessionStatus } from '@/types';

const STATUS_COLOR: Record<string, string> = {
  ready: 'green',
  partial: 'gold',
  empty: 'default',
  stale: 'orange',
  conflict: 'red',
};

const PROJECT_STATUS_LABEL: Record<string, string> = {
  ready: '就绪',
  creating: '创建中',
  indexing: '索引中',
  archived: '已归档',
  error: '异常',
};

const INDEX_STATUS_LABEL: Record<string, string> = {
  ready: '已就绪',
  indexing: '索引中',
  stale: '已过期',
  missing: '未建立',
  unknown: '未知',
};

export default function ProjectOverviewPage() {
  const { projectId = '' } = useParams<{ projectId: string }>();
  const navigate = useNavigate();
  const { data: cognition, isLoading } = useQuery({
    queryKey: ['project-cognition', projectId],
    queryFn: () => getCognition(projectId),
    enabled: !!projectId,
  });
  const { data: overview } = useQuery({
    queryKey: ['knowledge-overview', projectId],
    queryFn: () => getKnowledgeOverview(projectId),
    enabled: !!projectId,
    staleTime: 15_000,
  });
  const { data: sessionsData } = useQuery({
    queryKey: ['sessions', 'project-overview', projectId],
    queryFn: () => listSessions({ project_id: projectId, limit: 8 }),
    enabled: !!projectId,
    staleTime: 15_000,
  });

  if (isLoading) {
    return <div style={{ display: 'flex', justifyContent: 'center', padding: 40 }}><Spin /></div>;
  }
  if (!cognition) {
    return <Empty description="暂无项目数据" />;
  }

  const project = cognition.project;
  const dimensions = cognition.dimensions ?? [];
  const readyDimensions = dimensions.filter((dim) => dim.status === 'ready').length;
  const attention = cognition.attention ?? [];
  const sessions = sessionsData?.sessions ?? [];
  const recentSessions = [...sessions].sort((a, b) => new Date(b.created_at).getTime() - new Date(a.created_at).getTime());
  const latestSource = cognition.sources?.[0];

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      <section style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 12 }}>
        <SummaryCard label="项目状态" value={PROJECT_STATUS_LABEL[project.status] ?? project.status ?? '—'} hint={`来源：${project.source_type || '—'}`} />
        <SummaryCard label="认知覆盖" value={`${readyDimensions}/${dimensions.length || 7}`} hint="认知维度已就绪" />
        <SummaryCard label="知识资产" value={String(overview?.nodes.total ?? 0)} hint={`待审批 ${overview?.pending.batches ?? 0} 批次`} />
        <SummaryCard label="需要关注" value={String(attention.length)} hint="认知缺口、冲突或数据源异常" tone={attention.length > 0 ? 'warning' : 'default'} />
      </section>

      <div style={{ display: 'grid', gridTemplateColumns: 'minmax(0, 1.25fr) minmax(0, 1fr)', gap: 16 }}>
        <section style={cardStyle}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 10 }}>
            <h2 style={sectionTitleStyle}>项目状态与待办</h2>
            <Link to={`/projects/${projectId}/cognition`} style={linkStyle}>进入项目认知 <ArrowRight size={13} /></Link>
          </div>
          <div style={{ display: 'flex', gap: 16, flexWrap: 'wrap', fontSize: 13, marginBottom: 10 }}>
            <span>最新数据源版本：{latestSource?.revision ?? '—'}</span>
            <span>索引状态：{latestSource?.index_status ? (INDEX_STATUS_LABEL[latestSource.index_status] ?? latestSource.index_status) : '—'}</span>
            <span>最近更新：{latestSource?.indexed_at ? new Date(latestSource.indexed_at).toLocaleString('zh-CN') : '—'}</span>
          </div>
          {attention.length === 0 ? (
            <div style={{ fontSize: 13, color: 'var(--color-text-tertiary)' }}>暂无需要关注的认知问题</div>
          ) : (
            <ul style={{ margin: 0, paddingLeft: 18, fontSize: 13 }}>
              {attention.map((item) => (
                <li key={item.kind} style={{ marginBottom: 8 }}>
                  <ShieldAlert size={13} style={{ marginRight: 4, color: 'var(--state-warning)' }} />
                  {item.message}
                  {item.action && (
                    <Link to={item.action.route} style={{ marginLeft: 8, color: 'var(--rr-accent)' }}>
                      {item.action.label}
                    </Link>
                  )}
                </li>
              ))}
            </ul>
          )}
          <div style={{ display: 'flex', gap: 8, marginTop: 12, flexWrap: 'wrap' }}>
            <Link to={`/projects/${projectId}/knowledge/pending`} style={secondaryLinkStyle}>处理待审批知识</Link>
            <Link to={`/projects/${projectId}/sources`} style={secondaryLinkStyle}>查看数据源与索引</Link>
          </div>
        </section>

        <section style={cardStyle}>
          <h2 style={sectionTitleStyle}>认知维度状态</h2>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            {dimensions.map((dim) => (
              <Link
                key={dim.key}
                to={`/projects/${projectId}/cognition/blueprint#${dim.key}`}
                style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', textDecoration: 'none', color: 'inherit', fontSize: 13 }}
              >
                <span>{dim.label}</span>
                <span style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                  <Tag color={STATUS_COLOR[dim.status] ?? 'default'}>{dim.status}</Tag>
                  <span style={{ color: 'var(--color-text-tertiary)', fontSize: 12 }}>{dim.item_count} 条</span>
                </span>
              </Link>
            ))}
            {dimensions.length === 0 && <span style={{ fontSize: 13, color: 'var(--color-text-tertiary)' }}>暂无维度数据</span>}
          </div>
        </section>
      </div>

      <div style={{ display: 'grid', gridTemplateColumns: 'minmax(0, 1.25fr) minmax(0, 1fr)', gap: 16 }}>
        <section style={cardStyle}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 10 }}>
            <h2 style={sectionTitleStyle}>最近分析</h2>
            <Link to={`/projects/${projectId}/analysis`} style={linkStyle}>全部分析 <ArrowRight size={13} /></Link>
          </div>
          {recentSessions.length === 0 ? (
            <div style={{ fontSize: 13, color: 'var(--color-text-tertiary)' }}>暂无分析会话</div>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
              {recentSessions.slice(0, 6).map((session) => {
                const cfg = sessionStatusConfig[session.status as SessionStatus];
                return (
                  <button
                    key={session.session_id}
                    type="button"
                    onClick={() => navigate(`/sessions/${session.session_id}`)}
                    style={rowButtonStyle}
                  >
                    <span style={{ minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                      {session.requirement_text?.slice(0, 56) || '未命名会话'}
                    </span>
                    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, flexShrink: 0 }}>
                      <Tag color={cfg?.color}>{cfg?.label ?? session.status}</Tag>
                      <span style={{ fontSize: 11, color: 'var(--color-text-tertiary)' }}>{new Date(session.created_at).toLocaleDateString('zh-CN')}</span>
                    </span>
                  </button>
                );
              })}
            </div>
          )}
          <div style={{ display: 'flex', gap: 8, marginTop: 10 }}>
            <button type="button" onClick={() => navigate(`/analysis/new?projectId=${projectId}`)} style={primaryButtonStyle}>
              <Activity size={14} /> 新建分析
            </button>
          </div>
        </section>

        <section style={cardStyle}>
          <h2 style={sectionTitleStyle}>最近知识变化</h2>
          {(overview?.recent_changes ?? []).length === 0 ? (
            <div style={{ fontSize: 13, color: 'var(--color-text-tertiary)' }}>暂无知识变化</div>
          ) : (
            <ul style={{ margin: 0, paddingLeft: 18, fontSize: 13 }}>
              {overview!.recent_changes.slice(0, 7).map((change, index) => (
                <li key={`${change.target_id ?? change.operation_id ?? index}`} style={{ marginBottom: 6 }}>
                  <BookOpen size={12} style={{ marginRight: 4, color: 'var(--rr-accent)' }} />
                  {(change as { summary?: string; target_id?: string }).summary || change.target_id || change.action}
                </li>
              ))}
            </ul>
          )}
          <div style={{ display: 'flex', gap: 8, marginTop: 10, flexWrap: 'wrap' }}>
            <Link to={`/projects/${projectId}/knowledge`} style={secondaryLinkStyle}>进入知识总览</Link>
            <Link to={`/projects/${projectId}/knowledge/audit`} style={secondaryLinkStyle}>查看变更记录</Link>
          </div>
        </section>
      </div>

      <section style={cardStyle}>
        <h2 style={sectionTitleStyle}>快捷入口</h2>
        <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
          <Link to={`/projects/${projectId}/cognition`} style={quickLinkStyle}><GitBranch size={15} /> 项目认知</Link>
          <Link to={`/projects/${projectId}/analysis`} style={quickLinkStyle}><Activity size={15} /> 项目分析</Link>
          <Link to={`/projects/${projectId}/knowledge/assets`} style={quickLinkStyle}><BookOpen size={15} /> 知识资产</Link>
        </div>
      </section>
    </div>
  );
}

function SummaryCard({ label, value, hint, tone = 'default' }: { label: string; value: string; hint: string; tone?: 'default' | 'warning' }) {
  return (
    <div style={{ ...cardStyle, borderColor: tone === 'warning' ? 'var(--state-warning)' : 'var(--color-border)' }}>
      <div style={{ fontSize: 12, color: 'var(--color-text-tertiary)' }}>{label}</div>
      <div style={{ fontSize: 22, fontWeight: 650, margin: '4px 0', color: tone === 'warning' ? 'var(--state-warning)' : 'var(--color-text-primary)' }}>{value}</div>
      <div style={{ fontSize: 12, color: 'var(--color-text-tertiary)' }}>{hint}</div>
    </div>
  );
}

const cardStyle: React.CSSProperties = {
  background: 'var(--color-surface)',
  border: '1px solid var(--color-border)',
  borderRadius: 8,
  padding: 16,
};
const sectionTitleStyle: React.CSSProperties = { margin: 0, fontSize: 15 };
const linkStyle: React.CSSProperties = { display: 'inline-flex', alignItems: 'center', gap: 4, fontSize: 12, color: 'var(--rr-accent)', textDecoration: 'none' };
const secondaryLinkStyle: React.CSSProperties = { fontSize: 12, color: 'var(--rr-accent)', textDecoration: 'none' };
const rowButtonStyle: React.CSSProperties = {
  display: 'flex',
  alignItems: 'center',
  justifyContent: 'space-between',
  gap: 10,
  width: '100%',
  padding: '7px 0',
  border: 'none',
  borderBottom: '1px solid var(--color-divider)',
  background: 'transparent',
  color: 'var(--color-text-secondary)',
  fontSize: 13,
  textAlign: 'left',
  cursor: 'pointer',
};
const primaryButtonStyle: React.CSSProperties = {
  display: 'inline-flex',
  alignItems: 'center',
  gap: 5,
  padding: '6px 10px',
  border: '1px solid #7C3AED',
  borderRadius: 6,
  background: '#7C3AED',
  color: '#FFFFFF',
  fontSize: 12,
  cursor: 'pointer',
};
const quickLinkStyle: React.CSSProperties = {
  display: 'inline-flex',
  alignItems: 'center',
  gap: 6,
  padding: '8px 12px',
  border: '1px solid var(--color-border)',
  borderRadius: 6,
  color: 'var(--color-text-secondary)',
  fontSize: 13,
  textDecoration: 'none',
};
