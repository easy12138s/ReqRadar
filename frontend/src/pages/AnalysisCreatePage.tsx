import { useEffect, useMemo, useRef, useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Select } from 'antd';
import { AlertTriangle, BookMarked, CheckCircle2, FileText, GitBranch, Paperclip, Sparkles, Upload, X } from 'lucide-react';
import { cancelSession, createSession, startSession } from '@/api/sessions';
import { getProjectProfile, ingestDocument } from '@/api/projects';
import { listProjects } from '@/api/projects';
import { getCognition } from '@/api/cognition';
import { getKnowledgeOverview, getProjectKnowledge } from '@/api/knowledge';
import type { KnowledgeEntry } from '@/types';
import { extractErrorMessage } from '@/utils/errors';
import { hasAnyProjectWrite, getProjectCapabilities } from '@/utils/projectCapabilities';
import { useAuth } from '@/context/AuthContext';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';
import FormField from '@/components/ui/FormField';
import ConfirmDialog from '@/components/ui/ConfirmDialog';
import ErrorState from '@/components/ui/ErrorState';
import Skeleton from '@/components/ui/Skeleton';

type AnalysisDepth = 'quick' | 'standard' | 'deep';

const DEPTH_OPTIONS: Array<{ value: AnalysisDepth; label: string; desc: string; recommended?: boolean }> = [
  { value: 'quick', label: '快速扫描', desc: '快速识别主要影响面，适合确认方向与初步排查。' },
  { value: 'standard', label: '标准分析', desc: '约 3–8 分钟，覆盖 7 个维度并检索项目知识与代码关联。', recommended: true },
  { value: 'deep', label: '深度分析', desc: '更充分的多轮推理与证据验证，耗时更长。' },
];

const ACCEPTED_EXT = ['.md', '.txt', '.pdf'];
const MAX_FILE_MB = 10;

interface Suggestion {
  icon: React.ReactNode;
  type: string;
  title: string;
  source: string;
  fill: string;
}

function buildSuggestions(profile: Record<string, unknown> | null | undefined, knowledge: KnowledgeEntry[]): Suggestion[] {
  const result: Suggestion[] = [];
  const seen = new Set<string>();
  const modules = Array.isArray(profile?.modules) ? (profile.modules as Array<Record<string, unknown>>) : [];
  for (const mod of modules.slice(0, 2)) {
    const name = String(mod.name ?? '').trim();
    if (!name || seen.has(`module:${name}`)) continue;
    seen.add(`module:${name}`);
    result.push({ icon: <FileText size={14} />, type: '模块', title: name, source: '项目画像', fill: `请评估「${name}」模块的改动影响，并给出风险与验证要点。` });
  }
  const constraints = Array.isArray(profile?.constraints) ? (profile.constraints as Array<Record<string, unknown>>) : [];
  for (const c of constraints.slice(0, 2)) {
    const text = String(c.text ?? c.description ?? '').trim();
    if (!text || seen.has(`constraint:${text}`)) continue;
    seen.add(`constraint:${text}`);
    result.push({ icon: <GitBranch size={14} />, type: '约束', title: text.slice(0, 40), source: '项目画像', fill: `请校验本次需求是否符合架构约束：${text}。` });
  }
  for (const item of knowledge.slice(0, 3)) {
    const topic = String(item.topic ?? item.title ?? '').trim();
    if (!topic || seen.has(`k:${item.knowledge_id}`)) continue;
    seen.add(`k:${item.knowledge_id}`);
    result.push({ icon: <BookMarked size={14} />, type: '知识', title: topic.slice(0, 40), source: '项目知识', fill: `参考项目知识「${topic}」：${String(item.content ?? '').slice(0, 140)}。请结合该知识分析本次需求。` });
  }
  return result.slice(0, 5);
}

export default function AnalysisCreatePage() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const { user } = useAuth();
  const queriedProjectId = searchParams.get('projectId') ?? '';
  const [projectId, setProjectId] = useState(queriedProjectId);
  const [requirementText, setRequirementText] = useState('');
  const [depth, setDepth] = useState<AnalysisDepth>('standard');
  const [attachments, setAttachments] = useState<File[]>([]);
  const [errors, setErrors] = useState<{ project?: string; requirement?: string; attachment?: string }>({});
  const [submitError, setSubmitError] = useState('');
  const [leaveOpen, setLeaveOpen] = useState(false);
  const [dragActive, setDragActive] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const dirty = Boolean(projectId || requirementText.trim() || attachments.length);

  const projectsQuery = useQuery({ queryKey: ['projects'], queryFn: () => listProjects({ limit: 100 }), retry: false });
  const projects = useMemo(() => projectsQuery.data?.items ?? [], [projectsQuery.data]);
  const selectedProject = projects.find((p) => p.id === projectId);
  const perm = getProjectCapabilities(user, projectId);
  const canCreateAny = Boolean(user?.is_superuser) || String(user?.role).toLowerCase() === 'admin' || hasAnyProjectWrite(user);

  useEffect(() => {
    if (!queriedProjectId && projects.length > 0 && !projectId) {
      // 未指定项目时不自动选择，保持由用户选择。
    }
  }, [queriedProjectId, projects, projectId]);

  useEffect(() => {
    if (!dirty || submitting) return;
    const handler = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = '';
    };
    window.addEventListener('beforeunload', handler);
    return () => window.removeEventListener('beforeunload', handler);
  }, [dirty, submitting]);

  const cognitionQuery = useQuery({ queryKey: ['project-cognition', projectId], queryFn: () => getCognition(projectId), enabled: !!projectId, retry: false });
  const overviewQuery = useQuery({ queryKey: ['knowledge-overview', projectId], queryFn: () => getKnowledgeOverview(projectId), enabled: !!projectId, retry: false });
  const profileQuery = useQuery({ queryKey: ['project-profile', projectId], queryFn: () => getProjectProfile(projectId), enabled: !!projectId, retry: false });
  const knowledgeQuery = useQuery({ queryKey: ['project-knowledge', projectId], queryFn: () => getProjectKnowledge(projectId, { limit: 20 }), enabled: !!projectId, retry: false });
  const suggestions = useMemo(() => buildSuggestions(profileQuery.data?.profile_data, knowledgeQuery.data?.items ?? []), [profileQuery.data, knowledgeQuery.data]);

  const addFiles = (files: FileList | File[]) => {
    const next = [...attachments];
    const errs: string[] = [];
    for (const file of Array.from(files)) {
      const lower = file.name.toLowerCase();
      if (!ACCEPTED_EXT.some((ext) => lower.endsWith(ext))) { errs.push(`${file.name} 类型不支持（仅支持 .md / .txt / .pdf）`); continue; }
      if (file.size > MAX_FILE_MB * 1024 * 1024) { errs.push(`${file.name} 超过 ${MAX_FILE_MB}MB 限制`); continue; }
      if (!next.some((f) => f.name === file.name && f.size === file.size)) next.push(file);
    }
    setAttachments(next);
    setErrors((prev) => ({ ...prev, attachment: errs[0] }));
  };

  const validate = () => {
    const next: typeof errors = {};
    if (!projectId.trim()) next.project = '请选择要分析的项目';
    if (!requirementText.trim()) next.requirement = '请填写需求或变更描述';
    else if (requirementText.trim().length < 10) next.requirement = `至少需要 10 个字符，当前 ${requirementText.trim().length} 个`;
    if (projectId && !perm.canWrite && !canCreateAny) next.project = '当前项目角色没有新建分析权限';
    setErrors(next);
    return Object.keys(next).length === 0;
  };

  const handleSubmit = async () => {
    setSubmitError('');
    if (!validate() || submitting) return;
    setSubmitting(true);
    try {
      for (const file of attachments) {
        try {
          await ingestDocument(projectId, file);
        } catch (err) {
          setSubmitError(extractErrorMessage(err, `附件 ${file.name} 上传失败`));
          return;
        }
      }
      const session = await createSession({ project_id: projectId, requirement_text: requirementText.trim(), config: { depth } });
      try {
        await startSession(session.session_id);
        setAttachments([]);
        setRequirementText('');
        navigate(`/sessions/${session.session_id}`);
      } catch (err) {
        try { await cancelSession(session.session_id); } catch { /* ignore */ }
        setSubmitError(extractErrorMessage(err, '启动分析失败，请稍后重试'));
      }
    } catch (err) {
      setSubmitError(extractErrorMessage(err, '创建分析会话失败，请稍后重试'));
    } finally {
      setSubmitting(false);
    }
  };

  const backTo = queriedProjectId ? `/projects/${queriedProjectId}/analysis` : '/dashboard';
  const canSubmit = !submitting;

  if (!canCreateAny && queriedProjectId && !perm.canWrite) {
    return (
      <div className="rr-page rr-page--workspace">
        <PageHeader title="新建分析" back backTo={backTo} backLabel="返回" />
        <div className="rr-panel"><ErrorState title="无权限新建分析" description="当前账号在该项目中没有写权限，请联系项目管理员。" /></div>
      </div>
    );
  }

  return (
    <div className="rr-page rr-page--workspace">
      <PageHeader
        title="新建分析"
        subtitle="描述你准备实施的变更，ReqRadar 会结合项目认知给出有证据的影响分析。"
        back
        backTo={backTo}
        backLabel={queriedProjectId ? '返回项目分析' : '返回工作台'}
      />

      {submitError && <div className="rr-banner error" role="alert"><AlertTriangle size={15} /> {submitError}</div>}

      <div style={{ display: 'grid', gridTemplateColumns: 'minmax(0, 1fr) 320px', gap: 16, alignItems: 'start' }}>
        <div className="rr-panel rr-panel--lg" style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          <FormField label="项目" required error={errors.project} htmlFor="analysis-project">
            {projectsQuery.isLoading ? <Skeleton rows={1} /> : projectsQuery.isError ? (
              <ErrorState compact title="项目列表加载失败" onRetry={() => void projectsQuery.refetch()} />
            ) : (
              <Select
                id="analysis-project"
                showSearch
                optionFilterProp="label"
                placeholder="搜索并选择项目"
                value={projectId || undefined}
                onChange={(value) => { setProjectId(value); setErrors((e) => ({ ...e, project: undefined })); }}
                options={projects.map((p) => ({ value: p.id, label: p.name }))}
                status={errors.project ? 'error' : undefined}
                style={{ width: '100%' }}
                notFoundContent="暂无项目"
              />
            )}
          </FormField>

          <FormField
            label="需求 / 变更描述"
            required
            error={errors.requirement}
            help={`最少 10 字；已输入 ${requirementText.trim().length} 字`}
            htmlFor="analysis-requirement"
          >
            <textarea
              id="analysis-requirement"
              value={requirementText}
              onChange={(e) => { setRequirementText(e.target.value); setErrors((er) => ({ ...er, requirement: undefined })); }}
              placeholder="粘贴需求文档或描述变更目标，例如：医保限价规则需要支持按机构与药品目录分别配置…"
              style={{ width: '100%', minHeight: 180, padding: '10px 12px', fontSize: 'var(--text-base)', lineHeight: 1.6, background: 'var(--color-surface)', border: `1px solid ${errors.requirement ? 'var(--state-error)' : 'var(--color-border)'}`, borderRadius: 'var(--radius-sm)', outline: 'none', color: 'var(--color-text-primary)', resize: 'vertical' }}
              aria-invalid={!!errors.requirement}
            />
          </FormField>

          <div className="rr-field">
            <span className="rr-field-label">分析深度</span>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, minmax(0, 1fr))', gap: 8 }} role="radiogroup" aria-label="分析深度">
              {DEPTH_OPTIONS.map((opt) => {
                const active = depth === opt.value;
                return (
                  <button
                    key={opt.value}
                    type="button"
                    role="radio"
                    aria-checked={active}
                    onClick={() => setDepth(opt.value)}
                    style={{ textAlign: 'left', padding: '10px 12px', borderRadius: 'var(--radius-md)', border: `1px solid ${active ? 'var(--rr-accent)' : 'var(--color-border)'}`, background: active ? 'var(--rr-accent-bg)' : 'var(--color-surface)', cursor: 'pointer', color: 'inherit' }}
                  >
                    <span style={{ display: 'flex', alignItems: 'center', gap: 5, fontSize: 'var(--text-sm)', fontWeight: 600 }}>
                      {active && <CheckCircle2 size={13} style={{ color: 'var(--rr-accent)' }} />}
                      {opt.label}
                      {opt.recommended && <span style={{ fontSize: 'var(--text-xs)', color: 'var(--rr-accent)', fontWeight: 500 }}>推荐</span>}
                    </span>
                    <span className="rr-muted" style={{ display: 'block', marginTop: 4, lineHeight: 1.5 }}>{opt.desc}</span>
                  </button>
                );
              })}
            </div>
          </div>

          <div className="rr-field">
            <span className="rr-field-label">附件（可选）</span>
            <div
              onDragOver={(e) => { e.preventDefault(); setDragActive(true); }}
              onDragLeave={() => setDragActive(false)}
              onDrop={(e) => { e.preventDefault(); setDragActive(false); addFiles(e.dataTransfer.files); }}
              style={{ border: `1px dashed ${dragActive ? 'var(--rr-accent)' : errors.attachment ? 'var(--state-error)' : 'var(--color-border)'}`, borderRadius: 'var(--radius-md)', padding: 12, background: dragActive ? 'var(--rr-accent-bg)' : 'var(--color-bg)', display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}
            >
              <Upload size={16} style={{ color: 'var(--color-text-tertiary)' }} />
              <span className="rr-muted">拖拽文件到此处，或</span>
              <Button variant="secondary" size="sm" icon={<Paperclip size={13} />} onClick={() => fileInputRef.current?.click()}>选择文件</Button>
              <span className="rr-muted">支持 .md / .txt / .pdf，单个不超过 {MAX_FILE_MB}MB</span>
              <input ref={fileInputRef} type="file" accept={ACCEPTED_EXT.join(',')} multiple hidden onChange={(e) => { if (e.target.files) addFiles(e.target.files); e.target.value = ''; }} />
            </div>
            {errors.attachment && <div className="rr-field-error" role="alert">{errors.attachment}</div>}
            {attachments.length > 0 && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 4, marginTop: 4 }}>
                {attachments.map((file) => (
                  <div key={`${file.name}-${file.size}`} style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '6px 8px', border: '1px solid var(--color-border-light)', borderRadius: 'var(--radius-sm)', fontSize: 'var(--text-xs)' }}>
                    <FileText size={13} />
                    <span className="rr-truncate" style={{ flex: 1 }}>{file.name}</span>
                    <span className="rr-muted">{(file.size / 1024).toFixed(0)} KB</span>
                    <button type="button" aria-label={`移除 ${file.name}`} onClick={() => setAttachments((prev) => prev.filter((f) => f !== file))} style={{ border: 'none', background: 'transparent', cursor: 'pointer', color: 'var(--color-text-tertiary)', display: 'inline-flex' }}><X size={13} /></button>
                  </div>
                ))}
              </div>
            )}
          </div>

          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap', paddingTop: 4, borderTop: '1px solid var(--color-divider)' }}>
            <Button variant="ghost" onClick={() => (dirty ? setLeaveOpen(true) : navigate(backTo))}>取消</Button>
            <Button variant="primary" icon={<Sparkles size={15} />} loading={submitting} disabled={!canSubmit} onClick={() => void handleSubmit()}>
              {submitting ? '提交中…' : '提交并开始分析'}
            </Button>
          </div>
        </div>

        <aside style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          <div className="rr-panel">
            <h2 className="rr-card-title" style={{ marginBottom: 10 }}>项目上下文</h2>
            {!projectId ? (
              <div className="rr-muted">选择项目后，这里会展示项目认知覆盖、数据源与待审批知识摘要。</div>
            ) : (
              <>
                <div style={{ fontSize: 'var(--text-sm)', fontWeight: 600, marginBottom: 8 }}>{selectedProject?.name ?? '当前项目'}</div>
                {cognitionQuery.isLoading || overviewQuery.isLoading ? <Skeleton rows={3} /> : (
                  <div className="rr-definition" style={{ gridTemplateColumns: 'minmax(0,1fr) auto' }}>
                    <dt>认知覆盖</dt><dd>{cognitionQuery.data ? `${(cognitionQuery.data.dimensions ?? []).filter((d) => d.status === 'ready').length}/${cognitionQuery.data.dimensions?.length || 7}` : '—'}</dd>
                    <dt>数据源</dt><dd>{cognitionQuery.data ? `${cognitionQuery.data.sources.length} 个` : '—'}</dd>
                    <dt>知识资产</dt><dd>{overviewQuery.data ? `${overviewQuery.data.nodes.total} 条` : '—'}</dd>
                    <dt>待审批</dt><dd>{overviewQuery.data ? `${overviewQuery.data.pending.batches} 批次` : '—'}</dd>
                  </div>
                )}
                {cognitionQuery.data && (cognitionQuery.data.dimensions ?? []).filter((d) => d.status === 'ready').length === 0 && (
                  <div className="rr-banner warning" style={{ marginTop: 10 }}>该项目尚未建立完整认知，分析可能缺少项目上下文。</div>
                )}
                <div style={{ marginTop: 10 }}>
                  <Link to={`/projects/${projectId}/cognition`} style={{ fontSize: 'var(--text-sm)' }}>查看认知概览 →</Link>
                </div>
              </>
            )}
          </div>

          <div className="rr-panel">
            <h2 className="rr-card-title" style={{ marginBottom: 4 }}>推荐关注</h2>
            <p className="rr-muted" style={{ marginBottom: 10 }}>来自项目画像与知识，可点击填入描述。</p>
            {!projectId ? <div className="rr-muted">选择项目后可查看建议。</div> : profileQuery.isLoading || knowledgeQuery.isLoading ? <Skeleton rows={3} /> : suggestions.length === 0 ? <div className="rr-muted">暂无可用建议，可直接填写需求描述。</div> : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                {suggestions.map((s, idx) => (
                  <div key={`${s.type}-${idx}`} style={{ border: '1px solid var(--color-border-light)', borderRadius: 'var(--radius-md)', padding: '8px 10px' }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>
                      {s.icon} <span>{s.type}</span><span>·</span><span>{s.source}</span>
                      <button type="button" className="knowledge-link-btn" style={{ marginLeft: 'auto' }} onClick={() => setRequirementText((prev) => (prev.trim() ? `${prev.trim()}\n${s.fill}` : s.fill))}>填入</button>
                    </div>
                    <div className="rr-clamp-2" style={{ marginTop: 4, fontSize: 'var(--text-sm)', color: 'var(--color-text-primary)' }}>{s.title}</div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </aside>
      </div>

      <ConfirmDialog
        open={leaveOpen}
        title="放弃当前填写内容？"
        description="已填写的需求描述与附件尚未提交，离开后将丢失。"
        confirmText="放弃并离开"
        danger
        onCancel={() => setLeaveOpen(false)}
        onConfirm={() => { setLeaveOpen(false); navigate(backTo); }}
      />
    </div>
  );
}
