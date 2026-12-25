import { Link, useParams } from 'react-router-dom';
import { useMutation, useQuery } from '@tanstack/react-query';
import { Empty, Spin, Tag, message } from 'antd';
import { ArrowRight, Boxes, GitBranch, Network } from 'lucide-react';
import { getCognition, getCognitionAudit, recomputeGovernance } from '@/api/cognition';
import { useAuth } from '@/context/AuthContext';
import { getProjectCapabilities } from '@/utils/projectCapabilities';
import Button from '@/components/ui/Button';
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

function entityType(entry: KnowledgeEntry): string {
  return entry.node_type ?? entry.knowledge_type;
}

const ENTITY_GROUPS: Array<{ type: string; title: string }> = [
  { type: 'Requirement', title: '重要需求' },
  { type: 'ModuleProfile', title: '核心模块' },
  { type: 'Decision', title: '技术决策' },
  { type: 'Constraint', title: '业务约束' },
  { type: 'Risk', title: '风险' },
];

export default function CognitionOverviewPage() {
  const { projectId = '' } = useParams<{ projectId: string }>();
  const { user } = useAuth();
  const capabilities = getProjectCapabilities(user, projectId);
  const recomputeMutation = useMutation({
    mutationFn: () => recomputeGovernance(projectId),
    onSuccess: (res) => {
      message.success(`治理属性重算完成，变更 ${String((res as { changed?: number }).changed ?? 0)} 条`);
    },
    onError: () => message.error('治理属性重算失败'),
  });
  const { data: cognition, isLoading } = useQuery({
    queryKey: ['project-cognition', projectId],
    queryFn: () => getCognition(projectId),
    enabled: !!projectId,
  });
  const { data: knowledge } = useQuery({
    queryKey: ['project-knowledge-cognition-overview', projectId],
    queryFn: () => getProjectKnowledge(projectId, { limit: 200 }),
    enabled: !!projectId,
  });
  const { data: audit } = useQuery({
    queryKey: ['project-cognition-audit', projectId],
    queryFn: () => getCognitionAudit(projectId),
    enabled: !!projectId,
    retry: false,
  });
  const { data: entityGroups } = useQuery({
    queryKey: ['project-cognition-entities', projectId],
    queryFn: async () => {
      const types = ['Requirement', 'ModuleProfile', 'Decision', 'Constraint', 'Risk'];
      const results = await Promise.all(
        types.map(async (type) => ({
          type,
          items: (await getProjectKnowledge(projectId, { types: type, limit: 20 })).items,
        })),
      );
      return Object.fromEntries(results.map((result) => [result.type, result.items])) as Record<string, KnowledgeEntry[]>;
    },
    enabled: !!projectId,
    staleTime: 30_000,
  });

  if (isLoading) {
    return <div style={{ display: 'flex', justifyContent: 'center', padding: 40 }}><Spin /></div>;
  }
  if (!cognition) {
    return (
      <div className="knowledge-panel" style={{ padding: '48px 0' }}>
        <Empty description="暂无认知数据" />
      </div>
    );
  }

  const entries = knowledge?.items ?? [];
  const knowledgeTotal = knowledge?.total ?? entries.length;
  const profile = cognition.profile ?? {};
  const props = (profile.properties as Record<string, unknown> | undefined) ?? {};
  const scan = cognition.scan ?? {};
  const techStack = flattenTechStack(props.tech_stack).length
    ? flattenTechStack(props.tech_stack)
    : flattenTechStack(scan.tech_stack);
  const description = String(props.description ?? cognition.project.description ?? scan.description ?? '—');
  const domain = String(props.business_domain ?? props.domain ?? '—');
  const architecture = String(props.architecture ?? scan.architecture_style ?? '—');
  const dimensions = cognition.dimensions ?? [];
  const readyDimensions = dimensions.filter((dim) => dim.status === 'ready').length;
  const pendingCount = dimensions.reduce((sum, dim) => sum + (dim.pending_count ?? 0), 0);
  const staleCount = dimensions.reduce((sum, dim) => sum + (dim.stale_count ?? 0), 0);

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      <section style={cardStyle}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 16, flexWrap: 'wrap' }}>
          <div style={{ minWidth: 0 }}>
            <h2 style={{ margin: '0 0 8px', fontSize: 16 }}>认知概览</h2>
            <div style={{ display: 'flex', gap: 16, flexWrap: 'wrap', fontSize: 13 }}>
              <span>项目：<strong>{cognition.project.name}</strong></span>
              <span>业务领域：{domain}</span>
              <span>架构：{architecture}</span>
              <span>维度覆盖：{readyDimensions}/{dimensions.length || 7}</span>
            </div>
            <p style={{ margin: '8px 0 0', color: 'var(--color-text-tertiary)', fontSize: 13 }}>{description}</p>
            <div style={{ marginTop: 8, display: 'flex', gap: 6, flexWrap: 'wrap' }}>
              {techStack.length === 0 ? <span style={{ fontSize: 12, color: 'var(--color-text-tertiary)' }}>技术栈：未识别</span> : techStack.slice(0, 12).map((tech) => <Tag key={tech}>{tech}</Tag>)}
            </div>
          </div>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <Link to={`/projects/${projectId}/cognition/blueprint`} style={actionLinkStyle}>
              查看认知蓝图 <ArrowRight size={14} />
            </Link>
            <Link to={`/projects/${projectId}/cognition/graph`} style={actionLinkStyle}>
              打开认知图谱 <ArrowRight size={14} />
            </Link>
          </div>
        </div>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(130px, 1fr))', gap: 10, marginTop: 16 }}>
          <Metric label="认知节点" value={String(knowledgeTotal)} />
          <Metric label="认知维度就绪" value={`${readyDimensions}/${dimensions.length || 7}`} />
          <Metric label="待确认认知" value={String(pendingCount)} tone={pendingCount > 0 ? 'warning' : 'default'} />
          <Metric label="过期认知" value={String(staleCount)} tone={staleCount > 0 ? 'warning' : 'default'} />
          <Metric label="关注事项" value={String(cognition.attention.length)} tone={cognition.attention.length > 0 ? 'warning' : 'default'} />
        </div>
      </section>

      <section style={cardStyle}>
        <h3 style={sectionTitleStyle}>维度覆盖与缺失</h3>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))', gap: 10 }}>
          {dimensions.map((dim: CognitionDimension) => (
            <Link key={dim.key} to={`/projects/${projectId}/cognition/blueprint#${dim.key}`} style={{ ...dimStyle, textDecoration: 'none' }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8 }}>
                <span style={{ fontSize: 13, fontWeight: 600 }}>{dim.label}</span>
                <Tag color={STATUS_COLOR[dim.status] ?? 'default'}>{dim.status}</Tag>
              </div>
              <div style={{ fontSize: 12, color: 'var(--color-text-tertiary)', marginTop: 6 }}>
                {dim.item_count} 条 · 过期 {dim.stale_count} · 待确认 {dim.pending_count}
              </div>
            </Link>
          ))}
          {dimensions.length === 0 && <span style={{ color: 'var(--color-text-tertiary)', fontSize: 13 }}>暂无维度数据</span>}
        </div>
      </section>

      {audit && (
        <section style={cardStyle}>
          <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
            <h3 style={sectionTitleStyle}>认知质量审计 / 数据就绪检查</h3>
            <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
              <Tag color={audit.ready ? 'green' : audit.failed_checks.length > 0 ? 'red' : 'gold'}>
                {audit.ready ? '通过' : audit.failed_checks.length > 0 ? '未通过' : '有警告'}
              </Tag>
              {capabilities.canManage && (
                <Button
                  variant="ghost"
                  size="small"
                  disabled={recomputeMutation.isPending}
                  onClick={() => recomputeMutation.mutate()}
                >
                  {recomputeMutation.isPending ? '重算中...' : '重算治理属性'}
                </Button>
              )}
            </div>
          </div>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))', gap: 8 }}>
            {audit.checks.map((check) => (
              <div
                key={check.key}
                style={{
                  border: '1px solid var(--color-border)',
                  borderRadius: 8,
                  padding: 10,
                  fontSize: 12,
                }}
              >
                <div style={{ display: 'flex', justifyContent: 'space-between', gap: 6 }}>
                  <strong>{check.label}</strong>
                  <Tag color={check.status === 'pass' ? 'green' : check.status === 'warn' ? 'gold' : 'red'}>
                    {check.status}
                  </Tag>
                </div>
                <div style={{ color: 'var(--color-text-tertiary)', marginTop: 4 }}>{check.detail}</div>
              </div>
            ))}
          </div>
          <div style={{ display: 'flex', gap: 16, flexWrap: 'wrap', fontSize: 12, color: 'var(--color-text-secondary)', marginTop: 12 }}>
            <span>代码模块 {audit.code.code_modules ?? 0}</span>
            <span>代码依赖 {audit.code.code_dependencies ?? 0}</span>
            <span>需求关联 {audit.code.requirement_code_links ?? 0}</span>
            <span>Git 提交 {audit.code.git_commits ?? 0}</span>
            <span>待复核知识 {audit.knowledge.needs_review ?? 0}</span>
            <span>证据覆盖 {(audit.knowledge.sourced_or_verified_ratio * 100).toFixed(1)}%</span>
          </div>
        </section>
      )}

      <div style={{ display: 'grid', gridTemplateColumns: 'minmax(0, 1.3fr) minmax(0, 1fr)', gap: 16 }}>
        <section style={cardStyle}>
          <h3 style={sectionTitleStyle}>核心认知实体</h3>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            {ENTITY_GROUPS.map((group) => {
              const rawItems = entityGroups?.[group.type]
                ?? entries.filter((entry) => entityType(entry) === group.type);
              const items = rawItems.filter(
                (entry) => group.type !== 'ModuleProfile' || (entry.properties?.module_kind ?? 'business') !== 'code_directory',
              );
              if (items.length === 0) return null;
              return (
                <div key={group.type}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 4 }}>
                    <span style={{ fontSize: 13, fontWeight: 600 }}>{group.title}</span>
                    <span style={{ fontSize: 11, color: 'var(--color-text-tertiary)' }}>{items.length}</span>
                  </div>
                  <ul style={{ margin: 0, paddingLeft: 18, fontSize: 13 }}>
                    {items.slice(0, 5).map((entry) => (
                      <li key={entry.knowledge_id} style={{ marginBottom: 4 }}>
                        <Link to={`/projects/${projectId}/knowledge/assets?node=${entry.knowledge_id}`} style={{ color: 'inherit' }}>
                          {entry.title || entry.topic}
                        </Link>
                        <Tag style={{ marginLeft: 6 }}>{entry.freshness}</Tag>
                      </li>
                    ))}
                  </ul>
                </div>
              );
            })}
            {entries.length === 0 && <span style={{ color: 'var(--color-text-tertiary)', fontSize: 13 }}>暂无已入库认知实体</span>}
          </div>
        </section>

        <section style={cardStyle}>
          <h3 style={sectionTitleStyle}>需要关注与确认</h3>
          {cognition.attention.length === 0 ? (
            <span style={{ color: 'var(--color-text-tertiary)', fontSize: 13 }}>暂无需要关注的问题</span>
          ) : (
            <ul style={{ margin: 0, paddingLeft: 18, fontSize: 13 }}>
              {cognition.attention.map((item) => (
                <li key={item.kind} style={{ marginBottom: 8 }}>
                  <div>{item.message}</div>
                  {item.action && (
                    <Link to={item.action.route} style={{ color: 'var(--rr-accent)', fontSize: 12 }}>
                      {item.action.label}
                    </Link>
                  )}
                </li>
              ))}
            </ul>
          )}
          <div style={{ marginTop: 12, display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <Link to={`/projects/${projectId}/knowledge/pending`} style={secondaryLinkStyle}>前往待审批</Link>
            <Link to={`/projects/${projectId}/cognition/evolution`} style={secondaryLinkStyle}>查看认知演进</Link>
          </div>
        </section>
      </div>

      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))', gap: 16 }}>
        <section style={cardStyle}>
          <h3 style={sectionTitleStyle}>认知关系入口</h3>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            <Link to={`/projects/${projectId}/cognition/graph`} style={entryLinkStyle}>
              <Network size={16} /> 打开项目认知图谱
              <span style={{ marginLeft: 'auto', fontSize: 11, color: 'var(--color-text-tertiary)' }}>实体与真实关系</span>
            </Link>
            <Link to={`/projects/${projectId}/cognition/modules`} style={entryLinkStyle}>
              <Boxes size={16} /> 查看业务模块
              <span style={{ marginLeft: 'auto', fontSize: 11, color: 'var(--color-text-tertiary)' }}>职责、边界与代码</span>
            </Link>
            <Link to={`/projects/${projectId}/cognition/blueprint`} style={entryLinkStyle}>
              <GitBranch size={16} /> 查看认知蓝图
              <span style={{ marginLeft: 'auto', fontSize: 11, color: 'var(--color-text-tertiary)' }}>结构化理解</span>
            </Link>
          </div>
        </section>

        <section style={cardStyle}>
          <h3 style={sectionTitleStyle}>最近认知活动</h3>
          {cognition.recent_activity.length === 0 ? (
            <span style={{ color: 'var(--color-text-tertiary)', fontSize: 13 }}>暂无近期活动</span>
          ) : (
            <ul style={{ margin: 0, paddingLeft: 18, fontSize: 13 }}>
              {cognition.recent_activity.slice(0, 8).map((item, index) => (
                <li key={`${item.kind}-${index}`} style={{ marginBottom: 6 }}>
                  {item.title}
                  {item.at ? <span style={{ color: 'var(--color-text-tertiary)' }}> · {item.at}</span> : null}
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
    </div>
  );
}

function Metric({ label, value, tone = 'default' }: { label: string; value: string; tone?: 'default' | 'warning' }) {
  return (
    <div style={{ ...dimStyle, borderColor: tone === 'warning' ? 'var(--state-warning)' : 'var(--color-border)' }}>
      <div style={{ fontSize: 11, color: 'var(--color-text-tertiary)' }}>{label}</div>
      <div style={{ marginTop: 4, fontSize: 20, fontWeight: 600, color: tone === 'warning' ? 'var(--state-warning)' : 'var(--color-text-primary)' }}>{value}</div>
    </div>
  );
}

const cardStyle: React.CSSProperties = {
  background: 'var(--color-surface)',
  border: '1px solid var(--color-border)',
  borderRadius: 8,
  padding: 16,
};
const sectionTitleStyle: React.CSSProperties = { margin: '0 0 10px', fontSize: 15 };
const dimStyle: React.CSSProperties = {
  background: 'var(--color-bg)',
  border: '1px solid var(--color-border)',
  borderRadius: 6,
  padding: 10,
};
const actionLinkStyle: React.CSSProperties = {
  display: 'inline-flex',
  alignItems: 'center',
  gap: 4,
  padding: '6px 10px',
  border: '1px solid var(--color-border)',
  borderRadius: 6,
  color: 'var(--rr-accent)',
  fontSize: 12,
  textDecoration: 'none',
};
const secondaryLinkStyle: React.CSSProperties = {
  fontSize: 12,
  color: 'var(--rr-accent)',
  textDecoration: 'none',
};
const entryLinkStyle: React.CSSProperties = {
  display: 'flex',
  alignItems: 'center',
  gap: 8,
  padding: '9px 10px',
  border: '1px solid var(--color-border)',
  borderRadius: 6,
  color: 'var(--color-text-secondary)',
  fontSize: 13,
  textDecoration: 'none',
};
