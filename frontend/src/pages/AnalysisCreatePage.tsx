import { useState, useRef, useEffect } from 'react';
import type { ReactNode, ChangeEvent, DragEvent } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { useMemo } from 'react';
import { useMutation, useQuery } from '@tanstack/react-query';
import { message } from 'antd';
import type { AxiosError } from 'axios';
import { Sparkles, Upload, FileText, BookMarked, GitBranch, ChevronDown, Check } from 'lucide-react';
import { createSession, startSession, cancelSession } from '@/api/sessions';
import { listProjects, getProjectProfile, ingestDocument } from '@/api/projects';
import type { ProjectResponse } from '@/api/projects';
import type { ApiError, KnowledgeEntry } from '@/types';
import { getProjectKnowledge } from '@/api/knowledge';
import Button from '@/components/ui/Button';

/** 从 axios 错误中提取后端返回的错误消息 */
function extractErrorMessage(err: unknown, fallback: string): string {
  const axiosErr = err as AxiosError<ApiError>;
  const detail = axiosErr?.response?.data as { detail?: ApiError; error?: { message?: string } } | undefined;
  const msg = detail?.detail?.error?.message ?? detail?.error?.message;
  return msg ?? fallback;
}

type AnalysisDepth = 'quick' | 'standard' | 'deep';

interface DepthOption {
  value: AnalysisDepth;
  label: string;
  recommended?: boolean;
}

interface Suggestion {
  icon: ReactNode;
  type: string;
  title: string;
  source: string;
  fill: string;
}

const depthOptions: DepthOption[] = [
  { value: 'quick', label: '快速扫描' },
  { value: 'standard', label: '标准分析', recommended: true },
  { value: 'deep', label: '深度分析' },
];

const knowledgeTypeLabels: Record<string, string> = {
  ProjectProfile: '项目画像',
  Requirement: '需求',
  ModuleProfile: '模块',
  Constraint: '约束',
  Glossary: '术语',
  Risk: '风险',
  Incident: '事件',
  Decision: '决策',
  CodeSnippet: '代码',
  Solution: '方案',
  DesignIntent: '设计意图',
  Pitfall: '踩坑',
  // 兼容旧类型别名
  glossary: '术语',
  module_profile: '模块',
  constraint: '约束',
  decision: '决策',
  risk: '风险',
  requirement: '需求',
  incident: '事件',
  pattern: '模式',
};

/** 根据项目画像与知识条目生成可点击填入的 AI 建议（真实数据，无数据时隐藏） */
function buildSuggestions(
  profile: Record<string, unknown> | null | undefined,
  knowledge: KnowledgeEntry[],
): Suggestion[] {
  const result: Suggestion[] = [];
  const seen = new Set<string>();

  const modules = Array.isArray(profile?.modules) ? (profile.modules as Array<Record<string, unknown>>) : [];
  for (const mod of modules.slice(0, 2)) {
    const name = String(mod.name ?? '').trim();
    if (!name) continue;
    const codePath = String(mod.code_path ?? mod.path ?? '');
    const title = codePath ? `${name} (${codePath})` : name;
    if (seen.has(`module:${name}`)) continue;
    seen.add(`module:${name}`);
    result.push({
      icon: <FileText size={14} />,
      type: '模块',
      title,
      source: '项目画像',
      fill: `请评估「${name}」模块${codePath ? `（${codePath}）` : ''}的改动影响，并给出风险与验证要点。`,
    });
  }

  const constraints = Array.isArray(profile?.constraints) ? (profile.constraints as Array<Record<string, unknown>>) : [];
  for (const c of constraints.slice(0, 2)) {
    const text = String(c.text ?? c.description ?? '').trim();
    if (!text) continue;
    const source = String(c.source ?? '项目画像');
    if (seen.has(`constraint:${text}`)) continue;
    seen.add(`constraint:${text}`);
    result.push({
      icon: <GitBranch size={14} />,
      type: '约束',
      title: text.slice(0, 40),
      source,
      fill: `请校验本次需求是否符合架构约束：${text}（来源：${source}）。`,
    });
  }

  for (const item of knowledge.slice(0, 2)) {
    const topic = String(item.topic ?? '').trim();
    if (!topic) continue;
    if (seen.has(`knowledge:${item.knowledge_id}`)) continue;
    seen.add(`knowledge:${item.knowledge_id}`);
    const summary = String(item.content ?? '').slice(0, 160);
    result.push({
      icon: <BookMarked size={14} />,
      type: knowledgeTypeLabels[item.knowledge_type] ?? item.knowledge_type,
      title: topic.slice(0, 40),
      source: '项目知识库',
      fill: `参考项目知识「${topic}」：${summary}。请结合该知识分析本次需求。`,
    });
  }

  const techStack = (profile?.tech_stack && typeof profile.tech_stack === 'object'
    ? (profile.tech_stack as Record<string, unknown>)
    : null);
  if (result.length < 4 && techStack) {
    for (const [category, items] of Object.entries(techStack)) {
      if (!Array.isArray(items) || items.length === 0) continue;
      const tech = String(items[0] ?? '').trim();
      if (!tech) continue;
      const key = `tech:${category}:${tech}`;
      if (seen.has(key)) continue;
      seen.add(key);
      result.push({
        icon: <Sparkles size={14} />,
        type: '技术栈',
        title: `${category}: ${tech}`,
        source: '项目画像',
        fill: `请结合项目技术栈 ${tech} 评估本次需求的实现方案与兼容性风险。`,
      });
      break;
    }
  }

  return result.slice(0, 5);
}

/** 表单字段包装器：统一 label + required 星号 + 间距 */
function FormField({ label, required, children }: { label: string; required?: boolean; children: ReactNode }) {
  return (
    <div style={{ marginBottom: '20px' }}>
      <label style={{ display: 'block', fontSize: 'var(--text-sm)', fontWeight: 500, color: 'var(--color-text-primary)', marginBottom: '8px' }}>
        {label}
        {required && <span style={{ color: '#DC2626', marginLeft: '2px' }}>*</span>}
      </label>
      {children}
    </div>
  );
}

interface ProjectSelectProps {
  projects: ProjectResponse[];
  selected: ProjectResponse | null;
  onSelect: (p: ProjectResponse) => void;
  open: boolean;
  onToggle: () => void;
}

/** 自定义项目下拉选择器：点击展开 + 点击外部关闭 */
function ProjectSelect({ projects, selected, onSelect, open, onToggle }: ProjectSelectProps) {
  const ref = useRef<HTMLDivElement>(null);

  // 下拉展开时监听文档点击，点击外部关闭
  useEffect(() => {
    if (!open) return;
    function handleClickOutside(e: MouseEvent) {
      if (ref.current && !ref.current.contains(e.target as Node)) {
        onToggle();
      }
    }
    document.addEventListener('mousedown', handleClickOutside);
    return () => document.removeEventListener('mousedown', handleClickOutside);
  }, [open, onToggle]);

  return (
    <div ref={ref} style={{ position: 'relative' }}>
      <button
        type="button"
        onClick={onToggle}
        style={{
          width: '100%',
          height: '38px',
          padding: '0 12px',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          background: 'var(--color-surface)',
          border: `1px solid ${open ? '#7C3AED' : 'var(--color-border)'}`,
          borderRadius: 'var(--radius-sm)',
          cursor: 'pointer',
          fontSize: 'var(--text-sm)',
          color: selected ? 'var(--color-text-primary)' : 'var(--color-text-tertiary)',
          transition: 'border-color var(--transition-fast)',
          boxSizing: 'border-box',
        }}
      >
        <span>{selected ? selected.name : '请选择项目'}</span>
        <ChevronDown size={16} style={{ color: 'var(--color-text-tertiary)' }} />
      </button>

      {open && (
        <div style={{
          position: 'absolute',
          top: 'calc(100% + 4px)',
          left: 0,
          right: 0,
          background: 'var(--color-surface)',
          border: '1px solid var(--color-border)',
          borderRadius: 'var(--radius-sm)',
          boxShadow: '0 4px 12px rgba(0, 0, 0, 0.08)',
          zIndex: 10,
          maxHeight: '240px',
          overflowY: 'auto',
        }}>
          {projects.length === 0 ? (
            <div style={{ padding: '12px', textAlign: 'center', color: 'var(--color-text-tertiary)', fontSize: 'var(--text-sm)' }}>
              暂无项目
            </div>
          ) : (
            projects.map((p) => (
              <button
                key={p.id}
                type="button"
                onClick={() => onSelect(p)}
                style={{
                  width: '100%',
                  padding: '10px 12px',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  background: 'transparent',
                  border: 'none',
                  cursor: 'pointer',
                  textAlign: 'left',
                  gap: '8px',
                }}
              >
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-primary)', fontWeight: 500 }}>
                    {p.name}
                  </div>
                  {p.description && (
                    <div style={{
                      fontSize: 'var(--text-xs)',
                      color: 'var(--color-text-tertiary)',
                      marginTop: '2px',
                      overflow: 'hidden',
                      textOverflow: 'ellipsis',
                      whiteSpace: 'nowrap',
                    }}>
                      {p.description}
                    </div>
                  )}
                </div>
                {selected?.id === p.id && <Check size={16} style={{ color: '#7C3AED', flexShrink: 0 }} />}
              </button>
            ))
          )}
        </div>
      )}
    </div>
  );
}

interface SegmentedControlProps {
  value: AnalysisDepth;
  onChange: (v: AnalysisDepth) => void;
  options: DepthOption[];
}

/** 分段控件：选中项 inset 紫色边框 + 浅紫背景 */
function SegmentedControl({ value, onChange, options }: SegmentedControlProps) {
  return (
    <div style={{ display: 'flex', gap: '8px' }} role="radiogroup" aria-label="分析深度">
      {options.map((opt) => {
        const active = opt.value === value;
        return (
          <button
            key={opt.value}
            type="button"
            role="radio"
            aria-checked={active}
            onClick={() => onChange(opt.value)}
            style={{
              flex: 1,
              display: 'inline-flex',
              alignItems: 'center',
              justifyContent: 'center',
              gap: '6px',
              height: '40px',
              padding: '0 12px',
              border: '1px solid transparent',
              borderRadius: 'var(--radius-sm)',
              background: active ? '#FAF5FF' : 'var(--color-surface)',
              color: active ? '#6D28D9' : 'var(--color-text-primary)',
              fontSize: 'var(--text-sm)',
              fontWeight: 500,
              cursor: 'pointer',
              boxShadow: active ? 'inset 0 0 0 2px #7C3AED' : 'inset 0 0 0 1px var(--color-border)',
              transition: 'all var(--transition-fast)',
            }}
          >
            <span>{opt.label}</span>
            {opt.recommended && (
              <span style={{
                marginLeft: '4px',
                padding: '1px 6px',
                borderRadius: '999px',
                background: '#EDE9FE',
                color: '#6D28D9',
                fontSize: '10px',
                fontWeight: 600,
              }}>
                推荐
              </span>
            )}
          </button>
        );
      })}
    </div>
  );
}

/** 拖拽上传区：虚线边框，hover 变紫色实线 */
function UploadZone({ files, onChange, disabled }: {
  files: File[];
  onChange: (files: File[]) => void;
  disabled?: boolean;
}) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [hovered, setHovered] = useState(false);

  const handleClick = () => {
    if (disabled) return;
    inputRef.current?.click();
  };

  const handleFileChange = (e: ChangeEvent<HTMLInputElement>) => {
    const newFiles = Array.from(e.target.files ?? []);
    if (newFiles.length > 0) {
      onChange([...files, ...newFiles]);
    }
    e.target.value = '';
  };

  const handleDrop = (e: DragEvent) => {
    e.preventDefault();
    if (disabled) return;
    const droppedFiles = Array.from(e.dataTransfer.files);
    if (droppedFiles.length > 0) {
      onChange([...files, ...droppedFiles]);
    }
  };

  const handleDragOver = (e: DragEvent) => {
    e.preventDefault();
  };

  const removeFile = (idx: number) => {
    onChange(files.filter((_, i) => i !== idx));
  };

  return (
    <div>
      <div
        onClick={handleClick}
        onMouseEnter={() => setHovered(true)}
        onMouseLeave={() => setHovered(false)}
        onDrop={handleDrop}
        onDragOver={handleDragOver}
        style={{
          display: 'flex',
          flexDirection: 'column',
          alignItems: 'center',
          justifyContent: 'center',
          gap: '8px',
          minHeight: '120px',
          padding: '20px',
          border: `2px ${hovered && !disabled ? 'solid' : 'dashed'} ${hovered && !disabled ? '#7C3AED' : '#E2E2E2'}`,
          borderRadius: 'var(--radius-md)',
          background: hovered && !disabled ? '#FAF5FF' : 'var(--color-surface)',
          color: disabled ? 'var(--color-text-quaternary)' : 'var(--color-text-tertiary)',
          fontSize: 'var(--text-sm)',
          cursor: disabled ? 'not-allowed' : 'pointer',
          opacity: disabled ? 0.65 : 1,
          transition: 'border-color var(--transition-fast), background var(--transition-fast)',
        }}
      >
        <Upload size={22} style={{ color: hovered && !disabled ? '#7C3AED' : 'var(--color-text-tertiary)' }} />
        <div>{disabled ? '请先选择项目再上传附加文件' : '拖拽文件到此处或点击上传'}</div>
        <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>
          支持 .md、.txt、.pdf 等格式，提交时自动摄取到所选项目
        </div>
      </div>

      <input
        ref={inputRef}
        type="file"
        multiple
        disabled={disabled}
        onChange={handleFileChange}
        style={{ display: 'none' }}
      />

      {files.length > 0 && (
        <div style={{ marginTop: '8px', display: 'flex', flexDirection: 'column', gap: '4px' }}>
          {files.map((f, idx) => (
            <div key={`${f.name}-${idx}`} style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              padding: '6px 10px',
              background: 'var(--color-surface)',
              border: '1px solid var(--color-border)',
              borderRadius: 'var(--radius-sm)',
              fontSize: 'var(--text-xs)',
            }}>
              <span style={{ color: 'var(--color-text-primary)' }}>{f.name}</span>
              <button
                type="button"
                onClick={() => removeFile(idx)}
                style={{
                  background: 'transparent',
                  border: 'none',
                  color: 'var(--color-text-tertiary)',
                  cursor: 'pointer',
                  fontSize: 'var(--text-xs)',
                }}
              >
                移除
              </button>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

/** AI 建议面板：基于所选项目画像/知识生成，点击填入需求文本 */
function AiSuggestionsPanel({ suggestions, onPick }: {
  suggestions: Suggestion[];
  onPick: (fill: string) => void;
}) {
  if (suggestions.length === 0) return null;
  return (
    <div style={{
      background: '#FAF5FF',
      border: '1px solid #DDD6FE',
      borderRadius: 'var(--radius-md)',
      padding: '16px',
      marginBottom: '20px',
    }}>
      <div style={{
        display: 'flex',
        alignItems: 'center',
        gap: '6px',
        fontSize: 'var(--text-sm)',
        fontWeight: 600,
        color: '#6D28D9',
        marginBottom: '12px',
      }}>
        <Sparkles size={14} />
        <span>AI 建议</span>
        <span style={{ fontSize: 'var(--text-xs)', fontWeight: 400, color: 'var(--color-text-tertiary)' }}>
          基于所选项目画像与知识生成，点击填入需求描述
        </span>
      </div>
      <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
        {suggestions.map((s, idx) => (
          <button
            key={`${s.type}-${s.title}-${idx}`}
            type="button"
            onClick={() => onPick(s.fill)}
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: '10px',
              padding: '10px 14px',
              background: 'var(--color-surface)',
              border: '1px solid #EDE9FE',
              borderRadius: '999px',
              textDecoration: 'none',
              cursor: 'pointer',
              textAlign: 'left',
              transition: 'all var(--transition-fast)',
            }}
          >
            <span style={{ display: 'inline-flex', color: '#7C3AED' }}>{s.icon}</span>
            <span style={{
              fontSize: 'var(--text-xs)',
              fontWeight: 600,
              color: '#6D28D9',
              background: '#EDE9FE',
              padding: '2px 8px',
              borderRadius: '999px',
              flexShrink: 0,
            }}>
              {s.type}
            </span>
            <span style={{ fontSize: 'var(--text-sm)', fontWeight: 500, color: 'var(--color-text-primary)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
              {s.title}
            </span>
            <span style={{ marginLeft: 'auto', fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)', flexShrink: 0 }}>
              {s.source}
            </span>
          </button>
        ))}
      </div>
    </div>
  );
}

export default function AnalysisCreatePage() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const queriedProjectId = searchParams.get('projectId') ?? '';
  const [projectId, setProjectId] = useState(queriedProjectId);
  const [requirementText, setRequirementText] = useState('');
  const [depth, setDepth] = useState<AnalysisDepth>('standard');
  const [projectDropdownOpen, setProjectDropdownOpen] = useState(false);
  const [selectedProject, setSelectedProject] = useState<ProjectResponse | null>(null);
  const [attachments, setAttachments] = useState<File[]>([]);

  // 获取项目列表
  const { data: projectsData } = useQuery({
    queryKey: ['projects'],
    queryFn: () => listProjects({ limit: 100 }),
  });
  const projects = useMemo(() => projectsData?.items ?? [], [projectsData]);

  // 项目内「新建分析」通过 ?projectId= 进入时自动预选当前项目。
  useEffect(() => {
    if (!queriedProjectId) return;
    const matched = projects.find((project) => project.id === queriedProjectId);
    if (matched) {
      setSelectedProject(matched);
      setProjectId(matched.id);
    }
  }, [queriedProjectId, projects]);

  // 所选项目的画像与知识（用于生成真实 AI 建议）
  const { data: profileData } = useQuery({
    queryKey: ['project-profile', projectId],
    queryFn: () => getProjectProfile(projectId),
    enabled: !!projectId,
  });
  const { data: knowledgeData } = useQuery({
    queryKey: ['project-knowledge', projectId],
    queryFn: () => getProjectKnowledge(projectId),
    enabled: !!projectId,
  });
  const suggestions = useMemo(
    () => buildSuggestions(profileData?.profile_data, knowledgeData?.items ?? []),
    [profileData, knowledgeData],
  );

  // 创建会话
  const createMutation = useMutation({
    mutationFn: createSession,
    onError: (err) => {
      const errMsg = extractErrorMessage(err, '创建会话失败，请重试');
      message.error(errMsg);
    },
  });

  // 启动会话
  const startMutation = useMutation({
    mutationFn: (sessionId: string) => startSession(sessionId),
    onError: (err) => {
      const errMsg = extractErrorMessage(err, '启动分析失败，请重试');
      message.error(errMsg);
    },
  });

  const handleSubmit = async () => {
    // 输入校验
    if (!projectId.trim()) {
      message.warning('请选择项目');
      return;
    }
    if (!requirementText.trim() || requirementText.trim().length < 10) {
      message.warning('请输入需求描述（至少 10 个字符）');
      return;
    }

    try {
      // 附加文件：提交前上传并摄取到所选项目
      if (attachments.length > 0) {
        for (const file of attachments) {
          try {
            await ingestDocument(projectId, file);
          } catch (err) {
            const msg = extractErrorMessage(err, `附件 ${file.name} 上传失败`);
            message.error(msg);
            return;
          }
        }
      }
      const session = await createMutation.mutateAsync({
        project_id: projectId,
        requirement_text: requirementText,
        config: { depth },
      });
      // 创建成功后立即启动；start 失败时 cancel 清理残留 session
      try {
        await startMutation.mutateAsync(session.session_id);
        navigate(`/sessions/${session.session_id}`);
      } catch {
        // start 失败：取消已创建的 session，避免残留 READY 状态
        try {
          await cancelSession(session.session_id);
        } catch {
          // 取消失败不额外提示，主错误已在 onError 中展示
        }
      }
    } catch {
      // create 失败：错误已在 onError 中展示，无残留 session 需清理
    }
  };

  const isLoading = createMutation.isPending || startMutation.isPending;

  return (
    <div style={{ maxWidth: '800px', margin: '0 auto' }}>
      {/* 页头 */}
      <div style={{ marginBottom: '24px' }}>
        <h1 style={{ fontSize: 'var(--text-xl)', fontWeight: 600, color: 'var(--color-text-primary)', margin: '0 0 4px 0' }}>
          新建分析
        </h1>
        <p style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-tertiary)', margin: 0 }}>
          描述你的需求，AI 将自动分析并生成结构化报告
        </p>
      </div>

      {/* 表单卡 */}
      <div style={{
        background: 'var(--color-surface)',
        border: '1px solid var(--color-border)',
        borderRadius: 'var(--radius-md)',
        padding: '24px',
        marginBottom: '20px',
      }}>
        {/* 选择项目 - 自定义下拉 */}
        <FormField label="选择项目" required>
          <ProjectSelect
            projects={projects}
            selected={selectedProject}
            onSelect={(p) => {
              setSelectedProject(p);
              setProjectId(p.id);
              setProjectDropdownOpen(false);
            }}
            open={projectDropdownOpen}
            onToggle={() => setProjectDropdownOpen(!projectDropdownOpen)}
          />
        </FormField>

        {/* 需求描述 */}
        <FormField label="需求描述" required>
          <textarea
            value={requirementText}
            onChange={(e) => setRequirementText(e.target.value)}
            placeholder={'粘贴需求文档内容或描述分析目标...\n例如：用户登录功能需要支持 OAuth 2.0 和 JWT Token 两种认证方式...'}
            style={{
              width: '100%',
              minHeight: '200px',
              padding: '12px 14px',
              fontSize: 'var(--text-sm)',
              fontFamily: 'inherit',
              background: 'var(--color-surface)',
              border: '1px solid var(--color-border)',
              borderRadius: 'var(--radius-sm)',
              outline: 'none',
              color: 'var(--color-text-primary)',
              resize: 'vertical',
              boxSizing: 'border-box',
              transition: 'border-color var(--transition-fast), box-shadow var(--transition-fast)',
            }}
            onFocus={(e) => {
              e.target.style.borderColor = '#7C3AED';
              e.target.style.boxShadow = '0 0 0 3px rgba(124, 58, 237, 0.08)';
            }}
            onBlur={(e) => {
              e.target.style.borderColor = 'var(--color-border)';
              e.target.style.boxShadow = 'none';
            }}
          />
        </FormField>

        {/* 分析深度 - 分段控件 */}
        <FormField label="分析深度">
          <SegmentedControl
            value={depth}
            onChange={setDepth}
            options={depthOptions}
          />
        </FormField>

        {/* 附加文件 - 拖拽上传区 */}
        <FormField label="附加文件">
          <UploadZone
            files={attachments}
            onChange={setAttachments}
            disabled={!projectId}
          />
        </FormField>
      </div>

      {/* AI 建议面板：根据所选项目画像与知识生成，无数据时隐藏 */}
      <AiSuggestionsPanel
        suggestions={suggestions}
        onPick={(fill) =>
          setRequirementText((prev) => (prev.trim() ? `${prev.trim()}\n${fill}` : fill))
        }
      />

      {/* 提交区 */}
      <div style={{
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'space-between',
        padding: '16px 0',
      }}>
        <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)', margin: 0 }}>
          提交后 AI 将自动开始分析，过程中可随时查看推理进度
        </p>
        <Button
          variant="primary"
          icon={<Sparkles size={16} />}
          onClick={handleSubmit}
          disabled={isLoading}
        >
          {isLoading ? '正在创建...' : '提交并开始分析'}
        </Button>
      </div>
    </div>
  );
}
