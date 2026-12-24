import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Input, Select, message } from 'antd';
import { createProject, createProjectUpload, indexProject, scanProjectProfile } from '@/api/projects';
import { putKnowledgeProfile } from '@/api/knowledge';
import Button from '@/components/ui/Button';
import PageHeader from '@/components/ui/PageHeader';
import { useAuth } from '@/context/AuthContext';

export type SourceType = 'empty' | 'local' | 'git' | 'upload';

export function availableSourceTypes(isAdmin: boolean): SourceType[] {
  return isAdmin ? ['empty', 'upload', 'local', 'git'] : ['empty'];
}

function extractErrorMessage(err: unknown, fallback: string): string {
  const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  if (typeof detail === 'string') return detail;
  if (detail && typeof detail === 'object' && 'error' in detail) {
    const inner = (detail as { error?: { message?: string } }).error;
    if (inner?.message) return inner.message;
  }
  return fallback;
}

export default function ProjectOnboardingPage() {
  const navigate = useNavigate();
  const { user } = useAuth();
  const isAdmin = Boolean(user?.is_superuser) || String(user?.role ?? '').toLowerCase() === 'admin';
  const sourceTypes = availableSourceTypes(isAdmin);
  const [step, setStep] = useState(1);
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [sourceType, setSourceType] = useState<SourceType>('empty');
  const [localPath, setLocalPath] = useState('');
  const [gitUrl, setGitUrl] = useState('');
  const [gitBranch, setGitBranch] = useState('');
  const [file, setFile] = useState<File | null>(null);
  const [projectId, setProjectId] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [scanMessage, setScanMessage] = useState('');
  const [indexMessage, setIndexMessage] = useState('');
  const [profileName, setProfileName] = useState('');
  const [profileDescription, setProfileDescription] = useState('');
  const [profileArchitecture, setProfileArchitecture] = useState('');
  const [profileTechStack, setProfileTechStack] = useState('');

  const createAndContinue = async () => {
    if (!name.trim()) {
      message.warning('请填写项目名称');
      return;
    }
    if (!sourceTypes.includes(sourceType)) {
      message.warning('当前账号仅支持创建非代码项目');
      return;
    }
    if (sourceType === 'upload' && !file) {
      message.warning('请选择压缩包文件');
      return;
    }
    if (sourceType === 'local' && !localPath.trim()) {
      message.warning('请填写本地目录路径');
      return;
    }
    if (sourceType === 'git' && !gitUrl.trim()) {
      message.warning('请填写 Git 仓库地址');
      return;
    }
    setLoading(true);
    try {
      let project;
      if (sourceType === 'upload' && file) {
        project = await createProjectUpload(name.trim(), description.trim(), file);
      } else {
        const source_config =
          sourceType === 'local'
            ? { local_path: localPath.trim() }
            : sourceType === 'git'
              ? { git_url: gitUrl.trim(), branch: gitBranch.trim() || undefined }
              : {};
        project = await createProject({
          name: name.trim(),
          description: description.trim(),
          source_type: sourceType,
          source_config,
        });
      }
      setProjectId(project.id);
      setProfileName(project.name);
      setProfileDescription(description.trim() || project.description || '');
      setStep(3);
    } catch (err) {
      message.error(extractErrorMessage(err, '创建项目失败'));
    } finally {
      setLoading(false);
    }
  };

  const runScan = async () => {
    if (!projectId) return;
    setLoading(true);
    try {
      const res = await scanProjectProfile(projectId);
      setScanMessage(
        res.warnings && res.warnings.length > 0
          ? `扫描完成，提示：${res.warnings.join('；')}`
          : '扫描完成',
      );
    } catch (err) {
      setScanMessage(extractErrorMessage(err, '扫描失败，可稍后在项目内重试'));
    } finally {
      setLoading(false);
    }
  };

  const runIndex = async () => {
    if (!projectId) return;
    setLoading(true);
    try {
      const res = await indexProject(projectId);
      setIndexMessage(`索引${res.status === 'ready' ? '完成' : res.status}${res.errors?.length ? `：${res.errors[0]}` : ''}`);
    } catch (err) {
      setIndexMessage(extractErrorMessage(err, '索引失败，可稍后在数据源页重试'));
    } finally {
      setLoading(false);
    }
  };

  const submitInitialProfile = async () => {
    if (!projectId) return;
    if (!profileName.trim() || !profileDescription.trim()) {
      message.warning('请填写画像名称与描述，或直接跳过');
      return;
    }
    setLoading(true);
    try {
      const res = await putKnowledgeProfile(projectId, {
        operation_id: `onboarding-profile:${projectId}:${Date.now()}`,
        profile: {
          name: profileName.trim(),
          description: profileDescription.trim(),
          architecture: profileArchitecture.trim() || '未识别架构风格',
          tech_stack: profileTechStack
            .split(',')
            .map((s) => s.trim())
            .filter(Boolean),
        },
      });
      message.success(`初始认知候选已提交（${res.status ?? 'pending_review'}）`);
      navigate(`/projects/${projectId}`);
    } catch (err) {
      message.error(extractErrorMessage(err, '提交初始认知失败'));
    } finally {
      setLoading(false);
    }
  };

  return (
    <div>
      <PageHeader title="新建项目" subtitle={`步骤 ${step} / 4`} />
      <div style={{ maxWidth: 560, display: 'flex', flexDirection: 'column', gap: '12px' }}>
        {step === 1 && (
          <>
            <label>
              项目名称 *
              <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="输入项目名称" />
            </label>
            <label>
              项目描述 / 业务领域
              <Input.TextArea
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                rows={3}
                placeholder="项目定位、业务领域"
              />
            </label>
            <label>
              项目类型
              <Select
                value={sourceType}
                onChange={(value) => setSourceType(value as SourceType)}
                style={{ width: '100%' }}
                options={sourceTypes.map((value) => {
                  if (value === 'empty') {
                    return { value, label: '非代码 / 文档 / 人工项目（可跳过接入资料）' };
                  }
                  if (value === 'upload') return { value, label: '压缩包上传（管理员）' };
                  if (value === 'local') return { value, label: '本地目录（管理员）' };
                  return { value, label: 'Git 仓库（管理员）' };
                })}
              />
            </label>
            <div>
              <Button variant="accent" onClick={() => setStep(2)} disabled={!name.trim()}>
                下一步：接入资料
              </Button>
            </div>
          </>
        )}

        {step === 2 && (
          <>
            {sourceType === 'empty' && (
              <p style={{ fontSize: '13px', color: 'var(--color-text-tertiary)' }}>
                仅文档/人工项目可跳过接入资料，创建后在项目内手动沉淀知识画像与约束。
              </p>
            )}
            {sourceType === 'local' && (
              <label>
                本地目录路径
                <Input value={localPath} onChange={(e) => setLocalPath(e.target.value)} placeholder="/app/data/imports/..." />
              </label>
            )}
            {sourceType === 'git' && (
              <>
                <label>
                  Git 仓库地址
                  <Input value={gitUrl} onChange={(e) => setGitUrl(e.target.value)} placeholder="https://..." />
                </label>
                <label>
                  分支（可选）
                  <Input value={gitBranch} onChange={(e) => setGitBranch(e.target.value)} placeholder="main" />
                </label>
              </>
            )}
            {sourceType === 'upload' && (
              <label>
                压缩包（zip / tar.gz / tgz / tar）
                <input type="file" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
              </label>
            )}
            <div style={{ display: 'flex', gap: '8px' }}>
              <Button variant="ghost" onClick={() => setStep(1)} disabled={loading}>上一步</Button>
              <Button variant="accent" onClick={createAndContinue} disabled={loading}>
                {loading ? '创建中...' : '创建项目并继续'}
              </Button>
            </div>
          </>
        )}

        {step === 3 && (
          <>
            <p style={{ fontSize: '13px' }}>项目已创建。可立即执行初次发现（可选）：</p>
            <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
              {sourceType !== 'empty' && (
                <Button variant="ghost" onClick={runIndex} disabled={loading}>触发代码索引</Button>
              )}
              <Button variant="ghost" onClick={runScan} disabled={loading}>扫描项目画像</Button>
            </div>
            {indexMessage && <div style={{ fontSize: '12px' }}>{indexMessage}</div>}
            {scanMessage && <div style={{ fontSize: '12px' }}>{scanMessage}</div>}
            <div style={{ display: 'flex', gap: '8px' }}>
              <Button variant="ghost" onClick={() => setStep(4)}>跳过 / 下一步</Button>
            </div>
          </>
        )}

        {step === 4 && (
          <>
            <p style={{ fontSize: '13px' }}>初始认知（可选）：提交 ProjectProfile 候选，人工来源进入知识治理流程。</p>
            <label>
              项目画像名称
              <Input value={profileName} onChange={(e) => setProfileName(e.target.value)} />
            </label>
            <label>
              项目定位 / 描述
              <Input.TextArea
                rows={3}
                value={profileDescription}
                onChange={(e) => setProfileDescription(e.target.value)}
              />
            </label>
            <label>
              架构摘要
              <Input value={profileArchitecture} onChange={(e) => setProfileArchitecture(e.target.value)} />
            </label>
            <label>
              技术栈（逗号分隔）
              <Input value={profileTechStack} onChange={(e) => setProfileTechStack(e.target.value)} />
            </label>
            <div style={{ display: 'flex', gap: '8px' }}>
              <Button
                variant="ghost"
                onClick={() => projectId && navigate(`/projects/${projectId}`)}
              >
                跳过并完成
              </Button>
              <Button variant="accent" onClick={submitInitialProfile} disabled={loading}>
                {loading ? '提交中...' : '提交初始认知并完成'}
              </Button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
