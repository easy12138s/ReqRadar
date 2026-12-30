import { useMemo, useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Modal, message } from 'antd';
import { ArrowRight, BookOpen, Database, Pencil, ShieldCheck } from 'lucide-react';
import { getProject, getProjectProfile } from '@/api/projects';
import { getCognition } from '@/api/cognition';
import { getProjectKnowledge, putKnowledgeProfile, rebuildProjectKnowledge } from '@/api/knowledge';
import type { KnowledgeEntry } from '@/types/knowledge';
import NodeDetailDrawer from '@/components/knowledge/NodeDetailDrawer';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';
import StatusBadge from '@/components/ui/StatusBadge';
import Skeleton from '@/components/ui/Skeleton';
import ErrorState from '@/components/ui/ErrorState';
import EmptyState from '@/components/ui/EmptyState';
import FormField from '@/components/ui/FormField';
import { usePermission } from '@/hooks/usePermission';
import { extractErrorMessage } from '@/utils/errors';
import { formatConfidence, formatDateTime, maskTechnicalIds, stripMarkdown } from '@/utils/format';
import { dimensionLabels, freshnessConfig, knowledgeTypeConfig } from '@/constants/statusMappings';
import type { FreshnessStatus } from '@/types/knowledge';

interface SectionDef {
  key: string;
  label: string;
}

const SECTIONS: SectionDef[] = [
  { key: 'overview', label: '画像概览' },
  { key: 'identity', label: '身份与背景' },
  { key: 'domain', label: '业务领域' },
  { key: 'architecture', label: '架构' },
  { key: 'technology', label: '技术与代码' },
  { key: 'data_integration', label: '数据与集成' },
  { key: 'governance', label: '工程治理' },
  { key: 'runtime_evolution', label: '运行与演进' },
];

function entryType(entry: KnowledgeEntry): string {
  return String(entry.node_type ?? entry.knowledge_type ?? '');
}

/** 每个知识节点只归属一个主展示维度，避免跨区重复渲染。 */
function sectionForEntry(entry: KnowledgeEntry): string {
  const type = entryType(entry);
  const kind = entry.properties?.module_kind ?? 'business';
  if (type === 'ModuleProfile') return kind === 'code_directory' ? 'technology' : 'domain';
  if (type === 'Requirement') return 'identity';
  if (type === 'Glossary') return 'domain';
  if (['Decision', 'Constraint', 'Risk', 'Pitfall', 'Solution', 'DesignIntent'].includes(type)) return 'governance';
  if (type === 'ProjectProfile') return 'overview';
  if (type === 'CodeSnippet') return 'technology';
  return 'domain';
}

function flattenTechStack(raw: unknown): string[] {
  if (!raw) return [];
  if (Array.isArray(raw)) return raw.map(String);
  if (typeof raw === 'object') return Object.values(raw as Record<string, unknown>).flatMap((v) => (Array.isArray(v) ? v.map(String) : []));
  return [];
}

export default function ProjectProfilePage({ embedded = false }: { embedded?: boolean } = {}) {
  const { projectId = '' } = useParams<{ projectId: string }>();
  const queryClient = useQueryClient();
  const perm = usePermission(projectId);
  const [searchParams, setSearchParams] = useSearchParams();
  const drawerNodeId = searchParams.get('node');
  const [editOpen, setEditOpen] = useState(false);
  const [profileForm, setProfileForm] = useState({ name: '', description: '', architecture: '', techStack: '' });
  const [nameError, setNameError] = useState('');

  const projectQuery = useQuery({ queryKey: ['project', projectId], queryFn: () => getProject(projectId), enabled: !!projectId, staleTime: 60_000 });
  const profileQuery = useQuery({ queryKey: ['project-profile', projectId], queryFn: () => getProjectProfile(projectId), enabled: !!projectId, retry: false });
  const cognitionQuery = useQuery({ queryKey: ['project-cognition', projectId], queryFn: () => getCognition(projectId), enabled: !!projectId, retry: false });
  const knowledgeQuery = useQuery({ queryKey: ['project-knowledge-overview', projectId], queryFn: () => getProjectKnowledge(projectId, { limit: 200 }), enabled: !!projectId, retry: false });

  const entries = useMemo(() => knowledgeQuery.data?.items ?? [], [knowledgeQuery.data]);
  const grouped = useMemo(() => {
    const result: Record<string, KnowledgeEntry[]> = {};
    for (const entry of entries) {
      const key = sectionForEntry(entry);
      (result[key] ??= []).push(entry);
    }
    return result;
  }, [entries]);

  const knowledgeProfile = profileQuery.data?.knowledge_profile ?? null;
  const profileProps = (knowledgeProfile?.properties as Record<string, unknown> | undefined) ?? {};
  const scan = profileQuery.data?.scan ?? profileQuery.data?.profile_data ?? {};
  const scanObj = (scan ?? {}) as Record<string, unknown>;
  const health = profileQuery.data?.derived?.health ?? null;
  const warnings = profileQuery.data?.warnings ?? [];
  const techList = (() => {
    const profileStack = flattenTechStack(profileProps.tech_stack);
    return profileStack.length ? profileStack : flattenTechStack(scanObj.tech_stack);
  })();
  const architecture = String(profileProps.architecture ?? scanObj.architecture_style ?? '—');
  const dimensions = cognitionQuery.data?.dimensions ?? [];
  const readyCount = dimensions.filter((d) => d.status === 'ready').length;

  const updateProfileMutation = useMutation({
    mutationFn: () => putKnowledgeProfile(projectId, {
      operation_id: `ui-profile:${projectId}:${Date.now()}`,
      profile: {
        name: profileForm.name.trim(),
        description: profileForm.description.trim(),
        architecture: profileForm.architecture.trim() || '未识别架构风格',
        tech_stack: profileForm.techStack.split(',').map((s) => s.trim()).filter(Boolean),
      },
    }),
    onSuccess: (res) => {
      message.success(`画像编辑已提交（${res.status === 'pending_review' ? '待审批' : '已保存'}）`);
      setEditOpen(false);
      void queryClient.invalidateQueries({ queryKey: ['project-profile', projectId] });
      void queryClient.invalidateQueries({ queryKey: ['project-knowledge-overview', projectId] });
    },
    onError: (err) => message.error(extractErrorMessage(err, '提交画像编辑失败')),
  });

  const rebuildMutation = useMutation({
    mutationFn: () => rebuildProjectKnowledge(projectId),
    onSuccess: (res) => {
      if (res.status === 'noop') message.info('画像候选已是最新，无需重建');
      else if (res.pending) message.success(`已生成 ${res.pending} 条画像候选，请前往待审批`);
      else message.success('画像候选已提交');
      void queryClient.invalidateQueries({ queryKey: ['project-profile', projectId] });
      void queryClient.invalidateQueries({ queryKey: ['project-knowledge-overview', projectId] });
      void queryClient.invalidateQueries({ queryKey: ['knowledge-pending', projectId] });
    },
    onError: (err) => message.error(extractErrorMessage(err, '生成画像候选失败')),
  });

  const openNode = (id: string) => {
    const next = new URLSearchParams(searchParams);
    next.set('node', id);
    setSearchParams(next, { replace: true });
  };
  const closeNode = () => {
    const next = new URLSearchParams(searchParams);
    next.delete('node');
    setSearchParams(next, { replace: true });
  };

  const openEdit = () => {
    setProfileForm({
      name: String(profileProps.name ?? projectQuery.data?.name ?? ''),
      description: String(profileProps.description ?? scanObj.description ?? projectQuery.data?.description ?? ''),
      architecture: String(profileProps.architecture ?? scanObj.architecture_style ?? ''),
      techStack: techList.join(', '),
    });
    setNameError('');
    setEditOpen(true);
  };

  if (profileQuery.isLoading || knowledgeQuery.isLoading) {
    return (
      <div className="rr-page">
        <Skeleton rows={2} />
        <div className="rr-layout-toc"><Skeleton rows={7} /><Skeleton rows={8} /></div>
      </div>
    );
  }
  if (profileQuery.isError && knowledgeQuery.isError) {
    return (
      <div className="rr-page">
        <div className="rr-panel"><ErrorState title="画像蓝图加载失败" description="暂时无法获取项目画像与知识条目。" onRetry={() => { void profileQuery.refetch(); void knowledgeQuery.refetch(); }} /></div>
      </div>
    );
  }
  const hasAny = Boolean(knowledgeProfile || profileQuery.data?.scan || entries.length > 0);
  if (!hasAny) {
    return (
      <div className="rr-page">
        <div className="rr-panel">
          <EmptyState
            icon={<BookOpen size={22} />}
            title="暂无画像数据"
            description="接入数据源并启动认知构建后，这里会按 7 个维度展示项目画像。"
            actions={<Link to={`/projects/${projectId}/sources`}><Button variant="primary">前往数据源构建</Button></Link>}
          />
        </div>
      </div>
    );
  }

  const renderCard = (entry: KnowledgeEntry) => {
    const nodeId = entry.knowledge_id ?? entry.id ?? '';
    const type = entryType(entry);
    const typeCfg = knowledgeTypeConfig[type as keyof typeof knowledgeTypeConfig];
    const fresh = freshnessConfig[entry.freshness];
    const isModule = type === 'ModuleProfile' && (entry.properties?.module_kind ?? 'business') !== 'code_directory';
    return (
      <article
        key={nodeId}
        className="rr-card rr-card--interactive"
        style={{ display: 'flex', flexDirection: 'column', gap: 8, background: 'var(--color-bg)', cursor: 'pointer' }}
        onClick={() => openNode(nodeId)}
        onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); openNode(nodeId); } }}
        role="button"
        tabIndex={0}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
          <StatusBadge label={typeCfg?.label ?? type} tone={typeCfg?.tone ?? 'neutral'} size="small" />
          <StatusBadge label={fresh?.label ?? entry.freshness} tone={fresh?.tone ?? 'neutral'} size="small" />
          {isModule && <StatusBadge label="业务模块" tone="info" size="small" />}
        </div>
        <div className="rr-clamp-2" style={{ fontSize: 'var(--text-sm)', fontWeight: 600, color: 'var(--color-text-primary)', lineHeight: 1.45 }}>{stripMarkdown(entry.title || entry.topic) || '未命名条目'}</div>
        <div className="rr-clamp-2" style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)', lineHeight: 1.55 }}>{maskTechnicalIds(stripMarkdown(entry.content))}</div>
        <div className="rr-muted">置信度 {formatConfidence(entry.confidence_score ?? entry.confidence)} · {formatDateTime(entry.updated_at ?? entry.created_at)}</div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginTop: 2 }}>
          <button type="button" className="knowledge-link-btn" onClick={(e) => { e.stopPropagation(); openNode(nodeId); }}>查看详情 →</button>
          {isModule && (
            <Link to={`/projects/${projectId}/cognition/structure/modules/${nodeId}`} onClick={(e) => e.stopPropagation()} style={{ fontSize: 'var(--text-xs)' }}>
              进入模块 →
            </Link>
          )}
        </div>
      </article>
    );
  };

  const headerActions = (
    <>
      {perm.canReview && <Link to={`/projects/${projectId}/cognition/knowledge?section=pending`}><Button variant="secondary" size="sm">去待审批</Button></Link>}
      {perm.canManage && <Button variant="secondary" size="sm" loading={rebuildMutation.isPending} onClick={() => rebuildMutation.mutate()}>重建知识画像</Button>}
      {perm.canManage && <Button variant="primary" size="sm" icon={<Pencil size={13} />} onClick={openEdit}>编辑画像</Button>}
      <Link to={`/projects/${projectId}/sources`}><Button variant="ghost" size="sm" icon={<Database size={13} />}>去数据源构建</Button></Link>
    </>
  );

  return (
    <div className={embedded ? 'profile-embedded' : 'rr-page'}>
      {!embedded ? (
        <PageHeader
          level={2}
          title="画像蓝图"
          subtitle={`7 维度覆盖 ${readyCount}/${dimensions.length || 7} · ${knowledgeProfile ? '画像已建立' : '画像未建立'} · 结构化阅读视图`}
          actions={headerActions}
        />
      ) : (
        <div className="rr-toolbar" style={{ justifyContent: 'space-between', marginBottom: 12 }}>
          <div>
            <h2 className="rr-section-title" style={{ marginBottom: 2 }}>画像蓝图</h2>
            <span className="rr-muted">7 维度覆盖 {readyCount}/{dimensions.length || 7} · {knowledgeProfile ? '画像已建立' : '画像未建立'} · 结构化阅读视图</span>
          </div>
          <div className="rr-toolbar">{headerActions}</div>
        </div>
      )}

      {warnings.length > 0 && <div className="rr-banner warning"><ShieldCheck size={14} /> 提示：{warnings.join('；')}</div>}

      <div className="rr-layout-toc">
        <nav className="rr-toc rr-panel" aria-label="蓝图章节" style={{ padding: 8 }}>
          {SECTIONS.map((section) => <a key={section.key} href={`#${section.key}`}>{section.label}</a>)}
        </nav>

        <div style={{ display: 'flex', flexDirection: 'column', gap: 16, minWidth: 0 }}>
          <section id="overview" className="rr-panel rr-anchor" style={{ scrollMarginTop: 80 }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, marginBottom: 10 }}>
              <h3 className="rr-card-title">画像概览</h3>
              <span className="rr-muted">{knowledgeProfile?.version != null ? `版本 v${String(profileProps.version ?? knowledgeProfile.version)}` : ''} {knowledgeProfile?.freshness ? `· ${freshnessConfig[knowledgeProfile.freshness as FreshnessStatus]?.label ?? String(knowledgeProfile.freshness)}` : ''}</span>
            </div>
            {knowledgeProfile ? (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 8, fontSize: 'var(--text-sm)' }}>
                <div><strong>{String(profileProps.name ?? projectQuery.data?.name ?? '')}</strong></div>
                <p style={{ color: 'var(--color-text-secondary)', lineHeight: 1.65 }}>{String(profileProps.description ?? knowledgeProfile.content ?? '暂无描述')}</p>
                <div className="rr-definition" style={{ gridTemplateColumns: '100px minmax(0,1fr)' }}>
                  <dt>架构风格</dt><dd>{architecture}</dd>
                  <dt>技术栈</dt><dd>{techList.length ? techList.join('、') : '—'}</dd>
                  <dt>扫描信息</dt><dd>{profileQuery.data?.scan ? `schema v${String((profileQuery.data.scan_meta as Record<string, unknown> | undefined)?.schema_version ?? scanObj.schema_version ?? '—')} · ${formatDateTime(String((profileQuery.data.scan_meta as Record<string, unknown> | undefined)?.scanned_at ?? scanObj.scanned_at ?? ''))}` : '尚未扫描'}</dd>
                  {health && <><dt>画像健康度</dt><dd>{health.total} 条 · 过期 {health.stale} · 评分 {health.score}</dd></>}
                </div>
              </div>
            ) : (
              <div className="rr-muted">{perm.canManage ? '暂无已审批的项目画像；点击“重建知识画像”生成候选，审批通过后展示。' : '暂无已审批的项目画像。'}</div>
            )}
          </section>

          <section id="identity" className="rr-panel rr-anchor" style={{ scrollMarginTop: 80 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 10 }}><h3 className="rr-card-title">身份与背景</h3><span className="rr-muted">{grouped.identity?.length ?? 0} 条</span></div>
            {grouped.identity?.length ? <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(260px, 1fr))', gap: 10 }}>{grouped.identity.slice(0, 24).map(renderCard)}</div> : <div className="rr-muted">暂无归属身份与背景的知识条目。</div>}
          </section>

          <section id="domain" className="rr-panel rr-anchor" style={{ scrollMarginTop: 80 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 10 }}><h3 className="rr-card-title">业务领域</h3><span className="rr-muted">{grouped.domain?.length ?? 0} 条</span></div>
            {grouped.domain?.length ? <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(260px, 1fr))', gap: 10 }}>{grouped.domain.slice(0, 24).map(renderCard)}</div> : <div className="rr-muted">暂无业务领域条目。</div>}
          </section>

          <section id="architecture" className="rr-panel rr-anchor" style={{ scrollMarginTop: 80 }}>
            <h3 className="rr-card-title" style={{ marginBottom: 10 }}>架构</h3>
            <div style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)', lineHeight: 1.7 }}>
              <div>架构风格：{architecture}</div>
              <div>项目描述：{String(profileProps.description ?? projectQuery.data?.description ?? '—')}</div>
              <div style={{ marginTop: 8 }}><Link to={`/projects/${projectId}/cognition/structure`} style={{ fontSize: 'var(--text-sm)' }}>查看模块与代码结构 <ArrowRight size={12} /></Link></div>
            </div>
          </section>

          <section id="technology" className="rr-panel rr-anchor" style={{ scrollMarginTop: 80 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 10 }}><h3 className="rr-card-title">技术与代码</h3><Link to={`/projects/${projectId}/cognition/structure?view=code`} style={{ fontSize: 'var(--text-sm)' }}>打开代码结构 <ArrowRight size={12} /></Link></div>
            {techList.length > 0 && <div className="rr-chip-row" style={{ marginBottom: 10 }}>{techList.map((t) => <StatusBadge key={t} label={t} tone="info" size="small" />)}</div>}
            {grouped.technology?.length ? <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(260px, 1fr))', gap: 10 }}>{grouped.technology.slice(0, 12).map(renderCard)}</div> : <div className="rr-muted">暂无代码目录型知识条目；可前往“模块与代码”查看完整代码结构。</div>}
          </section>

          <section id="data_integration" className="rr-panel rr-anchor" style={{ scrollMarginTop: 80 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 10 }}><h3 className="rr-card-title">数据与集成</h3><Link to={`/projects/${projectId}/sources`} style={{ fontSize: 'var(--text-sm)' }}>数据源与构建 <ArrowRight size={12} /></Link></div>
            {(cognitionQuery.data?.sources ?? []).length === 0 ? <div className="rr-muted">暂无数据源配置；接入代码仓库或文档后会自动补齐数据与集成维度。</div> : (
              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(240px, 1fr))', gap: 10 }}>
                {(cognitionQuery.data?.sources ?? []).slice(0, 6).map((src) => (
                  <div key={src.source_id} className="rr-panel" style={{ padding: 10, background: 'var(--color-bg)' }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', gap: 6 }}><strong style={{ fontSize: 'var(--text-sm)' }}>{dimensionLabels.data_integration} · {src.kind || '资料源'}</strong><StatusBadge label={src.index_status === 'ready' ? '已就绪' : src.index_status || '未知'} tone={src.index_status === 'ready' ? 'success' : 'neutral'} size="small" /></div>
                    <div className="rr-muted" style={{ marginTop: 4 }}>{src.indexed_at ? `最近索引 ${formatDateTime(src.indexed_at)}` : '尚未索引'}</div>
                  </div>
                ))}
              </div>
            )}
          </section>

          <section id="governance" className="rr-panel rr-anchor" style={{ scrollMarginTop: 80 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 10 }}><h3 className="rr-card-title">工程治理</h3><span className="rr-muted">{grouped.governance?.length ?? 0} 条</span></div>
            {grouped.governance?.length ? <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(260px, 1fr))', gap: 10 }}>{grouped.governance.slice(0, 24).map(renderCard)}</div> : <div className="rr-muted">暂无决策、约束、风险等治理条目。</div>}
          </section>

          <section id="runtime_evolution" className="rr-panel rr-anchor" style={{ scrollMarginTop: 80 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 10 }}><h3 className="rr-card-title">运行与演进</h3><Link to={`/projects/${projectId}/cognition/history?view=evolution`} style={{ fontSize: 'var(--text-sm)' }}>查看认知演进 <ArrowRight size={12} /></Link></div>
            {(cognitionQuery.data?.recent_activity ?? []).length === 0 ? <div className="rr-muted">暂无认知演进记录。</div> : (
              <div>
                {(cognitionQuery.data?.recent_activity ?? []).slice(0, 5).map((item, idx) => (
                  <div key={`${item.kind}-${idx}`} className="rr-list-row" style={{ padding: '7px 0' }}>
                    <span style={{ fontSize: 'var(--text-sm)' }}>{item.title}</span>
                    <span className="rr-muted">{item.at ? formatDateTime(item.at) : '—'}</span>
                  </div>
                ))}
              </div>
            )}
          </section>
        </div>
      </div>

      <Modal
        open={editOpen}
        title="编辑项目画像"
        okText="提交候选"
        cancelText="取消"
        confirmLoading={updateProfileMutation.isPending}
        onCancel={() => setEditOpen(false)}
        onOk={() => {
          if (!profileForm.name.trim()) { setNameError('画像名称不能为空'); return; }
          updateProfileMutation.mutate();
        }}
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <FormField label="画像名称" required error={nameError} htmlFor="profile-name"><input id="profile-name" className="knowledge-input" value={profileForm.name} onChange={(e) => { setProfileForm((f) => ({ ...f, name: e.target.value })); setNameError(''); }} /></FormField>
          <FormField label="项目描述" htmlFor="profile-desc"><textarea id="profile-desc" className="knowledge-input" style={{ height: 80, padding: '8px 10px' }} value={profileForm.description} onChange={(e) => setProfileForm((f) => ({ ...f, description: e.target.value }))} /></FormField>
          <FormField label="架构风格" htmlFor="profile-arch"><input id="profile-arch" className="knowledge-input" value={profileForm.architecture} onChange={(e) => setProfileForm((f) => ({ ...f, architecture: e.target.value }))} /></FormField>
          <FormField label="技术栈（逗号分隔）" htmlFor="profile-tech"><input id="profile-tech" className="knowledge-input" value={profileForm.techStack} onChange={(e) => setProfileForm((f) => ({ ...f, techStack: e.target.value }))} /></FormField>
        </div>
      </Modal>

      <NodeDetailDrawer
        projectId={projectId}
        nodeId={drawerNodeId}
        open={!!drawerNodeId}
        onClose={closeNode}
        onSelectNode={(id) => openNode(id)}
      />
    </div>
  );
}
