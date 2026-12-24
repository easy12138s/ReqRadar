import { Link, useParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Spin, Tag } from 'antd';
import { getCognition, getModuleCode } from '@/api/cognition';
import type { CognitionDimension } from '@/api/cognition';
import { getProjectKnowledge } from '@/api/knowledge';
import type { KnowledgeEntry } from '@/types/knowledge';

const STATUS_COLOR: Record<string, string> = {
  ready: 'green',
  partial: 'gold',
  empty: 'default',
  stale: 'orange',
  conflict: 'red',
};

function flattenTechStack(raw: unknown): string[] {
  if (!raw) return [];
  if (Array.isArray(raw)) return raw.map(String);
  if (typeof raw === 'object') {
    return Object.values(raw as Record<string, unknown>).flatMap((value) =>
      Array.isArray(value) ? value.map(String) : [],
    );
  }
  return [];
}

function ModuleRow({
  projectId,
  entry,
}: {
  projectId: string;
  entry: KnowledgeEntry;
}) {
  const props = entry.properties ?? {};
  const nodeId = entry.knowledge_id ?? entry.id ?? '';
  const source = (entry.source ?? {}) as Record<string, unknown>;
  const refs = [
    ...(Array.isArray(source.code_refs) ? source.code_refs : []),
    ...(source.code_ref ? [source.code_ref] : []),
  ].filter((ref): ref is Record<string, unknown> => !!ref && typeof ref === 'object');
  const paths = refs
    .map((ref) => String(ref.file_path ?? ''))
    .filter(Boolean);
  const related = Array.isArray(props.related_requirements)
    ? props.related_requirements
    : [];
  const { data: code } = useQuery({
    queryKey: ['module-code', projectId, nodeId],
    queryFn: () => getModuleCode(projectId, nodeId, { limit: 50 }),
    enabled: !!projectId && !!nodeId,
    retry: false,
  });
  const moduleName = String(props.module_name ?? entry.title ?? '模块');

  return (
    <div style={{ display: 'flex', justifyContent: 'space-between', gap: '8px', padding: '8px 0', borderBottom: '1px solid var(--color-divider)' }}>
      <div style={{ minWidth: 0 }}>
        <Link to={`/projects/${projectId}/cognition/modules/${nodeId}`} style={{ fontWeight: 600, color: 'inherit' }}>
          {moduleName}
        </Link>
        <div style={{ fontSize: '12px', color: 'var(--color-text-tertiary)' }}>
          代码路径 {code ? code.items.length : paths.length || '—'} · 依赖 {code ? code.edges.length : '—'} · 关联需求 {related.length}
        </div>
        {paths.length > 0 && (
          <div style={{ fontSize: '11px', color: 'var(--color-text-quaternary)' }}>{paths.join(', ')}</div>
        )}
      </div>
      <Tag>{String(props.module_kind ?? 'business')}</Tag>
    </div>
  );
}

function KnowledgeGroup({
  title,
  items,
  projectId,
}: {
  title: string;
  items: KnowledgeEntry[];
  projectId: string;
}) {
  if (items.length === 0) return null;
  return (
    <div>
      <h3 style={{ margin: '0 0 6px', fontSize: '13px' }}>{title}</h3>
      <ul style={{ margin: 0, paddingLeft: '18px', fontSize: '13px' }}>
        {items.slice(0, 4).map((item) => {
          const evidence = (item.source as Record<string, unknown> | undefined)?.evidence;
          const hasEvidence = Array.isArray(evidence) ? evidence.length > 0 : !!item.evidence_ids?.length;
          return (
            <li key={item.knowledge_id ?? item.id ?? item.title} style={{ marginBottom: '4px' }}>
              <span>{item.title || item.topic}</span>{' '}
              <Tag>{item.freshness}</Tag>
              {hasEvidence && <Tag color="blue">证据</Tag>}
              <Link to={`/projects/${projectId}/knowledge/entries`} style={{ marginLeft: '6px', color: '#7C3AED', fontSize: '12px' }}>
                查看
              </Link>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

export default function ProjectOverviewPage() {
  const { projectId } = useParams<{ projectId: string }>();
  const { data, isLoading } = useQuery({
    queryKey: ['project-cognition', projectId],
    queryFn: () => getCognition(projectId!),
    enabled: !!projectId,
  });
  const { data: knowledge } = useQuery({
    queryKey: ['project-knowledge-overview', projectId],
    queryFn: () => getProjectKnowledge(projectId!, { limit: 200 }),
    enabled: !!projectId,
  });

  if (isLoading) {
    return <div style={{ display: 'flex', justifyContent: 'center', padding: '40px' }}><Spin /></div>;
  }
  if (!data) return null;
  const project = data.project;
  const scan = data.scan ?? {};
  const profile = data.profile ?? {};
  const profileProps = (profile.properties as Record<string, unknown> | undefined) ?? {};
  const profileTechStack = flattenTechStack(profileProps.tech_stack);
  const techStack = profileTechStack.length > 0 ? profileTechStack : flattenTechStack(scan.tech_stack);
  const architecture = String(profileProps.architecture ?? scan.architecture_style ?? '—');
  const description = String(profileProps.description ?? project.description ?? scan.description ?? '—');
  const allEntries = knowledge?.items ?? [];
  const modules = allEntries.filter(
    (entry) =>
      (entry.node_type ?? entry.knowledge_type) === 'ModuleProfile' &&
      (entry.properties?.module_kind ?? 'business') !== 'code_directory',
  );
  const byType = (type: string, limit = 4) =>
    allEntries.filter((entry) => (entry.node_type ?? entry.knowledge_type) === type).slice(0, limit);
  const latestVersion = data.sources?.[0]?.revision ?? '—';
  const domain = String(profileProps.business_domain ?? profileProps.domain ?? '—');

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '16px' }}>
      <section style={cardStyle}>
        <h2 style={sectionTitleStyle}>A · 项目身份</h2>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))', gap: '8px', fontSize: '13px' }}>
          <div>项目名称：{project.name}</div>
          <div>业务描述：{description}</div>
          <div>业务领域：{domain}</div>
          <div>数据源：{project.source_type || '—'}</div>
          <div>最新版本：{latestVersion}</div>
        </div>
        <div style={{ marginTop: '8px', display: 'flex', gap: '6px', flexWrap: 'wrap' }}>
          {techStack.length === 0 ? <span>技术栈：未识别</span> : techStack.map((tech) => <Tag key={tech}>{tech}</Tag>)}
        </div>
      </section>

      <section style={cardStyle}>
        <h2 style={sectionTitleStyle}>B · 认知状态</h2>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))', gap: '10px' }}>
          {data.dimensions.map((dim: CognitionDimension) => (
            <Link
              key={dim.key}
              to={`/projects/${projectId}/cognition/profile#${dim.key}`}
              style={{ ...cardStyle, textDecoration: 'none', padding: '12px' }}
            >
              <div style={{ fontWeight: 600, fontSize: '13px' }}>{dim.label}</div>
              <div style={{ marginTop: '6px' }}>
                <Tag color={STATUS_COLOR[dim.status] ?? 'default'}>{dim.status}</Tag>
                <span style={{ fontSize: '12px', color: 'var(--color-text-tertiary)' }}>
                  {dim.item_count} 条
                </span>
              </div>
              <div style={{ fontSize: '11px', color: 'var(--color-text-tertiary)', marginTop: '4px' }}>
                stale {dim.stale_count} · pending {dim.pending_count}
              </div>
            </Link>
          ))}
        </div>
      </section>

      <div style={{ display: 'grid', gridTemplateColumns: 'minmax(0, 1.4fr) minmax(0, 1fr)', gap: '16px' }}>
        <section style={cardStyle}>
          <h2 style={sectionTitleStyle}>C · 系统全景（业务模块）</h2>
          {modules.length === 0 ? (
            <p style={{ margin: 0, color: 'var(--color-text-tertiary)' }}>暂无业务模块</p>
          ) : (
            modules.map((entry) => (
              <ModuleRow key={entry.knowledge_id ?? entry.id} projectId={projectId!} entry={entry} />
            ))
          )}
        </section>
        <section style={cardStyle}>
          <h2 style={sectionTitleStyle}>C · 技术栈与入口</h2>
          <p style={{ margin: '0 0 6px', fontSize: '13px' }}>
            架构：{architecture}
          </p>
          <p style={{ margin: 0, fontSize: '13px' }}>
            入口/依赖：{Array.isArray(scan.dependencies) && scan.dependencies.length > 0 ? scan.dependencies.slice(0, 8).join(', ') : techStack.join(', ') || '—'}
          </p>
        </section>
      </div>

      <section style={cardStyle}>
        <h2 style={sectionTitleStyle}>D · 核心认知</h2>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: '12px' }}>
          <KnowledgeGroup title="关键业务规则" items={byType('Constraint')} projectId={projectId!} />
          <KnowledgeGroup title="核心模块" items={byType('ModuleProfile')} projectId={projectId!} />
          <KnowledgeGroup title="重要需求" items={byType('Requirement')} projectId={projectId!} />
          <KnowledgeGroup title="技术决策" items={byType('Decision')} projectId={projectId!} />
          <KnowledgeGroup title="风险" items={byType('Risk')} projectId={projectId!} />
        </div>
        {allEntries.length === 0 && (
          <p style={{ margin: 0, color: 'var(--color-text-tertiary)' }}>暂无已入库的核心认知</p>
        )}
      </section>

      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(280px, 1fr))', gap: '16px' }}>
        <section style={cardStyle}>
          <h2 style={sectionTitleStyle}>E · 近期变化</h2>
          {data.recent_activity.length === 0 ? (
            <p style={{ margin: 0, color: 'var(--color-text-tertiary)' }}>暂无近期活动</p>
          ) : (
            <ul style={{ margin: 0, paddingLeft: '18px', fontSize: '13px' }}>
              {data.recent_activity.map((item, idx) => (
                <li key={`${item.kind}-${idx}`} style={{ marginBottom: '6px' }}>
                  {item.title} {item.at ? `· ${item.at}` : ''} {item.actor ? `· ${item.actor}` : ''}
                </li>
              ))}
            </ul>
          )}
        </section>

        <section style={cardStyle}>
          <h2 style={sectionTitleStyle}>F · Attention Required</h2>
          {data.attention.length === 0 ? (
            <p style={{ margin: 0, color: 'var(--color-text-tertiary)' }}>暂无需要关注的问题</p>
          ) : (
            <ul style={{ margin: 0, paddingLeft: '18px', fontSize: '13px' }}>
              {data.attention.map((item) => (
                <li key={item.kind} style={{ marginBottom: '6px' }}>
                  {item.message}
                  {item.action && (
                    <Link to={item.action.route} style={{ marginLeft: '8px', color: '#7C3AED' }}>
                      {item.action.label}
                    </Link>
                  )}
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
    </div>
  );
}

const cardStyle: React.CSSProperties = {
  background: 'var(--color-surface)',
  border: '1px solid var(--color-border)',
  borderRadius: '8px',
  padding: '16px',
};
const sectionTitleStyle: React.CSSProperties = { margin: '0 0 10px', fontSize: '15px' };
