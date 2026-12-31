import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { message } from 'antd';
import {
  createLlmProvider,
  deleteLlmProvider,
  disableLlmProvider,
  enableLlmProvider,
  listLlmProviders,
  testLlmProvider,
  updateLlmProvider,
  updateLlmProviderCredentials,
  type LlmProviderRecord,
  type LlmTestResultRecord,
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
  protocol: 'openai_compatible',
  base_url: '',
  api_key: '',
  headers: '',
  proxy: '',
  enabled: true,
};

function parseHeaders(raw: string): Record<string, string> {
  if (!raw.trim()) return {};
  const parsed = JSON.parse(raw);
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) throw new Error('自定义 Header 必须是 JSON 对象');
  return Object.fromEntries(Object.entries(parsed).map(([k, v]) => [k, String(v)]));
}

export default function LlmProvidersPage({ embedded = false }: { embedded?: boolean }) {
  const queryClient = useQueryClient();
  const [includeDeleted, setIncludeDeleted] = useState(false);
  const [editing, setEditing] = useState<LlmProviderRecord | null>(null);
  const [formOpen, setFormOpen] = useState(false);
  const [form, setForm] = useState(EMPTY_FORM);
  const [formError, setFormError] = useState('');
  const [deleteTarget, setDeleteTarget] = useState<LlmProviderRecord | null>(null);
  const [testResults, setTestResults] = useState<Record<string, LlmTestResultRecord>>({});

  const listQuery = useQuery({
    queryKey: ['llm-providers', includeDeleted],
    queryFn: () => listLlmProviders({ include_deleted: includeDeleted }),
  });
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ['llm-providers'] });
    void queryClient.invalidateQueries({ queryKey: ['llm-models'] });
  };

  const saveMutation = useMutation({
    mutationFn: async () => {
      const payload: Record<string, unknown> = {
        name: form.name.trim(),
        protocol: form.protocol.trim() || 'openai_compatible',
        base_url: form.base_url.trim(),
        enabled: form.enabled,
      };
      if (form.api_key.trim()) payload.api_key = form.api_key.trim();
      if (form.headers.trim()) payload.headers = parseHeaders(form.headers);
      if (form.proxy.trim()) payload.proxy = form.proxy.trim();
      if (editing) {
        return updateLlmProvider(editing.id, payload);
      }
      payload.key = form.key.trim();
      return createLlmProvider(payload);
    },
    onSuccess: () => {
      message.success(editing ? 'Provider 已更新' : 'Provider 已创建');
      setFormOpen(false);
      setEditing(null);
      refresh();
    },
    onError: (err) => setFormError(extractErrorMessage(err, '保存 Provider 失败')),
  });

  const credentialsMutation = useMutation({
    mutationFn: (payload: { id: string; api_key?: string; headers?: Record<string, string>; proxy?: string }) =>
      updateLlmProviderCredentials(payload.id, payload),
    onSuccess: () => { message.success('凭据已更新'); setFormOpen(false); refresh(); },
    onError: (err) => setFormError(extractErrorMessage(err, '保存凭据失败')),
  });

  const toggleMutation = useMutation({
    mutationFn: (row: LlmProviderRecord) => (row.enabled ? disableLlmProvider(row.id) : enableLlmProvider(row.id)),
    onSuccess: () => { message.success('状态已更新'); refresh(); },
    onError: (err) => message.error(extractErrorMessage(err, '更新状态失败')),
  });
  const deleteMutation = useMutation({
    mutationFn: (row: LlmProviderRecord) => deleteLlmProvider(row.id, false),
    onSuccess: () => { message.success('Provider 已软删除'); setDeleteTarget(null); refresh(); },
    onError: (err) => message.error(extractErrorMessage(err, '删除 Provider 失败')),
  });
  const testMutation = useMutation({
    mutationFn: (row: LlmProviderRecord) => testLlmProvider(row.id),
    onSuccess: (result, row) => {
      setTestResults((prev) => ({ ...prev, [row.id]: result }));
      if (result.ok) message.success(result.message);
      else message.error(result.message);
    },
    onError: (err, row) => {
      const msg = extractErrorMessage(err, '连接测试失败');
      setTestResults((prev) => ({ ...prev, [row.id]: { ok: false, message: msg } }));
      message.error(msg);
    },
  });

  const openCreate = () => {
    setEditing(null);
    setForm(EMPTY_FORM);
    setFormError('');
    setFormOpen(true);
  };
  const openEdit = (row: LlmProviderRecord) => {
    setEditing(row);
    setForm({
      key: row.key,
      name: row.name,
      protocol: row.protocol,
      base_url: row.base_url,
      api_key: '',
      headers: '',
      proxy: '',
      enabled: row.enabled,
    });
    setFormError('');
    setFormOpen(true);
  };
  const submit = () => {
    setFormError('');
    if (!editing && !form.key.trim()) { setFormError('请填写 Provider key'); return; }
    if (!form.name.trim() || !form.base_url.trim()) { setFormError('请填写名称与 Base URL'); return; }
    try {
      saveMutation.mutate();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : 'Header 格式无效');
    }
  };
  const submitCredentials = () => {
    if (!editing) return;
    setFormError('');
    try {
      credentialsMutation.mutate({
        id: editing.id,
        api_key: form.api_key.trim() || undefined,
        headers: form.headers.trim() ? parseHeaders(form.headers) : undefined,
        proxy: form.proxy.trim() || undefined,
      });
    } catch (err) {
      setFormError(err instanceof Error ? err.message : 'Header 格式无效');
    }
  };

  const items = listQuery.data?.items ?? [];
  return (
    <div className={embedded ? '' : 'rr-page'}>
      {!embedded && <PageHeader title="Provider 管理" subtitle="管理模型服务连接、加密凭据与启停状态；密钥仅显示后 4 位。" />}
      <div className="rr-panel rr-panel--lg">
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap', marginBottom: 16 }}>
          <div>
            <h2 className="rr-section-title" style={{ marginBottom: 4 }}>Provider 列表</h2>
            <p className="rr-muted" style={{ margin: 0 }}>凭据加密保存，查询接口不返回明文。</p>
          </div>
          <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
            <label style={{ fontSize: 'var(--text-sm)' }}>
              <input type="checkbox" checked={includeDeleted} onChange={(e) => setIncludeDeleted(e.target.checked)} /> 显示已删除
            </label>
            <Button variant="primary" onClick={openCreate}>新增 Provider</Button>
          </div>
        </div>
        {listQuery.isLoading ? <Skeleton rows={5} /> : listQuery.isError ? (
          <ErrorState title="Provider 加载失败" description="暂时无法读取 Provider 列表。" onRetry={() => void listQuery.refetch()} />
        ) : items.length === 0 ? (
          <EmptyState title="暂无 Provider" description="点击「新增 Provider」配置模型服务连接。" />
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            {items.map((row) => {
              const result = testResults[row.id];
              return (
                <article key={row.id} className="rr-panel" style={{ padding: 12 }}>
                  <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap' }}>
                    <strong>{row.name}</strong>
                    <span className="mono rr-muted">{row.key}</span>
                    <StatusBadge label={row.enabled ? '已启用' : '已停用'} tone={row.enabled ? 'success' : 'neutral'} size="small" />
                    {row.delete_state !== 'active' && row.delete_state !== 'disabled' && <StatusBadge label={row.delete_state} tone="warning" size="small" />}
                    <span className="rr-muted">{row.protocol}</span>
                    <span className="mono" style={{ fontSize: 'var(--text-xs)' }}>{row.base_url}</span>
                    <span className="rr-muted">Key：{row.api_key_configured ? row.api_key_masked : '未配置'}</span>
                    {row.model_count != null && <span className="rr-muted">Model {row.model_count}</span>}
                    <div style={{ marginLeft: 'auto', display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                      <Button
                        size="sm"
                        variant="secondary"
                        disabled={row.model_count === 0}
                        title={row.model_count === 0 ? '请先创建 Model 后再测试连接' : undefined}
                        loading={testMutation.isPending && testMutation.variables?.id === row.id}
                        onClick={() => testMutation.mutate(row)}
                      >连接测试</Button>
                      <Button size="sm" variant="secondary" onClick={() => openEdit(row)}>编辑</Button>
                      {row.delete_state !== 'soft_deleted' && row.delete_state !== 'purged' && (
                        <>
                          <Button size="sm" variant="secondary" onClick={() => toggleMutation.mutate(row)}>{row.enabled ? '停用' : '启用'}</Button>
                          <Button size="sm" variant="danger" onClick={() => setDeleteTarget(row)}>删除</Button>
                        </>
                      )}
                    </div>
                  </div>
                  {result && (
                    <div className={`rr-banner ${result.ok ? 'info' : 'error'}`} role="status" style={{ marginTop: 8 }}>
                      {result.ok ? `连接成功${result.latency_ms != null ? `（${result.latency_ms} ms）` : ''}` : `测试失败：${result.message}`}
                      {result.run_id ? ` · run ${result.run_id.slice(0, 8)}` : ''}
                    </div>
                  )}
                </article>
              );
            })}
          </div>
        )}
      </div>

      {formOpen && (
        <div className="rr-panel" style={{ marginTop: 16 }} role="dialog" aria-label={editing ? '编辑 Provider' : '新增 Provider'}>
          <h3 className="rr-card-title" style={{ marginBottom: 12 }}>{editing ? `编辑 Provider：${editing.name}` : '新增 Provider'}</h3>
          {formError && <div className="rr-banner error" role="alert" style={{ marginBottom: 10 }}>{formError}</div>}
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 12 }}>
            {!editing && (
              <FormField label="Key（稳定标识）" required htmlFor="provider-key">
                <input id="provider-key" className="knowledge-input mono" value={form.key} onChange={(e) => setForm({ ...form, key: e.target.value })} />
              </FormField>
            )}
            <FormField label="名称" required htmlFor="provider-name">
              <input id="provider-name" className="knowledge-input" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
            </FormField>
            <FormField label="协议" htmlFor="provider-protocol">
              <select id="provider-protocol" className="knowledge-select" value={form.protocol} onChange={(e) => setForm({ ...form, protocol: e.target.value })}>
                <option value="openai_compatible">OpenAI 兼容</option>
              </select>
            </FormField>
            <FormField label="Base URL" required htmlFor="provider-base-url">
              <input id="provider-base-url" className="knowledge-input mono" value={form.base_url} onChange={(e) => setForm({ ...form, base_url: e.target.value })} placeholder="https://api.example.com/v1" />
            </FormField>
            <FormField label="API Key" htmlFor="provider-api-key" help={editing ? '留空保持不变；更新会加密保存' : '仅写入，不返回明文'}>
              <input id="provider-api-key" type="password" className="knowledge-input mono" value={form.api_key} onChange={(e) => setForm({ ...form, api_key: e.target.value })} placeholder={editing?.api_key_configured ? `当前 ${editing.api_key_masked}` : 'sk-...'} />
            </FormField>
            <FormField label="自定义 Header（JSON）" htmlFor="provider-headers">
              <input id="provider-headers" className="knowledge-input mono" value={form.headers} onChange={(e) => setForm({ ...form, headers: e.target.value })} placeholder='{"X-Custom":"value"}' />
            </FormField>
            <FormField label="代理 URL" htmlFor="provider-proxy">
              <input id="provider-proxy" className="knowledge-input mono" value={form.proxy} onChange={(e) => setForm({ ...form, proxy: e.target.value })} placeholder="http://proxy:8080" />
            </FormField>
          </div>
          <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end', marginTop: 12, flexWrap: 'wrap' }}>
            <Button variant="secondary" onClick={() => { setFormOpen(false); setEditing(null); }}>取消</Button>
            {editing && <Button variant="secondary" loading={credentialsMutation.isPending} onClick={submitCredentials}>仅更新凭据</Button>}
            <Button variant="primary" loading={saveMutation.isPending} onClick={submit}>{editing ? '保存修改' : '创建 Provider'}</Button>
          </div>
        </div>
      )}

      <ConfirmDialog
        open={!!deleteTarget}
        title={`软删除 Provider「${deleteTarget?.name ?? ''}」？`}
        description="软删除后配置不可再使用，历史执行记录仍可追溯。"
        confirmText="确认删除"
        danger
        loading={deleteMutation.isPending}
        onCancel={() => setDeleteTarget(null)}
        onConfirm={() => deleteTarget && deleteMutation.mutate(deleteTarget)}
      />
    </div>
  );
}
