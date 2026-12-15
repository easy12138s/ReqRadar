import { useEffect, useState } from 'react';
import type { CSSProperties, ReactNode } from 'react';
import { useNavigate } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ChevronRight, RotateCw, CheckCircle2, XCircle, Save } from 'lucide-react';
import { message, Spin, Empty } from 'antd';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';
import StatusTag from '@/components/ui/StatusTag';
import {
  getSettings,
  updateSettings,
  restartMcpServer,
  testLlmConnection,
  type SettingsResponse,
  type UpdateSettingsRequest,
  type LlmTestResult,
} from '@/api/settings';

type SectionId = 'basic' | 'llm' | 'mcp' | 'audit';

interface SectionNavItem {
  id: SectionId;
  label: string;
}

const SECTIONS: SectionNavItem[] = [
  { id: 'basic', label: '基础配置' },
  { id: 'llm', label: 'LLM 配置' },
  { id: 'mcp', label: 'MCP 服务' },
  { id: 'audit', label: '审计日志' },
];

const LOG_LEVELS = ['DEBUG', 'INFO', 'WARNING', 'ERROR'];
const LLM_PROVIDERS = [
  { value: 'openai', label: 'OpenAI' },
  { value: 'anthropic', label: 'Anthropic' },
  { value: 'azure', label: 'Azure OpenAI' },
  { value: 'custom', label: '自定义（OpenAI 兼容）' },
];
const AUDIT_RETENTION_DAYS = [7, 30, 90, 365];

const labelStyle: CSSProperties = {
  display: 'block',
  fontSize: 'var(--text-xs)',
  fontWeight: 500,
  color: 'var(--color-text-tertiary)',
  textTransform: 'uppercase',
  letterSpacing: 'var(--tracking-wide)',
  marginBottom: '6px',
};

const inputStyle: CSSProperties = {
  width: '100%',
  height: '32px',
  padding: '0 10px',
  fontSize: 'var(--text-sm)',
  color: 'var(--color-text-primary)',
  background: 'var(--color-surface)',
  border: '1px solid var(--color-border)',
  borderRadius: 'var(--radius-sm)',
  outline: 'none',
  transition: 'border-color var(--transition-fast)',
};

const rowStyle: CSSProperties = {
  marginBottom: '16px',
};

const hintStyle: CSSProperties = {
  fontSize: 'var(--text-xs)',
  color: 'var(--color-text-tertiary)',
  marginTop: '4px',
};

function extractErrorMessage(err: unknown, fallback: string): string {
  const data = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  if (typeof data === 'string') return data;
  if (data && typeof data === 'object' && 'error' in data) {
    const inner = (data as { error?: { message?: string } }).error;
    if (inner?.message) return inner.message;
  }
  return err instanceof Error ? err.message : fallback;
}

export default function SettingsPage() {
  const [activeSection, setActiveSection] = useState<SectionId>('basic');
  const queryClient = useQueryClient();

  const { data: settings, isLoading, isError, refetch } = useQuery({
    queryKey: ['settings'],
    queryFn: getSettings,
  });

  const updateMutation = useMutation({
    mutationFn: (payload: UpdateSettingsRequest) => updateSettings(payload),
    onSuccess: (data) => {
      queryClient.setQueryData(['settings'], data);
      message.success('设置已保存');
    },
    onError: (err: unknown) => {
      message.error(extractErrorMessage(err, '保存设置失败'));
    },
  });

  const restartMutation = useMutation({
    mutationFn: restartMcpServer,
    onSuccess: (res) => {
      if (res.restarted) {
        message.success('MCP 服务已重启');
      } else {
        message.warning('MCP 重启请求已提交，但服务当前未处于运行状态');
      }
      void queryClient.invalidateQueries({ queryKey: ['settings'] });
    },
    onError: (err: unknown) => {
      message.error(extractErrorMessage(err, 'MCP 服务重启失败'));
    },
  });

  const handleSave = (payload: UpdateSettingsRequest) => updateMutation.mutate(payload);

  return (
    <div>
      <PageHeader title="系统设置" subtitle="管理系统运行参数与集成配置" />
      {isLoading ? (
        <div style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', height: '300px' }}>
          <Spin size="large" />
        </div>
      ) : isError || !settings ? (
        <div style={{ background: 'var(--color-surface)', border: '1px solid var(--color-border)', borderRadius: 8, padding: '48px 0' }}>
          <Empty description="加载系统设置失败">
            <Button variant="ghost" onClick={() => { void refetch(); }}>重试</Button>
          </Empty>
        </div>
      ) : (
        <div style={{ display: 'flex', gap: '24px', alignItems: 'flex-start' }}>
          <SectionNav active={activeSection} onChange={setActiveSection} />
          <div style={{ flex: 1, minWidth: 0 }}>
            {activeSection === 'basic' && (
              <BasicConfigCard settings={settings} saving={updateMutation.isPending} onSave={handleSave} />
            )}
            {activeSection === 'llm' && (
              <LlmConfigCard settings={settings} saving={updateMutation.isPending} onSave={handleSave} />
            )}
            {activeSection === 'mcp' && (
              <McpServiceCard
                settings={settings}
                restarting={restartMutation.isPending}
                onRestart={() => restartMutation.mutate()}
              />
            )}
            {activeSection === 'audit' && (
              <AuditConfigCard settings={settings} saving={updateMutation.isPending} onSave={handleSave} />
            )}
          </div>
        </div>
      )}
    </div>
  );
}

function SectionNav({ active, onChange }: { active: SectionId; onChange: (id: SectionId) => void }) {
  return (
    <nav
      style={{
        width: '200px',
        flexShrink: 0,
        position: 'sticky',
        top: '24px',
        background: 'var(--color-surface)',
        border: '1px solid var(--color-border)',
        borderRadius: 'var(--radius-md)',
        padding: '8px',
      }}
    >
      {SECTIONS.map((item) => {
        const isActive = item.id === active;
        return (
          <button
            key={item.id}
            onClick={() => onChange(item.id)}
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              width: '100%',
              padding: '8px 12px',
              marginBottom: '2px',
              fontSize: 'var(--text-sm)',
              fontWeight: isActive ? 600 : 500,
              color: isActive ? 'var(--color-text-primary)' : 'var(--color-text-secondary)',
              background: isActive ? 'var(--color-bg-tertiary)' : 'transparent',
              border: 'none',
              borderRadius: 'var(--radius-sm)',
              cursor: 'pointer',
              transition: 'all var(--transition-fast)',
              textAlign: 'left',
            }}
          >
            {item.label}
            {isActive && <ChevronRight size={14} style={{ color: 'var(--color-text-tertiary)' }} />}
          </button>
        );
      })}
    </nav>
  );
}

function CardShell({ title, description, children }: { title: string; description?: string; children: ReactNode }) {
  return (
    <div
      style={{
        background: 'var(--color-surface)',
        border: '1px solid var(--color-border)',
        borderRadius: 'var(--radius-md)',
        padding: '24px',
      }}
    >
      <div style={{ marginBottom: '20px' }}>
        <h2 style={{ fontSize: 'var(--text-lg)', fontWeight: 600, color: 'var(--color-text-primary)', margin: 0 }}>
          {title}
        </h2>
        {description && (
          <p style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-tertiary)', margin: '4px 0 0 0' }}>
            {description}
          </p>
        )}
      </div>
      {children}
    </div>
  );
}

function Field({ label, children, hint }: { label: string; children: ReactNode; hint?: string }) {
  return (
    <div style={rowStyle}>
      <label style={labelStyle}>{label}</label>
      {children}
      {hint && <div style={hintStyle}>{hint}</div>}
    </div>
  );
}

function SaveBar({ saving, onClick, label = '保存配置' }: { saving: boolean; onClick: () => void; label?: string }) {
  return (
    <div style={{ display: 'flex', justifyContent: 'flex-end', marginTop: '12px', paddingTop: '12px', borderTop: '1px solid var(--color-divider)' }}>
      <Button variant="primary" icon={<Save size={14} />} disabled={saving} onClick={onClick}>
        {saving ? '保存中...' : label}
      </Button>
    </div>
  );
}

function BasicConfigCard({ settings, saving, onSave }: {
  settings: SettingsResponse;
  saving: boolean;
  onSave: (payload: UpdateSettingsRequest) => void;
}) {
  const [systemName, setSystemName] = useState(settings.basic.system_name);
  const [dataPath, setDataPath] = useState(settings.basic.data_path);
  const [logLevel, setLogLevel] = useState(settings.basic.log_level);
  const [maxConcurrency, setMaxConcurrency] = useState(settings.basic.max_concurrency);
  const [autoSaveInterval, setAutoSaveInterval] = useState(settings.basic.auto_save_interval);

  useEffect(() => {
    setSystemName(settings.basic.system_name);
    setDataPath(settings.basic.data_path);
    setLogLevel(settings.basic.log_level);
    setMaxConcurrency(settings.basic.max_concurrency);
    setAutoSaveInterval(settings.basic.auto_save_interval);
  }, [settings.basic]);

  const handleSave = () => {
    if (!systemName.trim()) {
      message.warning('系统名称不能为空');
      return;
    }
    onSave({
      basic: {
        system_name: systemName.trim(),
        data_path: dataPath.trim(),
        log_level: logLevel,
        max_concurrency: maxConcurrency,
        auto_save_interval: autoSaveInterval,
      },
    });
  };

  return (
    <CardShell title="基础配置" description="系统运行的基础参数（保存后持久化到数据库）">
      <Field label="系统名称">
        <input type="text" value={systemName} onChange={(e) => setSystemName(e.target.value)} style={inputStyle} />
      </Field>
      <Field label="数据存储路径" hint="分析数据与知识库的持久化目录">
        <input
          type="text"
          value={dataPath}
          onChange={(e) => setDataPath(e.target.value)}
          style={{ ...inputStyle, fontFamily: 'var(--font-mono)', fontSize: 'var(--text-xs)' }}
        />
      </Field>
      <Field label="日志级别">
        <select value={logLevel} onChange={(e) => setLogLevel(e.target.value)} style={inputStyle}>
          {LOG_LEVELS.map((lv) => (
            <option key={lv} value={lv}>{lv}</option>
          ))}
        </select>
      </Field>
      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '16px' }}>
        <Field label="最大并发数">
          <input
            type="number"
            min={1}
            max={32}
            value={maxConcurrency}
            onChange={(e) => setMaxConcurrency(Number(e.target.value))}
            style={inputStyle}
          />
        </Field>
        <Field label="自动保存间隔（秒）">
          <input
            type="number"
            min={0}
            step={60}
            value={autoSaveInterval}
            onChange={(e) => setAutoSaveInterval(Number(e.target.value))}
            style={inputStyle}
          />
        </Field>
      </div>
      <SaveBar saving={saving} onClick={handleSave} />
    </CardShell>
  );
}

function LlmConfigCard({ settings, saving, onSave }: {
  settings: SettingsResponse;
  saving: boolean;
  onSave: (payload: UpdateSettingsRequest) => void;
}) {
  const [provider, setProvider] = useState(settings.llm.provider);
  const [modelName, setModelName] = useState(settings.llm.model);
  const [apiBaseUrl, setApiBaseUrl] = useState(settings.llm.base_url);
  const [apiKey, setApiKey] = useState('');
  const [temperature, setTemperature] = useState(settings.llm.temperature);
  const [maxTokens, setMaxTokens] = useState(settings.llm.max_tokens);
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<LlmTestResult | null>(null);

  useEffect(() => {
    setProvider(settings.llm.provider);
    setModelName(settings.llm.model);
    setApiBaseUrl(settings.llm.base_url);
    setTemperature(settings.llm.temperature);
    setMaxTokens(settings.llm.max_tokens);
  }, [settings.llm]);

  const handleTestConnection = async () => {
    if (!apiBaseUrl.trim() || !modelName.trim()) {
      message.warning('请先填写 Base URL 和模型名');
      return;
    }
    if (!apiKey.trim() && !settings.llm.api_key_configured) {
      message.warning('请先填写 API Key');
      return;
    }
    setTesting(true);
    setTestResult(null);
    try {
      const result = await testLlmConnection({
        provider,
        base_url: apiBaseUrl.trim(),
        api_key: apiKey.trim(),
        model: modelName.trim(),
      });
      setTestResult(result);
      if (result.ok) {
        message.success(result.latency_ms != null ? `连接成功（${result.latency_ms} ms）` : result.message);
      } else {
        message.error(result.message);
      }
    } catch (err) {
      const msg = extractErrorMessage(err, '测试连接失败');
      setTestResult({ ok: false, message: msg });
      message.error(msg);
    } finally {
      setTesting(false);
    }
  };

  const handleSave = () => {
    onSave({
      llm: {
        provider,
        model: modelName.trim(),
        base_url: apiBaseUrl.trim(),
        temperature,
        max_tokens: maxTokens,
      },
    });
  };

  return (
    <CardShell title="LLM 配置" description="AI 推理服务的接入参数（模型/地址保存后持久化）">
      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '16px' }}>
        <Field label="Provider">
          <select value={provider} onChange={(e) => setProvider(e.target.value)} style={inputStyle}>
            {LLM_PROVIDERS.map((p) => (
              <option key={p.value} value={p.value}>{p.label}</option>
            ))}
          </select>
        </Field>
        <Field label="模型名">
          <input type="text" value={modelName} onChange={(e) => setModelName(e.target.value)} style={inputStyle} />
        </Field>
      </div>
      <Field label="API Base URL">
        <input
          type="text"
          value={apiBaseUrl}
          onChange={(e) => setApiBaseUrl(e.target.value)}
          style={{ ...inputStyle, fontFamily: 'var(--font-mono)', fontSize: 'var(--text-xs)' }}
        />
      </Field>
      <Field
        label="API Key"
        hint={
          settings.llm.api_key_configured
            ? '环境变量中已配置 API Key；留空则测试连接使用已配置密钥，且密钥不会保存到数据库'
            : '未检测到环境变量 API Key，请填写用于测试连接（不会保存到数据库）'
        }
      >
        <input
          type="password"
          value={apiKey}
          onChange={(e) => setApiKey(e.target.value)}
          placeholder={settings.llm.api_key_configured ? '已配置（留空沿用当前密钥）' : 'sk-...'}
          style={{ ...inputStyle, fontFamily: 'var(--font-mono)', fontSize: 'var(--text-xs)' }}
        />
      </Field>
      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '16px' }}>
        <Field label="Temperature">
          <input
            type="number"
            min={0}
            max={2}
            step={0.1}
            value={temperature}
            onChange={(e) => setTemperature(Number(e.target.value))}
            style={inputStyle}
          />
        </Field>
        <Field label="Max Tokens">
          <input
            type="number"
            min={1}
            value={maxTokens}
            onChange={(e) => setMaxTokens(Number(e.target.value))}
            style={inputStyle}
          />
        </Field>
      </div>
      {testResult && (
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: '8px',
            padding: '10px 12px',
            marginBottom: '12px',
            borderRadius: 'var(--radius-sm)',
            border: `1px solid ${testResult.ok ? 'var(--state-success)' : 'var(--state-error)'}`,
            background: testResult.ok ? 'var(--state-success-bg)' : 'var(--state-error-bg)',
            color: testResult.ok ? 'var(--state-success)' : 'var(--state-error)',
            fontSize: 'var(--text-sm)',
          }}
        >
          {testResult.ok ? <CheckCircle2 size={16} /> : <XCircle size={16} />}
          <span>
            {testResult.ok
              ? `连接成功${testResult.latency_ms != null ? `，延迟 ${testResult.latency_ms} ms` : ''}`
              : `连接失败：${testResult.message}`}
          </span>
        </div>
      )}
      <div style={{ display: 'flex', justifyContent: 'flex-end', gap: '8px', marginTop: '12px', paddingTop: '12px', borderTop: '1px solid var(--color-divider)' }}>
        <Button variant="ghost" disabled={testing || saving} onClick={handleTestConnection}>
          {testing ? '测试中...' : '测试连接'}
        </Button>
        <Button variant="primary" icon={<Save size={14} />} disabled={saving} onClick={handleSave}>
          {saving ? '保存中...' : '保存配置'}
        </Button>
      </div>
    </CardShell>
  );
}

function McpServiceCard({ settings, restarting, onRestart }: {
  settings: SettingsResponse;
  restarting: boolean;
  onRestart: () => void;
}) {
  const navigate = useNavigate();
  const mcp = settings.mcp;
  const running = mcp.available && mcp.mcp_running;

  return (
    <CardShell title="MCP 服务" description="Model Context Protocol 服务真实运行状态">
      {!mcp.available && (
        <div
          style={{
            padding: '10px 12px',
            marginBottom: '16px',
            borderRadius: 'var(--radius-sm)',
            background: 'var(--state-error-bg)',
            color: 'var(--state-error)',
            fontSize: 'var(--text-sm)',
          }}
        >
          {mcp.error || 'MCP 服务不可用，无法读取运行状态'}
        </div>
      )}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: '24px',
          padding: '16px',
          background: 'var(--color-bg)',
          borderRadius: 'var(--radius-sm)',
          marginBottom: '20px',
          flexWrap: 'wrap',
        }}
      >
        <StatusItem label="服务状态">
          {running ? (
            <StatusTag color="var(--state-success)" bg="var(--state-success-bg)" label="运行中" size="small" />
          ) : (
            <StatusTag color="var(--state-error)" bg="var(--state-error-bg)" label={mcp.available ? '未运行' : '不可用'} size="small" />
          )}
        </StatusItem>
        <StatusItem label="端口">
          <span style={{ fontFamily: 'var(--font-mono)', fontSize: 'var(--text-sm)', color: 'var(--color-text-primary)' }}>
            {mcp.mcp_port ?? '-'}
          </span>
        </StatusItem>
        <StatusItem label="协议路径">
          <span style={{ fontFamily: 'var(--font-mono)', fontSize: 'var(--text-sm)', color: 'var(--color-text-primary)' }}>
            {mcp.mcp_path ?? '-'}
          </span>
        </StatusItem>
        <StatusItem label="传输方式">
          <span style={{ fontFamily: 'var(--font-mono)', fontSize: 'var(--text-sm)', color: 'var(--color-text-primary)' }}>
            {mcp.transport ?? '-'}
          </span>
        </StatusItem>
        <StatusItem label="访问密钥数">
          <span style={{ fontFamily: 'var(--font-mono)', fontSize: 'var(--text-sm)', color: 'var(--color-text-primary)' }}>
            {mcp.key_count ?? 0}
          </span>
        </StatusItem>
      </div>
      <div style={{ display: 'flex', gap: '8px' }}>
        <Button variant="ghost" icon={<RotateCw size={14} />} disabled={restarting || !mcp.available} onClick={onRestart}>
          {restarting ? '重启中...' : '重启 MCP 服务'}
        </Button>
        <Button variant="ghost" onClick={() => navigate('/settings/mcp')}>
          MCP 管理
          <ChevronRight size={14} />
        </Button>
      </div>
    </CardShell>
  );
}

function StatusItem({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '4px' }}>
      <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)', textTransform: 'uppercase', letterSpacing: 'var(--tracking-wide)' }}>
        {label}
      </span>
      {children}
    </div>
  );
}

function AuditConfigCard({ settings, saving, onSave }: {
  settings: SettingsResponse;
  saving: boolean;
  onSave: (payload: UpdateSettingsRequest) => void;
}) {
  const [retentionDays, setRetentionDays] = useState(settings.audit.retention_days);

  useEffect(() => {
    setRetentionDays(settings.audit.retention_days);
  }, [settings.audit]);

  return (
    <CardShell title="审计日志" description="系统操作审计日志的保留策略">
      <Field label="日志保留期" hint="超过保留期的审计记录将被自动清理">
        <select
          value={retentionDays}
          onChange={(e) => setRetentionDays(Number(e.target.value))}
          style={inputStyle}
        >
          {Array.from(new Set([...AUDIT_RETENTION_DAYS, retentionDays])).sort((a, b) => a - b).map((d) => (
            <option key={d} value={d}>{d} 天</option>
          ))}
        </select>
      </Field>
      <SaveBar
        saving={saving}
        onClick={() => onSave({ audit: { retention_days: retentionDays } })}
      />
    </CardShell>
  );
}
