import { useEffect, useState } from 'react';
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { message } from 'antd';
import { AlertTriangle, ClipboardCheck, Copy, LockKeyhole, Save, Trash2 } from 'lucide-react';
import { deleteProject, getProject, updateProject } from '@/api/projects';
import { usePermission } from '@/hooks/usePermission';
import { extractErrorMessage } from '@/utils/errors';
import { formatDateTime, shortId } from '@/utils/format';
import { indexStatusConfig, projectStatusConfig, sourceTypeConfig } from '@/constants/statusMappings';
import { PROJECT_SETTINGS_SECTIONS } from '@/utils/routes';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';
import StatusBadge from '@/components/ui/StatusBadge';
import FormField from '@/components/ui/FormField';
import ConfirmDialog from '@/components/ui/ConfirmDialog';
import ErrorState from '@/components/ui/ErrorState';
import Skeleton from '@/components/ui/Skeleton';
import DefinitionList from '@/components/ui/DefinitionList';

export default function ProjectSettingsPage() {
  const { projectId = '', section: paramSection } = useParams<{ projectId: string; section?: string }>();
  const location = useLocation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const perm = usePermission(projectId);
  const section = paramSection ?? location.pathname.split('/').filter(Boolean).pop() ?? 'general';
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [nameError, setNameError] = useState('');
  const [dirty, setDirty] = useState(false);
  const [pendingPath, setPendingPath] = useState<string | null>(null);
  const [deleteOpen, setDeleteOpen] = useState(false);

  const projectQuery = useQuery({ queryKey: ['project', projectId], queryFn: () => getProject(projectId), enabled: !!projectId });
  const project = projectQuery.data;

  useEffect(() => {
    if (project) {
      setName(project.name);
      setDescription(project.description ?? '');
      setDirty(false);
    }
  }, [project]);

  useEffect(() => {
    if (!dirty) return;
    const handler = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = ''; };
    window.addEventListener('beforeunload', handler);
    return () => window.removeEventListener('beforeunload', handler);
  }, [dirty]);

  const saveMutation = useMutation({
    mutationFn: () => updateProject(projectId, { name: name.trim(), description: description.trim() }),
    onSuccess: (data) => {
      queryClient.setQueryData(['project', projectId], data);
      void queryClient.invalidateQueries({ queryKey: ['projects-portfolio'] });
      message.success('项目信息已保存');
      setDirty(false);
    },
    onError: (err) => message.error(extractErrorMessage(err, '保存项目信息失败')),
  });
  const deleteMutation = useMutation({
    mutationFn: () => deleteProject(projectId),
    onSuccess: () => {
      message.success('项目已删除');
      void queryClient.invalidateQueries({ queryKey: ['projects-portfolio'] });
      navigate('/projects');
    },
    onError: (err) => message.error(extractErrorMessage(err, '删除项目失败')),
  });

  if (!perm.canManage) {
    return (
      <div className="rr-page">
        <div className="rr-panel">
          <div className="rr-error" role="alert">
            <span className="rr-error-icon"><LockKeyhole size={20} /></span>
            <div className="rr-error-title">无权限访问项目设置</div>
            <div className="rr-error-desc">项目设置仅项目所有者、管理员与 PM 可用；当前账号仍可查看项目内容。</div>
            <div className="rr-empty-actions"><Link to={`/projects/${projectId}`}><Button variant="secondary">返回项目总览</Button></Link></div>
          </div>
        </div>
      </div>
    );
  }

  const go = (target: string) => {
    if (dirty) setPendingPath(target);
    else navigate(target);
  };
  const base = `/projects/${projectId}/settings`;

  const pStatus = project ? projectStatusConfig[project.status] ?? { label: project.status || '未知', tone: 'neutral' as const } : null;
  const projectIndexStatus = (project as unknown as { index_status?: string } | null)?.index_status;
  const iStatus = projectIndexStatus ? indexStatusConfig[projectIndexStatus] ?? { label: projectIndexStatus, tone: 'neutral' as const } : null;
  const sourceLabel = sourceTypeConfig[project?.source_type ?? '']?.label ?? project?.source_type ?? '—';

  return (
    <div className="rr-page">
      <PageHeader level={2} title="项目设置" subtitle={project?.name ? `管理「${project.name}」的基础信息、评测入口与危险操作。` : undefined} />
      <div style={{ display: 'grid', gridTemplateColumns: '180px minmax(0, 1fr)', gap: 20, alignItems: 'start' }}>
        <nav className="rr-panel" aria-label="项目设置分区" style={{ padding: 8, position: 'sticky', top: 0 }}>
          {PROJECT_SETTINGS_SECTIONS.map((item) => {
            const active = section === item.key;
            return (
              <button
                key={item.key}
                type="button"
                onClick={() => go(`${base}/${item.path}`)}
                aria-current={active ? 'page' : undefined}
                style={{ display: 'block', width: '100%', padding: '8px 10px', marginBottom: 2, border: 'none', borderRadius: 'var(--radius-sm)', background: active ? 'var(--color-bg-secondary)' : 'transparent', color: active ? 'var(--color-text-primary)' : item.key === 'danger' ? 'var(--state-error)' : 'var(--color-text-secondary)', fontWeight: active ? 600 : 400, fontSize: 'var(--text-sm)', cursor: 'pointer', textAlign: 'left' }}
              >
                {item.label}
              </button>
            );
          })}
        </nav>

        <div style={{ minWidth: 0, maxWidth: 880 }}>
          {projectQuery.isLoading ? (
            <div className="rr-panel"><Skeleton rows={6} /></div>
          ) : projectQuery.isError || !project ? (
            <div className="rr-panel"><ErrorState title="项目加载失败" description="无法读取项目信息，请检查链接或权限。" onRetry={() => void projectQuery.refetch()} /></div>
          ) : section === 'evaluation' ? (
            <div className="rr-panel rr-panel--lg">
              <h2 className="rr-section-title" style={{ marginBottom: 6 }}>评测与验证</h2>
              <p className="rr-muted" style={{ marginBottom: 16 }}>评测中心已作为项目次级页面收口，用于管理评测任务、运行记录与 A/B/C 对照结果；不占用项目一级导航。</p>
              <div className="rr-panel" style={{ background: 'var(--color-bg)', display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap' }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                  <span className="rr-empty-icon"><ClipboardCheck size={18} /></span>
                  <div>
                    <div style={{ fontWeight: 600 }}>评测中心</div>
                    <div className="rr-muted">任务管理、运行记录与对照评测结果</div>
                  </div>
                </div>
                <Link to={`/projects/${projectId}/evaluation`}><Button variant="primary">进入评测与验证 →</Button></Link>
              </div>
            </div>
          ) : section === 'danger' ? (
            <div className="rr-panel rr-panel--lg" style={{ borderColor: 'var(--state-error-border)' }}>
              <h2 className="rr-section-title" style={{ marginBottom: 6, display: 'flex', alignItems: 'center', gap: 6, color: 'var(--state-error)' }}><AlertTriangle size={16} /> 危险区</h2>
              <p className="rr-muted" style={{ marginBottom: 16 }}>以下操作会移除项目在界面中的活跃展示，请确认影响范围后再执行。</p>
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap', padding: 12, border: '1px solid var(--state-error-border)', borderRadius: 'var(--radius-md)', background: 'var(--state-error-bg)' }}>
                <div>
                  <div style={{ fontWeight: 600, color: 'var(--state-error)' }}>删除项目「{project.name}」</div>
                  <div style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)', marginTop: 2 }}>项目将被归档并从项目列表移除，关联会话与知识不再作为活跃数据展示。</div>
                </div>
                <Button variant="danger" icon={<Trash2 size={14} />} onClick={() => setDeleteOpen(true)}>删除项目</Button>
              </div>
            </div>
          ) : (
            <div className="rr-panel rr-panel--lg">
              <h2 className="rr-section-title" style={{ marginBottom: 4 }}>通用</h2>
              <p className="rr-muted" style={{ marginBottom: 16 }}>编辑项目名称与业务描述，保存后同步到项目列表与工作空间头部。</p>
              <div style={{ display: 'grid', gap: 14 }}>
                <FormField label="项目名称" required error={nameError} htmlFor="project-settings-name">
                  <input
                    id="project-settings-name"
                    className="knowledge-input"
                    value={name}
                    onChange={(e) => { setName(e.target.value); setNameError(''); setDirty(true); }}
                    aria-invalid={!!nameError}
                  />
                </FormField>
                <FormField label="项目描述" help="最多显示在项目总览与项目列表中，建议 1–2 句话说明业务范围。" htmlFor="project-settings-desc">
                  <textarea
                    id="project-settings-desc"
                    className="knowledge-input"
                    style={{ height: 96, padding: '8px 10px', resize: 'vertical' }}
                    value={description}
                    onChange={(e) => { setDescription(e.target.value); setDirty(true); }}
                    placeholder="描述项目业务范围与目标…"
                  />
                </FormField>
                <div style={{ padding: '12px 0', borderTop: '1px solid var(--color-divider)', borderBottom: '1px solid var(--color-divider)' }}>
                  <DefinitionList items={[
                    { label: '项目状态', value: pStatus ? <StatusBadge label={pStatus.label} tone={pStatus.tone} dot /> : '—' },
                    { label: '索引状态', value: iStatus ? <StatusBadge label={iStatus.label} tone={iStatus.tone} /> : '—' },
                    { label: '来源类型', value: sourceLabel },
                    { label: '创建时间', value: formatDateTime(project.created_at) },
                    { label: '更新时间', value: formatDateTime(project.updated_at) },
                    { label: '项目 ID', value: <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}><span className="mono" title="项目 ID（可复制）">{shortId(project.id, 12)}</span><button type="button" className="rr-copy-btn" aria-label="复制项目 ID" title="复制完整项目 ID" onClick={() => { void navigator.clipboard?.writeText(project.id); message.success('项目 ID 已复制'); }}><Copy size={12} /></button></span> },
                  ]} />
                </div>
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
                  <span className="rr-muted">{dirty ? '有未保存的修改' : '当前信息已保存'}</span>
                  <Button
                    variant="primary"
                    icon={<Save size={14} />}
                    loading={saveMutation.isPending}
                    disabled={!dirty}
                    onClick={() => {
                      if (!name.trim()) { setNameError('项目名称不能为空'); return; }
                      saveMutation.mutate();
                    }}
                  >
                    保存修改
                  </Button>
                </div>
              </div>
            </div>
          )}
        </div>
      </div>

      <ConfirmDialog
        open={!!pendingPath}
        title="放弃未保存的项目设置修改？"
        description="项目名称或描述有未保存的修改，离开后修改将丢失。"
        confirmText="放弃修改并离开"
        danger
        onCancel={() => setPendingPath(null)}
        onConfirm={() => { const target = pendingPath; setPendingPath(null); setDirty(false); if (target) navigate(target); }}
      />
      <ConfirmDialog
        open={deleteOpen}
        title={`确认删除项目「${project?.name ?? ''}」？`}
        description="删除后项目将从项目列表移除，关联的分析会话与知识不再作为活跃数据展示。"
        impact="此操作会软删除项目，界面不可撤销，请确认项目名称与影响范围。"
        confirmText="确认删除项目"
        danger
        loading={deleteMutation.isPending}
        onCancel={() => setDeleteOpen(false)}
        onConfirm={() => deleteMutation.mutate()}
      />
    </div>
  );
}
