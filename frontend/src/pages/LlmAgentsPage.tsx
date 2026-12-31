import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { message } from 'antd';
import {
  createLlmAgent,
  deleteLlmAgent,
  listLlmAgentVersions,
  listLlmAgents,
  listLlmProfiles,
  listLlmTools,
  previewLlmAgent,
  rollbackLlmAgent,
  updateLlmAgent,
  type LlmAgentPreview,
  type LlmAgentRecord,
} from '@/api/llmAdmin';
import { extractErrorMessage } from '@/utils/errors';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';
import FormField from '@/components/ui/FormField';
import ConfirmDialog from '@/components/ui/ConfirmDialog';
import ErrorState from '@/components/ui/ErrorState';
import EmptyState from '@/components/ui/EmptyState';
import Skeleton from '@/components/ui/Skeleton';
import StatusBadge from '@/components/ui/StatusBadge';

const OVERRIDE_FIELD_OPTIONS = ['temperature', 'top_p', 'max_output_tokens', 'thinking', 'stop', 'tools', 'tools_mode', 'response_format'];

const EMPTY_FORM = {
  key: '',
  name: '',
  role: '',
  model_role: '',
  system_prompt: '',
  profile_id: '',
  tools: [] as string[],
  tools_mode: 'intersect',
  allowed_override_fields: [] as string[],
  run_params: '{}',
  output_constraints: '{}',
  context_config: '{}',
  enabled: true,
};

function parseJsonObject(raw: string, label: string): Record<string, unknown> {
  if (!raw.trim()) return {};
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    throw new Error(`${label} 不是合法 JSON`);
  }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) throw new Error(`${label} 必须是 JSON 对象`);
  return parsed as Record<string, unknown>;
}

export default function LlmAgentsPage({ embedded = false }: { embedded?: boolean }) {
  const queryClient = useQueryClient();
  const [formOpen, setFormOpen] = useState(false);
  const [editing, setEditing] = useState<LlmAgentRecord | null>(null);
  const [form, setForm] = useState(EMPTY_FORM);
  const [formError, setFormError] = useState('');
  const [historyId, setHistoryId] = useState<string | null>(null);
  const [preview, setPreview] = useState<LlmAgentPreview | null>(null);
  const [previewTarget, setPreviewTarget] = useState<string | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<LlmAgentRecord | null>(null);

  const agentsQuery = useQuery({ queryKey: ['llm-agents'], queryFn: () => listLlmAgents() });
  const profilesQuery = useQuery({ queryKey: ['llm-profiles'], queryFn: () => listLlmProfiles() });
  const toolsQuery = useQuery({ queryKey: ['llm-tools'], queryFn: listLlmTools });
  const historyQuery = useQuery({
    queryKey: ['llm-agent-versions', historyId],
    queryFn: () => listLlmAgentVersions(historyId!),
    enabled: !!historyId,
  });
  const profiles = profilesQuery.data?.items ?? [];
  const tools = toolsQuery.data?.items ?? [];
  const profileName = (id: string | null) => (id ? profiles.find((p) => p.id === id)?.name ?? id : '—');
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ['llm-agents'] });
    void queryClient.invalidateQueries({ queryKey: ['llm-agent-versions'] });
  };

  const saveMutation = useMutation({
    mutationFn: () => {
      const payload: Record<string, unknown> = {
        name: form.name.trim(),
        role: form.role.trim() || null,
        model_role: form.model_role.trim() || null,
        system_prompt: form.system_prompt,
        profile_id: form.profile_id || null,
        tools: form.tools,
        tools_mode: form.tools_mode,
        allowed_override_fields: form.allowed_override_fields,
        run_params: parseJsonObject(form.run_params, '运行参数'),
        output_constraints: parseJsonObject(form.output_constraints, '输出约束'),
        context_config: parseJsonObject(form.context_config, '上下文配置'),
        enabled: form.enabled,
      };
      if (editing) return updateLlmAgent(editing.id, payload);
      payload.key = form.key.trim();
      return createLlmAgent(payload);
    },
    onSuccess: () => { message.success(editing ? 'Agent 已更新（版本 +1）' : 'Agent 已创建'); setFormOpen(false); setEditing(null); refresh(); },
    onError: (err) => setFormError(extractErrorMessage(err, '保存 Agent 失败')),
  });
  const deleteMutation = useMutation({
    mutationFn: (row: LlmAgentRecord) => deleteLlmAgent(row.id),
    onSuccess: () => { message.success('Agent 已软删除'); setDeleteTarget(null); refresh(); },
    onError: (err) => message.error(extractErrorMessage(err, '删除 Agent 失败')),
  });
  const rollbackMutation = useMutation({
    mutationFn: ({ id, version }: { id: string; version: number }) => rollbackLlmAgent(id, version),
    onSuccess: () => { message.success('已回滚（生成新版本，历史保留）'); refresh(); },
    onError: (err) => message.error(extractErrorMessage(err, '回滚 Agent 失败')),
  });
  const previewMutation = useMutation({
    mutationFn: ({ id, mode }: { id: string; mode: 'config' | 'assembled' }) => previewLlmAgent(id, { mode, source: 'sample' }),
    onSuccess: (data, variables) => { setPreview(data); setPreviewTarget(variables.id); },
    onError: (err) => message.error(extractErrorMessage(err, '加载预览失败')),
  });

  const openCreate = () => {
    setEditing(null);
    setForm({ ...EMPTY_FORM, profile_id: profiles[0]?.id ?? '' });
    setFormError('');
    setFormOpen(true);
  };
  const openEdit = (row: LlmAgentRecord) => {
    setEditing(row);
    setForm({
      key: row.key,
      name: row.name,
      role: row.role ?? '',
      model_role: row.model_role ?? '',
      system_prompt: row.system_prompt ?? '',
      profile_id: row.profile_id ?? '',
      tools: [...(row.tools ?? [])],
      tools_mode: row.tools_mode ?? 'intersect',
      allowed_override_fields: [...(row.allowed_override_fields ?? [])],
      run_params: JSON.stringify(row.run_params ?? {}, null, 2),
      output_constraints: JSON.stringify(row.output_constraints ?? {}, null, 2),
      context_config: JSON.stringify(row.context_config ?? {}, null, 2),
      enabled: row.enabled,
    });
    setFormError('');
    setFormOpen(true);
  };
  const toggleValue = <K extends 'tools' | 'allowed_override_fields'>(key: K, value: string) => {
    setForm((prev) => {
      const current = prev[key];
      return { ...prev, [key]: current.includes(value) ? current.filter((item) => item !== value) : [...current, value] };
    });
  };
  const submit = () => {
    setFormError('');
    if (!form.name.trim()) { setFormError('请填写 Agent 名称'); return; }
    if (!editing && !form.key.trim()) { setFormError('请填写 Agent key（创建后不可修改）'); return; }
    try {
      parseJsonObject(form.run_params, '运行参数');
      parseJsonObject(form.output_constraints, '输出约束');
      parseJsonObject(form.context_config, '上下文配置');
    } catch (err) {
      setFormError(err instanceof Error ? err.message : 'JSON 格式无效');
      return;
    }
    saveMutation.mutate();
  };

  const items = agentsQuery.data?.items ?? [];
  return (
    <div className={embedded ? '' : 'rr-page'}>
      {!embedded && <PageHeader title="Agent 管理" subtitle="配置指令、Profile、工具白名单、运行参数与输出约束；工具白名单只认内部 ToolRegistry。" />}
      <div className="rr-panel rr-panel--lg">
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, flexWrap: 'wrap', marginBottom: 16 }}>
          <div>
            <h2 className="rr-section-title" style={{ marginBottom: 4 }}>Agent 列表</h2>
            <p className="rr-muted" style={{ margin: 0 }}>key 全局唯一且创建后不可变；每次修改保存完整版本快照，回滚生成新版本。</p>
          </div>
          <Button variant="primary" onClick={openCreate} disabled={profiles.length === 0}>新增 Agent</Button>
        </div>
        {agentsQuery.isLoading ? <Skeleton rows={5} /> : agentsQuery.isError ? (
          <ErrorState title="Agent 加载失败" description="暂时无法读取 Agent 列表。" onRetry={() => void agentsQuery.refetch()} />
        ) : items.length === 0 ? (
          <EmptyState title="暂无 Agent" description={profiles.length === 0 ? '请先创建 Profile。' : '点击「新增 Agent」配置分析 Agent。'} />
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            {items.map((row) => (
              <article key={row.id} className="rr-panel" style={{ padding: 12 }}>
                <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap' }}>
                  <strong>{row.name}</strong>
                  <span className="mono rr-muted">{row.key}</span>
                  <StatusBadge label={row.enabled ? '已启用' : '已停用'} tone={row.enabled ? 'success' : 'neutral'} size="small" />
                  <StatusBadge label={`v${row.version}`} tone="info" size="small" />
                  <span className="rr-muted">Profile：{profileName(row.profile_id)}</span>
                  <span className="rr-muted">工具：{(row.tools ?? []).length === 0 ? '无（禁止调用工具）' : row.tools.join(', ')}</span>
                  <div style={{ marginLeft: 'auto', display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                    <Button size="sm" variant="secondary" loading={previewMutation.isPending && previewMutation.variables?.id === row.id} onClick={() => previewMutation.mutate({ id: row.id, mode: 'config' })}>预览生效配置</Button>
                    <Button size="sm" variant="secondary" loading={previewMutation.isPending && previewMutation.variables?.id === row.id} onClick={() => previewMutation.mutate({ id: row.id, mode: 'assembled' })}>装配预览</Button>
                    <Button size="sm" variant="secondary" onClick={() => setHistoryId(row.id)}>版本历史</Button>
                    <Button size="sm" variant="secondary" onClick={() => openEdit(row)}>编辑</Button>
                    <Button size="sm" variant="danger" onClick={() => setDeleteTarget(row)}>删除</Button>
                  </div>
                </div>
              </article>
            ))}
          </div>
        )}
      </div>

      {formOpen && (
        <div className="rr-panel rr-panel--lg" style={{ marginTop: 16 }} role="dialog" aria-label={editing ? '编辑 Agent' : '新增 Agent'}>
          <h3 className="rr-card-title" style={{ marginBottom: 12 }}>{editing ? `编辑 Agent：${editing.name}` : '新增 Agent'}</h3>
          {formError && <div className="rr-banner error" role="alert" style={{ marginBottom: 10 }}>{formError}</div>}
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 12 }}>
            {!editing && (
              <FormField label="Key（创建后不可变）" required htmlFor="agent-key">
                <input id="agent-key" className="knowledge-input mono" value={form.key} onChange={(e) => setForm({ ...form, key: e.target.value })} />
              </FormField>
            )}
            <FormField label="名称" required htmlFor="agent-name">
              <input id="agent-name" className="knowledge-input" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
            </FormField>
            <FormField label="角色" htmlFor="agent-role">
              <input id="agent-role" className="knowledge-input" value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value })} placeholder="primary_analysis" />
            </FormField>
            <FormField label="模型角色" htmlFor="agent-model-role">
              <select id="agent-model-role" className="knowledge-select" value={form.model_role} onChange={(e) => setForm({ ...form, model_role: e.target.value })}>
                <option value="">自动（按任务角色）</option>
                {['primary', 'auxiliary', 'report', 'conversation', 'review'].map((r) => <option key={r} value={r}>{r}</option>)}
              </select>
            </FormField>
            <FormField label="Profile" htmlFor="agent-profile">
              <select id="agent-profile" className="knowledge-select" value={form.profile_id} onChange={(e) => setForm({ ...form, profile_id: e.target.value })}>
                <option value="">未绑定</option>
                {profiles.map((p) => <option key={p.id} value={p.id}>{p.name}（v{p.version}）</option>)}
              </select>
            </FormField>
            <FormField label="工具白名单模式" htmlFor="agent-tools-mode">
              <select id="agent-tools-mode" className="knowledge-select" value={form.tools_mode} onChange={(e) => setForm({ ...form, tools_mode: e.target.value })}>
                <option value="intersect">与 Profile 交集（默认）</option>
                <option value="replace">替换</option>
              </select>
            </FormField>
            <FormField label="运行参数（JSON）" htmlFor="agent-run-params">
              <textarea id="agent-run-params" className="knowledge-input mono" style={{ height: 84, padding: 8 }} value={form.run_params} onChange={(e) => setForm({ ...form, run_params: e.target.value })} />
            </FormField>
            <FormField label="输出约束（JSON）" htmlFor="agent-output-constraints">
              <textarea id="agent-output-constraints" className="knowledge-input mono" style={{ height: 84, padding: 8 }} value={form.output_constraints} onChange={(e) => setForm({ ...form, output_constraints: e.target.value })} />
            </FormField>
            <FormField label="上下文配置（JSON）" htmlFor="agent-context-config">
              <textarea id="agent-context-config" className="knowledge-input mono" style={{ height: 84, padding: 8 }} value={form.context_config} onChange={(e) => setForm({ ...form, context_config: e.target.value })} />
            </FormField>
          </div>
          <FormField label="System Prompt" htmlFor="agent-system-prompt">
            <textarea id="agent-system-prompt" className="knowledge-input" style={{ height: 96, padding: 8 }} value={form.system_prompt} onChange={(e) => setForm({ ...form, system_prompt: e.target.value })} />
          </FormField>
          <div style={{ marginTop: 12 }}>
            <div className="rr-field-label">工具白名单（来自内部 ToolRegistry，MCP 目录不参与校验；未勾选表示禁止调用任何工具）</div>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(210px, 1fr))', gap: 6, marginTop: 6 }}>
              {tools.map((tool) => (
                <label key={tool.name} style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 'var(--text-sm)' }} title={tool.description}>
                  <input type="checkbox" checked={form.tools.includes(tool.name)} onChange={() => toggleValue('tools', tool.name)} />
                  <span className="mono">{tool.name}</span>
                </label>
              ))}
            </div>
          </div>
          <div style={{ marginTop: 12 }}>
            <div className="rr-field-label">允许 Request 覆盖字段</div>
            <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', marginTop: 6 }}>
              {OVERRIDE_FIELD_OPTIONS.map((field) => (
                <label key={field} style={{ display: 'inline-flex', alignItems: 'center', gap: 4, fontSize: 'var(--text-sm)' }}>
                  <input type="checkbox" checked={form.allowed_override_fields.includes(field)} onChange={() => toggleValue('allowed_override_fields', field)} />
                  <span className="mono">{field}</span>
                </label>
              ))}
            </div>
          </div>
          <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end', marginTop: 12 }}>
            <Button variant="secondary" onClick={() => { setFormOpen(false); setEditing(null); }}>取消</Button>
            <Button variant="primary" loading={saveMutation.isPending} onClick={submit}>{editing ? '保存修改' : '创建 Agent'}</Button>
          </div>
        </div>
      )}

      {historyId && (
        <div className="rr-panel rr-panel--lg" style={{ marginTop: 16 }} role="region" aria-label="Agent 版本历史">
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12 }}>
            <h3 className="rr-card-title">版本历史</h3>
            <Button size="sm" variant="secondary" onClick={() => setHistoryId(null)}>关闭</Button>
          </div>
          {historyQuery.isLoading ? <Skeleton rows={3} /> : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
              {(historyQuery.data?.items ?? []).slice().reverse().map((v) => (
                <div key={v.id} className="rr-list-row" style={{ gap: 8, flexWrap: 'wrap' }}>
                  <strong>v{v.version}</strong>
                  <span>{v.change_summary || '—'}</span>
                  <span className="rr-muted">{v.created_at}</span>
                  <Button size="sm" variant="secondary" style={{ marginLeft: 'auto' }} loading={rollbackMutation.isPending} onClick={() => rollbackMutation.mutate({ id: historyId, version: v.version })}>回滚到此版本</Button>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {preview && (
        <div className="rr-panel rr-panel--lg" style={{ marginTop: 16 }} role="region" aria-label="Agent 生效配置预览">
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12 }}>
            <h3 className="rr-card-title">{preview.mode === 'assembled' ? '最终装配预览' : '生效配置预览'} {previewTarget ? `· ${previewTarget.slice(0, 8)}` : ''}</h3>
            <Button size="sm" variant="secondary" onClick={() => setPreview(null)}>关闭</Button>
          </div>
          {preview.mode === 'assembled' && (
            <div style={{ marginBottom: 8, display: 'flex', gap: 12, flexWrap: 'wrap' }} className="rr-muted">
              <span>任务角色：{preview.task_role}</span>
              <span>模型角色：{preview.model_role ?? '—'}</span>
              <span>Token 估算：{preview.token_estimate}</span>
              <span>Prompt Hash：{String(preview.prompt_hash ?? '').slice(0, 16)}</span>
              <span>生效预算：{JSON.stringify(preview.effective_budget ?? {})}</span>
              <span>模板：{preview.template?.template_key} / {preview.template?.template_version}</span>
            </div>
          )}
          <pre className="rr-code-block" style={{ whiteSpace: 'pre-wrap', maxHeight: 360, overflow: 'auto' }}>{JSON.stringify(preview, null, 2)}</pre>
        </div>
      )}

      <ConfirmDialog
        open={!!deleteTarget}
        title={`软删除 Agent「${deleteTarget?.name ?? ''}」？`}
        description="软删除后 agent_key 仍可用于识别历史执行记录。"
        confirmText="确认删除"
        danger
        loading={deleteMutation.isPending}
        onCancel={() => setDeleteTarget(null)}
        onConfirm={() => deleteTarget && deleteMutation.mutate(deleteTarget)}
      />
    </div>
  );
}
