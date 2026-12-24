import { useMemo, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Empty, Input, Modal, Spin, Tag, message } from 'antd';
import { getProjectKnowledge } from '@/api/knowledge';
import { getModuleCode, listCodeModules, submitNodeCreate, updateKnowledgeNode } from '@/api/cognition';
import type { KnowledgeEntry } from '@/types/knowledge';
import Button from '@/components/ui/Button';
import { useAuth } from '@/context/AuthContext';
import { getProjectCapabilities } from '@/utils/projectCapabilities';
import { buildModuleSource, moduleCodeRefsOf } from '@/utils/moduleCodeRefs';
import type { ModuleCodeRefDraft } from '@/utils/moduleCodeRefs';

type ViewMode = 'business' | 'code_directory' | 'dependencies';

interface ModuleFormState {
  name: string;
  responsibility: string;
  boundary: string;
  business_domain: string;
  inputs: string;
  outputs: string;
  related_requirements: string;
  code_refs: ModuleCodeRefDraft[];
}

const EMPTY_FORM: ModuleFormState = {
  name: '',
  responsibility: '',
  boundary: '',
  business_domain: '',
  inputs: '',
  outputs: '',
  related_requirements: '',
  code_refs: [],
};

function nodeIdOf(entry: KnowledgeEntry): string {
  return entry.knowledge_id ?? entry.id ?? '';
}

function refsOf(entry: KnowledgeEntry): ModuleCodeRefDraft[] {
  return moduleCodeRefsOf(entry);
}

function ModuleDependencyRow({ projectId, entry }: { projectId: string; entry: KnowledgeEntry }) {
  const id = nodeIdOf(entry);
  const props = entry.properties ?? {};
  const { data: code } = useQuery({
    queryKey: ['module-code', projectId, id],
    queryFn: () => getModuleCode(projectId, id),
    enabled: !!projectId && !!id,
    retry: false,
  });
  return (
    <div style={rowStyle}>
      <strong>{String(props.module_name ?? entry.title ?? '模块')}</strong>
      <span style={{ fontSize: '12px', color: 'var(--color-text-tertiary)' }}>
        代码模块 {code?.items.length ?? 0} · 依赖边 {code?.edges.length ?? 0}
      </span>
    </div>
  );
}

export default function ProjectModulesPage() {
  const { projectId } = useParams<{ projectId: string }>();
  const queryClient = useQueryClient();
  const { user } = useAuth();
  const capabilities = getProjectCapabilities(user, projectId);
  const [view, setView] = useState<ViewMode>('business');
  const [formOpen, setFormOpen] = useState(false);
  const [editing, setEditing] = useState<KnowledgeEntry | null>(null);
  const [form, setForm] = useState<ModuleFormState>(EMPTY_FORM);

  const { data, isLoading } = useQuery({
    queryKey: ['project-modules', projectId],
    queryFn: () => getProjectKnowledge(projectId!, { types: 'module_profile', limit: 200 }),
    enabled: !!projectId,
  });
  const { data: codeModuleData } = useQuery({
    queryKey: ['code-modules', projectId],
    queryFn: () => listCodeModules(projectId!, { limit: 500 }),
    enabled: !!projectId && view === 'code_directory',
  });

  const allModules = useMemo(() => data?.items ?? [], [data]);
  const businessModules = useMemo(
    () => allModules.filter((item) => item.properties?.module_kind !== 'code_directory'),
    [allModules],
  );
  const codeDirectoryModules = useMemo(
    () => allModules.filter((item) => item.properties?.module_kind === 'code_directory'),
    [allModules],
  );

  const saveMutation = useMutation({
    mutationFn: async () => {
      const props: Record<string, unknown> = {
        ...(editing?.properties ?? {}),
        module_name: form.name.trim(),
        responsibility: form.responsibility.trim(),
        module_kind: 'business',
        boundary: form.boundary.trim(),
        business_domain: form.business_domain.trim(),
        inputs: form.inputs.split(/[\n,]/).map((s) => s.trim()).filter(Boolean),
        outputs: form.outputs.split(/[\n,]/).map((s) => s.trim()).filter(Boolean),
        related_requirements: form.related_requirements
          .split(',')
          .map((s) => s.trim())
          .filter(Boolean),
      };
      const source = buildModuleSource(projectId!, editing, form.code_refs);
      if (editing) {
        return updateKnowledgeNode(projectId!, nodeIdOf(editing), {
          base_version: Number(editing.version ?? 1),
          operation_id: `ui-module-update:${nodeIdOf(editing)}:${Date.now()}`,
          title: form.name.trim(),
          content: form.responsibility.trim(),
          properties: props,
          tags: ['module', 'business'],
          source,
        });
      }
      return submitNodeCreate(projectId!, {
        entity_type: 'ModuleProfile',
        operation_id: `ui-module-create:${projectId}:${Date.now()}`,
        title: form.name.trim(),
        content: form.responsibility.trim(),
        properties: props,
        tags: ['module', 'business'],
        source,
      });
    },
    onSuccess: (res) => {
      message.success(`模块候选已提交（${res.status ?? 'pending_review'}）`);
      setFormOpen(false);
      setEditing(null);
      void queryClient.invalidateQueries({ queryKey: ['project-modules', projectId] });
      void queryClient.invalidateQueries({ queryKey: ['project-cognition', projectId] });
    },
    onError: () => message.error('保存模块失败，请检查输入'),
  });

  const openCreate = () => {
    setEditing(null);
    setForm(EMPTY_FORM);
    setFormOpen(true);
  };

  const openEdit = (entry: KnowledgeEntry) => {
    const props = entry.properties ?? {};
    setEditing(entry);
    setForm({
      name: String(props.module_name ?? entry.title ?? ''),
      responsibility: String(props.responsibility ?? entry.content ?? ''),
      boundary: String(props.boundary ?? ''),
      business_domain: String(props.business_domain ?? ''),
      inputs: Array.isArray(props.inputs) ? props.inputs.join(', ') : String(props.inputs ?? ''),
      outputs: Array.isArray(props.outputs) ? props.outputs.join(', ') : String(props.outputs ?? ''),
      related_requirements: Array.isArray(props.related_requirements)
        ? props.related_requirements.join(', ')
        : String(props.related_requirements ?? ''),
      code_refs: refsOf(entry),
    });
    setFormOpen(true);
  };

  if (isLoading) return <Spin />;

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '8px', flexWrap: 'wrap' }}>
        <div style={{ display: 'flex', gap: '4px' }}>
          {(
            [
              ['business', '业务模块'],
              ['code_directory', '代码目录'],
              ['dependencies', '代码依赖'],
            ] as [ViewMode, string][]
          ).map(([key, label]) => (
            <button
              key={key}
              type="button"
              onClick={() => setView(key)}
              style={{
                ...tabButtonStyle,
                background: view === key ? 'rgba(124,58,237,0.1)' : 'transparent',
                color: view === key ? '#7C3AED' : 'var(--color-text-secondary)',
                fontWeight: view === key ? 600 : 400,
              }}
            >
              {label}
            </button>
          ))}
        </div>
        {view === 'business' && capabilities.canWrite && (
          <Button variant="accent" size="small" onClick={openCreate}>新建业务模块</Button>
        )}
      </div>

      {view === 'business' && (
        businessModules.length === 0 ? (
          <Empty description="暂无业务模块" />
        ) : (
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(280px, 1fr))', gap: '12px' }}>
            {businessModules.map((entry) => {
              const props = entry.properties ?? {};
              const id = nodeIdOf(entry);
              const refs = refsOf(entry);
              const related = Array.isArray(props.related_requirements) ? props.related_requirements : [];
              return (
                <div key={id} style={cardStyle}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', gap: '8px' }}>
                    <Link to={`/projects/${projectId}/cognition/modules/${id}`} style={{ fontWeight: 600, color: 'inherit' }}>
                      {String(props.module_name ?? entry.title ?? '模块')}
                    </Link>
                    {capabilities.canWrite && (
                      <button type="button" onClick={() => openEdit(entry)} style={linkButtonStyle}>编辑</button>
                    )}
                  </div>
                  <div style={{ fontSize: '12px', color: 'var(--color-text-tertiary)', marginTop: '4px' }}>
                    领域：{String(props.business_domain || '—')}
                  </div>
                  <p style={{ fontSize: '13px', margin: '6px 0' }}>{entry.content}</p>
                  <div style={{ display: 'flex', gap: '4px', flexWrap: 'wrap' }}>
                    <Tag>{entry.freshness}</Tag>
                    <Tag>代码路径 {refs.length}</Tag>
                    <Tag>关联需求 {related.length}</Tag>
                  </div>
                </div>
              );
            })}
          </div>
        )
      )}

      {view === 'code_directory' && (
        codeDirectoryModules.length === 0 ? (
          (codeModuleData?.items ?? []).length === 0 ? (
            <Empty description="暂无代码目录型模块" />
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
              {(codeModuleData?.items ?? []).map((module) => (
                <div key={module.id} style={rowStyle}>
                  <strong>{module.qualified_name}</strong>
                  <span style={{ fontSize: '12px', color: 'var(--color-text-tertiary)' }}>
                    {module.file_path} · {module.module_type}
                  </span>
                </div>
              ))}
            </div>
          )
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
            {codeDirectoryModules.map((entry) => {
              const props = entry.properties ?? {};
              const refs = refsOf(entry);
              return (
                <div key={nodeIdOf(entry)} style={rowStyle}>
                  <strong>{String(props.module_name ?? entry.title ?? '')}</strong>
                  <span style={{ fontSize: '12px', color: 'var(--color-text-tertiary)' }}>
                    {refs.map((r) => r.file_path).join(', ') || '—'}
                  </span>
                </div>
              );
            })}
          </div>
        )
      )}

      {view === 'dependencies' && (
        businessModules.length === 0 ? (
          <Empty description="暂无业务模块依赖" />
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
            {businessModules.map((entry) => (
              <ModuleDependencyRow key={nodeIdOf(entry)} projectId={projectId!} entry={entry} />
            ))}
          </div>
        )
      )}

      <Modal
        open={formOpen}
        title={editing ? '编辑业务模块' : '新建业务模块'}
        onCancel={() => setFormOpen(false)}
        onOk={() => {
          if (!form.name.trim() || !form.responsibility.trim()) {
            message.warning('请填写模块名称与职责');
            return;
          }
          saveMutation.mutate();
        }}
        okText="提交候选"
        confirmLoading={saveMutation.isPending}
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
          <Input placeholder="模块名称 *" value={form.name} onChange={(e) => setForm((f) => ({ ...f, name: e.target.value }))} />
          <Input.TextArea placeholder="职责 *" rows={2} value={form.responsibility} onChange={(e) => setForm((f) => ({ ...f, responsibility: e.target.value }))} />
          <Input.TextArea placeholder="边界" rows={2} value={form.boundary} onChange={(e) => setForm((f) => ({ ...f, boundary: e.target.value }))} />
          <Input placeholder="业务领域" value={form.business_domain} onChange={(e) => setForm((f) => ({ ...f, business_domain: e.target.value }))} />
          <Input placeholder="输入（逗号分隔）" value={form.inputs} onChange={(e) => setForm((f) => ({ ...f, inputs: e.target.value }))} />
          <Input placeholder="输出（逗号分隔）" value={form.outputs} onChange={(e) => setForm((f) => ({ ...f, outputs: e.target.value }))} />
          <Input placeholder="关联需求 release_code（逗号分隔）" value={form.related_requirements} onChange={(e) => setForm((f) => ({ ...f, related_requirements: e.target.value }))} />
          <div>
            <div style={{ fontSize: '12px', marginBottom: '4px' }}>代码引用（code_refs）</div>
            {form.code_refs.map((ref, idx) => (
              <div key={idx} style={{ display: 'flex', gap: '4px', marginBottom: '4px' }}>
                <Input
                  placeholder="路径，如 src/auth"
                  value={ref.file_path}
                  onChange={(e) => setForm((f) => ({
                    ...f,
                    code_refs: f.code_refs.map((r, i) => (i === idx ? { ...r, file_path: e.target.value } : r)),
                  }))}
                />
                <select
                  value={ref.symbol_kind}
                  onChange={(e) => setForm((f) => ({
                    ...f,
                    code_refs: f.code_refs.map((r, i) => (i === idx ? { ...r, symbol_kind: e.target.value } : r)),
                  }))}
                >
                  {['directory', 'file', 'module', 'class', 'function', 'method'].map((kind) => (
                    <option key={kind} value={kind}>{kind}</option>
                  ))}
                </select>
                <button
                  type="button"
                  onClick={() => setForm((f) => ({ ...f, code_refs: f.code_refs.filter((_, i) => i !== idx) }))}
                >
                  删除
                </button>
              </div>
            ))}
            <Button
              variant="ghost"
              size="small"
              onClick={() => setForm((f) => ({ ...f, code_refs: [...f.code_refs, { file_path: '', symbol_kind: 'directory' }] }))}
            >
              添加代码引用
            </Button>
          </div>
        </div>
      </Modal>
    </div>
  );
}

const cardStyle: React.CSSProperties = {
  border: '1px solid var(--color-border)',
  borderRadius: '8px',
  padding: '12px',
  background: 'var(--color-surface)',
};
const rowStyle: React.CSSProperties = {
  border: '1px solid var(--color-border-light)',
  borderRadius: '8px',
  padding: '10px 12px',
  display: 'flex',
  justifyContent: 'space-between',
  gap: '8px',
  background: 'var(--color-surface)',
};
const tabButtonStyle: React.CSSProperties = {
  border: 'none',
  borderRadius: '6px',
  padding: '5px 10px',
  cursor: 'pointer',
  fontSize: '13px',
};
const linkButtonStyle: React.CSSProperties = {
  border: 'none',
  background: 'transparent',
  color: '#7C3AED',
  cursor: 'pointer',
  padding: 0,
  fontSize: '12px',
};
