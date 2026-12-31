import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { message } from 'antd';
import {
  createLlmModel,
  createLlmPricing,
  createLlmProvider,
  deleteLlmModel,
  disableLlmModel,
  enableLlmModel,
  getLlmModel,
  listLlmModels,
  listLlmProviders,
  testLlmModelCapability,
  updateLlmModel,
  type LlmModelRecord,
  type LlmPricingSnapshotRecord,
  type LlmTestResultRecord,
} from '@/api/llmAdmin';
import { testLlmConnection, type LlmTestResult } from '@/api/settings';
import { extractErrorMessage } from '@/utils/errors';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';
import FormField from '@/components/ui/FormField';
import ConfirmDialog from '@/components/ui/ConfirmDialog';
import ErrorState from '@/components/ui/ErrorState';
import EmptyState from '@/components/ui/EmptyState';
import Skeleton from '@/components/ui/Skeleton';
import StatusBadge from '@/components/ui/StatusBadge';

const CAPABILITY_KEYS = [
  ['supports_tool_calling', '支持工具调用'],
  ['requires_reasoning_content_passthrough', '需要回传 reasoning_content'],
  ['max_tokens_includes_reasoning', 'max_tokens 包含推理 token'],
] as const;

const EMPTY_MODEL_FORM = {
  key: '',
  provider_id: '',
  name: '',
  model_id: '',
  supports_tool_calling: false,
  structured_output_kind: 'prompt_json',
  thinking_kind: 'none',
  requires_reasoning_content_passthrough: false,
  max_tokens_includes_reasoning: false,
  cache_kind: 'none',
  context_window: '128000',
  max_output_tokens: '8192',
  temperature: '0.7',
  thinking: '',
  reasoning_effort_values: '',
  provider_name: '',
  provider_base_url: '',
  provider_api_key: '',
  enabled: true,
};

const EMPTY_PRICING_FORM = {
  currency: 'CNY',
  input_price_per_1k: '0',
  output_price_per_1k: '0',
  cached_input_price_per_1k: '',
  reasoning_price_per_1k: '',
  is_free: false,
  effective_from: '',
  effective_to: '',
};

export default function LlmModelsPage({ embedded = false }: { embedded?: boolean }) {
  const queryClient = useQueryClient();
  const [includeDeleted, setIncludeDeleted] = useState(false);
  const [formOpen, setFormOpen] = useState(false);
  const [editing, setEditing] = useState<LlmModelRecord | null>(null);
  const [form, setForm] = useState(EMPTY_MODEL_FORM);
  const [formError, setFormError] = useState('');
  const [detailId, setDetailId] = useState<string | null>(null);
  const [pricingForm, setPricingForm] = useState(EMPTY_PRICING_FORM);
  const [pricingError, setPricingError] = useState('');
  const [deleteTarget, setDeleteTarget] = useState<LlmModelRecord | null>(null);
  const [testResults, setTestResults] = useState<Record<string, LlmTestResultRecord>>({});
  const [providerTestResult, setProviderTestResult] = useState<LlmTestResult | null>(null);

  const providersQuery = useQuery({ queryKey: ['llm-providers', false], queryFn: () => listLlmProviders({ include_deleted: false }) });
  const modelsQuery = useQuery({
    queryKey: ['llm-models', includeDeleted],
    queryFn: () => listLlmModels({ include_deleted: includeDeleted }),
  });
  const detailQuery = useQuery({
    queryKey: ['llm-model-detail', detailId],
    queryFn: () => getLlmModel(detailId!),
    enabled: !!detailId,
  });
  const providers = providersQuery.data?.items ?? [];
  const providerName = (id: string) => providers.find((p) => p.id === id)?.name ?? id;

  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ['llm-models'] });
    void queryClient.invalidateQueries({ queryKey: ['llm-model-detail'] });
    void queryClient.invalidateQueries({ queryKey: ['llm-providers'] });
  };

  const saveMutation = useMutation({
    mutationFn: async () => {
      let providerId = form.provider_id;
      if (providerId === '__new__') {
        const baseUrl = form.provider_base_url.trim();
        if (!baseUrl) throw new Error('请填写供应商接口地址');
        let host = '';
        try { host = new URL(baseUrl).hostname; } catch { host = ''; }
        const createdProvider = await createLlmProvider({
          key: `provider-${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`,
          name: form.provider_name.trim() || host || '自定义供应商',
          protocol: 'openai_compatible',
          base_url: baseUrl,
          ...(form.provider_api_key.trim() ? { api_key: form.provider_api_key.trim() } : {}),
          enabled: true,
        });
        providerId = createdProvider.id;
      }
      const existingExtensions =
        editing && typeof editing.capabilities?.provider_extensions === 'object' && editing.capabilities.provider_extensions
          ? { ...(editing.capabilities.provider_extensions as Record<string, unknown>) }
          : {};
      const allowedEfforts = form.reasoning_effort_values
        .split(',')
        .map((item) => item.trim())
        .filter(Boolean);
      if (allowedEfforts.length > 0) existingExtensions.reasoning_effort_values = allowedEfforts;
      else delete existingExtensions.reasoning_effort_values;
      const capabilities: Record<string, unknown> = {
        structured_output_kind: form.structured_output_kind || 'prompt_json',
        supports_tool_calling: form.supports_tool_calling,
        thinking_kind: form.thinking_kind,
        requires_reasoning_content_passthrough: form.requires_reasoning_content_passthrough,
        max_tokens_includes_reasoning: form.max_tokens_includes_reasoning,
        cache_kind: form.cache_kind,
        context_window: Number(form.context_window) || 128000,
        max_output_tokens: Number(form.max_output_tokens) || 8192,
        input_modalities: ['text'],
        output_modalities: ['text'],
        ...(Object.keys(existingExtensions).length > 0 ? { provider_extensions: existingExtensions } : {}),
      };
      const default_params: Record<string, unknown> = {
        ...(editing?.default_params ?? {}),
        temperature: Number(form.temperature),
        max_output_tokens: Number(form.max_output_tokens) || 8192,
      };
      if (form.thinking.trim()) default_params.thinking = form.thinking.trim();
      else delete default_params.thinking;
      const payload: Record<string, unknown> = {
        provider_id: providerId,
        name: form.name.trim(),
        model_id: form.model_id.trim(),
        capabilities,
        default_params,
        enabled: form.enabled,
      };
      if (editing) return updateLlmModel(editing.id, payload);
      const slug = form.model_id.trim().toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '') || 'model';
      payload.key = form.key.trim() || `${slug}-${Math.random().toString(36).slice(2, 6)}`;
      return createLlmModel(payload);
    },
    onSuccess: () => {
      message.success(editing ? 'Model 已更新' : 'Model 已创建');
      setFormOpen(false);
      setEditing(null);
      refresh();
    },
    onError: (err) => setFormError(extractErrorMessage(err, '保存 Model 失败')),
  });

  const pricingMutation = useMutation({
    mutationFn: (modelId: string) => {
      const payload: Record<string, unknown> = {
        currency: pricingForm.currency.trim(),
        input_price_per_1k: pricingForm.input_price_per_1k === '' ? null : Number(pricingForm.input_price_per_1k),
        output_price_per_1k: pricingForm.output_price_per_1k === '' ? null : Number(pricingForm.output_price_per_1k),
        cached_input_price_per_1k: pricingForm.cached_input_price_per_1k === '' ? null : Number(pricingForm.cached_input_price_per_1k),
        reasoning_price_per_1k: pricingForm.reasoning_price_per_1k === '' ? null : Number(pricingForm.reasoning_price_per_1k),
        is_free: pricingForm.is_free,
        effective_from: pricingForm.effective_from || new Date().toISOString(),
        effective_to: pricingForm.effective_to || null,
      };
      return createLlmPricing(modelId, payload);
    },
    onSuccess: () => {
      message.success('定价快照已新增（既有快照不可变）');
      setPricingForm(EMPTY_PRICING_FORM);
      refresh();
    },
    onError: (err) => setPricingError(extractErrorMessage(err, '新增定价快照失败')),
  });

  const toggleMutation = useMutation({
    mutationFn: (row: LlmModelRecord) => (row.enabled ? disableLlmModel(row.id) : enableLlmModel(row.id)),
    onSuccess: () => { message.success('状态已更新'); refresh(); },
    onError: (err) => message.error(extractErrorMessage(err, '更新状态失败')),
  });
  const deleteMutation = useMutation({
    mutationFn: (row: LlmModelRecord) => deleteLlmModel(row.id, false),
    onSuccess: () => { message.success('Model 已软删除'); setDeleteTarget(null); refresh(); },
    onError: (err) => message.error(extractErrorMessage(err, '删除 Model 失败')),
  });
  const testProviderMutation = useMutation({
    mutationFn: () => testLlmConnection({
      provider: 'custom',
      base_url: form.provider_base_url.trim(),
      api_key: form.provider_api_key.trim(),
      model: form.model_id.trim(),
    }),
    onSuccess: (result) => {
      setProviderTestResult(result);
      if (result.ok) message.success(result.latency_ms != null ? `连接成功（${result.latency_ms} ms）` : result.message);
      else message.error(result.message);
    },
    onError: (err) => {
      const msg = extractErrorMessage(err, '测试连接失败');
      setProviderTestResult({ ok: false, message: msg });
      message.error(msg);
    },
  });
  const testMutation = useMutation({
    mutationFn: (row: LlmModelRecord) => testLlmModelCapability(row.id),
    onSuccess: (result, row) => {
      setTestResults((prev) => ({ ...prev, [row.id]: result }));
      if (result.ok) message.success(result.message);
      else message.error(result.message);
    },
    onError: (err, row) => {
      const msg = extractErrorMessage(err, '能力测试失败');
      setTestResults((prev) => ({ ...prev, [row.id]: { ok: false, message: msg } }));
      message.error(msg);
    },
  });

  const openCreate = () => {
    setEditing(null);
    setForm({ ...EMPTY_MODEL_FORM, provider_id: providers[0]?.id ?? '__new__' });
    setProviderTestResult(null);
    setFormError('');
    setFormOpen(true);
  };
  const openEdit = (row: LlmModelRecord) => {
    const caps = (row.capabilities ?? {}) as Record<string, unknown>;
    const params = (row.default_params ?? {}) as Record<string, unknown>;
    const extensions = (caps.provider_extensions ?? {}) as Record<string, unknown>;
    const allowedRaw =
      extensions.reasoning_effort_values ??
      extensions.allowed_reasoning_effort ??
      extensions.allowed_reasoning_efforts;
    const allowedEfforts = Array.isArray(allowedRaw) ? allowedRaw.map(String).join(', ') : '';
    const rawThinking = params.thinking;
    const thinkingValue =
      typeof rawThinking === 'string'
        ? rawThinking
        : rawThinking && typeof rawThinking === 'object'
          ? String((rawThinking as Record<string, unknown>).effort ?? (rawThinking as Record<string, unknown>).level ?? '')
          : '';
    setEditing(row);
    setForm({
      key: row.key,
      provider_id: row.provider_id,
      name: row.name,
      model_id: row.model_id,
      supports_tool_calling: Boolean(caps.supports_tool_calling),
      structured_output_kind: String(caps.structured_output_kind ?? 'prompt_json'),
      thinking_kind: String(caps.thinking_kind ?? 'none'),
      requires_reasoning_content_passthrough: Boolean(caps.requires_reasoning_content_passthrough),
      max_tokens_includes_reasoning: Boolean(caps.max_tokens_includes_reasoning),
      cache_kind: String(caps.cache_kind ?? 'none'),
      context_window: String(caps.context_window ?? 128000),
      max_output_tokens: String(caps.max_output_tokens ?? params.max_output_tokens ?? 8192),
      temperature: String(params.temperature ?? 0.7),
      thinking: thinkingValue,
      reasoning_effort_values: allowedEfforts,
      provider_name: '',
      provider_base_url: '',
      provider_api_key: '',
      enabled: row.enabled,
    });
    setProviderTestResult(null);
    setFormError('');
    setFormOpen(true);
  };
  const submit = () => {
    setFormError('');
    if (!form.provider_id) { setFormError('请选择供应商'); return; }
    if (form.provider_id === '__new__' && !form.provider_base_url.trim()) { setFormError('请填写供应商接口地址'); return; }
    if (!form.name.trim() || !form.model_id.trim()) { setFormError('请填写名称与模型 ID'); return; }
    saveMutation.mutate();
  };

  const items = modelsQuery.data?.items ?? [];
  const detail = detailQuery.data ?? null;
  return (
    <div className={embedded ? '' : 'rr-page'}>
      {!embedded && <PageHeader title="Model 管理" subtitle="声明模型能力、默认参数与不可变定价快照；能力不匹配时显式处理。" />}
      <div className="rr-panel rr-panel--lg">
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap', marginBottom: 16 }}>
          <div>
            <h2 className="rr-section-title" style={{ marginBottom: 4 }}>Model 列表</h2>
            <p className="rr-muted" style={{ margin: 0 }}>默认结构化输出为 prompt_json；定价按模型 + 生效时间保存为不可变快照。</p>
          </div>
          <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
            <label style={{ fontSize: 'var(--text-sm)' }}>
              <input type="checkbox" checked={includeDeleted} onChange={(e) => setIncludeDeleted(e.target.checked)} /> 显示已删除
            </label>
            <Button variant="primary" onClick={openCreate}>新增 Model</Button>
          </div>
        </div>
        {modelsQuery.isLoading ? <Skeleton rows={5} /> : modelsQuery.isError ? (
          <ErrorState title="Model 加载失败" description="暂时无法读取 Model 列表。" onRetry={() => void modelsQuery.refetch()} />
        ) : items.length === 0 ? (
          <EmptyState title="暂无 Model" description="点击「新增 Model」在同一表单中配置供应商与模型。" />
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            {items.map((row) => {
              const result = testResults[row.id];
              const caps = row.capabilities ?? {};
              return (
                <article key={row.id} className="rr-panel" style={{ padding: 12 }}>
                  <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap' }}>
                    <strong>{row.name}</strong>
                    <span className="mono rr-muted">{row.key}</span>
                    <span className="mono">{row.model_id}</span>
                    <StatusBadge label={row.enabled ? '已启用' : '已停用'} tone={row.enabled ? 'success' : 'neutral'} size="small" />
                    {row.delete_state !== 'active' && row.delete_state !== 'disabled' && <StatusBadge label={row.delete_state} tone="warning" size="small" />}
                    <span className="rr-muted">Provider：{providerName(row.provider_id)}</span>
                    <span className="rr-muted">结构化：{String(caps.structured_output_kind ?? 'prompt_json')}</span>
                    <span className="rr-muted">{caps.supports_tool_calling ? '支持工具' : '不支持工具'}</span>
                    <div style={{ marginLeft: 'auto', display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                      <Button size="sm" variant="secondary" onClick={() => setDetailId(row.id)}>定价/详情</Button>
                      <Button size="sm" variant="secondary" loading={testMutation.isPending && testMutation.variables?.id === row.id} onClick={() => testMutation.mutate(row)}>能力测试</Button>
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
                      {result.ok ? `能力测试成功${result.latency_ms != null ? `（${result.latency_ms} ms）` : ''}` : `测试失败：${result.message}`}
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
        <div className="rr-panel" style={{ marginTop: 16 }} role="dialog" aria-label={editing ? '编辑 Model' : '新增 Model'}>
          <h3 className="rr-card-title" style={{ marginBottom: 12 }}>{editing ? `编辑 Model：${editing.name}` : '新增 Model'}</h3>
          {formError && <div className="rr-banner error" role="alert" style={{ marginBottom: 10 }}>{formError}</div>}
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 12 }}>
            {!editing && (
              <FormField label="Key（稳定标识，留空自动生成）" htmlFor="model-key">
                <input id="model-key" className="knowledge-input mono" value={form.key} onChange={(e) => setForm({ ...form, key: e.target.value })} />
              </FormField>
            )}
            <FormField label="供应商" required htmlFor="model-provider">
              <select
                id="model-provider"
                className="knowledge-select"
                value={form.provider_id}
                onChange={(e) => { setProviderTestResult(null); setForm({ ...form, provider_id: e.target.value }); }}
              >
                {providers.map((p) => <option key={p.id} value={p.id}>{p.name}（{p.key}）</option>)}
                <option value="__new__">＋ 新建供应商（OpenAI 兼容）</option>
              </select>
            </FormField>
            {form.provider_id === '__new__' && (
              <>
                <FormField label="供应商名称（可选）" htmlFor="model-provider-name">
                  <input id="model-provider-name" className="knowledge-input" value={form.provider_name} onChange={(e) => setForm({ ...form, provider_name: e.target.value })} placeholder="默认使用接口域名" />
                </FormField>
                <FormField label="接口地址" required htmlFor="model-provider-base-url">
                  <input id="model-provider-base-url" className="knowledge-input mono" value={form.provider_base_url} onChange={(e) => { setProviderTestResult(null); setForm({ ...form, provider_base_url: e.target.value }); }} placeholder="https://api.example.com/v1" />
                </FormField>
                <FormField label="API Key" htmlFor="model-provider-api-key" help="仅写入，不返回明文">
                  <input id="model-provider-api-key" type="password" className="knowledge-input mono" value={form.provider_api_key} onChange={(e) => { setProviderTestResult(null); setForm({ ...form, provider_api_key: e.target.value }); }} placeholder="sk-..." />
                </FormField>
                <div style={{ display: 'flex', alignItems: 'flex-end', gap: 8 }}>
                  <Button
                    variant="secondary"
                    loading={testProviderMutation.isPending}
                    onClick={() => {
                      setFormError('');
                      if (!form.provider_base_url.trim() || !form.model_id.trim()) {
                        setFormError('测试连接前请填写接口地址与模型 ID');
                        return;
                      }
                      testProviderMutation.mutate();
                    }}
                  >测试连接</Button>
                </div>
              </>
            )}
            <FormField label="显示名称" required htmlFor="model-name">
              <input id="model-name" className="knowledge-input" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
            </FormField>
            <FormField label="供应商模型 ID" required htmlFor="model-model-id">
              <input id="model-model-id" className="knowledge-input mono" value={form.model_id} onChange={(e) => setForm({ ...form, model_id: e.target.value })} />
            </FormField>
            <FormField label="结构化输出声明" htmlFor="model-structured">
              <select id="model-structured" className="knowledge-select" value={form.structured_output_kind} onChange={(e) => setForm({ ...form, structured_output_kind: e.target.value })}>
                <option value="prompt_json">prompt_json（提示词 JSON）</option>
                <option value="native_json_schema">native_json_schema</option>
              </select>
            </FormField>
            <FormField label="思考类型" htmlFor="model-thinking">
              <select id="model-thinking" className="knowledge-select" value={form.thinking_kind} onChange={(e) => setForm({ ...form, thinking_kind: e.target.value })}>
                <option value="none">none</option>
                <option value="reasoning_effort">reasoning_effort</option>
                <option value="budget_tokens">budget_tokens</option>
              </select>
            </FormField>
            <FormField label="缓存类型" htmlFor="model-cache">
              <select id="model-cache" className="knowledge-select" value={form.cache_kind} onChange={(e) => setForm({ ...form, cache_kind: e.target.value })}>
                <option value="none">none</option>
                <option value="provider_prompt_cache">provider_prompt_cache</option>
              </select>
            </FormField>
            <FormField label="上下文窗口" htmlFor="model-context-window">
              <input id="model-context-window" type="number" className="knowledge-input" value={form.context_window} onChange={(e) => setForm({ ...form, context_window: e.target.value })} />
            </FormField>
            <FormField label="最大输出 Tokens" htmlFor="model-max-output">
              <input id="model-max-output" type="number" className="knowledge-input" value={form.max_output_tokens} onChange={(e) => setForm({ ...form, max_output_tokens: e.target.value })} />
            </FormField>
            <FormField label="默认温度" htmlFor="model-temperature">
              <input id="model-temperature" type="number" step="0.1" min="0" max="2" className="knowledge-input" value={form.temperature} onChange={(e) => setForm({ ...form, temperature: e.target.value })} />
            </FormField>
            <FormField label="默认思考档位（可选）" htmlFor="model-thinking-default" help="如 low/high/max；声明 none 时不会注入环境思考参数">
              <input id="model-thinking-default" className="knowledge-input mono" value={form.thinking} onChange={(e) => setForm({ ...form, thinking: e.target.value })} placeholder="如 high" />
            </FormField>
            <FormField label="供应商允许的思考档位（逗号分隔）" htmlFor="model-thinking-allowed" help="用于 reasoning_effort 校验，留空不限制">
              <input id="model-thinking-allowed" className="knowledge-input mono" value={form.reasoning_effort_values} onChange={(e) => setForm({ ...form, reasoning_effort_values: e.target.value })} placeholder="low, high, max" />
            </FormField>
          </div>
          <div style={{ display: 'flex', gap: 16, flexWrap: 'wrap', marginTop: 12 }}>
            {CAPABILITY_KEYS.map(([key, label]) => (
              <label key={key} style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 'var(--text-sm)' }}>
                <input
                  type="checkbox"
                  checked={Boolean(form[key])}
                  onChange={(e) => setForm({ ...form, [key]: e.target.checked })}
                /> {label}
              </label>
            ))}
          </div>
          {providerTestResult && (
            <div className={`rr-banner ${providerTestResult.ok ? 'info' : 'error'}`} role="status" style={{ marginTop: 10 }}>
              {providerTestResult.ok ? `连接成功${providerTestResult.latency_ms != null ? `（${providerTestResult.latency_ms} ms）` : ''}` : `测试失败：${providerTestResult.message}`}
            </div>
          )}
          <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end', marginTop: 12 }}>
            <Button variant="secondary" onClick={() => { setFormOpen(false); setEditing(null); }}>取消</Button>
            <Button variant="primary" loading={saveMutation.isPending} onClick={submit}>{editing ? '保存修改' : '创建 Model'}</Button>
          </div>
        </div>
      )}

      {detail && (
        <div className="rr-panel rr-panel--lg" style={{ marginTop: 16 }} role="region" aria-label="Model 定价快照">
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12 }}>
            <h3 className="rr-card-title">定价快照 · {detail.name}</h3>
            <Button size="sm" variant="secondary" onClick={() => setDetailId(null)}>关闭</Button>
          </div>
          {pricingError && <div className="rr-banner error" role="alert" style={{ marginBottom: 10 }}>{pricingError}</div>}
          {(detail.pricing_snapshots ?? []).length === 0 ? (
            <p className="rr-muted">暂无定价快照；未知定价调用成本记为 null，不按 0 计。</p>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 6, marginBottom: 12 }}>
              {(detail.pricing_snapshots ?? []).map((p: LlmPricingSnapshotRecord) => (
                <div key={p.id} className="rr-list-row" style={{ fontSize: 'var(--text-sm)', gap: 8, flexWrap: 'wrap' }}>
                  <strong>{p.currency}</strong>
                  <span>{p.is_free ? '免费' : `输入 ${p.input_price_per_1k ?? '—'} / 输出 ${p.output_price_per_1k ?? '—'} 每 1K token`}</span>
                  <span className="rr-muted">生效：{p.effective_from}{p.effective_to ? ` ~ ${p.effective_to}` : ' 起'}</span>
                </div>
              ))}
            </div>
          )}
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(160px, 1fr))', gap: 10 }}>
            <FormField label="币种" htmlFor="pricing-currency">
              <input id="pricing-currency" className="knowledge-input" value={pricingForm.currency} onChange={(e) => setPricingForm({ ...pricingForm, currency: e.target.value })} />
            </FormField>
            <FormField label="输入 / 1K" htmlFor="pricing-input">
              <input id="pricing-input" type="number" step="0.0001" className="knowledge-input" value={pricingForm.input_price_per_1k} onChange={(e) => setPricingForm({ ...pricingForm, input_price_per_1k: e.target.value })} />
            </FormField>
            <FormField label="输出 / 1K" htmlFor="pricing-output">
              <input id="pricing-output" type="number" step="0.0001" className="knowledge-input" value={pricingForm.output_price_per_1k} onChange={(e) => setPricingForm({ ...pricingForm, output_price_per_1k: e.target.value })} />
            </FormField>
            <FormField label="缓存输入 / 1K" htmlFor="pricing-cached">
              <input id="pricing-cached" type="number" step="0.0001" className="knowledge-input" value={pricingForm.cached_input_price_per_1k} onChange={(e) => setPricingForm({ ...pricingForm, cached_input_price_per_1k: e.target.value })} />
            </FormField>
            <FormField label="推理 / 1K" htmlFor="pricing-reasoning">
              <input id="pricing-reasoning" type="number" step="0.0001" className="knowledge-input" value={pricingForm.reasoning_price_per_1k} onChange={(e) => setPricingForm({ ...pricingForm, reasoning_price_per_1k: e.target.value })} />
            </FormField>
            <FormField label="生效时间（ISO，可选）" htmlFor="pricing-from">
              <input id="pricing-from" className="knowledge-input mono" value={pricingForm.effective_from} onChange={(e) => setPricingForm({ ...pricingForm, effective_from: e.target.value })} placeholder="默认现在" />
            </FormField>
          </div>
          <div style={{ display: 'flex', gap: 12, alignItems: 'center', marginTop: 10, flexWrap: 'wrap' }}>
            <label style={{ fontSize: 'var(--text-sm)' }}>
              <input type="checkbox" checked={pricingForm.is_free} onChange={(e) => setPricingForm({ ...pricingForm, is_free: e.target.checked })} /> 免费模型
            </label>
            <Button variant="primary" size="sm" loading={pricingMutation.isPending} onClick={() => { setPricingError(''); pricingMutation.mutate(detail.id); }}>新增定价快照</Button>
          </div>
        </div>
      )}

      <ConfirmDialog
        open={!!deleteTarget}
        title={`软删除 Model「${deleteTarget?.name ?? ''}」？`}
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
