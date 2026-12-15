import type { ReactNode } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Spin, Empty } from 'antd';
import { Search, Activity, FolderKanban, ArrowRight } from 'lucide-react';
import { listSessions } from '@/api/sessions';
import { listProjects } from '@/api/projects';
import { sessionStatusConfig } from '@/constants/statusMappings';
import type { SessionStatus } from '@/types';
import { formatTimeAgo, truncateId } from '@/utils/format';
import PageHeader from '@/components/ui/PageHeader';
import StatusTag from '@/components/ui/StatusTag';

/** 全局搜索结果页：按关键词过滤会话与项目并展示 */
export default function SearchResultsPage() {
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const keyword = (searchParams.get('q') ?? '').trim();
  const kw = keyword.toLowerCase();

  const { data: sessionsData, isLoading: sessionsLoading } = useQuery({
    queryKey: ['search-sessions'],
    queryFn: () => listSessions({ limit: 200 }),
    enabled: !!kw,
  });
  const { data: projectsData, isLoading: projectsLoading } = useQuery({
    queryKey: ['search-projects'],
    queryFn: () => listProjects({ limit: 200 }),
    enabled: !!kw,
  });

  const matchedSessions = (sessionsData?.sessions ?? []).filter((s) => {
    const haystack = `${s.session_id} ${s.requirement_text ?? ''}`.toLowerCase();
    return haystack.includes(kw);
  });
  const matchedProjects = (projectsData?.items ?? []).filter((p) => {
    const haystack = `${p.id} ${p.name} ${p.description ?? ''}`.toLowerCase();
    return haystack.includes(kw);
  });

  const isLoading = sessionsLoading || projectsLoading;

  return (
    <div>
      <PageHeader
        title="全局搜索"
        subtitle={keyword ? `关键词：${keyword}` : '请输入搜索关键词'}
      />

      {!kw ? (
        <div style={{ background: 'var(--color-surface)', border: '1px solid var(--color-border)', borderRadius: 8, padding: '48px 0' }}>
          <Empty description="请在顶部搜索框输入会话、需求或项目关键词" />
        </div>
      ) : isLoading ? (
        <div style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', height: '300px' }}>
          <Spin size="large" />
        </div>
      ) : matchedSessions.length === 0 && matchedProjects.length === 0 ? (
        <div style={{ background: 'var(--color-surface)', border: '1px solid var(--color-border)', borderRadius: 8, padding: '48px 0' }}>
          <Empty description={`未找到与“${keyword}”匹配的会话或项目`} />
        </div>
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: '20px' }}>
          <ResultSection
            title="分析会话"
            icon={<Activity size={16} />}
            count={matchedSessions.length}
          >
            {matchedSessions.length === 0 ? (
              <div style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-tertiary)' }}>无匹配会话</div>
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
                        {truncateId(session.session_id, 12)} · {formatTimeAgo(session.created_at)}
                      </div>
                    </div>
                    <StatusTag color={cfg.color} bg={cfg.bg} label={cfg.label} size="small" />
                    <ArrowRight size={14} style={{ color: 'var(--color-text-tertiary)' }} />
                  </div>
                );
              })
            )}
          </ResultSection>

          <ResultSection
            title="项目"
            icon={<FolderKanban size={16} />}
            count={matchedProjects.length}
          >
            {matchedProjects.length === 0 ? (
              <div style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-tertiary)' }}>无匹配项目</div>
            ) : (
              matchedProjects.map((project) => (
                <div
                  key={project.id}
                  onClick={() => navigate(`/projects/${project.id}/profile`)}
                  style={resultRowStyle}
                >
                  <div style={{ minWidth: 0, flex: 1 }}>
                    <div style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-primary)', fontWeight: 500 }}>{project.name}</div>
                    <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)', marginTop: 4, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                      {project.description || project.repo_path || project.id}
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
