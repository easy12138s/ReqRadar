import { useState, useRef } from 'react';
import type { ReactNode } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { Spin, Empty, Modal, Input, Upload, message } from 'antd';
import {
  Plus, MessageSquare, BookOpen, Rocket, Clock,
  Settings, UserCircle, Database, AlertCircle,
  FolderOpen, GitBranch, Upload as UploadIcon,
} from 'lucide-react';
import { listProjects, createProject, createProjectUpload, updateProject, deleteProject } from '@/api/projects';
import type { ProjectResponse, ProjectStats } from '@/api/projects';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';
import { formatTimeAgo } from '@/utils/format';

/** 新建项目来源类型 */
type CreateSourceType = 'local' | 'git' | 'upload';

interface CreateSourceOption {
  value: CreateSourceType;
  label: string;
  description: string;
  icon: ReactNode;
}

const createSourceOptions: CreateSourceOption[] = [
  {
    value: 'local',
    label: '本地目录',
    description: '指定服务器本地项目路径',
    icon: <FolderOpen size={18} />,
  },
  {
    value: 'git',
    label: 'Git 仓库',
    description: '从 Git 仓库克隆',
    icon: <GitBranch size={18} />,
  },
  {
    value: 'upload',
    label: '压缩包上传',
    description: '上传 ZIP 压缩包',
    icon: <UploadIcon size={18} />,
  },
];

/** 项目状态徽章配置 */
interface BadgeConfig {
  color: string;
  bg: string;
  border: string;
  label: string;
}

/** 根据项目状态返回徽章配置：archived=灰点，其他视为 active=绿点 */
function getProjectBadge(status: string): BadgeConfig {
  if (status === 'archived') {
    return { color: '#6B7280', bg: '#F3F4F6', border: '#E5E7EB', label: '归档' };
  }
  return { color: '#16A34A', bg: '#F0FDF4', border: '#BBF7D0', label: '活跃' };
}

/** 项目状态徽章：圆点 + 文案 */
function ProjectStatusBadge({ status }: { status: string }) {
  const cfg = getProjectBadge(status);
  return (
    <span
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        gap: '4px',
        fontSize: 'var(--text-xs)',
        fontWeight: 500,
        color: cfg.color,
        background: cfg.bg,
        border: `1px solid ${cfg.border}`,
        padding: '2px 8px',
        borderRadius: '9999px',
        whiteSpace: 'nowrap',
        lineHeight: 1.4,
      }}
    >
      <span
        style={{
          width: '6px',
          height: '6px',
          minWidth: '6px',
          borderRadius: '50%',
          background: cfg.color,
        }}
      />
      {cfg.label}
    </span>
  );
}

/** 统计单项：图标 + 值 + 标签 */
function StatItem({ icon, value, label }: { icon: ReactNode; value: string; label: string }) {
  return (
    <span
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        gap: '4px',
        fontSize: 'var(--text-xs)',
        color: 'var(--color-text-tertiary)',
        whiteSpace: 'nowrap',
      }}
    >
      {icon}
      <span>{value}</span>
      {label && <span>{label}</span>}
    </span>
  );
}

/** 操作链接按钮：紫色文字，hover 变深 */
function ActionLink({ icon, label, onClick }: { icon: ReactNode; label: string; onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        gap: '4px',
        fontSize: 'var(--text-sm)',
        color: '#7C3AED',
        background: 'transparent',
        border: 'none',
        cursor: 'pointer',
        whiteSpace: 'nowrap',
        padding: 0,
        transition: 'color var(--transition-fast)',
      }}
      onMouseEnter={(e) => {
        e.currentTarget.style.color = '#6D28D9';
      }}
      onMouseLeave={(e) => {
        e.currentTarget.style.color = '#7C3AED';
      }}
    >
      {icon}
      {label}
    </button>
  );
}

interface ProjectCardProps {
  project: ProjectResponse;
  stats?: ProjectStats;
  onSettings: (project: ProjectResponse) => void;
}

/** 项目卡片：展示项目名称、状态、描述、统计与操作 */
function ProjectCard({ project, stats, onSettings }: ProjectCardProps) {
  const navigate = useNavigate();

  const formatStat = (n: number | undefined): string =>
    n != null ? String(n) : '-';

  const statsItems = [
    { icon: <MessageSquare size={14} />, value: formatStat(stats?.session_count), label: '会话' },
    { icon: <BookOpen size={14} />, value: formatStat(stats?.knowledge_count), label: '知识' },
    { icon: <Rocket size={14} />, value: formatStat(stats?.release_count), label: '发布' },
  ];

  return (
    <div
      style={{
        background: 'var(--color-surface)',
        border: '1px solid var(--color-border)',
        borderRadius: 'var(--radius-md)',
        boxShadow: 'var(--shadow-sm)',
        padding: '20px',
        display: 'flex',
        flexDirection: 'column',
        gap: '12px',
        transition: 'box-shadow var(--transition-normal), border-color var(--transition-normal)',
      }}
      onMouseEnter={(e) => {
        e.currentTarget.style.boxShadow = 'var(--shadow-md)';
        e.currentTarget.style.borderColor = '#D1D5DB';
      }}
      onMouseLeave={(e) => {
        e.currentTarget.style.boxShadow = 'var(--shadow-sm)';
        e.currentTarget.style.borderColor = 'var(--color-border)';
      }}
    >
      {/* 标题行：项目名 + 状态徽章 */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: '8px',
          minWidth: 0,
        }}
      >
        <h3
          style={{
            fontSize: 'var(--text-base)',
            fontWeight: 600,
            color: 'var(--color-text-primary)',
            margin: 0,
            whiteSpace: 'nowrap',
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            minWidth: 0,
          }}
        >
          {project.name}
        </h3>
        <ProjectStatusBadge status={project.status} />
      </div>

      {/* 描述：截断 2 行 */}
      <p
        style={{
          fontSize: 'var(--text-sm)',
          color: 'var(--color-text-tertiary)',
          margin: 0,
          lineHeight: 1.5,
          display: '-webkit-box',
          WebkitLineClamp: 2,
          WebkitBoxOrient: 'vertical',
          overflow: 'hidden',
          minHeight: '39px',
        }}
      >
        {project.description || '暂无描述'}
      </p>

      {/* 统计行 */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: '16px',
          flexWrap: 'wrap',
        }}
      >
        {statsItems.map((s, i) => (
          <StatItem key={i} icon={s.icon} value={s.value} label={s.label} />
        ))}
        <StatItem icon={<Clock size={14} />} value={formatTimeAgo(project.updated_at)} label="" />
      </div>

      {/* 操作行 */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: '16px',
          paddingTop: '12px',
          borderTop: '1px solid var(--color-divider)',
        }}
      >
        <ActionLink
          icon={<UserCircle size={14} />}
          label="查看画像"
          onClick={() => navigate(`/projects/${project.id}/profile`)}
        />
        <ActionLink
          icon={<Database size={14} />}
          label="知识库"
          onClick={() => navigate(`/knowledge/${project.id}`)}
        />
        <button
          type="button"
          onClick={() => onSettings(project)}
          aria-label="项目设置"
          title="项目设置（编辑名称与描述）"
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            justifyContent: 'center',
            width: '28px',
            height: '28px',
            border: 'none',
            background: 'transparent',
            color: 'var(--color-text-quaternary)',
            cursor: 'pointer',
            borderRadius: 'var(--radius-sm)',
            marginLeft: 'auto',
            transition: 'color var(--transition-fast), background var(--transition-fast)',
          }}
          onMouseEnter={(e) => {
            e.currentTarget.style.color = 'var(--color-text-secondary)';
            e.currentTarget.style.background = 'var(--color-bg-secondary)';
          }}
          onMouseLeave={(e) => {
            e.currentTarget.style.color = 'var(--color-text-quaternary)';
            e.currentTarget.style.background = 'transparent';
          }}
        >
          <Settings size={15} />
        </button>
      </div>
    </div>
  );
}

export default function ProjectsPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [createModalOpen, setCreateModalOpen] = useState(false);
  const [createSource, setCreateSource] = useState<CreateSourceType>('local');
  const [formName, setFormName] = useState('');
  const [formDesc, setFormDesc] = useState('');
  const [formGitUrl, setFormGitUrl] = useState('');
  const [formGitBranch, setFormGitBranch] = useState('');
  const [formLocalPath, setFormLocalPath] = useState('');
  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const submittingRef = useRef(false);
  const [settingsProject, setSettingsProject] = useState<ProjectResponse | null>(null);
  const [settingsName, setSettingsName] = useState('');
  const [settingsDesc, setSettingsDesc] = useState('');

  const { data, isLoading, isError } = useQuery({
    queryKey: ['projects'],
    queryFn: () => listProjects({ limit: 100 }),
  });

  const projects = data?.items ?? [];
  const statsMap = data?.stats;

  const createMutation = useMutation({
    mutationFn: async () => {
      const description = formDesc || undefined;
      if (createSource === 'upload') {
        if (!uploadFile) throw new Error('请选择 ZIP 文件');
        return createProjectUpload(formName, formDesc || '', uploadFile);
      }
      if (createSource === 'git') {
        return createProject({
          name: formName,
          description,
          source_type: 'git',
          source_config: { git_url: formGitUrl, branch: formGitBranch || undefined },
        });
      }
      // local
      return createProject({
        name: formName,
        description,
        source_type: 'local',
        source_config: { local_path: formLocalPath },
      });
    },
    onSuccess: (project) => {
      submittingRef.current = false;
      message.success('项目创建成功');
      closeCreateModal();
      queryClient.invalidateQueries({ queryKey: ['projects'] });
      navigate(`/projects/${project.id}/profile`);
    },
    onError: () => {
      submittingRef.current = false;
      message.error('创建项目失败，请重试');
    },
  });

  const updateMutation = useMutation({
    mutationFn: (payload: { projectId: string; name: string; description: string }) =>
      updateProject(payload.projectId, {
        name: payload.name,
        description: payload.description,
      }),
    onSuccess: () => {
      message.success('项目设置已保存');
      setSettingsProject(null);
      void queryClient.invalidateQueries({ queryKey: ['projects'] });
    },
    onError: (err: unknown) => {
      const data = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
      message.error(typeof data === 'string' ? data : '保存项目设置失败，请重试');
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (projectId: string) => deleteProject(projectId),
    onSuccess: () => {
      message.success('项目已删除，相关知识已归档');
      setSettingsProject(null);
      void queryClient.invalidateQueries({ queryKey: ['projects'] });
      void queryClient.invalidateQueries({ queryKey: ['knowledge'] });
    },
    onError: (err: unknown) => {
      const data = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
      message.error(typeof data === 'string' ? data : '删除项目失败，请稍后重试');
    },
  });

  const handleDeleteProject = () => {
    if (!settingsProject) return;
    const target = settingsProject;
    Modal.confirm({
      title: '删除项目',
      content: `确定删除项目「${target.name}」吗？项目将被停用，其长期知识会被归档并保留审计记录。`,
      okText: '删除',
      okType: 'danger',
      cancelText: '取消',
      onOk: () => deleteMutation.mutateAsync(target.id),
    });
  };

  const openSettings = (project: ProjectResponse) => {
    setSettingsProject(project);
    setSettingsName(project.name);
    setSettingsDesc(project.description ?? '');
  };

  const handleSaveSettings = () => {
    if (!settingsProject) return;
    const name = settingsName.trim();
    if (!name) {
      message.warning('项目名称不能为空');
      return;
    }
    updateMutation.mutate({
      projectId: settingsProject.id,
      name,
      description: settingsDesc.trim(),
    });
  };

  const closeCreateModal = () => {
    if (submittingRef.current) return;
    setCreateModalOpen(false);
    setCreateSource('local');
    setFormName('');
    setFormDesc('');
    setFormGitUrl('');
    setFormGitBranch('');
    setFormLocalPath('');
    setUploadFile(null);
  };

  const handleCreate = () => {
    if (!formName.trim()) {
      message.warning('请输入项目名称');
      return;
    }
    if (createSource === 'git' && !formGitUrl.trim()) {
      message.warning('请输入 Git 仓库地址');
      return;
    }
    if (createSource === 'local' && !formLocalPath.trim()) {
      message.warning('请输入本地路径');
      return;
    }
    if (createSource === 'upload' && !uploadFile) {
      message.warning('请选择 ZIP 文件');
      return;
    }
    submittingRef.current = true;
    createMutation.mutate();
  };

  return (
    <div>
      <PageHeader
        title="项目管理"
        subtitle="管理你的分析项目和数据源"
        actions={
          <Button
            variant="primary"
            icon={<Plus size={16} />}
            onClick={() => setCreateModalOpen(true)}
          >
            新建项目
          </Button>
        }
      />

      {isLoading ? (
        <div style={{ display: 'flex', justifyContent: 'center', padding: '80px 0' }}>
          <Spin size="large" />
        </div>
      ) : isError ? (
        <div
          style={{
            background: 'var(--color-surface)',
            border: '1px solid var(--color-border)',
            borderRadius: 'var(--radius-md)',
            padding: '60px 24px',
            textAlign: 'center',
          }}
        >
          <AlertCircle size={32} style={{ color: 'var(--state-error)', marginBottom: '12px' }} />
          <p
            style={{
              margin: '0 0 8px 0',
              fontSize: 'var(--text-base)',
              color: 'var(--color-text-primary)',
            }}
          >
            加载项目列表失败
          </p>
          <p style={{ margin: 0, fontSize: 'var(--text-sm)', color: 'var(--color-text-tertiary)' }}>
            请检查网络连接后刷新页面重试
          </p>
        </div>
      ) : projects.length === 0 ? (
        <div
          style={{
            background: 'var(--color-surface)',
            border: '1px solid var(--color-border)',
            borderRadius: 'var(--radius-md)',
            padding: '60px 24px',
            textAlign: 'center',
          }}
        >
          <Empty
            image={Empty.PRESENTED_IMAGE_SIMPLE}
            description={
              <span style={{ color: 'var(--color-text-tertiary)' }}>
                暂无项目，点击右上角"新建项目"开始管理你的分析项目
              </span>
            }
          />
        </div>
      ) : (
        <div
          style={{
            display: 'grid',
            gridTemplateColumns: 'repeat(3, 1fr)',
            gap: '20px',
          }}
        >
          {projects.map((p) => (
            <ProjectCard key={p.id} project={p} stats={statsMap?.[p.id]} onSettings={openSettings} />
          ))}
        </div>
      )}

      <Modal
        title="新建项目"
        open={createModalOpen}
        onCancel={closeCreateModal}
        onOk={handleCreate}
        confirmLoading={createMutation.isPending}
        okText="创建"
        cancelText="取消"
        maskClosable={!createMutation.isPending}
        width={520}
        destroyOnClose
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: '16px', paddingTop: '8px' }}>
          {/* 来源类型选择 */}
          <div>
            <label style={{ display: 'block', fontSize: 'var(--text-sm)', fontWeight: 500, marginBottom: '8px' }}>
              来源类型 <span style={{ color: '#DC2626' }}>*</span>
            </label>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: '8px' }}>
              {createSourceOptions.map((opt) => {
                const active = createSource === opt.value;
                return (
                  <button
                    key={opt.value}
                    type="button"
                    onClick={() => setCreateSource(opt.value)}
                    style={{
                      display: 'flex',
                      flexDirection: 'column',
                      alignItems: 'center',
                      gap: '6px',
                      padding: '12px 8px',
                      border: `1px solid ${active ? '#7C3AED' : 'var(--color-border)'}`,
                      borderRadius: 'var(--radius-sm)',
                      background: active ? '#FAF5FF' : 'var(--color-surface)',
                      color: active ? '#6D28D9' : 'var(--color-text-primary)',
                      cursor: 'pointer',
                      transition: 'all var(--transition-fast)',
                    }}
                  >
                    {opt.icon}
                    <span style={{ fontSize: 'var(--text-sm)', fontWeight: 500 }}>{opt.label}</span>
                    <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)', textAlign: 'center' }}>
                      {opt.description}
                    </span>
                  </button>
                );
              })}
            </div>
          </div>

          {/* 项目名称 */}
          <div>
            <label style={{ display: 'block', fontSize: 'var(--text-sm)', fontWeight: 500, marginBottom: '6px' }}>
              项目名称 <span style={{ color: '#DC2626' }}>*</span>
            </label>
            <Input
              value={formName}
              onChange={(e) => setFormName(e.target.value)}
              placeholder="my-project"
              maxLength={64}
            />
          </div>

          {/* 项目描述 */}
          <div>
            <label style={{ display: 'block', fontSize: 'var(--text-sm)', fontWeight: 500, marginBottom: '6px' }}>
              项目描述
            </label>
            <Input.TextArea
              value={formDesc}
              onChange={(e) => setFormDesc(e.target.value)}
              placeholder="简要描述项目（可选）"
              rows={2}
              maxLength={500}
            />
          </div>

          {/* 来源配置 - 根据类型显示 */}
          {createSource === 'local' && (
            <div>
              <label style={{ display: 'block', fontSize: 'var(--text-sm)', fontWeight: 500, marginBottom: '6px' }}>
                本地路径 <span style={{ color: '#DC2626' }}>*</span>
              </label>
              <Input
                value={formLocalPath}
                onChange={(e) => setFormLocalPath(e.target.value)}
                placeholder="/path/to/your/project"
              />
            </div>
          )}

          {createSource === 'git' && (
            <>
              <div>
                <label style={{ display: 'block', fontSize: 'var(--text-sm)', fontWeight: 500, marginBottom: '6px' }}>
                  Git 仓库地址 <span style={{ color: '#DC2626' }}>*</span>
                </label>
                <Input
                  value={formGitUrl}
                  onChange={(e) => setFormGitUrl(e.target.value)}
                  placeholder="https://github.com/user/repo.git"
                />
              </div>
              <div>
                <label style={{ display: 'block', fontSize: 'var(--text-sm)', fontWeight: 500, marginBottom: '6px' }}>
                  分支（可选）
                </label>
                <Input
                  value={formGitBranch}
                  onChange={(e) => setFormGitBranch(e.target.value)}
                  placeholder="main"
                />
              </div>
            </>
          )}

          {createSource === 'upload' && (
            <div>
              <label style={{ display: 'block', fontSize: 'var(--text-sm)', fontWeight: 500, marginBottom: '6px' }}>
                ZIP 文件 <span style={{ color: '#DC2626' }}>*</span>
              </label>
              <Upload
                beforeUpload={(file) => {
                  setUploadFile(file);
                  return false;
                }}
                accept=".zip"
                maxCount={1}
                onRemove={() => setUploadFile(null)}
                fileList={uploadFile ? [{ uid: '-1', name: uploadFile.name, status: 'done' }] : []}
              >
                <Button variant="ghost" icon={<UploadIcon size={14} />}>
                  选择 ZIP 文件
                </Button>
              </Upload>
            </div>
          )}
        </div>
      </Modal>

      <Modal
        title={`项目设置 - ${settingsProject?.name ?? ''}`}
        open={settingsProject !== null}
        onCancel={() => setSettingsProject(null)}
        footer={[
          <Button
            key="delete"
            variant="danger"
            disabled={deleteMutation.isPending || updateMutation.isPending}
            onClick={handleDeleteProject}
          >
            删除项目
          </Button>,
          <Button key="cancel" variant="ghost" onClick={() => setSettingsProject(null)}>
            取消
          </Button>,
          <Button
            key="save"
            variant="primary"
            disabled={updateMutation.isPending || deleteMutation.isPending}
            onClick={handleSaveSettings}
          >
            {updateMutation.isPending ? '保存中...' : '保存'}
          </Button>,
        ]}
        width={480}
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: '16px', paddingTop: '8px' }}>
          <div>
            <label style={{ display: 'block', fontSize: 'var(--text-sm)', fontWeight: 500, marginBottom: '6px' }}>
              项目名称 <span style={{ color: '#DC2626' }}>*</span>
            </label>
            <Input
              value={settingsName}
              onChange={(e) => setSettingsName(e.target.value)}
              placeholder="项目名称"
              maxLength={64}
            />
          </div>
          <div>
            <label style={{ display: 'block', fontSize: 'var(--text-sm)', fontWeight: 500, marginBottom: '6px' }}>
              项目描述
            </label>
            <Input.TextArea
              value={settingsDesc}
              onChange={(e) => setSettingsDesc(e.target.value)}
              placeholder="简要描述项目（可选）"
              rows={3}
              maxLength={500}
            />
          </div>
          {settingsProject?.repo_path && (
            <div>
              <label style={{ display: 'block', fontSize: 'var(--text-sm)', fontWeight: 500, marginBottom: '6px' }}>
                仓库路径
              </label>
              <div style={{ fontFamily: 'var(--font-mono)', fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)', wordBreak: 'break-all' }}>
                {settingsProject.repo_path}
              </div>
            </div>
          )}
        </div>
      </Modal>
    </div>
  );
}
