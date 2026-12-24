import { useMemo, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { Spin, Empty, Tag, Modal, Input, message } from 'antd';
import { getProject, getProjectProfile, scanProjectProfile } from '@/api/projects';
import {
  deprecateKnowledge,
  getProjectKnowledge,
  putKnowledgeProfile,
  rebuildProjectKnowledge,
  verifyKnowledge,
} from '@/api/knowledge';
import type { KnowledgeEntry } from '@/types/knowledge';
import { getCognition } from '@/api/cognition';
import { updateKnowledgeNode } from '@/api/cognition';
import NodeDetailDrawer from '@/components/knowledge/NodeDetailDrawer';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';
import { useAuth } from '@/context/AuthContext';
import { getProjectCapabilities } from '@/utils/projectCapabilities';

interface DimensionSection {
  key: string;
  label: string;
  types: string[];
  tagFilter?: string[];
}

const SECTIONS: DimensionSection[] = [
  {
    key: 'identity',
    label: 'Overview / Identity',
    types: ['ProjectProfile', 'Glossary', 'Requirement'],
  },
  {
    key: 'domain',
    label: 'Business Domain',
    types: ['Glossary', 'ModuleProfile', 'Constraint', 'Requirement'],
  },
  { key: 'architecture', label: 'Architecture', types: ['ModuleProfile', 'Decision'] },
  { key: 'technology', label: 'Technology & Code', types: [] },
  {
    key: 'data_integration',
    label: 'Data & Integration',
    types: ['Glossary', 'Decision'],
    tagFilter: ['data', 'api', 'integration'],
  },
  { key: 'governance', label: 'Engineering Governance', types: ['Constraint', 'Decision', 'Risk'] },
  { key: 'runtime_evolution', label: 'Runtime & Evolution', types: [] },
];

function extractErrorMessage(err: unknown, fallback: string): string {
  const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  if (typeof detail === 'string') return detail;
  if (detail && typeof detail === 'object' && 'error' in detail) {
    const inner = (detail as { error?: { message?: string } }).error;
    if (inner?.message) return inner.message;
  }
  return fallback;
}

function entryType(entry: KnowledgeEntry): string {
  return String(entry.node_type ?? entry.knowledge_type ?? '');
}

function evidenceEntries(entry: KnowledgeEntry): Record<string, unknown>[] {
  const source = (entry.source ?? {}) as Record<string, unknown>;
  const evidence = source.evidence;
  if (Array.isArray(evidence)) {
    return evidence.filter((item): item is Record<string, unknown> => !!item && typeof item === 'object');
  }
  return [];
}

function EntryCard({
  entry,
  onOpen,
  onVerify,
  onCorrect,
  onArchive,
  verifying,
  canReview,
  canWrite,
  canManage,
}: {
  entry: KnowledgeEntry;
  onOpen: () => void;
  onVerify: () => void;
  onCorrect: () => void;
  onArchive: () => void;
  verifying: boolean;
  canReview: boolean;
  canWrite: boolean;
  canManage: boolean;
}) {
  const evidence = evidenceEntries(entry);
  const quality = (entry as KnowledgeEntry & { quality?: Record<string, unknown> }).quality ?? {};
  const nodeId = entry.knowledge_id ?? entry.id ?? '';
  return (
    <article style={entryCardStyle} data-testid="knowledge-entry">
      <div style={{ display: 'flex', justifyContent: 'space-between', gap: '8px', flexWrap: 'wrap' }}>
        <strong>{entry.title || entry.topic || nodeId}</strong>
        <div style={{ display: 'flex', gap: '4px', flexWrap: 'wrap' }}>
          <Tag>{entryType(entry)}</Tag>
          <Tag color={entry.freshness === 'active' ? 'green' : entry.freshness === 'stale' ? 'orange' : 'default'}>
            {entry.freshness}
          </Tag>
          {quality.human_verified === true && <Tag color="blue">已人工确认</Tag>}
        </div>
      </div>
      <p style={{ margin: '6px 0', fontSize: '13px', whiteSpace: 'pre-wrap' }}>{entry.content}</p>
      <div style={{ fontSize: '12px', color: 'var(--color-text-tertiary)' }}>
        置信度：{Math.round(Number(entry.confidence_score ?? entry.confidence ?? 0) * 100)}%
        {entry.updated_at || entry.created_at ? ` · ${entry.updated_at ?? entry.created_at}` : ''}
      </div>
      {evidence.length > 0 && (
        <div style={{ marginTop: '6px', fontSize: '12px', color: 'var(--color-text-secondary)' }}>
          证据：
          {evidence.slice(0, 2).map((ev, idx) => (
            <div key={`${String(ev.evidence_id ?? idx)}-${idx}`}>
              [{String(ev.kind ?? 'evidence')}] {String(ev.source_uri ?? '')} — {String(ev.excerpt ?? '').slice(0, 120)}
            </div>
          ))}
        </div>
      )}
      <div style={{ marginTop: '8px', display: 'flex', gap: '10px', fontSize: '12px' }}>
        <button type="button" onClick={onOpen} style={linkButtonStyle}>查看详情</button>
        {canReview && (
          <button
            type="button"
            onClick={onVerify}
            disabled={verifying}
            style={{ ...linkButtonStyle, opacity: verifying ? 0.5 : 1 }}
          >
            人工验证
          </button>
        )}
        {canWrite && (
          <button type="button" onClick={onCorrect} style={linkButtonStyle}>提交修正</button>
        )}
        {canManage && entry.freshness === 'stale' && (
          <button type="button" onClick={onArchive} style={linkButtonStyle}>归档</button>
        )}
      </div>
    </article>
  );
}

export default function ProjectProfilePage() {
  const { projectId } = useParams<{ projectId: string }>();
  const queryClient = useQueryClient();
  const { user } = useAuth();
  const capabilities = getProjectCapabilities(user, projectId);
  const [drawerNodeId, setDrawerNodeId] = useState<string | null>(null);
  const [editingEntry, setEditingEntry] = useState<KnowledgeEntry | null>(null);
  const [editContent, setEditContent] = useState('');
  const [editProfileOpen, setEditProfileOpen] = useState(false);
  const [profileForm, setProfileForm] = useState({
    name: '',
    description: '',
    architecture: '',
    tech_stack: '',
  });

  const { data: project, isLoading: projectLoading } = useQuery({
    queryKey: ['project', projectId],
    queryFn: () => getProject(projectId!),
    enabled: !!projectId,
  });
  const { data: profileData, isLoading: profileLoading, isError: profileError } = useQuery({
    queryKey: ['project-profile', projectId],
    queryFn: () => getProjectProfile(projectId!),
    enabled: !!projectId,
  });
  const { data: cognition } = useQuery({
    queryKey: ['project-cognition', projectId],
    queryFn: () => getCognition(projectId!),
    enabled: !!projectId,
    retry: false,
  });
  const { data: knowledgeData } = useQuery({
    queryKey: ['project-knowledge-overview', projectId],
    queryFn: () => getProjectKnowledge(projectId!, { limit: 200 }),
    enabled: !!projectId,
    retry: false,
  });

  const entries = useMemo(() => knowledgeData?.items ?? [], [knowledgeData]);
  const profile = profileData?.scan ?? profileData?.profile_data ?? null;
  const knowledgeProfile = profileData?.knowledge_profile ?? null;
  const health = profileData?.derived?.health ?? null;
  const warnings = profileData?.warnings ?? [];

  const scanMutation = useMutation({
    mutationFn: () => scanProjectProfile(projectId!),
    onSuccess: (res) => {
      if (res.warnings && res.warnings.length > 0) {
        message.warning(`项目画像扫描完成（${res.warnings[0]}）`);
      } else {
        message.success('项目画像扫描完成');
      }
      void queryClient.invalidateQueries({ queryKey: ['project-profile', projectId] });
      void queryClient.invalidateQueries({ queryKey: ['project', projectId] });
      void queryClient.invalidateQueries({ queryKey: ['project-cognition', projectId] });
    },
    onError: (err: unknown) => {
      message.error(extractErrorMessage(err, '项目画像扫描失败，请稍后重试'));
    },
  });

  const rebuildMutation = useMutation({
    mutationFn: () => rebuildProjectKnowledge(projectId!),
    onSuccess: (res) => {
      const bits = [
        res.status ? `状态 ${res.status}` : null,
        res.decision ? `决策 ${res.decision}` : null,
        res.batch_id ? `批次 ${res.batch_id}` : null,
      ].filter(Boolean);
      message.success(`知识画像重建已提交${bits.length ? `：${bits.join('，')}` : ''}`);
      void queryClient.invalidateQueries({ queryKey: ['project-knowledge-pending', projectId] });
      void queryClient.invalidateQueries({ queryKey: ['project-cognition', projectId] });
    },
    onError: (err: unknown) => message.error(extractErrorMessage(err, '重建知识画像失败')),
  });

  const verifyMutation = useMutation({
    mutationFn: (nodeId: string) => verifyKnowledge(projectId!, nodeId),
    onSuccess: () => {
      message.success('已完成人工验证');
      void queryClient.invalidateQueries({ queryKey: ['project-knowledge-overview', projectId] });
      void queryClient.invalidateQueries({ queryKey: ['project-cognition', projectId] });
    },
    onError: (err: unknown) => message.error(extractErrorMessage(err, '人工验证失败')),
  });

  const correctMutation = useMutation({
    mutationFn: async (entry: KnowledgeEntry) => {
      const nodeId = entry.knowledge_id ?? entry.id ?? '';
      return updateKnowledgeNode(projectId!, nodeId, {
        base_version: Number((entry as KnowledgeEntry & { version?: number }).version ?? 1),
        content: editContent,
        title: entry.title ?? entry.topic,
        properties: entry.properties ?? {},
        tags: entry.tags ?? [],
      });
    },
    onSuccess: (res) => {
      message.success(`修正候选已提交（${res.status ?? 'pending_review'}）`);
      setEditingEntry(null);
      void queryClient.invalidateQueries({ queryKey: ['project-knowledge-overview', projectId] });
    },
    onError: (err: unknown) => message.error(extractErrorMessage(err, '提交修正失败')),
  });

  const archiveMutation = useMutation({
    mutationFn: (entry: KnowledgeEntry) =>
      deprecateKnowledge(
        projectId!,
        entry.knowledge_id ?? entry.id ?? '',
        entryType(entry) || 'Glossary',
        'stale_archived',
      ),
    onSuccess: () => {
      message.success('知识节点已归档');
      void queryClient.invalidateQueries({ queryKey: ['project-knowledge-overview', projectId] });
      void queryClient.invalidateQueries({ queryKey: ['project-cognition', projectId] });
    },
    onError: (err: unknown) => message.error(extractErrorMessage(err, '归档失败')),
  });

  const profileMutation = useMutation({
    mutationFn: () =>
      putKnowledgeProfile(projectId!, {
        operation_id: `ui-profile:${projectId}:${Date.now()}`,
        profile: {
          name: profileForm.name.trim(),
          description: profileForm.description.trim(),
          architecture: profileForm.architecture.trim() || '未识别架构风格',
          tech_stack: profileForm.tech_stack
            .split(',')
            .map((s) => s.trim())
            .filter(Boolean),
        },
      }),
    onSuccess: (res) => {
      message.success(`画像编辑已提交（${res.status ?? 'pending_review'}）`);
      setEditProfileOpen(false);
      void queryClient.invalidateQueries({ queryKey: ['project-profile', projectId] });
    },
    onError: (err: unknown) => message.error(extractErrorMessage(err, '提交画像编辑失败')),
  });

  const grouped = useMemo(() => {
    const result: Record<string, KnowledgeEntry[]> = {};
    for (const section of SECTIONS) {
      result[section.key] = entries.filter((entry) => {
        const type = entryType(entry);
        if (!section.types.includes(type)) return false;
        if (type === 'ModuleProfile' && (entry.properties?.module_kind ?? 'business') === 'code_directory') {
          if (section.key !== 'architecture') return false;
        }
        if (section.tagFilter) {
          const tags = (entry.tags ?? []).map((tag) => String(tag).toLowerCase());
          return section.tagFilter.some((token) => tags.some((tag) => tag.includes(token)));
        }
        return true;
      });
    }
    return result;
  }, [entries]);

  if (projectLoading || profileLoading) {
    return (
      <div style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', height: '300px' }}>
        <Spin size="large" />
      </div>
    );
  }

  const dimensions = cognition?.dimensions ?? [];
  const readyDimensions = dimensions.filter((d) => d.status === 'ready').length;
  const attentionCount = cognition?.attention?.length ?? 0;
  const canReview = capabilities.canReview;
  const canManage = capabilities.canManage;
  const canWrite = capabilities.canWrite;
  const profileProps = (knowledgeProfile?.properties as Record<string, unknown> | undefined) ?? {};
  const scan = profile ?? {};
  const scanMeta = (profileData?.scan_meta as Record<string, unknown> | undefined) ?? {};
  const flattenStack = (raw: unknown): string[] =>
    Array.isArray(raw)
      ? raw.map(String)
      : raw && typeof raw === 'object'
        ? Object.values(raw as Record<string, unknown>).flatMap((v) => (Array.isArray(v) ? v.map(String) : []))
        : [];
  const profileTechStack = flattenStack(profileProps.tech_stack);
  const techList = profileTechStack.length > 0 ? profileTechStack : flattenStack(scan.tech_stack);
  const architecture = String(profileProps.architecture ?? scan.architecture_style ?? '—');

  const openEditProfile = () => {
    setProfileForm({
      name: String(profileProps.name ?? project?.name ?? ''),
      description: String(profileProps.description ?? scan.description ?? project?.description ?? ''),
      architecture: String(profileProps.architecture ?? scan.architecture_style ?? ''),
      tech_stack: Array.isArray(profileProps.tech_stack)
        ? profileProps.tech_stack.join(', ')
        : techList.join(', '),
    });
    setEditProfileOpen(true);
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '16px' }}>
      <PageHeader
        back
        backTo={`/projects/${projectId}/cognition`}
        title="认知蓝图"
        subtitle={project ? `${project.name}${project.description ? ` · ${project.description}` : ''}` : undefined}
        actions={
          <>
            <span style={{ fontSize: '12px', color: 'var(--color-text-secondary)' }}>
              7 维度覆盖 {readyDimensions}/{dimensions.length || 7} · 待处理问题 {attentionCount} · 画像
              {knowledgeProfile ? '已建立' : '未建立'}
            </span>
            {canManage && (
              <>
                <Button variant="ghost" size="small" onClick={openEditProfile}>编辑画像</Button>
                <Button
                  variant="ghost"
                  size="small"
                  disabled={rebuildMutation.isPending}
                  onClick={() => rebuildMutation.mutate()}
                >
                  {rebuildMutation.isPending ? '提交中...' : '重建知识画像'}
                </Button>
                <Button
                  variant="accent"
                  size="small"
                  disabled={scanMutation.isPending}
                  onClick={() => scanMutation.mutate()}
                >
                  {scanMutation.isPending ? '扫描中...' : '重新扫描'}
                </Button>
              </>
            )}
          </>
        }
      />

      <nav aria-label="蓝图章节" style={{ display: 'flex', gap: '8px', flexWrap: 'wrap', fontSize: '12px' }}>
        {SECTIONS.map((section) => (
          <a key={section.key} href={`#${section.key}`} style={{ color: '#7C3AED' }}>
            {section.label}
          </a>
        ))}
      </nav>

      {profileError ? (
        <Empty description="加载画像数据失败，请稍后重试" />
      ) : !profile && !knowledgeProfile && entries.length === 0 ? (
        <Empty description="暂无画像数据，点击右上角“重新扫描”生成" />
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: '14px' }}>
          {warnings.length > 0 && (
            <div style={{ fontSize: '12px', color: 'var(--state-warning)' }}>提示：{warnings.join('；')}</div>
          )}
          <section id="overview" style={sectionStyle}>
            <h2 style={sectionTitleStyle}>Overview</h2>
            {knowledgeProfile ? (
              <div style={{ fontSize: '13px', display: 'flex', flexDirection: 'column', gap: '4px' }}>
                <div>
                  画像：{String(profileProps.name ?? project?.name ?? '')} · 版本 v
                  {String(knowledgeProfile.version ?? 1)} · freshness {String(knowledgeProfile.freshness ?? '—')}
                </div>
                <div>{String(profileProps.description ?? knowledgeProfile.content ?? '')}</div>
                <div>架构：{String(profileProps.architecture ?? '—')}</div>
              </div>
            ) : (
              <p style={{ margin: 0, fontSize: '13px', color: 'var(--color-text-tertiary)' }}>暂无已审批的 ProjectProfile</p>
            )}
            <div style={{ marginTop: '8px', fontSize: '12px', color: 'var(--color-text-tertiary)' }}>
              scan：{profile ? `schema v${String(scanMeta.schema_version ?? scan.schema_version ?? '—')} · 扫描时间 ${String(scanMeta.scanned_at ?? '—')}` : '尚未扫描'}
            </div>
          </section>

          {SECTIONS.filter((section) => section.key !== 'identity').map((section) => (
            <section key={section.key} id={section.key} style={sectionStyle}>
              <h2 style={sectionTitleStyle}>{section.label}</h2>
              {section.key === 'technology' && (
                <div style={{ fontSize: '13px', marginBottom: '8px' }}>
                  <div>技术栈：{techList.join(', ') || '—'}</div>
                  <div>架构风格：{architecture}</div>
                  <div>健康度：{health ? `${health.total} 条 · stale ${health.stale} · 评分 ${health.score}` : '—'}</div>
                </div>
              )}
              {section.key === 'runtime_evolution' && (
                <div style={{ fontSize: '13px', marginBottom: '8px' }}>
                  {cognition?.sources?.map((src) => (
                    <div key={src.source_id}>
                      {src.source_id} · revision {src.revision ?? '—'} · index {src.index_status}
                    </div>
                  ))}
                </div>
              )}
              {(grouped[section.key] ?? []).length === 0 ? (
                <p style={{ margin: 0, fontSize: '13px', color: 'var(--color-text-tertiary)' }}>
                  {section.key === 'data_integration' ? '暂无专属数据/集成实体（unknown）' : '暂无条目'}
                </p>
              ) : (
                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(300px, 1fr))', gap: '10px' }}>
                  {(grouped[section.key] ?? []).map((entry) => {
                    const nodeId = entry.knowledge_id ?? entry.id ?? '';
                    return (
                      <EntryCard
                        key={nodeId}
                        entry={entry}
                        canReview={canReview}
                        canWrite={canWrite}
                        canManage={canManage}
                        verifying={verifyMutation.isPending}
                        onOpen={() => setDrawerNodeId(nodeId)}
                        onVerify={() => verifyMutation.mutate(nodeId)}
                        onArchive={() => archiveMutation.mutate(entry)}
                        onCorrect={() => {
                          setEditingEntry(entry);
                          setEditContent(entry.content ?? '');
                        }}
                      />
                    );
                  })}
                </div>
              )}
            </section>
          ))}

          <section id="identity" style={sectionStyle}>
            <h2 style={sectionTitleStyle}>Identity & Business Context</h2>
            {(grouped.identity ?? []).length === 0 ? (
              <p style={{ margin: 0, fontSize: '13px', color: 'var(--color-text-tertiary)' }}>暂无条目</p>
            ) : (
              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(300px, 1fr))', gap: '10px' }}>
                {(grouped.identity ?? []).map((entry) => {
                  const nodeId = entry.knowledge_id ?? entry.id ?? '';
                  return (
                    <EntryCard
                      key={nodeId}
                      entry={entry}
                      canReview={canReview}
                      canWrite={canWrite}
                      canManage={canManage}
                      verifying={verifyMutation.isPending}
                      onOpen={() => setDrawerNodeId(nodeId)}
                      onVerify={() => verifyMutation.mutate(nodeId)}
                      onArchive={() => archiveMutation.mutate(entry)}
                      onCorrect={() => {
                        setEditingEntry(entry);
                        setEditContent(entry.content ?? '');
                      }}
                    />
                  );
                })}
              </div>
            )}
          </section>

          {canReview && (
            <div style={{ fontSize: '12px', color: 'var(--color-text-tertiary)' }}>
              待审队列：
              <Link to={`/projects/${projectId}/knowledge/pending`} style={{ color: '#7C3AED' }}>
                前往审批
              </Link>
            </div>
          )}
        </div>
      )}

      <Modal
        open={!!editingEntry}
        title="提交知识修正"
        onCancel={() => setEditingEntry(null)}
        onOk={() => editingEntry && correctMutation.mutate(editingEntry)}
        okText="提交修正"
        confirmLoading={correctMutation.isPending}
      >
        <Input.TextArea
          rows={5}
          value={editContent}
          onChange={(e) => setEditContent(e.target.value)}
          aria-label="修正内容"
        />
      </Modal>

      <Modal
        open={editProfileOpen}
        title="编辑知识画像"
        onCancel={() => setEditProfileOpen(false)}
        onOk={() => profileMutation.mutate()}
        okText="提交候选"
        confirmLoading={profileMutation.isPending}
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
          <Input
            value={profileForm.name}
            onChange={(e) => setProfileForm((f) => ({ ...f, name: e.target.value }))}
            placeholder="画像名称"
          />
          <Input.TextArea
            rows={3}
            value={profileForm.description}
            onChange={(e) => setProfileForm((f) => ({ ...f, description: e.target.value }))}
            placeholder="项目描述"
          />
          <Input
            value={profileForm.architecture}
            onChange={(e) => setProfileForm((f) => ({ ...f, architecture: e.target.value }))}
            placeholder="架构风格"
          />
          <Input
            value={profileForm.tech_stack}
            onChange={(e) => setProfileForm((f) => ({ ...f, tech_stack: e.target.value }))}
            placeholder="技术栈（逗号分隔）"
          />
        </div>
      </Modal>

      <NodeDetailDrawer
        projectId={projectId!}
        nodeId={drawerNodeId}
        open={!!drawerNodeId}
        onClose={() => setDrawerNodeId(null)}
        onSelectNode={(id) => setDrawerNodeId(id)}
      />
    </div>
  );
}

const sectionStyle: React.CSSProperties = {
  background: 'var(--color-surface)',
  border: '1px solid var(--color-border)',
  borderRadius: '8px',
  padding: '16px',
};
const sectionTitleStyle: React.CSSProperties = { margin: '0 0 10px', fontSize: '15px' };
const entryCardStyle: React.CSSProperties = {
  border: '1px solid var(--color-border-light)',
  borderRadius: '8px',
  padding: '12px',
  background: 'var(--color-bg)',
};
const linkButtonStyle: React.CSSProperties = {
  border: 'none',
  background: 'transparent',
  color: '#7C3AED',
  cursor: 'pointer',
  padding: 0,
  fontSize: '12px',
};
