import { useEffect, useMemo, useRef, useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Select } from 'antd';
import { AlertTriangle, BookMarked, CheckCircle2, FileText, GitBranch, Paperclip, Sparkles, Upload, X } from 'lucide-react';
import { cancelSession, createSession, startSession } from '@/api/sessions';
import {
  createRequirementTextDraft,
  getProjectProfile,
  getProjectRequirement,
  listProjectRequirements,
  listProjects,
  parseRequirementDocument,
} from '@/api/projects';
import type {
  RequirementDocumentDetail,
  RequirementParsePreview,
  RequirementReleaseRecord,
} from '@/api/projects';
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
import MarkdownContent from '@/components/ui/MarkdownContent';

type AnalysisDepth = 'quick' | 'standard' | 'deep';
type SourceMode = 'upload' | 'text';
type ExistingMode = 'current' | 'update';

const DEPTH_OPTIONS: Array<{ value: AnalysisDepth; label: string; desc: string; recommended?: boolean }> = [
  { value: 'quick', label: '快速扫描', desc: '快速识别主要影响面，适合确认方向与初步排查。' },
  { value: 'standard', label: '标准分析', desc: '约 3–8 分钟，覆盖 7 个维度并检索项目知识与代码关联。', recommended: true },
  { value: 'deep', label: '深度分析', desc: '更充分的多轮推理与证据验证，耗时更长。' },
];

const ACCEPT_ATTR = '.md,.markdown,.txt,.pdf,.docx,.pptx,.xlsx,.html,.htm';
const ACCEPTED_EXT = ['.md', '.markdown', '.txt', '.pdf', '.docx', '.pptx', '.xlsx', '.html', '.htm'];
const MAX_FILE_MB = 20;
const PRIORITIES = ['P0', 'P1', 'P2', 'P3'];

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

function validateFile(file: File): string | null {
  const lower = file.name.toLowerCase();
  if (!ACCEPTED_EXT.some((ext) => lower.endsWith(ext))) {
    return `${file.name} 类型不支持（支持 ${ACCEPTED_EXT.join(' / ')}）`;
  }
  if (file.size > MAX_FILE_MB * 1024 * 1024) return `${file.name} 超过 ${MAX_FILE_MB}MB 限制`;
  return null;
}

export default function AnalysisCreatePage() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const { user } = useAuth();
  const queriedProjectId = searchParams.get('projectId') ?? '';
  const [projectId, setProjectId] = useState(queriedProjectId);
  const [requirementTitle, setRequirementTitle] = useState('');
  const [sourceMode, setSourceMode] = useState<SourceMode>('upload');
  const [requirementText, setRequirementText] = useState('');
  const [analysisFocus, setAnalysisFocus] = useState('');
  const [mainFile, setMainFile] = useState<File | null>(null);
  const [mainParse, setMainParse] = useState<RequirementParsePreview | null>(null);
  const [parsingMain, setParsingMain] = useState(false);
  const [priority, setPriority] = useState('P2');
  const [moduleName, setModuleName] = useState('');
  const [acceptanceCriteria, setAcceptanceCriteria] = useState('');
  const [existingDocId, setExistingDocId] = useState<number | null>(null);
  const [existingMode, setExistingMode] = useState<ExistingMode>('current');
  const [existingDetail, setExistingDetail] = useState<RequirementDocumentDetail | null>(null);
  const [depth, setDepth] = useState<AnalysisDepth>('standard');
  const [attachments, setAttachments] = useState<File[]>([]);
  const [errors, setErrors] = useState<{ project?: string; requirement?: string; attachment?: string; title?: string }>({});
  const [submitError, setSubmitError] = useState('');
  const [leaveOpen, setLeaveOpen] = useState(false);
  const [dragActive, setDragActive] = useState(false);
  const [attachmentDragActive, setAttachmentDragActive] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const attachmentInputRef = useRef<HTMLInputElement>(null);
  const dirty = Boolean(
    projectId || requirementTitle.trim() || requirementText.trim() || analysisFocus.trim() || attachments.length || mainFile,
  );

  const projectsQuery = useQuery({ queryKey: ['projects'], queryFn: () => listProjects({ limit: 100 }), retry: false });
  const projects = useMemo(() => projectsQuery.data?.items ?? [], [projectsQuery.data]);
  const selectedProject = projects.find((p) => p.id === projectId);
  const perm = getProjectCapabilities(user, projectId);
  const canCreateAny = Boolean(user?.is_superuser) || String(user?.role).toLowerCase() === 'admin' || hasAnyProjectWrite(user);

  const requirementsQuery = useQuery({
    queryKey: ['project-requirements', projectId],
    queryFn: () => listProjectRequirements(projectId),
    enabled: !!projectId,
    retry: false,
  });
  const requirementOptions = useMemo(() => {
    const items = requirementsQuery.data?.items ?? [];
    return items.map((item) => ({
      value: item.id,
      label: `${item.title || '未命名需求'} · ${item.release_code || '草稿'}${item.latest_version ? ` v${item.latest_version}` : ''}`,
    }));
  }, [requirementsQuery.data]);

  useEffect(() => {
    if (!existingDocId || !projectId) {
      setExistingDetail(null);
      return;
    }
    let cancelled = false;
    void getProjectRequirement(projectId, existingDocId)
      .then((detail) => {
        if (cancelled) return;
        setExistingDetail(detail);
      })
      .catch(() => { if (!cancelled) setExistingDetail(null); });
    return () => { cancelled = true; };
  }, [existingDocId, projectId]);

  useEffect(() => {
    if (!existingDocId || !existingDetail) return;
    const latest = existingDetail.latest_release;
    setRequirementTitle(latest?.title || existingDetail.title || '');
    setRequirementText(latest?.content || existingDetail.content || '');
    setPriority(String(latest?.context_json?.priority || 'P2'));
    setModuleName(String(latest?.context_json?.module || ''));
    setAcceptanceCriteria(String(latest?.context_json?.acceptance_criteria || ''));
    setMainParse(null);
    setMainFile(null);
  }, [existingDocId, existingDetail]);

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

  const latestBaseline: RequirementReleaseRecord | null = existingDetail?.latest_release ?? null;
  const isExistingCurrentMode = Boolean(existingDocId && existingMode === 'current');

  const parseMainFile = async (file: File) => {
    if (!projectId) {
      setErrors((prev) => ({ ...prev, project: '请选择要分析的项目' }));
      return;
    }
    const fileError = validateFile(file);
    if (fileError) {
      setErrors((prev) => ({ ...prev, requirement: fileError }));
      return;
    }
    setParsingMain(true);
    setSubmitError('');
    setErrors((prev) => ({ ...prev, requirement: undefined, title: undefined }));
    try {
      const parsed = await parseRequirementDocument(projectId, file, {
        role: 'requirement',
        requirementDocumentId:
          existingDocId && existingMode === 'update' ? existingDocId : undefined,
        title: requirementTitle.trim() || undefined,
      });
      setMainFile(file);
      setMainParse(parsed);
      if (parsed.title) setRequirementTitle(parsed.title);
      setRequirementText(parsed.markdown_text || parsed.markdown_preview || '');
    } catch (err) {
      setMainFile(null);
      setMainParse(null);
      setErrors((prev) => ({ ...prev, requirement: extractErrorMessage(err, '需求文档解析失败') }));
    } finally {
      setParsingMain(false);
    }
  };

  const addAttachments = (files: FileList | File[]) => {
    const next = [...attachments];
    const errs: string[] = [];
    for (const file of Array.from(files)) {
      const err = validateFile(file);
      if (err) { errs.push(err); continue; }
      if (!next.some((f) => f.name === file.name && f.size === file.size)) next.push(file);
    }
    setAttachments(next);
    setErrors((prev) => ({ ...prev, attachment: errs[0] }));
  };

  const validate = () => {
    const next: typeof errors = {};
    if (!projectId.trim()) next.project = '请选择要分析的项目';
    if (projectId && !perm.canWrite && !canCreateAny) next.project = '当前项目角色没有新建分析权限';
    if (isExistingCurrentMode) {
      if (!latestBaseline) next.requirement = '该需求尚未发布可分析版本，请先选择更新需求内容';
      else if (!requirementTitle.trim()) next.requirement = '需求标题不能为空';
    } else if (sourceMode === 'upload') {
      if (!mainFile) next.requirement = '请上传主需求文档';
      else if (parsingMain) next.requirement = '主需求文档正在解析，请稍候';
      else if (!mainParse || !mainParse.requirement_document_id) next.requirement = '主需求文档尚未解析成功';
      if (!requirementTitle.trim()) next.title = '请填写需求标题';
    } else {
      if (!requirementTitle.trim()) next.title = '请填写需求标题';
      if (!requirementText.trim()) next.requirement = '请填写原始需求正文';
      else if (requirementText.trim().length < 10) next.requirement = `原始需求正文至少需要 10 个字符，当前 ${requirementText.trim().length} 个`;
    }
    setErrors(next);
    return Object.keys(next).length === 0;
  };

  const handleSubmit = async () => {
    setSubmitError('');
    if (!validate() || submitting) return;
    setSubmitting(true);
    try {
      let docId: number | undefined = existingDocId ?? undefined;
      let finalText = requirementText.trim();
      let finalTitle = requirementTitle.trim();
      const mainRawIds: string[] = [];
      const attachmentRawIds: string[] = [];
      const attachmentWarnings: string[] = [];
      if (existingDocId && existingDetail?.source_files?.length && !(sourceMode === 'upload' && mainParse)) {
        for (const item of existingDetail.source_files) {
          const rawId = typeof item?.raw_context_id === 'string' ? item.raw_context_id : '';
          if (rawId) mainRawIds.push(rawId);
        }
      }

      for (const file of attachments) {
        try {
          const parsed = await parseRequirementDocument(projectId, file, { role: 'attachment' });
          if (parsed.raw_context_id) attachmentRawIds.push(parsed.raw_context_id);
          if (parsed.warnings?.length) attachmentWarnings.push(...parsed.warnings);
        } catch (err) {
          setSubmitError(extractErrorMessage(err, `附件 ${file.name} 上传解析失败`));
          return;
        }
      }

      if (isExistingCurrentMode) {
        if (!latestBaseline) {
          setSubmitError('该需求尚未发布可分析版本');
          return;
        }
        docId = existingDocId ?? undefined;
        finalText = latestBaseline.content;
        finalTitle = latestBaseline.title || finalTitle;
      } else if (sourceMode === 'upload') {
        if (!mainParse?.requirement_document_id) {
          setSubmitError('主需求文档尚未解析成功');
          return;
        }
        docId = mainParse.requirement_document_id;
        finalText = mainParse.markdown_text || requirementText.trim();
        finalTitle = requirementTitle.trim() || mainParse.title;
        if (mainParse.raw_context_id) mainRawIds.push(mainParse.raw_context_id);
      } else {
        if (!finalTitle) {
          setSubmitError('需求标题不能为空');
          return;
        }
        if (finalText.length < 10) {
          setSubmitError('原始需求正文至少需要 10 个字符');
          return;
        }
        const draft = await createRequirementTextDraft(projectId, {
          title: finalTitle,
          content: finalText,
          requirement_document_id: existingDocId ?? undefined,
        });
        docId = draft.requirement_document_id;
        finalText = draft.markdown_text || finalText;
      }

      const draftSourceFiles = (!isExistingCurrentMode && sourceMode === 'text')
        ? []
        : (Array.isArray(mainParse?.document?.source_files)
          ? mainParse?.document?.source_files
          : existingDetail?.source_files ?? []);
      const baseReleaseId = existingDocId ? (latestBaseline?.id ?? null) : null;
      const config: Record<string, unknown> = {
        depth,
        requirement_document_id: docId,
        requirement_raw_context_ids: mainRawIds,
        raw_context_ids: [...mainRawIds, ...attachmentRawIds],
        analysis_focus: analysisFocus.trim(),
        base_release_id: baseReleaseId,
        existing_requirement_mode: existingDocId ? (isExistingCurrentMode ? 'current' : 'update') : 'new',
        requirement_draft: {
          title: finalTitle,
          content: finalText,
          source_files: draftSourceFiles,
          priority,
          module: moduleName.trim(),
          acceptance_criteria: acceptanceCriteria.trim(),
          analysis_summary: '',
        },
        attachment_warnings: attachmentWarnings,
      };
      const session = await createSession({
        project_id: projectId,
        requirement_text: finalText,
        config,
      });
      try {
        await startSession(session.session_id);
        setAttachments([]);
        setRequirementText('');
        setRequirementTitle('');
        setAnalysisFocus('');
        setMainFile(null);
        setMainParse(null);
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
  const canSubmit = !submitting && !parsingMain;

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
        subtitle="录入原始需求并发起分析；发布时将把原始需求正式落为 Requirement 节点。"
        back
        backTo={backTo}
        backLabel={queriedProjectId ? '返回项目分析' : '返回工作台'}
      />

      <div style={{ display: 'grid', gridTemplateColumns: 'minmax(0, 1fr) 320px', gap: 16, alignItems: 'start' }}>
        <div className="rr-panel rr-panel--lg" style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          {submitError && <div className="rr-banner error" role="alert"><AlertTriangle size={15} /> {submitError}</div>}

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
                onChange={(value) => {
                  setProjectId(value);
                  setExistingDocId(null);
                  setExistingDetail(null);
                  setMainParse(null);
                  setMainFile(null);
                  setErrors((e) => ({ ...e, project: undefined }));
                }}
                options={projects.map((p) => ({ value: p.id, label: p.name }))}
                status={errors.project ? 'error' : undefined}
                style={{ width: '100%' }}
                notFoundContent="暂无项目"
              />
            )}
          </FormField>

          <FormField label="关联已有需求（可选）" help="选择已有需求可仅分析当前版本，或更新需求内容后分析；不选则为新需求">
            <Select
              allowClear
              showSearch
              optionFilterProp="label"
              placeholder="新建需求"
              disabled={!projectId || requirementsQuery.isLoading}
              value={existingDocId ?? undefined}
              onChange={(value) => {
                const id = value == null ? null : Number(value);
                setExistingDocId(id);
                setExistingMode('current');
                setMainParse(null);
                setMainFile(null);
                if (id == null) {
                  setExistingDetail(null);
                  setRequirementTitle('');
                  setRequirementText('');
                }
              }}
              options={requirementOptions}
              style={{ width: '100%' }}
              notFoundContent={requirementsQuery.isLoading ? '加载中…' : '暂无已有需求'}
            />
          </FormField>

          {existingDocId && (
            <div className="rr-panel" style={{ background: 'var(--color-bg)', padding: 12 }}>
              <div className="rr-field-label" style={{ marginBottom: 8 }}>已有需求分析方式</div>
              <div role="radiogroup" aria-label="已有需求分析方式" style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 'var(--text-sm)' }}>
                  <input type="radio" name="existing-mode" checked={existingMode === 'current'} onChange={() => { setExistingMode('current'); setMainParse(null); }} />
                  仅分析当前已发布版本 {latestBaseline ? `v${latestBaseline.version}` : '（暂无已发布版本）'}
                </label>
                <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 'var(--text-sm)' }}>
                  <input type="radio" name="existing-mode" checked={existingMode === 'update'} onChange={() => setExistingMode('update')} />
                  更新需求内容后分析（不发布不影响现有 Requirement 节点）
                </label>
              </div>
              {existingDetail?.latest_release && (
                <div className="rr-muted" style={{ marginTop: 8, fontSize: 'var(--text-xs)' }}>
                  当前最新发布：{existingDetail.latest_release.release_code} · v{existingDetail.latest_release.version}
                </div>
              )}
            </div>
          )}

          <FormField label="需求标题" required error={errors.title} htmlFor="analysis-title">
            <input
              id="analysis-title"
              className="knowledge-input"
              value={requirementTitle}
              onChange={(e) => { setRequirementTitle(e.target.value); setErrors((er) => ({ ...er, title: undefined })); }}
              placeholder="例如：医保限价规则按机构与药品目录配置"
              aria-invalid={!!errors.title}
            />
          </FormField>

          {!isExistingCurrentMode && (
            <>
              <div className="rr-field">
                <span className="rr-field-label">主需求来源（二选一）</span>
                <div role="radiogroup" aria-label="主需求来源" style={{ display: 'inline-flex', gap: 6, padding: 3, border: '1px solid var(--color-border)', borderRadius: 8, marginTop: 4 }}>
                  <button
                    type="button"
                    role="radio"
                    aria-checked={sourceMode === 'upload'}
                    onClick={() => { setSourceMode('upload'); setErrors((er) => ({ ...er, requirement: undefined })); }}
                    style={{ padding: '6px 12px', border: 'none', borderRadius: 6, cursor: 'pointer', background: sourceMode === 'upload' ? 'var(--rr-accent-bg)' : 'transparent', color: sourceMode === 'upload' ? 'var(--rr-accent)' : 'inherit', fontWeight: sourceMode === 'upload' ? 600 : 400 }}
                  >
                    上传主需求文档
                  </button>
                  <button
                    type="button"
                    role="radio"
                    aria-checked={sourceMode === 'text'}
                    onClick={() => { setSourceMode('text'); setErrors((er) => ({ ...er, requirement: undefined })); }}
                    style={{ padding: '6px 12px', border: 'none', borderRadius: 6, cursor: 'pointer', background: sourceMode === 'text' ? 'var(--rr-accent-bg)' : 'transparent', color: sourceMode === 'text' ? 'var(--rr-accent)' : 'inherit', fontWeight: sourceMode === 'text' ? 600 : 400 }}
                  >
                    直接填写需求正文
                  </button>
                </div>
              </div>

              {sourceMode === 'upload' ? (
                <div className="rr-field">
                  <span className="rr-field-label">主需求文档 *</span>
                  <div
                    onDragOver={(e) => { e.preventDefault(); setDragActive(true); }}
                    onDragLeave={() => setDragActive(false)}
                    onDrop={(e) => { e.preventDefault(); setDragActive(false); const file = e.dataTransfer.files?.[0]; if (file) void parseMainFile(file); }}
                    style={{ border: `1px dashed ${dragActive ? 'var(--rr-accent)' : errors.requirement ? 'var(--state-error)' : 'var(--color-border)'}`, borderRadius: 'var(--radius-md)', padding: 12, background: dragActive ? 'var(--rr-accent-bg)' : 'var(--color-bg)', display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}
                  >
                    <Upload size={16} style={{ color: 'var(--color-text-tertiary)' }} />
                    <span className="rr-muted">拖拽一个主需求文档到此处，或</span>
                    <Button variant="secondary" size="sm" icon={<Paperclip size={13} />} loading={parsingMain} onClick={() => fileInputRef.current?.click()}>选择文件</Button>
                    <span className="rr-muted">支持 {ACCEPT_ATTR}，单个不超过 {MAX_FILE_MB}MB</span>
                    <input
                      ref={fileInputRef}
                      type="file"
                      accept={ACCEPT_ATTR}
                      hidden
                      onChange={(e) => { const file = e.target.files?.[0]; if (file) void parseMainFile(file); e.target.value = ''; }}
                    />
                  </div>
                  {errors.requirement && <div className="rr-field-error" role="alert">{errors.requirement}</div>}
                  {mainFile && (
                    <div className="rr-muted" style={{ marginTop: 6, fontSize: 'var(--text-xs)' }}>
                      已选择：{mainFile.name}{mainParse ? ` · 解析完成：${mainParse.chunk_count ?? 0} chunks / ${mainParse.section_count ?? 0} 章节 / ${mainParse.assets?.length ?? 0} 张图片` : ' · 解析中…'}
                    </div>
                  )}
                  {mainParse && (
                    <div className="rr-panel" style={{ marginTop: 8, padding: 10, background: 'var(--color-bg)' }}>
                      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', fontSize: 'var(--text-xs)', marginBottom: 6 }}>
                        <span>标题：<strong>{mainParse.title}</strong></span>
                        <span>转换器：{mainParse.converter || 'markitdown'}</span>
                        {mainParse.assets?.length ? <span>图片：{mainParse.assets.length} 张</span> : null}
                      </div>
                      {mainParse.warnings?.length ? (
                        <div className="rr-banner warning" style={{ marginBottom: 6, fontSize: 'var(--text-xs)' }}>解析提示：{mainParse.warnings.join('；')}</div>
                      ) : null}
                      <div style={{ maxHeight: 180, overflow: 'auto', fontSize: 'var(--text-xs)', lineHeight: 1.5 }}>
                        <MarkdownContent content={mainParse.markdown_text || mainParse.markdown_preview} projectId={projectId} />
                      </div>
                      {mainParse.assets?.length ? (
                        <div className="rr-chip-row" style={{ marginTop: 6 }}>
                          {mainParse.assets.slice(0, 8).map((asset) => (
                            <span key={asset.asset_id} className="rr-muted" style={{ fontSize: 'var(--text-xs)' }}>
                              图片资产 {asset.asset_id.slice(0, 8)}…
                            </span>
                          ))}
                        </div>
                      ) : null}
                    </div>
                  )}
                </div>
              ) : (
                <FormField label="原始需求正文" required error={errors.requirement} help={`至少 10 字；已输入 ${requirementText.trim().length} 字`} htmlFor="analysis-requirement">
                  <textarea
                    id="analysis-requirement"
                    value={requirementText}
                    onChange={(e) => { setRequirementText(e.target.value); setErrors((er) => ({ ...er, requirement: undefined })); }}
                    placeholder="粘贴原始需求正文（Markdown / 纯文本），例如：医保限价规则需要支持按机构与药品目录分别配置…"
                    style={{ width: '100%', minHeight: 180, padding: '10px 12px', fontSize: 'var(--text-base)', lineHeight: 1.6, background: 'var(--color-surface)', border: `1px solid ${errors.requirement ? 'var(--state-error)' : 'var(--color-border)'}`, borderRadius: 'var(--radius-sm)', outline: 'none', color: 'var(--color-text-primary)', resize: 'vertical' }}
                    aria-invalid={!!errors.requirement}
                  />
                </FormField>
              )}
            </>
          )}

          {isExistingCurrentMode && (
            <div className="rr-panel" style={{ background: 'var(--color-bg)', padding: 10 }}>
              <div className="rr-muted" style={{ fontSize: 'var(--text-xs)', marginBottom: 6 }}>当前已发布版本原始需求（仅分析，不修改需求内容）</div>
              {latestBaseline ? (
                <pre style={{ whiteSpace: 'pre-wrap', maxHeight: 220, overflow: 'auto', fontSize: 'var(--text-xs)', lineHeight: 1.5, margin: 0 }}>{latestBaseline.content}</pre>
              ) : (
                <div className="rr-banner warning">该需求尚未发布版本，请切换为“更新需求内容后分析”。</div>
              )}
            </div>
          )}

          <FormField label="分析重点 / 变更说明（可选）" help="只作为分析指令，不进入需求正文" htmlFor="analysis-focus">
            <textarea
              id="analysis-focus"
              className="knowledge-input"
              value={analysisFocus}
              onChange={(e) => setAnalysisFocus(e.target.value)}
              placeholder="例如：重点评估退费、医保结算影响；不涉及报表模块"
              style={{ minHeight: 76, padding: '8px 10px', resize: 'vertical' }}
            />
          </FormField>

          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, minmax(0, 1fr))', gap: 10 }}>
            <FormField label="优先级" htmlFor="analysis-priority">
              <select id="analysis-priority" className="knowledge-select" value={priority} onChange={(e) => setPriority(e.target.value)}>
                {PRIORITIES.map((p) => <option key={p} value={p}>{p}</option>)}
              </select>
            </FormField>
            <FormField label="业务模块" htmlFor="analysis-module">
              <input id="analysis-module" className="knowledge-input" value={moduleName} onChange={(e) => setModuleName(e.target.value)} placeholder="如：医保服务" />
            </FormField>
            <FormField label="验收标准（可选）" htmlFor="analysis-acceptance">
              <input id="analysis-acceptance" className="knowledge-input" value={acceptanceCriteria} onChange={(e) => setAcceptanceCriteria(e.target.value)} placeholder="可选" />
            </FormField>
          </div>

          <div className="rr-field">
            <span className="rr-field-label">补充材料（可选，可多个）</span>
            <div
              onDragOver={(e) => { e.preventDefault(); setAttachmentDragActive(true); }}
              onDragLeave={() => setAttachmentDragActive(false)}
              onDrop={(e) => { e.preventDefault(); setAttachmentDragActive(false); addAttachments(e.dataTransfer.files); }}
              style={{ border: `1px dashed ${attachmentDragActive ? 'var(--rr-accent)' : errors.attachment ? 'var(--state-error)' : 'var(--color-border)'}`, borderRadius: 'var(--radius-md)', padding: 12, background: attachmentDragActive ? 'var(--rr-accent-bg)' : 'var(--color-bg)', display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap', marginTop: 4 }}
            >
              <Upload size={16} style={{ color: 'var(--color-text-tertiary)' }} />
              <span className="rr-muted">拖拽文件到此处，或</span>
              <Button variant="secondary" size="sm" icon={<Paperclip size={13} />} onClick={() => attachmentInputRef.current?.click()}>选择文件</Button>
              <span className="rr-muted">仅作为分析证据，不进入需求正文；支持 {ACCEPT_ATTR}，单个不超过 {MAX_FILE_MB}MB</span>
              <input ref={attachmentInputRef} type="file" accept={ACCEPT_ATTR} multiple hidden onChange={(e) => { if (e.target.files) addAttachments(e.target.files); e.target.value = ''; }} />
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
            <p className="rr-muted" style={{ marginBottom: 10 }}>来自项目画像与知识，可点击填入分析重点。</p>
            {!projectId ? <div className="rr-muted">选择项目后可查看建议。</div> : profileQuery.isLoading || knowledgeQuery.isLoading ? <Skeleton rows={3} /> : suggestions.length === 0 ? <div className="rr-muted">暂无可用建议，可直接填写原始需求。</div> : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                {suggestions.map((s, idx) => (
                  <div key={`${s.type}-${idx}`} style={{ border: '1px solid var(--color-border-light)', borderRadius: 'var(--radius-md)', padding: '8px 10px' }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>
                      {s.icon} <span>{s.type}</span><span>·</span><span>{s.source}</span>
                      <button type="button" className="knowledge-link-btn" style={{ marginLeft: 'auto' }} onClick={() => setAnalysisFocus((prev) => (prev.trim() ? `${prev.trim()}\n${s.fill}` : s.fill))}>填入</button>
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
        description="已填写的需求内容与附件尚未提交，离开后将丢失。"
        confirmText="放弃并离开"
        danger
        onCancel={() => setLeaveOpen(false)}
        onConfirm={() => { setLeaveOpen(false); navigate(backTo); }}
      />
    </div>
  );
}
