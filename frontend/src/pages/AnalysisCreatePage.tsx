import { useEffect, useMemo, useRef, useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Select, message } from 'antd';
import { AlertTriangle, BookMarked, CheckCircle2, FileText, GitBranch, Paperclip, Sparkles, Upload, X } from 'lucide-react';
import { cancelSession, createSession, startSession } from '@/api/sessions';
import {
  createRequirementTextDraft,
  getProjectProfile,
  getProjectRequirement,
  getRequirementReleaseChunks,
  listProjectRequirements,
  listProjects,
  parseRequirementDocument,
} from '@/api/projects';
import type {
  RequirementDocumentDetail,
  RequirementParsePreview,
  RequirementReleaseChunk,
  RequirementReleaseRecord,
} from '@/api/projects';
import { getCognition } from '@/api/cognition';
import { getKnowledgeOverview, getProjectKnowledge } from '@/api/knowledge';
import type { KnowledgeEntry } from '@/types';
import { extractErrorMessage } from '@/utils/errors';
import { hasAnyProjectWrite, getProjectCapabilities } from '@/utils/projectCapabilities';
import { useAuth } from '@/context/AuthContext';
import { analysisPaths } from '@/utils/analysisContext';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';
import FormField from '@/components/ui/FormField';
import ConfirmDialog from '@/components/ui/ConfirmDialog';
import ErrorState from '@/components/ui/ErrorState';
import Skeleton from '@/components/ui/Skeleton';
import MarkdownContent from '@/components/ui/MarkdownContent';

type AnalysisDepth = 'quick' | 'standard' | 'deep';
type SourceMode = 'upload' | 'text';

const DEPTH_OPTIONS: Array<{ value: AnalysisDepth; label: string; desc: string; recommended?: boolean }> = [
  { value: 'quick', label: '快速扫描', desc: '快速识别主要影响面，适合确认方向与初步排查。' },
  { value: 'standard', label: '标准分析', desc: '检索项目知识与代码关联，生成完整报告并执行质量门禁。', recommended: true },
  { value: 'deep', label: '深度分析', desc: '更充分的多轮推理与证据验证，耗时更长。' },
];

const ACCEPT_ATTR = '.md,.markdown,.txt,.pdf,.docx,.pptx,.xlsx,.html,.htm';
const ACCEPTED_EXT = ['.md', '.markdown', '.txt', '.pdf', '.docx', '.pptx', '.xlsx', '.html', '.htm'];
const MAX_FILE_MB = 20;

interface Suggestion {
  icon: React.ReactNode;
  type: string;
  title: string;
  source: string;
  fill: string;
}

interface PublishedInput {
  documentId: number;
  title: string;
  releaseCode: string | null;
  releases: RequirementReleaseRecord[];
  releaseId?: number;
  chunks: RequirementReleaseChunk[];
  selectedPositions: number[];
  loadingChunks: boolean;
  chunkError: string;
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

function composeRequirementText(inputs: Array<Record<string, unknown>>): string {
  const sections: string[] = [];
  for (const input of inputs) {
    if (input.kind === 'published') {
      const header = `## 需求来源：${String(input.title || '未命名需求')}（${String(input.release_code || '')} v${String(input.version || '')}）`;
      const chunks = Array.isArray(input.selected_chunks) ? (input.selected_chunks as RequirementReleaseChunk[]) : [];
      const lines = [header];
      for (const chunk of [...chunks].sort((a, b) => a.position - b.position)) {
        if (chunk.section_path) lines.push(`### ${chunk.section_path}`);
        lines.push(chunk.content);
      }
      sections.push(lines.join('\n\n'));
    } else if (input.kind === 'draft') {
      sections.push(`## 新需求草稿：${String(input.title || '新需求')}\n\n${String(input.content || '')}`);
    }
  }
  return sections.join('\n\n');
}

export default function AnalysisCreatePage() {
  const navigate = useNavigate();
  const paths = analysisPaths;
  const [searchParams] = useSearchParams();
  const { user } = useAuth();
  const queriedProjectId = searchParams.get('projectId') ?? '';
  const sourceSessionId = searchParams.get('sourceSessionId') ?? '';
  const sourceArtifactRevisionId = searchParams.get('sourceArtifactRevisionId') ?? '';
  const presetRequirementDocumentId = searchParams.get('requirementDocumentId') ?? '';
  const [selectedProjectId, setSelectedProjectId] = useState(queriedProjectId);
  const projectId = selectedProjectId;
  const setProjectId = setSelectedProjectId;
  const [publishedInputs, setPublishedInputs] = useState<PublishedInput[]>([]);
  const [requirementTitle, setRequirementTitle] = useState('');
  const [sourceMode, setSourceMode] = useState<SourceMode>('upload');
  const [requirementText, setRequirementText] = useState('');
  const [savedDraftId, setSavedDraftId] = useState<number | null>(null);
  const [savingDraft, setSavingDraft] = useState(false);
  const [analysisFocus, setAnalysisFocus] = useState('');
  const [mainFile, setMainFile] = useState<File | null>(null);
  const [mainParse, setMainParse] = useState<RequirementParsePreview | null>(null);
  const [parsingMain, setParsingMain] = useState(false);
  const [depth, setDepth] = useState<AnalysisDepth>('standard');
  const [attachments, setAttachments] = useState<File[]>([]);
  const [errors, setErrors] = useState<{ project?: string; requirement?: string; attachment?: string; title?: string; inputs?: string }>({});
  const [submitError, setSubmitError] = useState('');
  const [leaveOpen, setLeaveOpen] = useState(false);
  const [dragActive, setDragActive] = useState(false);
  const [attachmentDragActive, setAttachmentDragActive] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const attachmentInputRef = useRef<HTMLInputElement>(null);
  const dirty = Boolean(
    projectId || publishedInputs.length || requirementTitle.trim() || requirementText.trim() || savedDraftId || analysisFocus.trim() || attachments.length || mainFile,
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
  const publishedRequirementOptions = useMemo(() => {
    const added = new Set(publishedInputs.map((item) => item.documentId));
    return (requirementsQuery.data?.items ?? [])
      .filter((item) => item.latest_release_id && !added.has(item.id))
      .map((item) => ({
        value: item.id,
        label: `${item.title || '未命名需求'} · ${item.release_code || '草稿'}${item.latest_version ? ` v${item.latest_version}` : ''}`,
      }));
  }, [requirementsQuery.data, publishedInputs]);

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

  const addPublishedRequirement = async (docId: number) => {
    if (!projectId || publishedInputs.some((item) => item.documentId === docId)) return;
    try {
      const detail: RequirementDocumentDetail = await getProjectRequirement(projectId, docId);
      const releases = (detail.releases ?? []).filter((rel) => rel.status === 'published');
      const latestRelease = [...releases].sort((a, b) => Number(b.version ?? 0) - Number(a.version ?? 0))[0];
      let chunks: RequirementReleaseChunk[] = [];
      let chunkError = '';
      if (latestRelease) {
        try {
          const res = await getRequirementReleaseChunks(projectId, detail.id, latestRelease.id);
          chunks = res.chunks;
        } catch (err) {
          chunkError = extractErrorMessage(err, '加载内容片段失败');
        }
      }
      setPublishedInputs((prev) => [
        ...prev,
        {
          documentId: detail.id,
          title: detail.title || '未命名需求',
          releaseCode: detail.release_code,
          releases,
          releaseId: latestRelease?.id,
          chunks,
          selectedPositions: [],
          loadingChunks: false,
          chunkError,
        },
      ]);
    } catch (err) {
      setErrors((prev) => ({ ...prev, inputs: extractErrorMessage(err, '加载需求版本失败') }));
    }
  };

  const presetRequirementAppliedRef = useRef(false);
  useEffect(() => {
    if (!projectId || !presetRequirementDocumentId || presetRequirementAppliedRef.current) return;
    const docId = Number(presetRequirementDocumentId);
    if (!Number.isFinite(docId) || docId <= 0) return;
    const items = requirementsQuery.data?.items ?? [];
    if (!items.some((item) => item.id === docId && item.latest_release_id)) return;
    presetRequirementAppliedRef.current = true;
    void addPublishedRequirement(docId);
  }, [projectId, presetRequirementDocumentId, requirementsQuery.data, addPublishedRequirement]);

  const loadChunks = async (docId: number, releaseId: number) => {
    setPublishedInputs((prev) =>
      prev.map((item) =>
        item.documentId === docId
          ? { ...item, releaseId, chunks: [], selectedPositions: [], loadingChunks: true, chunkError: '' }
          : item,
      ),
    );
    try {
      const res = await getRequirementReleaseChunks(projectId, docId, releaseId);
      setPublishedInputs((prev) =>
        prev.map((item) =>
          item.documentId === docId && item.releaseId === releaseId
            ? { ...item, chunks: res.chunks, loadingChunks: false }
            : item,
        ),
      );
    } catch (err) {
      setPublishedInputs((prev) =>
        prev.map((item) =>
          item.documentId === docId && item.releaseId === releaseId
            ? { ...item, chunks: [], loadingChunks: false, chunkError: extractErrorMessage(err, '加载内容片段失败') }
            : item,
        ),
      );
    }
  };

  const toggleChunk = (docId: number, position: number, checked: boolean) => {
    setPublishedInputs((prev) =>
      prev.map((item) => {
        if (item.documentId !== docId) return item;
        const next = new Set(item.selectedPositions);
        if (checked) next.add(position); else next.delete(position);
        return { ...item, selectedPositions: Array.from(next) };
      }),
    );
  };

  const toggleAllChunks = (docId: number, checked: boolean) => {
    setPublishedInputs((prev) =>
      prev.map((item) =>
        item.documentId === docId
          ? { ...item, selectedPositions: checked ? item.chunks.map((chunk) => chunk.position) : [] }
          : item,
      ),
    );
  };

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
        title: requirementTitle.trim() || undefined,
      });
      setMainFile(file);
      setMainParse(parsed);
      setSavedDraftId(parsed.requirement_document_id ?? null);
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

  const hasNewRequirement = sourceMode === 'upload' ? Boolean(mainFile || mainParse) : Boolean(requirementTitle.trim() || requirementText.trim());

  const saveTextDraft = async () => {
    if (!projectId) {
      setErrors((prev) => ({ ...prev, project: '请选择要分析的项目' }));
      return null;
    }
    if (!requirementTitle.trim()) {
      setErrors((prev) => ({ ...prev, title: '请填写需求标题' }));
      return null;
    }
    if (requirementText.trim().length < 10) {
      setErrors((prev) => ({ ...prev, requirement: '原始需求正文至少需要 10 个字符' }));
      return null;
    }
    setSavingDraft(true);
    try {
      const draft = await createRequirementTextDraft(projectId, {
        title: requirementTitle.trim(),
        content: requirementText.trim(),
        requirement_document_id: savedDraftId ?? undefined,
      });
      setSavedDraftId(draft.requirement_document_id);
      if (draft.markdown_text) setRequirementText(draft.markdown_text);
      return draft;
    } catch (err) {
      setSubmitError(extractErrorMessage(err, '保存需求草稿失败'));
      return null;
    } finally {
      setSavingDraft(false);
    }
  };

  const handleSaveDraftClick = async () => {
    const draft = await saveTextDraft();
    if (draft) message.success('需求草稿已保存，可在需求库编辑并发布');
  };

  const validate = () => {
    const next: typeof errors = {};
    if (!projectId.trim()) next.project = '请选择要分析的项目';
    if (projectId && !perm.canWrite && !canCreateAny) next.project = '当前项目角色没有新建分析权限';
    if (publishedInputs.length === 0 && !hasNewRequirement) {
      next.inputs = '请至少选择一个已发布需求的内容片段或录入一份新需求';
    }
    for (const input of publishedInputs) {
      if (!input.releaseId) {
        next.inputs = `请为需求「${input.title}」选择发布版本`;
        break;
      }
      if (input.selectedPositions.length === 0) {
        next.inputs = `请为需求「${input.title}」至少选择一个内容片段`;
        break;
      }
    }
    if (hasNewRequirement) {
      if (sourceMode === 'upload') {
        if (!mainFile) next.requirement = '请上传主需求文档';
        else if (parsingMain) next.requirement = '主需求文档正在解析，请稍候';
        else if (!mainParse?.requirement_document_id) next.requirement = '主需求文档尚未解析成功';
        if (!requirementTitle.trim()) next.title = '请填写需求标题';
      } else {
        if (!requirementTitle.trim()) next.title = '请填写需求标题';
        if (!requirementText.trim()) next.requirement = '请填写原始需求正文';
        else if (requirementText.trim().length < 10) next.requirement = `原始需求正文至少需要 10 个字符，当前 ${requirementText.trim().length} 个`;
      }
    }
    setErrors(next);
    return Object.keys(next).length === 0;
  };

  const handleSubmit = async () => {
    setSubmitError('');
    if (!validate() || submitting) return;
    setSubmitting(true);
    try {
      const requirementInputs: Array<Record<string, unknown>> = [];
      for (const input of publishedInputs) {
        const release = input.releases.find((rel) => rel.id === input.releaseId);
        const selected = input.chunks
          .filter((chunk) => input.selectedPositions.includes(chunk.position))
          .sort((a, b) => a.position - b.position)
          .map((chunk) => ({
            position: chunk.position,
            chunk_type: chunk.chunk_type,
            section_path: chunk.section_path,
            content: chunk.content,
            content_hash: chunk.content_hash,
            offset_start: chunk.offset_start,
            offset_end: chunk.offset_end,
            chunker_version: chunk.chunker_version,
          }));
        requirementInputs.push({
          kind: 'published',
          requirement_document_id: input.documentId,
          release_id: input.releaseId,
          release_code: release?.release_code || input.releaseCode || '',
          version: release?.version,
          requirement_key: release ? `${release.release_code}:v${release.version}` : '',
          title: release?.title || input.title,
          selected_chunks: selected,
        });
      }

      if (hasNewRequirement) {
        let draftDocId: number | null = null;
        let finalTitle = requirementTitle.trim();
        let finalText = requirementText.trim();
        let sourceFiles: Array<Record<string, unknown>> = [];
        if (sourceMode === 'upload') {
          if (!mainParse?.requirement_document_id) {
            setSubmitError('主需求文档尚未解析成功');
            return;
          }
          draftDocId = mainParse.requirement_document_id;
          finalText = mainParse.markdown_text || requirementText.trim();
          finalTitle = requirementTitle.trim() || mainParse.title;
          sourceFiles = Array.isArray(mainParse.document?.source_files) ? (mainParse.document?.source_files as Array<Record<string, unknown>>) : [];
        } else {
          const draft = await saveTextDraft();
          if (!draft) return;
          draftDocId = draft.requirement_document_id;
          finalTitle = draft.title || finalTitle;
          finalText = draft.markdown_text || finalText;
          sourceFiles = Array.isArray(draft.document?.source_files) ? (draft.document?.source_files as Array<Record<string, unknown>>) : [];
        }
        requirementInputs.push({
          kind: 'draft',
          requirement_document_id: draftDocId,
          title: finalTitle,
          content: finalText,
          source_files: sourceFiles,
        });
      }

      const attachmentRawIds: string[] = [];
      const attachmentWarnings: string[] = [];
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

      const composedText = composeRequirementText(requirementInputs);
      const config: Record<string, unknown> = {
        depth,
        raw_context_ids: attachmentRawIds,
        requirement_inputs: requirementInputs,
        analysis_focus: analysisFocus.trim(),
        attachment_warnings: attachmentWarnings,
        ...(sourceSessionId ? { source_session_id: sourceSessionId } : {}),
        ...(sourceArtifactRevisionId ? { source_artifact_revision_id: sourceArtifactRevisionId } : {}),
      };
      const session = await createSession({
        project_id: projectId,
        requirement_text: composedText,
        config,
      });
      try {
        await startSession(session.session_id);
        setAttachments([]);
        setRequirementText('');
        setRequirementTitle('');
        setAnalysisFocus('');
        setPublishedInputs([]);
        setSavedDraftId(null);
        setMainFile(null);
        setMainParse(null);
        navigate(paths.detail(session.session_id));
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

  const backTo = projectId ? `/analysis?projectId=${projectId}` : '/analysis';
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
        subtitle="选择项目与输入来源，创建独立的分析会话并自动生成报告与证据链。"
        back
        backTo={backTo}
        backLabel="返回分析中心"
        showTitle
      />

      {sourceSessionId && (
        <div className="rr-panel" style={{ padding: 12, marginBottom: 12 }} data-testid="source-session-notice">
          <strong>来源历史 Session：{sourceSessionId.slice(0, 8)}</strong>
          {sourceArtifactRevisionId && <span className="rr-muted"> · 引用 Revision：{sourceArtifactRevisionId.slice(0, 8)}</span>}
          <div className="rr-banner" style={{ marginTop: 6 }}>这是一次新分析，不会修改原分析结果；原 Session 保持只读。</div>
        </div>
      )}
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
                placeholder="请选择项目"
                value={projectId || undefined}
                onChange={(value) => {
                  setProjectId(value);
                  setPublishedInputs([]);
                  setSavedDraftId(null);
                  setMainParse(null);
                  setMainFile(null);
                  setRequirementTitle('');
                  setRequirementText('');
                  setErrors((e) => ({ ...e, project: undefined, inputs: undefined }));
                }}
                options={projects.map((p) => ({ value: p.id, label: p.name }))}
                status={errors.project ? 'error' : undefined}
                style={{ width: '100%' }}
                notFoundContent="暂无项目"
              />
            )}
          </FormField>

          <div className="rr-field">
            <span className="rr-field-label">已发布需求（可多选，默认选中最新发布版本，可切换版本并选择内容片段）</span>
            <select
              className="knowledge-select"
              aria-label="添加已发布需求"
              style={{ width: '100%' }}
              disabled={!projectId || requirementsQuery.isLoading}
              value=""
              onChange={(e) => {
                const value = e.target.value;
                if (value) void addPublishedRequirement(Number(value));
              }}
            >
              <option value="">{requirementsQuery.isLoading ? '加载中…' : '添加已发布需求'}</option>
              {publishedRequirementOptions.map((opt) => (
                <option key={opt.value} value={opt.value}>{opt.label}</option>
              ))}
            </select>
            {errors.inputs && <div className="rr-field-error" role="alert">{errors.inputs}</div>}
            {publishedInputs.length > 0 && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 10, marginTop: 10 }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', padding: '6px 8px', background: 'var(--rr-accent-bg)', borderRadius: 6, fontSize: 12, color: 'var(--rr-accent)' }}>
                  <span>已选 {publishedInputs.length} 个需求 / {publishedInputs.reduce((sum, i) => sum + i.selectedPositions.length, 0)} 个内容片段</span>
                  {publishedInputs.map((i) => (
                    <span key={i.documentId} className="ws-tag" style={{ padding: '1px 7px' }}>
                      {i.title.slice(0, 16)}（{i.selectedPositions.length} 内容片段）
                    </span>
                  ))}
                </div>
                {publishedInputs.map((input) => {
                  const allSelected = input.chunks.length > 0 && input.chunks.every((chunk) => input.selectedPositions.includes(chunk.position));
                  return (
                    <div key={input.documentId} className="rr-panel" style={{ padding: 12 }}>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                        <strong style={{ fontSize: 'var(--text-sm)' }}>{input.title}</strong>
                        <select
                          className="knowledge-select"
                          aria-label={`${input.title} 版本`}
                          value={input.releaseId ?? ''}
                          onChange={(e) => {
                            const value = e.target.value ? Number(e.target.value) : undefined;
                            if (value === undefined) {
                              setPublishedInputs((prev) => prev.map((item) => item.documentId === input.documentId ? { ...item, releaseId: undefined, chunks: [], selectedPositions: [] } : item));
                            } else {
                              void loadChunks(input.documentId, value);
                            }
                          }}
                        >
                          <option value="">请选择发布版本</option>
                          {input.releases.map((rel) => <option key={rel.id} value={rel.id}>v{rel.version} · {rel.release_code}</option>)}
                        </select>
                        <button
                          type="button"
                          aria-label={`移除需求 ${input.title}`}
                          onClick={() => setPublishedInputs((prev) => prev.filter((item) => item.documentId !== input.documentId))}
                          style={{ marginLeft: 'auto', border: 'none', background: 'transparent', cursor: 'pointer', color: 'var(--color-text-tertiary)' }}
                        >
                          <X size={15} />
                        </button>
                      </div>
                      {input.loadingChunks && <div className="rr-muted" style={{ marginTop: 8, fontSize: 'var(--text-xs)' }}>正在加载内容片段…</div>}
                      {input.chunkError && <div className="rr-field-error" role="alert" style={{ marginTop: 8 }}>{input.chunkError}</div>}
                      {!input.loadingChunks && input.releaseId && input.chunks.length > 0 && (
                        <div style={{ marginTop: 10 }}>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 6 }}>
                            <Button
                              variant="secondary"
                              size="sm"
                              onClick={() => toggleAllChunks(input.documentId, true)}
                              disabled={allSelected}
                            >
                              全选片段
                            </Button>
                            <Button
                              variant="ghost"
                              size="sm"
                              onClick={() => toggleAllChunks(input.documentId, false)}
                              disabled={input.selectedPositions.length === 0}
                            >
                              清空选择
                            </Button>
                            <span className="rr-muted" style={{ fontSize: 'var(--text-xs)' }}>
                              已选 {input.selectedPositions.length} / {input.chunks.length} 个内容片段
                            </span>
                          </div>
                          <div style={{ display: 'flex', flexDirection: 'column', gap: 6, maxHeight: 260, overflow: 'auto' }}>
                            {input.chunks.map((chunk) => {
                              const checked = input.selectedPositions.includes(chunk.position);
                              return (
                                <label key={chunk.position} style={{ display: 'flex', gap: 8, alignItems: 'flex-start', padding: '6px 8px', border: '1px solid var(--color-border-light)', borderRadius: 'var(--radius-sm)', fontSize: 'var(--text-xs)', cursor: 'pointer' }}>
                                  <input
                                    type="checkbox"
                                    aria-label={`${input.title} 内容片段 ${chunk.position + 1}`}
                                    checked={checked}
                                    onChange={(e) => toggleChunk(input.documentId, chunk.position, e.target.checked)}
                                  />
                                  <span>
                                    <strong>片段 {chunk.position + 1}{chunk.section_path ? ` · ${chunk.section_path}` : ''}</strong>
                                    <span className="rr-muted" style={{ display: 'block', marginTop: 2, lineHeight: 1.5 }}>{chunk.content.slice(0, 160)}</span>
                                  </span>
                                </label>
                              );
                            })}
                          </div>
                        </div>
                      )}
                      {input.releaseId && !input.loadingChunks && input.chunks.length === 0 && !input.chunkError && (
                        <div className="rr-muted" style={{ marginTop: 8, fontSize: 'var(--text-xs)' }}>该版本暂无内容片段。</div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          <div className="rr-field">
            <span className="rr-field-label">录入新需求（可选，保存为需求草稿并全文参与分析）</span>
            <div role="radiogroup" aria-label="新需求来源" style={{ display: 'inline-flex', gap: 6, padding: 3, border: '1px solid var(--color-border)', borderRadius: 8, marginTop: 4 }}>
              <button
                type="button"
                role="radio"
                aria-checked={sourceMode === 'upload'}
                onClick={() => { setSourceMode('upload'); setSavedDraftId(null); setErrors((er) => ({ ...er, requirement: undefined })); }}
                style={{ padding: '6px 12px', border: 'none', borderRadius: 6, cursor: 'pointer', background: sourceMode === 'upload' ? 'var(--rr-accent-bg)' : 'transparent', color: sourceMode === 'upload' ? 'var(--rr-accent)' : 'inherit', fontWeight: sourceMode === 'upload' ? 600 : 400 }}
              >
                上传需求文档
              </button>
              <button
                type="button"
                role="radio"
                aria-checked={sourceMode === 'text'}
                onClick={() => { setSourceMode('text'); setMainFile(null); setMainParse(null); setSavedDraftId(null); setErrors((er) => ({ ...er, requirement: undefined })); }}
                style={{ padding: '6px 12px', border: 'none', borderRadius: 6, cursor: 'pointer', background: sourceMode === 'text' ? 'var(--rr-accent-bg)' : 'transparent', color: sourceMode === 'text' ? 'var(--rr-accent)' : 'inherit', fontWeight: sourceMode === 'text' ? 600 : 400 }}
              >
                直接填写需求正文
              </button>
            </div>

            <FormField label="新需求标题" error={errors.title} htmlFor="analysis-title">
              <input
                id="analysis-title"
                className="knowledge-input"
                value={requirementTitle}
                onChange={(e) => { setRequirementTitle(e.target.value); setErrors((er) => ({ ...er, title: undefined })); }}
                placeholder="例如：医保限价规则按机构与药品目录配置"
                aria-invalid={!!errors.title}
              />
            </FormField>

            {sourceMode === 'upload' ? (
              <div className="rr-field">
                <div
                  onDragOver={(e) => { e.preventDefault(); setDragActive(true); }}
                  onDragLeave={() => setDragActive(false)}
                  onDrop={(e) => { e.preventDefault(); setDragActive(false); const file = e.dataTransfer.files?.[0]; if (file) void parseMainFile(file); }}
                  style={{ border: `1px dashed ${dragActive ? 'var(--rr-accent)' : errors.requirement ? 'var(--state-error)' : 'var(--color-border)'}`, borderRadius: 'var(--radius-md)', padding: 12, background: dragActive ? 'var(--rr-accent-bg)' : 'var(--color-bg)', display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}
                >
                  <Upload size={16} style={{ color: 'var(--color-text-tertiary)' }} />
                  <span className="rr-muted">拖拽需求文档到此处，或</span>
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
                    已选择：{mainFile.name}{mainParse ? ` · 解析完成：${mainParse.chunk_count ?? 0} 个内容片段 / ${mainParse.section_count ?? 0} 章节 / ${mainParse.assets?.length ?? 0} 张图片` : ' · 解析中…'}
                  </div>
                )}
                {mainParse && (
                  <div className="rr-panel" style={{ marginTop: 8, padding: 10, background: 'var(--color-bg)' }}>
                    <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', fontSize: 'var(--text-xs)', marginBottom: 6 }}>
                      <span>标题：<strong>{mainParse.title}</strong></span>
                      <span>转换器：{mainParse.converter || 'markitdown'}</span>
                      {mainParse.requirement_document_id && (
                        <Link to={`/requirements/${projectId}/${mainParse.requirement_document_id}`} style={{ marginLeft: 'auto' }}>查看需求草稿</Link>
                      )}
                    </div>
                    {mainParse.warnings?.length ? (
                      <div className="rr-banner warning" style={{ marginBottom: 6, fontSize: 'var(--text-xs)' }}>解析提示：{mainParse.warnings.join('；')}</div>
                    ) : null}
                    <div style={{ maxHeight: 180, overflow: 'auto', fontSize: 'var(--text-xs)', lineHeight: 1.5 }}>
                      <MarkdownContent content={mainParse.markdown_text || mainParse.markdown_preview} projectId={projectId} />
                    </div>
                  </div>
                )}
              </div>
            ) : (
              <>
                <FormField label="原始需求正文" error={errors.requirement} help={`至少 10 字；已输入 ${requirementText.trim().length} 字`} htmlFor="analysis-requirement">
                  <textarea
                    id="analysis-requirement"
                    value={requirementText}
                    onChange={(e) => { setRequirementText(e.target.value); setErrors((er) => ({ ...er, requirement: undefined })); }}
                    placeholder="粘贴原始需求正文（Markdown / 纯文本）"
                    style={{ width: '100%', minHeight: 160, padding: '10px 12px', fontSize: 'var(--text-base)', lineHeight: 1.6, background: 'var(--color-surface)', border: `1px solid ${errors.requirement ? 'var(--state-error)' : 'var(--color-border)'}`, borderRadius: 'var(--radius-sm)', outline: 'none', color: 'var(--color-text-primary)', resize: 'vertical' }}
                    aria-invalid={!!errors.requirement}
                  />
                </FormField>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginTop: 6 }}>
                  <Button variant="secondary" size="sm" loading={savingDraft} onClick={() => void handleSaveDraftClick()}>保存需求草稿</Button>
                  {savedDraftId != null && (
                    <Link to={`/requirements/${projectId}/${savedDraftId}`} style={{ fontSize: 'var(--text-xs)' }}>
                      已保存草稿，前往需求库查看 / 发布 →
                    </Link>
                  )}
                </div>
              </>
            )}
          </div>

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

          <div className="rr-field">
            <span className="rr-field-label">补充材料（可选，可多个，仅作为分析证据）</span>
            <div
              onDragOver={(e) => { e.preventDefault(); setAttachmentDragActive(true); }}
              onDragLeave={() => setAttachmentDragActive(false)}
              onDrop={(e) => { e.preventDefault(); setAttachmentDragActive(false); addAttachments(e.dataTransfer.files); }}
              style={{ border: `1px dashed ${attachmentDragActive ? 'var(--rr-accent)' : errors.attachment ? 'var(--state-error)' : 'var(--color-border)'}`, borderRadius: 'var(--radius-md)', padding: 12, background: attachmentDragActive ? 'var(--rr-accent-bg)' : 'var(--color-bg)', display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap', marginTop: 4 }}
            >
              <Upload size={16} style={{ color: 'var(--color-text-tertiary)' }} />
              <span className="rr-muted">拖拽文件到此处，或</span>
              <Button variant="secondary" size="sm" icon={<Paperclip size={13} />} onClick={() => attachmentInputRef.current?.click()}>选择文件</Button>
              <span className="rr-muted">支持 {ACCEPT_ATTR}，单个不超过 {MAX_FILE_MB}MB</span>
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

          <div className="create-sticky-footer">
            <div style={{ fontSize: 13, color: !projectId ? '#B45309' : canSubmit ? '#15803D' : '#71717A' }}>
              {!projectId
                ? '○ 还差：请选择分析项目（右侧或上方下拉框）'
                : `✓ 项目已选${publishedInputs.length ? ` · ${publishedInputs.length} 个已发布需求` : ''}${(requirementText.trim() || savedDraftId) ? ' · 已含需求正文' : ''}`}
            </div>
            <div style={{ display: 'flex', gap: 8 }}>
              <Button variant="ghost" onClick={() => (dirty ? setLeaveOpen(true) : navigate(backTo))}>取消</Button>
              <Button variant="primary" icon={<Sparkles size={15} />} loading={submitting} disabled={!canSubmit} onClick={() => void handleSubmit()}>
                {submitting ? '提交中…' : '提交并开始分析'}
              </Button>
            </div>
          </div>
        </div>

        <aside style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          <div className="rr-panel">
            <h2 className="rr-card-title" style={{ marginBottom: 10 }}>项目上下文</h2>
            {!projectId ? (
              <div className="rr-muted">选择项目后，这里会展示项目数据源、知识资产与待审批知识摘要。</div>
            ) : (
              <>
                <div style={{ fontSize: 'var(--text-sm)', fontWeight: 600, marginBottom: 8 }}>{selectedProject?.name ?? '当前项目'}</div>
                {cognitionQuery.isLoading || overviewQuery.isLoading ? <Skeleton rows={3} /> : (
                  <div className="rr-definition" style={{ gridTemplateColumns: 'minmax(0,1fr) auto' }}>
                    <dt>代码/文档数据源</dt><dd>{cognitionQuery.data ? `${cognitionQuery.data.sources.length} 个` : '—'}</dd>
                    <dt>知识资产</dt><dd>{overviewQuery.data ? `${overviewQuery.data.nodes.total} 条` : '—'}</dd>
                    <dt>待审批知识</dt><dd>{overviewQuery.data ? `${overviewQuery.data.pending.batches} 批次` : '—'}</dd>
                  </div>
                )}
                {cognitionQuery.data && (cognitionQuery.data.sources ?? []).length === 0 && (
                  <div className="rr-banner warning" style={{ marginTop: 10 }}>该项目尚未接入代码/文档数据源，分析将主要基于你输入的需求正文与项目知识进行。</div>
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
            {!projectId ? <div className="rr-muted">选择项目后可查看建议。</div> : profileQuery.isLoading || knowledgeQuery.isLoading ? <Skeleton rows={3} /> : suggestions.length === 0 ? <div className="rr-muted">暂无可用建议，可直接录入新需求。</div> : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                {suggestions.map((s, idx) => (
                  <div key={`${s.type}-${idx}`} style={{ border: '1px solid var(--color-border-light)', borderRadius: 'var(--radius-md)', padding: '8px 10px' }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>
                      {s.icon} <span>{s.type}</span><span>·</span><span>{s.source}</span>
                      {analysisFocus.includes(s.fill) ? (
                        <span style={{ marginLeft: 'auto', fontSize: 11, color: 'var(--state-success)', fontWeight: 600 }}>✓ 已加入</span>
                      ) : (
                        <Button variant="text" size="sm" style={{ marginLeft: 'auto', height: 22, padding: '0 6px', fontSize: 12 }} onClick={() => setAnalysisFocus((prev) => (prev.trim() ? `${prev.trim()}\n${s.fill}` : s.fill))}>填入</Button>
                      )}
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
