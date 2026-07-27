import type { ReactNode } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Spin, Empty } from 'antd';
import {
  Plus, MessageSquare, BookOpen, Rocket, Clock,
  Settings, UserCircle, Database, AlertCircle,
} from 'lucide-react';
import { listProjects, getProjectStats } from '@/api/projects';
import type { ProjectResponse } from '@/api/projects';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';
import { formatTimeAgo } from '@/utils/format';

/** 项目状态徽章配置 */
interface BadgeConfig {
  color: string;
  bg: string;
  border: string;
  label: string;
}

/** 根据项目状态返回徽章配置：archived=灰点，其他视为 active=绿点 */
function getProjectBadge(status: string): BadgeConfig {
  if (status === 'archived') {
    return { color: '#6B7280', bg: '#F3F4F6', border: '#E5E7EB', label: '归档' };
  }
  return { color: '#16A34A', bg: '#F0FDF4', border: '#BBF7D0', label: '活跃' };
}

/** 项目状态徽章：圆点 + 文案 */
function ProjectStatusBadge({ status }: { status: string }) {
  const cfg = getProjectBadge(status);
  return (
    <span
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        gap: '4px',
        fontSize: 'var(--text-xs)',
        fontWeight: 500,
        color: cfg.color,
        background: cfg.bg,
        border: `1px solid ${cfg.border}`,
        padding: '2px 8px',
        borderRadius: '9999px',
        whiteSpace: 'nowrap',
        lineHeight: 1.4,
      }}
    >
      <span
        style={{
          width: '6px',
          height: '6px',
          minWidth: '6px',
          borderRadius: '50%',
          background: cfg.color,
        }}
      />
      {cfg.label}
    </span>
  );
}

/** 统计单项：图标 + 值 + 标签 */
function StatItem({ icon, value, label }: { icon: ReactNode; value: string; label: string }) {
  return (
    <span
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        gap: '4px',
        fontSize: 'var(--text-xs)',
        color: 'var(--color-text-tertiary)',
        whiteSpace: 'nowrap',
      }}
    >
      {icon}
      <span>{value}</span>
      {label && <span>{label}</span>}
    </span>
  );
}

/** 操作链接按钮：紫色文字，hover 变深 */
function ActionLink({ icon, label, onClick }: { icon: ReactNode; label: string; onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        gap: '4px',
        fontSize: 'var(--text-sm)',
        color: '#7C3AED',
        background: 'transparent',
        border: 'none',
        cursor: 'pointer',
        whiteSpace: 'nowrap',
        padding: 0,
        transition: 'color var(--transition-fast)',
      }}
      onMouseEnter={(e) => {
        e.currentTarget.style.color = '#6D28D9';
      }}
      onMouseLeave={(e) => {
        e.currentTarget.style.color = '#7C3AED';
      }}
    >
      {icon}
      {label}
    </button>
  );
}

interface ProjectCardProps {
  project: ProjectResponse;
}

/** 项目卡片：展示项目名称、状态、描述、统计与操作 */
function ProjectCard({ project }: ProjectCardProps) {
  const navigate = useNavigate();

  // 拉取项目统计信息（会话/知识/发布计数）；加载中或失败回退显示 '-'
  const { data: statsData } = useQuery({
    queryKey: ['project-stats', project.id],
    queryFn: () => getProjectStats(project.id),
    staleTime: 60_000,
    refetchOnWindowFocus: false,
  });

  const formatStat = (n: number | undefined): string =>
    n != null ? String(n) : '-';

  const stats = [
    { icon: <MessageSquare size={14} />, value: formatStat(statsData?.session_count), label: '会话' },
    { icon: <BookOpen size={14} />, value: formatStat(statsData?.knowledge_count), label: '知识' },
    { icon: <Rocket size={14} />, value: formatStat(statsData?.release_count), label: '发布' },
  ];

  return (
    <div
      style={{
        background: 'var(--color-surface)',
        border: '1px solid var(--color-border)',
        borderRadius: 'var(--radius-md)',
        boxShadow: 'var(--shadow-sm)',
        padding: '20px',
        display: 'flex',
        flexDirection: 'column',
        gap: '12px',
        transition: 'box-shadow var(--transition-normal), border-color var(--transition-normal)',
      }}
      onMouseEnter={(e) => {
        e.currentTarget.style.boxShadow = 'var(--shadow-md)';
        e.currentTarget.style.borderColor = '#D1D5DB';
      }}
      onMouseLeave={(e) => {
        e.currentTarget.style.boxShadow = 'var(--shadow-sm)';
        e.currentTarget.style.borderColor = 'var(--color-border)';
      }}
    >
      {/* 标题行：项目名 + 状态徽章 */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: '8px',
          minWidth: 0,
        }}
      >
        <h3
          style={{
            fontSize: 'var(--text-base)',
            fontWeight: 600,
            color: 'var(--color-text-primary)',
            margin: 0,
            whiteSpace: 'nowrap',
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            minWidth: 0,
          }}
        >
          {project.name}
        </h3>
        <ProjectStatusBadge status={project.status} />
      </div>

      {/* 描述：截断 2 行 */}
      <p
        style={{
          fontSize: 'var(--text-sm)',
          color: 'var(--color-text-tertiary)',
          margin: 0,
          lineHeight: 1.5,
          display: '-webkit-box',
          WebkitLineClamp: 2,
          WebkitBoxOrient: 'vertical',
          overflow: 'hidden',
          minHeight: '39px',
        }}
      >
        {project.description || '暂无描述'}
      </p>

      {/* 统计行 */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: '16px',
          flexWrap: 'wrap',
        }}
      >
        {stats.map((s, i) => (
          <StatItem key={i} icon={s.icon} value={s.value} label={s.label} />
        ))}
        <StatItem icon={<Clock size={14} />} value={formatTimeAgo(project.updated_at)} label="" />
      </div>

      {/* 操作行 */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: '16px',
          paddingTop: '12px',
          borderTop: '1px solid var(--color-divider)',
        }}
      >
        <ActionLink
          icon={<UserCircle size={14} />}
          label="查看画像"
          onClick={() => navigate(`/projects/${project.id}/profile`)}
        />
        <ActionLink
          icon={<Database size={14} />}
          label="知识库"
          onClick={() => navigate(`/knowledge/${project.id}`)}
        />
        <button
          type="button"
          onClick={() => navigate(`/projects/${project.id}/profile`)}
          aria-label="项目设置"
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            justifyContent: 'center',
            width: '28px',
            height: '28px',
            border: 'none',
            background: 'transparent',
            color: 'var(--color-text-quaternary)',
            cursor: 'pointer',
            borderRadius: 'var(--radius-sm)',
            marginLeft: 'auto',
            transition: 'color var(--transition-fast), background var(--transition-fast)',
          }}
          onMouseEnter={(e) => {
            e.currentTarget.style.color = 'var(--color-text-secondary)';
            e.currentTarget.style.background = 'var(--color-bg-secondary)';
          }}
          onMouseLeave={(e) => {
            e.currentTarget.style.color = 'var(--color-text-quaternary)';
            e.currentTarget.style.background = 'transparent';
          }}
        >
          <Settings size={15} />
        </button>
      </div>
    </div>
  );
}

export default function ProjectsPage() {
  const { data, isLoading, isError } = useQuery({
    queryKey: ['projects'],
    queryFn: () => listProjects({ limit: 100 }),
  });

  const projects = data?.items ?? [];

  return (
    <div>
      <PageHeader
        title="项目管理"
        subtitle="管理你的分析项目和数据源"
        actions={
          <Button variant="primary" icon={<Plus size={16} />}>
            新建项目
          </Button>
        }
      />

      {isLoading ? (
        <div style={{ display: 'flex', justifyContent: 'center', padding: '80px 0' }}>
          <Spin size="large" />
        </div>
      ) : isError ? (
        <div
          style={{
            background: 'var(--color-surface)',
            border: '1px solid var(--color-border)',
            borderRadius: 'var(--radius-md)',
            padding: '60px 24px',
            textAlign: 'center',
          }}
        >
          <AlertCircle size={32} style={{ color: 'var(--state-error)', marginBottom: '12px' }} />
          <p
            style={{
              margin: '0 0 8px 0',
              fontSize: 'var(--text-base)',
              color: 'var(--color-text-primary)',
            }}
          >
            加载项目列表失败
          </p>
          <p style={{ margin: 0, fontSize: 'var(--text-sm)', color: 'var(--color-text-tertiary)' }}>
            请检查网络连接后刷新页面重试
          </p>
        </div>
      ) : projects.length === 0 ? (
        <div
          style={{
            background: 'var(--color-surface)',
            border: '1px solid var(--color-border)',
            borderRadius: 'var(--radius-md)',
            padding: '60px 24px',
            textAlign: 'center',
          }}
        >
          <Empty
            image={Empty.PRESENTED_IMAGE_SIMPLE}
            description={
              <span style={{ color: 'var(--color-text-tertiary)' }}>
                暂无项目，点击右上角"新建项目"开始管理你的分析项目
              </span>
            }
          />
        </div>
      ) : (
        <div
          style={{
            display: 'grid',
            gridTemplateColumns: 'repeat(3, 1fr)',
            gap: '20px',
          }}
        >
          {projects.map((p) => (
            <ProjectCard key={p.id} project={p} />
          ))}
        </div>
      )}
    </div>
  );
}
