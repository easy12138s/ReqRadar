import type { ReactNode } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Spin, Empty } from 'antd';
import { Activity, FolderKanban, BookOpen, ArrowRight, AlertTriangle } from 'lucide-react';
import { globalSearch } from '@/api/search';
import { sessionStatusConfig } from '@/constants/statusMappings';
import type { SessionStatus } from '@/types';
import { formatTimeAgo } from '@/utils/format';
import { getKnowledgeTypeLabel } from '@/utils/knowledgeFormat';
import PageHeader from '@/components/ui/PageHeader';
import StatusTag from '@/components/ui/StatusTag';

/** 全局搜索结果页：从 BFF /search 获取项目、会话与跨项目知识。 */
export default function SearchResultsPage() {
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const keyword = (searchParams.get('q') ?? '').trim();

  const { data, isLoading } = useQuery({
    queryKey: ['global-search-page', keyword],
    queryFn: () => globalSearch({ q: keyword, limit: 50 }),
    enabled: !!keyword,
  });

  const matchedSessions = data?.sessions ?? [];
  const matchedProjects = data?.projects ?? [];
  const matchedKnowledge = data?.knowledge ?? [];
  const isEmpty = matchedSessions.length === 0 && matchedProjects.length === 0 && matchedKnowledge.length === 0;

  return (
    <div>
      <PageHeader
        title="全局搜索"
        subtitle={keyword ? `关键词：${keyword}` : '请输入搜索关键词'}
      />

      {data?.degraded && (
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '10px 12px', marginBottom: 16, border: '1px solid var(--state-warning)', borderRadius: 8, background: 'var(--state-warning-bg)', color: 'var(--state-warning)', fontSize: 13 }}>
          <AlertTriangle size={15} />
          部分项目的知识检索未完成{data.degraded_reason ? `：${data.degraded_reason}` : ''}，当前结果可能不完整。
        </div>
      )}

      {!keyword ? (
        <div style={{ background: 'var(--color-surface)', border: '1px solid var(--color-border)', borderRadius: 8, padding: '48px 0' }}>
          <Empty description="请在顶部搜索框输入项目、会话、需求或知识关键词" />
        </div>
      ) : isLoading ? (
        <div style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', height: '300px' }}>
          <Spin size="large" />
        </div>
      ) : isEmpty ? (
        <div style={{ background: 'var(--color-surface)', border: '1px solid var(--color-border)', borderRadius: 8, padding: '48px 0' }}>
          <Empty description={`未找到与“${keyword}”匹配的项目、会话或知识`} />
        </div>
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: '20px' }}>
          <ResultSection
            title="项目"
            icon={<FolderKanban size={16} />}
            count={matchedProjects.length}
          >
            {matchedProjects.length === 0 ? (
              <EmptyRow text="无匹配项目" />
            ) : (
              matchedProjects.map((project) => (
                <div
                  key={project.id}
                  onClick={() => navigate(`/projects/${project.id}`)}
                  style={resultRowStyle}
                >
                  <div style={{ minWidth: 0, flex: 1 }}>
                    <div style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-primary)', fontWeight: 500 }}>{project.name}</div>
                    <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)', marginTop: 4, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                      {project.description || '暂无描述'}
                    </div>
                  </div>
                  <ArrowRight size={14} style={{ color: 'var(--color-text-tertiary)' }} />
                </div>
              ))
            )}
          </ResultSection>

          <ResultSection
            title="分析会话"
            icon={<Activity size={16} />}
            count={matchedSessions.length}
          >
            {matchedSessions.length === 0 ? (
              <EmptyRow text="无匹配会话" />
            ) : (
              matchedSessions.map((session) => {
                const cfg = sessionStatusConfig[session.status as SessionStatus];
                return (
                  <div
                    key={session.session_id}
                    onClick={() => navigate(`/sessions/${session.session_id}`)}
                    style={resultRowStyle}
                  >
                    <div style={{ minWidth: 0, flex: 1 }}>
                      <div style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-primary)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                        {session.requirement_text || '未命名会话'}
                      </div>
                      <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)', marginTop: 4 }}>
                        {formatTimeAgo(session.created_at)}
                      </div>
                    </div>
                    <StatusTag color={cfg?.color ?? '#6B7280'} bg={cfg?.bg ?? 'rgba(107,114,128,0.1)'} label={cfg?.label ?? session.status} size="small" />
                    <ArrowRight size={14} style={{ color: 'var(--color-text-tertiary)' }} />
                  </div>
                );
              })
            )}
          </ResultSection>

          <ResultSection
            title="知识资产"
            icon={<BookOpen size={16} />}
            count={matchedKnowledge.length}
          >
            {matchedKnowledge.length === 0 ? (
              <EmptyRow text="无匹配知识（跨项目知识检索需要知识库服务可用）" />
            ) : (
              matchedKnowledge.map((item) => (
                <div
                  key={`${item.project_id}-${item.knowledge_id}`}
                  onClick={() =>
                    navigate(
                      item.project_id
                        ? `/projects/${item.project_id}/knowledge/assets?node=${item.knowledge_id}`
                        : '/knowledge',
                    )
                  }
                  style={resultRowStyle}
                >
                  <div style={{ minWidth: 0, flex: 1 }}>
                    <div style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-primary)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                      {item.title || item.topic}
                    </div>
                    <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)', marginTop: 4, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                      {getKnowledgeTypeLabel(item.knowledge_type)} · {item.project_name || item.project_id}
                      {item.content_preview ? ` · ${item.content_preview}` : ''}
                    </div>
                  </div>
                  <ArrowRight size={14} style={{ color: 'var(--color-text-tertiary)' }} />
                </div>
              ))
            )}
          </ResultSection>
        </div>
      )}
    </div>
  );
}

function EmptyRow({ text }: { text: string }) {
  return <div style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-tertiary)' }}>{text}</div>;
}

function ResultSection({ title, icon, count, children }: {
  title: string;
  icon: ReactNode;
  count: number;
  children: ReactNode;
}) {
  return (
    <section style={{ background: 'var(--color-surface)', border: '1px solid var(--color-border)', borderRadius: 'var(--radius-md)', padding: '20px' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginBottom: '14px' }}>
        <span style={{ color: 'var(--color-text-secondary)', display: 'inline-flex' }}>{icon}</span>
        <h2 style={{ margin: 0, fontSize: 'var(--text-base)', fontWeight: 600, color: 'var(--color-text-primary)' }}>{title}</h2>
        <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>{count} 条结果</span>
      </div>
      <div style={{ display: 'flex', flexDirection: 'column', gap: '6px' }}>{children}</div>
    </section>
  );
}

const resultRowStyle = {
  display: 'flex',
  alignItems: 'center',
  gap: '12px',
  padding: '10px 12px',
  borderRadius: 'var(--radius-sm)',
  cursor: 'pointer',
  background: 'var(--color-bg)',
} as const;
