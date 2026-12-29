import { useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { Checkbox, message } from 'antd';
import { ArrowLeft, ArrowRight, Check, CheckCircle2, Copy, Database, FileArchive, FolderGit2, FolderOpen, Rocket, Sparkles } from 'lucide-react';
import { rebuildProjectKnowledge } from '@/api/knowledge';
import { createCognitionBuildTask, createProject, createProjectUpload, scanProjectProfile } from '@/api/projects';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';
import FormField from '@/components/ui/FormField';
import ConfirmDialog from '@/components/ui/ConfirmDialog';
import TaskFeedback from '@/components/ui/TaskFeedback';
import ErrorState from '@/components/ui/ErrorState';
import { useAuth } from '@/context/AuthContext';
import { extractErrorMessage } from '@/utils/errors';
import { formatDateTime } from '@/utils/format';

export type SourceType = 'empty' | 'local' | 'git' | 'upload';

export function availableSourceTypes(isAdmin: boolean): SourceType[] {
  return isAdmin ? ['empty', 'upload', 'local', 'git'] : ['empty'];
}

const STEPS = [
  { n: 1, label: '基本信息' },
  { n: 2, label: '接入资料' },
  { n: 3, label: '初始化认知' },
  { n: 4, label: '完成' },
];

const SOURCE_CARDS: Record<SourceType, { title: string; desc: string; icon: React.ReactNode }> = {
  git: { title: 'Git 仓库', desc: '固定 commit / 分支索引，适合有代码仓库的项目', icon: <FolderGit2 size={18} /> },
  upload: { title: '压缩包上传', desc: 'zip / tar.gz 等归档，适合一次性导入代码', icon: <FileArchive size={18} /> },
  local: { title: '本地目录', desc: '服务器允许根目录下的本地路径', icon: <FolderOpen size={18} /> },
  empty: { title: '暂不接入', desc: '人工/文档项目，可稍后在数据源中补充', icon: <Database size={18} /> },
};

export default function ProjectOnboardingPage() {
  const navigate = useNavigate();
  const { user } = useAuth();
  const isAdmin = Boolean(user?.is_superuser) || String(user?.role ?? '').toLowerCase() === 'admin';
  const sourceTypes = availableSourceTypes(isAdmin);
  const [step, setStep] = useState(1);
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [sourceType, setSourceType] = useState<SourceType>('empty');
  const [gitUrl, setGitUrl] = useState('');
  const [gitBranch, setGitBranch] = useState('');
  const [excludeGlobs, setExcludeGlobs] = useState('');
  const [localPath, setLocalPath] = useState('');
  const [file, setFile] = useState<File | null>(null);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [cancelOpen, setCancelOpen] = useState(false);
  const [triggerIndex, setTriggerIndex] = useState(true);
  const [triggerScan, setTriggerScan] = useState(true);
  const [creating, setCreating] = useState(false);
  const [createdId, setCreatedId] = useState<string | null>(null);
  const [createdAt, setCreatedAt] = useState<string | null>(null);
  const [createError, setCreateError] = useState('');
  const [runTasks, setRunTasks] = useState<Array<{ key: string; title: string; status: string; message?: string }>>([]);
  const dirty = Boolean(name.trim() || description.trim() || sourceType !== 'empty' || gitUrl || localPath || file);

  useEffect(() => {
    if (!isAdmin && !sourceTypes.includes(sourceType)) setSourceType('empty');
  }, [isAdmin, sourceTypes, sourceType]);

  const validateStep1 = () => {
    const next: Record<string, string> = {};
    if (!name.trim()) next.name = '请填写项目名称';
    else if (name.trim().length < 2) next.name = '项目名称至少 2 个字符';
    setErrors(next);
    return Object.keys(next).length === 0;
  };
  const validateStep2 = () => {
    const next: Record<string, string> = {};
    if (!sourceTypes.includes(sourceType)) next.source = '当前账号无权选择该资料类型';
    if (sourceType === 'git' && !/^(https?:\/\/|git@|ssh:\/\/)/.test(gitUrl.trim())) next.gitUrl = '请填写合法的 Git 仓库地址（http(s)://、git@ 或 ssh://）';
    if (sourceType === 'local' && !localPath.trim()) next.localPath = '请填写本地目录路径';
    if (sourceType === 'upload' && !file) next.file = '请选择压缩包文件';
    setErrors(next);
    return Object.keys(next).length === 0;
  };

  const nextFrom1 = () => { if (validateStep1()) { setErrors({}); setStep(2); } };
  const nextFrom2 = () => { if (validateStep2()) { setErrors({}); setStep(3); } };
  const nextFrom3 = () => setStep(4);

  const create = async () => {
    setCreateError('');
    if (!validateStep1() || !validateStep2()) { setStep(errors.name ? 1 : 2); return; }
    setCreating(true);
    setRunTasks([]);
    let projectId: string | null = null;
    try {
      if (sourceType === 'upload' && file) {
        const project = await createProjectUpload(name.trim(), description.trim(), file);
        projectId = project.id;
      } else {
        const source_config = sourceType === 'local'
          ? { local_path: localPath.trim() }
          : sourceType === 'git'
            ? { git_url: gitUrl.trim(), branch: gitBranch.trim() || undefined, exclude_globs: excludeGlobs.split(/[\n,]/).map((s) => s.trim()).filter(Boolean) }
            : {};
        const project = await createProject({ name: name.trim(), description: description.trim(), source_type: sourceType, source_config });
        projectId = project.id;
      }
      setCreatedId(projectId);
      setCreatedAt(new Date().toISOString());

      const tasks: Array<{ key: string; title: string; status: string; message?: string }> = [];
      if (sourceType !== 'empty' && triggerIndex) {
        setRunTasks([{ key: 'index', title: '认知构建', status: 'running' }]);
        try {
          const task = await createCognitionBuildTask(projectId, { trigger: 'manual' });
          tasks.push({ key: 'index', title: '认知构建', status: 'success', message: `任务 ${task.task_id.slice(0, 8)} 已创建，可在数据源页查看索引进度` });
        } catch (err) {
          tasks.push({ key: 'index', title: '认知构建', status: 'error', message: extractErrorMessage(err, '创建认知构建任务失败，可稍后在数据源页重试') });
        }
        setRunTasks([...tasks]);
      }
      if (triggerScan) {
        setRunTasks([...tasks, { key: 'scan', title: '扫描画像并生成候选', status: 'running' }]);
        try {
          const res = await scanProjectProfile(projectId);
          let scanStatus = res.warnings?.length ? 'warning' : 'success';
          let message = res.warnings?.length ? `扫描完成，提示：${res.warnings.slice(0, 2).join('；')}` : '画像扫描完成';
          try {
            const rebuild = await rebuildProjectKnowledge(projectId);
            if (rebuild.status === 'noop') message += '；画像候选已是最新';
            else if (rebuild.pending) message += `；已生成 ${rebuild.pending} 条画像候选，待审批后展示`;
            else if (rebuild.batch_id) message += '；画像候选已提交';
          } catch (err) {
            scanStatus = 'warning';
            message += `；生成画像候选失败：${extractErrorMessage(err, '请稍后重试')}`;
          }
          tasks.push({ key: 'scan', title: '扫描画像并生成候选', status: scanStatus, message });
        } catch (err) {
          tasks.push({ key: 'scan', title: '扫描画像并生成候选', status: 'error', message: extractErrorMessage(err, '画像扫描失败，可稍后在数据源页重试') });
        }
        setRunTasks([...tasks]);
      }
      message.success('项目创建完成');
    } catch (err) {
      setCreateError(extractErrorMessage(err, '创建项目失败，请重试'));
    } finally {
      setCreating(false);
    }
  };

  const copyId = () => {
    if (!createdId) return;
    void navigator.clipboard?.writeText(createdId);
    message.success('项目 ID 已复制');
  };

  return (
    <div className="rr-page rr-page--reading" style={{ maxWidth: 960 }}>
      <PageHeader
        title="新建项目"
        subtitle="4 步完成项目创建；最后一步点击“创建项目”才会落库，中途取消不会产生孤儿项目。"
        actions={<Button variant="ghost" size="sm" onClick={() => (dirty && !createdId ? setCancelOpen(true) : navigate('/projects'))}>取消</Button>}
      />

      <div className="rr-panel" style={{ padding: '12px 16px' }}>
        <ol style={{ listStyle: 'none', display: 'flex', alignItems: 'center', gap: 8, margin: 0, padding: 0, flexWrap: 'wrap' }} aria-label="创建项目步骤">
          {STEPS.map((s, idx) => {
            const active = step === s.n;
            const done = step > s.n || (!!createdId && s.n === 4);
            return (
              <li key={s.n} style={{ display: 'flex', alignItems: 'center', gap: 8, flex: '1 1 150px', minWidth: 130 }}>
                <span aria-current={active ? 'step' : undefined} style={{ width: 26, height: 26, borderRadius: '50%', display: 'inline-flex', alignItems: 'center', justifyContent: 'center', fontSize: 'var(--text-xs)', fontWeight: 600, background: done ? 'var(--state-success)' : active ? 'var(--rr-accent)' : 'var(--color-bg-secondary)', color: done || active ? 'var(--color-text-inverse)' : 'var(--color-text-tertiary)', flexShrink: 0 }}>
                  {done ? <Check size={14} /> : s.n}
                </span>
                <span style={{ fontSize: 'var(--text-sm)', fontWeight: active ? 600 : 400, color: active ? 'var(--color-text-primary)' : done ? 'var(--color-text-secondary)' : 'var(--color-text-tertiary)' }}>{s.label}</span>
                {idx < STEPS.length - 1 && <span style={{ flex: 1, height: 1, background: 'var(--color-border)', minWidth: 12 }} aria-hidden />}
              </li>
            );
          })}
        </ol>
      </div>

      <div className="rr-panel rr-panel--lg" style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
        {step === 1 && (
          <>
            <div>
              <h2 className="rr-section-title" style={{ marginBottom: 4 }}>基本信息</h2>
              <p className="rr-muted">填写项目名称与业务描述，后续可在项目设置中修改。</p>
            </div>
            <FormField label="项目名称" required error={errors.name} htmlFor="onboarding-name">
              <input id="onboarding-name" className="knowledge-input" value={name} onChange={(e) => { setName(e.target.value); setErrors((er) => ({ ...er, name: '' })); }} placeholder="如：中方诊药云系统-标杆基准" aria-invalid={!!errors.name} />
            </FormField>
            <FormField label="项目描述 / 业务领域" help="描述项目定位、业务范围与主要使用场景" htmlFor="onboarding-desc">
              <textarea id="onboarding-desc" className="knowledge-input" style={{ height: 100, padding: '8px 10px', resize: 'vertical' }} value={description} onChange={(e) => setDescription(e.target.value)} placeholder="如：多仓库云 HIS，覆盖药库、门诊收费与医保结算…" />
            </FormField>
            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
              <Button variant="primary" icon={<ArrowRight size={14} />} onClick={nextFrom1}>下一步：接入资料</Button>
            </div>
          </>
        )}

        {step === 2 && (
          <>
            <div>
              <h2 className="rr-section-title" style={{ marginBottom: 4 }}>接入资料</h2>
              <p className="rr-muted">选择项目资料类型；创建后仍可在“数据源”中新增更多来源。</p>
            </div>
            {errors.source && <div className="rr-banner error">{errors.source}</div>}
            <div role="radiogroup" aria-label="资料类型" style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(190px, 1fr))', gap: 10 }}>
              {sourceTypes.map((type) => {
                const card = SOURCE_CARDS[type];
                const active = sourceType === type;
                return (
                  <button key={type} type="button" role="radio" aria-checked={active} onClick={() => { setSourceType(type); setErrors({}); }} style={{ textAlign: 'left', padding: '12px 14px', borderRadius: 'var(--radius-md)', border: `1px solid ${active ? 'var(--rr-accent)' : 'var(--color-border)'}`, background: active ? 'var(--rr-accent-bg)' : 'var(--color-surface)', cursor: 'pointer', color: 'inherit' }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontWeight: 600, fontSize: 'var(--text-sm)' }}>
                      <span style={{ color: active ? 'var(--rr-accent)' : 'var(--color-text-secondary)' }}>{card.icon}</span>
                      {card.title}
                      {active && <CheckCircle2 size={14} style={{ marginLeft: 'auto', color: 'var(--rr-accent)' }} />}
                    </div>
                    <div className="rr-muted" style={{ marginTop: 5, lineHeight: 1.5 }}>{card.desc}</div>
                  </button>
                );
              })}
            </div>

            {sourceType === 'empty' && <div className="rr-banner info">该类型无需接入资料，可直接进入下一步初始化认知配置。</div>}
            {sourceType === 'git' && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
                <FormField label="Git 仓库地址" required error={errors.gitUrl} htmlFor="onboarding-git"><input id="onboarding-git" className="knowledge-input mono" value={gitUrl} onChange={(e) => { setGitUrl(e.target.value); setErrors((er) => ({ ...er, gitUrl: '' })); }} placeholder="https://github.com/org/repo.git" /></FormField>
                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}>
                  <FormField label="分支" htmlFor="onboarding-branch"><input id="onboarding-branch" className="knowledge-input" value={gitBranch} onChange={(e) => setGitBranch(e.target.value)} placeholder="main" /></FormField>
                  <FormField label="排除 glob" help="逗号分隔" htmlFor="onboarding-glob"><input id="onboarding-glob" className="knowledge-input" value={excludeGlobs} onChange={(e) => setExcludeGlobs(e.target.value)} placeholder="**/node_modules/**, **/dist/**" /></FormField>
                </div>
              </div>
            )}
            {sourceType === 'local' && <FormField label="本地目录路径" required error={errors.localPath} help="需位于服务端允许的根目录内" htmlFor="onboarding-local"><input id="onboarding-local" className="knowledge-input mono" value={localPath} onChange={(e) => { setLocalPath(e.target.value); setErrors((er) => ({ ...er, localPath: '' })); }} placeholder="/repos/your-project" /></FormField>}
            {sourceType === 'upload' && (
              <FormField label="压缩包文件" required error={errors.file} help="支持 zip / tar.gz / tgz / tar" htmlFor="onboarding-upload">
                <input id="onboarding-upload" type="file" accept=".zip,.tar.gz,.tgz,.tar" onChange={(e) => { setFile(e.target.files?.[0] ?? null); setErrors((er) => ({ ...er, file: '' })); }} />
              </FormField>
            )}

            <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8 }}>
              <Button variant="ghost" icon={<ArrowLeft size={14} />} onClick={() => setStep(1)}>上一步</Button>
              <Button variant="primary" onClick={nextFrom2}>下一步：初始化认知 <ArrowRight size={14} /></Button>
            </div>
          </>
        )}

        {step === 3 && (
          <>
            <div>
              <h2 className="rr-section-title" style={{ marginBottom: 4 }}>初始化认知</h2>
              <p className="rr-muted">选择项目创建后立即执行的初始化动作（可选，稍后也可在数据源页执行）。</p>
            </div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              <label style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '10px 12px', border: '1px solid var(--color-border)', borderRadius: 'var(--radius-md)' }}>
                <Checkbox checked={triggerIndex} disabled={sourceType === 'empty'} onChange={(e) => setTriggerIndex(e.target.checked)} />
                <span><strong style={{ fontSize: 'var(--text-sm)' }}>启动认知构建</strong><span className="rr-muted" style={{ display: 'block' }}>{sourceType === 'empty' ? '暂不接入资料时不执行认知构建' : '创建异步构建任务：解析代码模块、依赖与 Git 历史'}</span></span>
              </label>
              <label style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '10px 12px', border: '1px solid var(--color-border)', borderRadius: 'var(--radius-md)' }}>
                <Checkbox checked={triggerScan} onChange={(e) => setTriggerScan(e.target.checked)} />
                <span><strong style={{ fontSize: 'var(--text-sm)' }}>扫描画像并生成候选</strong><span className="rr-muted" style={{ display: 'block' }}>扫描项目画像基础数据，并提交知识画像候选等待审批</span></span>
              </label>
            </div>
            <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8 }}>
              <Button variant="ghost" icon={<ArrowLeft size={14} />} onClick={() => setStep(2)}>上一步</Button>
              <Button variant="primary" onClick={nextFrom3}>下一步：确认并完成 <ArrowRight size={14} /></Button>
            </div>
          </>
        )}

        {step === 4 && (
          <>
            {!createdId ? (
              <>
                <div>
                  <h2 className="rr-section-title" style={{ marginBottom: 4 }}>确认并创建项目</h2>
                  <p className="rr-muted">确认以下信息后点击“创建项目”；在此之前不会写入任何项目数据。</p>
                </div>
                {createError && <ErrorState compact title="创建项目失败" description={createError} onRetry={() => void create()} />}
                <div className="rr-panel" style={{ background: 'var(--color-bg)' }}>
                  <dl className="rr-definition" style={{ gridTemplateColumns: '110px minmax(0, 1fr)' }}>
                    <dt>项目名称</dt><dd>{name}</dd>
                    <dt>项目描述</dt><dd>{description || '—'}</dd>
                    <dt>资料类型</dt><dd>{SOURCE_CARDS[sourceType].title}{sourceType === 'git' ? ` · ${gitUrl}` : sourceType === 'local' ? ` · ${localPath}` : sourceType === 'upload' && file ? ` · ${file.name}` : ''}</dd>
                    <dt>初始化动作</dt><dd>{[sourceType !== 'empty' && triggerIndex ? '认知构建' : null, triggerScan ? '扫描画像并生成候选' : null].filter(Boolean).join('、') || '暂不执行，稍后在数据源页初始化'}</dd>
                  </dl>
                </div>
                <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8 }}>
                  <Button variant="ghost" icon={<ArrowLeft size={14} />} disabled={creating} onClick={() => setStep(3)}>上一步</Button>
                  <Button variant="primary" icon={<Rocket size={14} />} loading={creating} onClick={() => void create()}>创建项目</Button>
                </div>
              </>
            ) : (
              <>
                <div className="rr-empty" style={{ padding: '12px 0' }}>
                  <span className="rr-empty-icon" style={{ background: 'var(--state-success-bg)', color: 'var(--state-success)' }}><CheckCircle2 size={22} /></span>
                  <div className="rr-empty-title">项目创建成功</div>
                  <div className="rr-empty-desc">「{name}」已创建于 {formatDateTime(createdAt)}。你可以进入项目查看总览，或继续在数据源页添加更多资料。</div>
                </div>
                {runTasks.length > 0 && (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                    {runTasks.map((task) => (
                      <TaskFeedback key={task.key} family={task.key === 'index' ? 'index' : 'profile_scan'} status={task.status} title={task.title} message={task.message} />
                    ))}
                  </div>
                )}
                <div className="rr-panel" style={{ background: 'var(--color-bg)', display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                  <span className="rr-muted">项目 ID</span><code className="mono">{createdId}</code>
                  <button type="button" className="rr-copy-btn" aria-label="复制项目 ID" onClick={copyId}><Copy size={13} /></button>
                </div>
                <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', justifyContent: 'flex-end' }}>
                  <Link to={`/projects/${createdId}/sources`}><Button variant="secondary" icon={<Database size={14} />}>查看数据源 / 添加更多</Button></Link>
                  <Link to={`/projects/${createdId}`}><Button variant="primary" icon={<Sparkles size={14} />}>进入项目</Button></Link>
                </div>
              </>
            )}
          </>
        )}
      </div>

      <ConfirmDialog open={cancelOpen} title="取消创建项目？" description="已填写的内容尚未创建项目，取消后将丢失且不会留下孤儿项目。" confirmText="放弃并返回项目列表" danger onCancel={() => setCancelOpen(false)} onConfirm={() => { setCancelOpen(false); navigate('/projects'); }} />
    </div>
  );
}
