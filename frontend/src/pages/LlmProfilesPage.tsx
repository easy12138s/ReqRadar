import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { message } from 'antd';
import {
  createLlmProfile,
  deleteLlmProfile,
  listLlmModels,
  listLlmProfileVersions,
  listLlmProfiles,
  rollbackLlmProfile,
  updateLlmProfile,
  type LlmProfileRecord,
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

const EMPTY_FORM = {
  key: '',
  name: '',
  description: '',
  primary_model_id: '',
  fallback_model_id: '',
  temperature: '',
  max_output_tokens: '',
  thinking: '',
  timeout_ms: '120000',
  max_retries: '2',
  backoff_base_ms: '500',
  budget_currency: 'CNY',
  budget_limit: '',
  enabled: true,
};

function parseRetry(
  form: typeof EMPTY_FORM,
  existing: Record<string, unknown> = {},
): Record<string, unknown> {
  const retry: Record<string, unknown> = { ...existing };
  if (form.max_retries !== '') retry.max_retries = Number(form.max_retries);
  else delete retry.max_retries;
  if (form.backoff_base_ms !== '') retry.backoff_base_ms = Number(form.backoff_base_ms);
  else delete retry.backoff_base_ms;
  return retry;
}

function parseParams(
  form: typeof EMPTY_FORM,
  existing: Record<string, unknown> = {},
): Record<string, unknown> {
  const params: Record<string, unknown> = { ...existing };
  if (form.temperature !== '') params.temperature = Number(form.temperature);
  else delete params.temperature;
  if (form.max_output_tokens !== '') params.max_output_tokens = Number(form.max_output_tokens);
  else delete params.max_output_tokens;
  if (form.thinking.trim()) params.thinking = form.thinking.trim();
  else delete params.thinking;
  return params;
}

function parseBudget(
  form: typeof EMPTY_FORM,
  existing: Record<string, unknown> = {},
): Record<string, unknown> {
  const budget: Record<string, unknown> = { ...existing };
  const currency = form.budget_currency.trim().toUpperCase();
  if (!form.budget_limit.trim()) {
    if (currency) delete budget[currency];
    return budget;
  }
  budget[currency || 'CNY'] = Number(form.budget_limit);
  return budget;
}

export default function LlmProfilesPage({ embedded = false }: { embedded?: boolean }) {
  const queryClient = useQueryClient();
  const [formOpen, setFormOpen] = useState(false);
  const [editing, setEditing] = useState<LlmProfileRecord | null>(null);
  const [form, setForm] = useState(EMPTY_FORM);
  const [formError, setFormError] = useState('');
  const [historyId, setHistoryId] = useState<string | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<LlmProfileRecord | null>(null);

  const modelsQuery = useQuery({ queryKey: ['llm-models', false], queryFn: () => listLlmModels({ include_deleted: false }) });
  const profilesQuery = useQuery({ queryKey: ['llm-profiles'], queryFn: () => listLlmProfiles() });
  const historyQuery = useQuery({
    queryKey: ['llm-profile-versions', historyId],
    queryFn: () => listLlmProfileVersions(historyId!),
    enabled: !!historyId,
  });
  const models = modelsQuery.data?.items ?? [];
  const modelName = (id: string | null) => (id ? models.find((m) => m.id === id)?.name ?? id : '—');
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ['llm-profiles'] });
    void queryClient.invalidateQueries({ queryKey: ['llm-profile-versions'] });
  };

  const saveMutation = useMutation({
    mutationFn: () => {
      const payload: Record<string, unknown> = {
        name: form.name.trim(),
        description: form.description.trim() || null,
        primary_model_id: form.primary_model_id,
        fallback_model_id: form.fallback_model_id || null,
        params: parseParams(form, editing?.params ?? {}),
        budget: parseBudget(form, editing?.budget ?? {}),
        timeout_ms: form.timeout_ms ? Number(form.timeout_ms) : null,
        retry_policy: parseRetry(form, editing?.retry_policy ?? {}),
        enabled: form.enabled,
      };
      if (editing) return updateLlmProfile(editing.id, payload);
      payload.key = form.key.trim();
      return createLlmProfile(payload);
    },
    onSuccess: () => { message.success(editing ? 'Profile 已更新（版本 +1）' : 'Profile 已创建'); setFormOpen(false); setEditing(null); refresh(); },
    onError: (err) => setFormError(extractErrorMessage(err, '保存 Profile 失败')),
  });
  const deleteMutation = useMutation({
    mutationFn: (row: LlmProfileRecord) => deleteLlmProfile(row.id),
    onSuccess: () => { message.success('Profile 已软删除'); setDeleteTarget(null); refresh(); },
    onError: (err) => message.error(extractErrorMessage(err, '删除 Profile 失败')),
  });
  const rollbackMutation = useMutation({
    mutationFn: ({ id, version }: { id: string; version: number }) => rollbackLlmProfile(id, version),
    onSuccess: () => { message.success('已回滚（生成新版本，历史保留）'); refresh(); },
    onError: (err) => message.error(extractErrorMessage(err, '回滚 Profile 失败')),
  });

  const openCreate = () => {
    setEditing(null);
    setForm({ ...EMPTY_FORM, primary_model_id: models[0]?.id ?? '' });
    setFormError('');
    setFormOpen(true);
  };
  const openEdit = (row: LlmProfileRecord) => {
    const params = row.params ?? {};
    const retry = row.retry_policy ?? {};
    const budgetEntries = Object.entries(row.budget ?? {});
    const firstBudget = budgetEntries[0];
    setEditing(row);
    setForm({
      key: row.key,
      name: row.name,
      description: row.description ?? '',
      primary_model_id: row.primary_model_id ?? '',
      fallback_model_id: row.fallback_model_id ?? '',
      temperature: params.temperature != null ? String(params.temperature) : '',
      max_output_tokens: params.max_output_tokens != null ? String(params.max_output_tokens) : '',
      thinking: typeof params.thinking === 'string'
        ? params.thinking
        : params.thinking && typeof params.thinking === 'object'
          ? String((params.thinking as Record<string, unknown>).effort ?? (params.thinking as Record<string, unknown>).level ?? '')
          : '',
      timeout_ms: row.timeout_ms != null ? String(row.timeout_ms) : '',
      max_retries: retry.max_retries != null ? String(retry.max_retries) : '',
      backoff_base_ms: retry.backoff_base_ms != null ? String(retry.backoff_base_ms) : '',
      budget_currency: firstBudget ? firstBudget[0] : 'CNY',
      budget_limit: firstBudget && typeof firstBudget[1] === 'number' ? String(firstBudget[1]) : '',
      enabled: row.enabled,
    });
    setFormError('');
    setFormOpen(true);
  };
  const submit = () => {
    setFormError('');
    if (!form.name.trim()) { setFormError('请填写 Profile 名称'); return; }
    if (!form.primary_model_id) { setFormError('请选择主模型（必须是已启用 Model）'); return; }
    if (!editing && !form.key.trim()) { setFormError('请填写 Profile key'); return; }
    if (form.fallback_model_id && form.fallback_model_id === form.primary_model_id) { setFormError('主备模型不能相同'); return; }
    saveMutation.mutate();
  };

  const items = profilesQuery.data?.items ?? [];
  return (
    <div className={embedded ? '' : 'rr-page'}>
      {!embedded && <PageHeader title="Profile 管理" subtitle="配置主备模型、默认参数、预算、超时与重试策略；每次修改生成不可变版本。" />}
      <div className="rr-panel rr-panel--lg">
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, flexWrap: 'wrap', marginBottom: 16 }}>
          <div>
            <h2 className="rr-section-title" style={{ marginBottom: 4 }}>Profile 列表</h2>
            <p className="rr-muted" style={{ margin: 0 }}>主备模型必须引用已启用的 Model；连接字段只能在 Provider 配置。</p>
          </div>
          <Button variant="primary" onClick={openCreate} disabled={models.length === 0}>新增 Profile</Button>
        </div>
        {profilesQuery.isLoading ? <Skeleton rows={5} /> : profilesQuery.isError ? (
          <ErrorState title="Profile 加载失败" description="暂时无法读取 Profile 列表。" onRetry={() => void profilesQuery.refetch()} />
        ) : items.length === 0 ? (
          <EmptyState title="暂无 Profile" description={models.length === 0 ? '请先创建并启用 Model。' : '点击「新增 Profile」配置模型策略。'} />
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            {items.map((row) => (
              <article key={row.id} className="rr-panel" style={{ padding: 12 }}>
                <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap' }}>
                  <strong>{row.name}</strong>
                  <span className="mono rr-muted">{row.key}</span>
                  <StatusBadge label={row.enabled ? '已启用' : '已停用'} tone={row.enabled ? 'success' : 'neutral'} size="small" />
                  <StatusBadge label={`v${row.version}`} tone="info" size="small" />
                  <span className="rr-muted">主模型：{modelName(row.primary_model_id)}</span>
                  <span className="rr-muted">备用：{modelName(row.fallback_model_id)}</span>
                  <div style={{ marginLeft: 'auto', display: 'flex', gap: 6, flexWrap: 'wrap' }}>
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
        <div className="rr-panel rr-panel--lg" style={{ marginTop: 16 }} role="dialog" aria-label={editing ? '编辑 Profile' : '新增 Profile'}>
          <h3 className="rr-card-title" style={{ marginBottom: 12 }}>{editing ? `编辑 Profile：${editing.name}` : '新增 Profile'}</h3>
          {formError && <div className="rr-banner error" role="alert" style={{ marginBottom: 10 }}>{formError}</div>}
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 12 }}>
            {!editing && (
              <FormField label="Key（稳定标识）" required htmlFor="profile-key">
                <input id="profile-key" className="knowledge-input mono" value={form.key} onChange={(e) => setForm({ ...form, key: e.target.value })} />
              </FormField>
            )}
            <FormField label="名称" required htmlFor="profile-name">
              <input id="profile-name" className="knowledge-input" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
            </FormField>
            <FormField label="主模型" required htmlFor="profile-primary-model">
              <select id="profile-primary-model" className="knowledge-select" value={form.primary_model_id} onChange={(e) => setForm({ ...form, primary_model_id: e.target.value })}>
                <option value="">请选择</option>
                {models.filter((m) => m.enabled).map((m) => <option key={m.id} value={m.id}>{m.name}（{m.model_id}）</option>)}
              </select>
            </FormField>
            <FormField label="备用模型" htmlFor="profile-fallback-model">
              <select id="profile-fallback-model" className="knowledge-select" value={form.fallback_model_id} onChange={(e) => setForm({ ...form, fallback_model_id: e.target.value })}>
                <option value="">无</option>
                {models.filter((m) => m.enabled).map((m) => <option key={m.id} value={m.id}>{m.name}（{m.model_id}）</option>)}
              </select>
            </FormField>
            <FormField label="默认温度" htmlFor="profile-temperature">
              <input id="profile-temperature" type="number" step="0.1" min="0" max="2" className="knowledge-input" value={form.temperature} onChange={(e) => setForm({ ...form, temperature: e.target.value })} />
            </FormField>
            <FormField label="最大输出 Tokens" htmlFor="profile-max-output">
              <input id="profile-max-output" type="number" className="knowledge-input" value={form.max_output_tokens} onChange={(e) => setForm({ ...form, max_output_tokens: e.target.value })} />
            </FormField>
            <FormField label="默认思考档位（可选）" htmlFor="profile-thinking">
              <input id="profile-thinking" className="knowledge-input mono" value={form.thinking} onChange={(e) => setForm({ ...form, thinking: e.target.value })} placeholder="如 high" />
            </FormField>
            <FormField label="超时（ms）" htmlFor="profile-timeout">
              <input id="profile-timeout" type="number" className="knowledge-input" value={form.timeout_ms} onChange={(e) => setForm({ ...form, timeout_ms: e.target.value })} />
            </FormField>
            <FormField label="最大重试次数" htmlFor="profile-retries">
              <input id="profile-retries" type="number" className="knowledge-input" value={form.max_retries} onChange={(e) => setForm({ ...form, max_retries: e.target.value })} />
            </FormField>
            <FormField label="退避基数（ms）" htmlFor="profile-backoff">
              <input id="profile-backoff" type="number" className="knowledge-input" value={form.backoff_base_ms} onChange={(e) => setForm({ ...form, backoff_base_ms: e.target.value })} />
            </FormField>
            <FormField label="预算币种" htmlFor="profile-budget-currency">
              <input id="profile-budget-currency" className="knowledge-input mono" value={form.budget_currency} onChange={(e) => setForm({ ...form, budget_currency: e.target.value })} />
            </FormField>
            <FormField label="预算上限" htmlFor="profile-budget-limit">
              <input id="profile-budget-limit" type="number" step="0.01" className="knowledge-input" value={form.budget_limit} onChange={(e) => setForm({ ...form, budget_limit: e.target.value })} />
            </FormField>
            <FormField label="说明" htmlFor="profile-description">
              <input id="profile-description" className="knowledge-input" value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />
            </FormField>
          </div>
          <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end', marginTop: 12 }}>
            <Button variant="secondary" onClick={() => { setFormOpen(false); setEditing(null); }}>取消</Button>
            <Button variant="primary" loading={saveMutation.isPending} onClick={submit}>{editing ? '保存修改' : '创建 Profile'}</Button>
          </div>
        </div>
      )}

      {historyId && (
        <div className="rr-panel rr-panel--lg" style={{ marginTop: 16 }} role="region" aria-label="Profile 版本历史">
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

      <ConfirmDialog
        open={!!deleteTarget}
        title={`软删除 Profile「${deleteTarget?.name ?? ''}」？`}
        description="软删除后不可再绑定新 Agent，历史版本与执行记录仍可追溯。"
        confirmText="确认删除"
        danger
        loading={deleteMutation.isPending}
        onCancel={() => setDeleteTarget(null)}
        onConfirm={() => deleteTarget && deleteMutation.mutate(deleteTarget)}
      />
    </div>
  );
}
