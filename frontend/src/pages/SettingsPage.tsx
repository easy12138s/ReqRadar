import { useState } from 'react';
import type { CSSProperties, ReactNode } from 'react';
import { useNavigate } from 'react-router-dom';
import { ChevronRight, RotateCw } from 'lucide-react';
import { message } from 'antd';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';
import StatusTag from '@/components/ui/StatusTag';
import { testLlmConnection } from '@/api/settings';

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
  { value: 'custom', label: '自定义' },
];
const AUDIT_RETENTION_DAYS = [7, 30, 90, 365];

// 共享表单样式：统一使用设计系统 CSS 变量，避免重复定义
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

export default function SettingsPage() {
  const [activeSection, setActiveSection] = useState<SectionId>('basic');

  return (
    <div>
      <PageHeader title="系统设置" subtitle="管理系统运行参数与集成配置" />
      <div style={{ display: 'flex', gap: '24px', alignItems: 'flex-start' }}>
        <SectionNav active={activeSection} onChange={setActiveSection} />
        <div style={{ flex: 1, minWidth: 0 }}>
          {activeSection === 'basic' && <BasicConfigCard />}
          {activeSection === 'llm' && <LlmConfigCard />}
          {activeSection === 'mcp' && <McpServiceCard />}
          {activeSection === 'audit' && <AuditConfigCard />}
        </div>
      </div>
    </div>
  );
}

/** 左侧 section 导航：sticky 定位，便于长表单滚动时保持可见 */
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

/** 卡片外壳：统一标题 + 内容区样式 */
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

/** 字段标签 + 输入控件包装 */
function Field({ label, children, hint }: { label: string; children: ReactNode; hint?: string }) {
  return (
    <div style={rowStyle}>
      <label style={labelStyle}>{label}</label>
      {children}
      {hint && <div style={hintStyle}>{hint}</div>}
    </div>
  );
}

function BasicConfigCard() {
  const [systemName, setSystemName] = useState('ReqRadar');
  const [dataPath, setDataPath] = useState('/var/lib/reqradar/data');
  const [logLevel, setLogLevel] = useState('INFO');
  const [maxConcurrency, setMaxConcurrency] = useState(4);
  const [autoSaveInterval, setAutoSaveInterval] = useState(300);

  return (
    <CardShell title="基础配置" description="系统运行的基础参数">
      <Field label="系统名称">
        <input
          type="text"
          value={systemName}
          onChange={(e) => setSystemName(e.target.value)}
          style={inputStyle}
        />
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
    </CardShell>
  );
}

function LlmConfigCard() {
  const [provider, setProvider] = useState('openai');
  const [modelName, setModelName] = useState('gpt-4');
  const [apiBaseUrl, setApiBaseUrl] = useState('https://api.openai.com/v1');
  const [apiKey, setApiKey] = useState('');
  const [temperature, setTemperature] = useState(0.7);
  const [maxTokens, setMaxTokens] = useState(4096);
  const [testing, setTesting] = useState(false);

  /** 测试连接：调用后端验证 LLM 服务连通性，展示成功/失败提示 */
  const handleTestConnection = async () => {
    if (!apiBaseUrl || !apiKey || !modelName) {
      message.warning('请先填写 Base URL、API Key 和模型名');
      return;
    }
    setTesting(true);
    try {
      const result = await testLlmConnection({
        provider,
        base_url: apiBaseUrl,
        api_key: apiKey,
        model: modelName,
      });
      if (result.ok) {
        message.success(result.latency_ms != null ? `连接成功（${result.latency_ms} ms）` : result.message);
      } else {
        message.error(result.message);
      }
    } catch (err) {
      // 网络/认证错误：axios 已拦截 401 跳转登录，其他错误展示原始信息
      const errMsg = err instanceof Error ? err.message : '测试连接失败';
      message.error(errMsg);
    } finally {
      setTesting(false);
    }
  };

  return (
    <CardShell title="LLM 配置" description="AI 推理服务的接入参数">
      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '16px' }}>
        <Field label="Provider">
          <select value={provider} onChange={(e) => setProvider(e.target.value)} style={inputStyle}>
            {LLM_PROVIDERS.map((p) => (
              <option key={p.value} value={p.value}>{p.label}</option>
            ))}
          </select>
        </Field>
        <Field label="模型名">
          <input
            type="text"
            value={modelName}
            onChange={(e) => setModelName(e.target.value)}
            style={inputStyle}
          />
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
      <Field label="API Key" hint="仅用于测试连接，不会持久化存储">
        <input
          type="password"
          value={apiKey}
          onChange={(e) => setApiKey(e.target.value)}
          placeholder="sk-..."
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
      <div style={{ display: 'flex', justifyContent: 'flex-end', marginTop: '8px' }}>
        <Button variant="ghost" disabled={testing} onClick={handleTestConnection}>
          {testing ? '测试中...' : '测试连接'}
        </Button>
      </div>
    </CardShell>
  );
}

function McpServiceCard() {
  const navigate = useNavigate();

  return (
    <CardShell title="MCP 服务" description="Model Context Protocol 服务运行状态">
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
          <StatusTag color="var(--state-success)" bg="var(--state-success-bg)" label="运行中" size="small" />
        </StatusItem>
        <StatusItem label="端口">
          <span style={{ fontFamily: 'var(--font-mono)', fontSize: 'var(--text-sm)', color: 'var(--color-text-primary)' }}>
            8080
          </span>
        </StatusItem>
        <StatusItem label="SSE 通道">
          <StatusTag color="var(--state-info)" bg="var(--state-info-bg)" label="已启用" size="small" />
        </StatusItem>
      </div>
      <div style={{ display: 'flex', gap: '8px' }}>
        <Button variant="ghost" icon={<RotateCw size={14} />}>重启服务</Button>
        <Button variant="ghost" onClick={() => navigate('/settings/mcp')}>
          MCP 管理
          <ChevronRight size={14} />
        </Button>
      </div>
    </CardShell>
  );
}

/** 状态条单项：标签 + 值的纵向排列 */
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

function AuditConfigCard() {
  const [retentionDays, setRetentionDays] = useState(30);

  return (
    <CardShell title="审计日志" description="系统操作审计日志的保留策略">
      <Field label="日志保留期" hint="超过保留期的审计记录将被自动清理">
        <select
          value={retentionDays}
          onChange={(e) => setRetentionDays(Number(e.target.value))}
          style={inputStyle}
        >
          {AUDIT_RETENTION_DAYS.map((d) => (
            <option key={d} value={d}>{d} 天</option>
          ))}
        </select>
      </Field>
    </CardShell>
  );
}
