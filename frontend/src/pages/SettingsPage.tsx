import { useEffect, useState } from 'react';
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { message } from 'antd';
import { LockKeyhole, Save } from 'lucide-react';
import { getSettings, updateSettings, type SettingsResponse, type UpdateSettingsRequest } from '@/api/settings';
import { usePermission } from '@/hooks/usePermission';
import { extractErrorMessage } from '@/utils/errors';
import { SETTINGS_SECTIONS } from '@/utils/routes';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';
import FormField from '@/components/ui/FormField';
import ErrorState from '@/components/ui/ErrorState';
import Skeleton from '@/components/ui/Skeleton';
import ConfirmDialog from '@/components/ui/ConfirmDialog';
import McpPage from '@/pages/McpPage';
import SystemOpsPage from '@/pages/SystemOpsPage';
import LlmModelConfigPage from '@/pages/LlmModelConfigPage';
import LlmAgentConfigPage from '@/pages/LlmAgentConfigPage';
import LlmObservabilityPage from '@/pages/LlmObservabilityPage';

const LOG_LEVELS = ['DEBUG', 'INFO', 'WARNING', 'ERROR'];

export default function SettingsPage() {
  const location = useLocation();
  const navigate = useNavigate();
  const { section: paramSection } = useParams<{ section?: string }>();
  const perm = usePermission();
  const rawSection = paramSection ?? location.pathname.split('/').filter(Boolean)[1] ?? 'general';
  const section = ['general', 'models', 'agents', 'observability', 'integrations', 'ops', 'audit'].includes(rawSection) ? rawSection : 'general';
  const [dirty, setDirty] = useState(false);
  const [pendingPath, setPendingPath] = useState<string | null>(null);

  useEffect(() => { setDirty(false); }, [section]);
  useEffect(() => {
    if (!dirty) return;
    const handler = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = ''; };
    window.addEventListener('beforeunload', handler);
    return () => window.removeEventListener('beforeunload', handler);
  }, [dirty]);

  if (!perm.isGlobalAdmin) {
    return (
      <div className="rr-page rr-page--reading">
        <PageHeader title="系统设置" />
        <div className="rr-panel">
          <div className="rr-error" role="alert">
            <span className="rr-error-icon"><LockKeyhole size={20} /></span>
            <div className="rr-error-title">无权限访问系统设置</div>
            <div className="rr-error-desc">系统设置与平台 MCP 管理仅全局管理员可用。当前账号仍可正常使用项目级功能。</div>
            <div className="rr-empty-actions"><Link to="/dashboard"><Button variant="secondary">返回工作台</Button></Link></div>
          </div>
        </div>
      </div>
    );
  }

  const go = (path: string) => {
    if (dirty) setPendingPath(path);
    else navigate(path);
  };

  return (
    <div className="rr-page rr-page--workspace">
      <PageHeader title="系统设置" subtitle="系统运行参数、模型接入、平台集成、系统运维与审计策略。" />
      <div style={{ display: 'grid', gridTemplateColumns: '200px minmax(0, 1fr)', gap: 20, alignItems: 'start' }}>
        <nav className="rr-panel" aria-label="系统设置分区" style={{ padding: 8, position: 'sticky', top: 0 }}>
          {SETTINGS_SECTIONS.filter((item) => !('adminOnly' in item && item.adminOnly) || perm.isGlobalAdmin).map((item) => {
            const active = section === item.key;
            return (
              <button
                key={item.key}
                type="button"
                onClick={() => go(item.path)}
                aria-current={active ? 'page' : undefined}
                style={{ display: 'flex', width: '100%', alignItems: 'center', justifyContent: 'space-between', padding: '8px 10px', marginBottom: 2, border: 'none', borderRadius: 'var(--radius-sm)', background: active ? 'var(--color-bg-secondary)' : 'transparent', color: active ? 'var(--color-text-primary)' : 'var(--color-text-secondary)', fontWeight: active ? 600 : 400, fontSize: 'var(--text-sm)', cursor: 'pointer', textAlign: 'left' }}
              >
                {item.label}
              </button>
            );
          })}
        </nav>
        <div style={{ maxWidth: section === 'ops' ? '100%' : 880, minWidth: 0, width: '100%' }}>
          {section === 'integrations' ? <McpPage embedded /> : section === 'ops' ? <SystemOpsPage /> : section === 'models' ? <LlmModelConfigPage embedded /> : section === 'agents' ? <LlmAgentConfigPage embedded /> : section === 'observability' ? <LlmObservabilityPage embedded /> : <SettingsForms section={section as 'general' | 'audit'} onDirtyChange={setDirty} />}
        </div>
      </div>
      <ConfirmDialog
        open={!!pendingPath}
        title="离开当前设置分区？"
        description="当前表单有未保存的修改，离开后修改将丢失。"
        confirmText="放弃修改并离开"
        danger
        onCancel={() => setPendingPath(null)}
        onConfirm={() => { const target = pendingPath; setPendingPath(null); setDirty(false); if (target) navigate(target); }}
      />
    </div>
  );
}

function SettingsForms({ section, onDirtyChange }: { section: 'general' | 'audit'; onDirtyChange: (dirty: boolean) => void }) {
  const queryClient = useQueryClient();
  const { data: settings, isLoading, isError, refetch } = useQuery({ queryKey: ['settings'], queryFn: getSettings, retry: false });
  const updateMutation = useMutation({
    mutationFn: (payload: UpdateSettingsRequest) => updateSettings(payload),
    onSuccess: (data) => {
      queryClient.setQueryData(['settings'], data);
      message.success('设置已保存');
      onDirtyChange(false);
    },
    onError: (err) => message.error(extractErrorMessage(err, '保存设置失败')),
  });

  if (isLoading) return <div className="rr-panel"><Skeleton rows={6} /></div>;
  if (isError || !settings) return <div className="rr-panel"><ErrorState title="加载系统设置失败" description="暂时无法读取系统配置。" onRetry={() => void refetch()} /></div>;

  if (section === 'general') return <BasicForm settings={settings} saving={updateMutation.isPending} onSave={(payload) => updateMutation.mutate(payload)} onDirty={onDirtyChange} />;
  return <AuditForm settings={settings} saving={updateMutation.isPending} onSave={(payload) => updateMutation.mutate(payload)} onDirty={onDirtyChange} />;
}

function BasicForm({ settings, saving, onSave, onDirty }: { settings: SettingsResponse; saving: boolean; onSave: (p: UpdateSettingsRequest) => void; onDirty: (d: boolean) => void }) {
  const [systemName, setSystemName] = useState(settings.basic.system_name);
  const [dataPath, setDataPath] = useState(settings.basic.data_path);
  const [logLevel, setLogLevel] = useState(settings.basic.log_level);
  const [maxConcurrency, setMaxConcurrency] = useState(settings.basic.max_concurrency);
  const [autoSaveInterval, setAutoSaveInterval] = useState(settings.basic.auto_save_interval);
  const [errors, setErrors] = useState<Record<string, string>>({});

  useEffect(() => {
    setSystemName(settings.basic.system_name);
    setDataPath(settings.basic.data_path);
    setLogLevel(settings.basic.log_level);
    setMaxConcurrency(settings.basic.max_concurrency);
    setAutoSaveInterval(settings.basic.auto_save_interval);
  }, [settings.basic]);

  const mark = () => onDirty(true);
  const save = () => {
    const next: Record<string, string> = {};
    if (!systemName.trim()) next.systemName = '系统名称不能为空';
    if (!Number.isFinite(maxConcurrency) || maxConcurrency < 1 || maxConcurrency > 32) next.maxConcurrency = '请输入 1–32 的整数';
    if (!Number.isFinite(autoSaveInterval) || autoSaveInterval < 0) next.autoSaveInterval = '请输入不小于 0 的秒数';
    setErrors(next);
    if (Object.keys(next).length > 0) return;
    onSave({ basic: { system_name: systemName.trim(), data_path: dataPath.trim(), log_level: logLevel, max_concurrency: maxConcurrency, auto_save_interval: autoSaveInterval } });
  };

  return (
    <div className="rr-panel rr-panel--lg">
      <h2 className="rr-section-title" style={{ marginBottom: 4 }}>基础配置</h2>
      <p className="rr-muted" style={{ marginBottom: 16 }}>系统运行的基础参数，保存后持久化到数据库。</p>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
        <FormField label="系统名称" required error={errors.systemName} htmlFor="settings-system-name">
          <input id="settings-system-name" className="knowledge-input" value={systemName} onChange={(e) => { setSystemName(e.target.value); mark(); }} aria-invalid={!!errors.systemName} />
        </FormField>
        <FormField label="数据存储路径" help="分析数据与知识库的持久化目录（只读建议由部署配置管理）" htmlFor="settings-data-path">
          <input id="settings-data-path" className="knowledge-input mono" value={dataPath} onChange={(e) => { setDataPath(e.target.value); mark(); }} />
        </FormField>
        <FormField label="日志级别" htmlFor="settings-log-level">
          <select id="settings-log-level" className="knowledge-select" style={{ width: '100%' }} value={logLevel} onChange={(e) => { setLogLevel(e.target.value); mark(); }}>
            {LOG_LEVELS.map((lv) => <option key={lv} value={lv}>{lv}</option>)}
          </select>
        </FormField>
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}>
          <FormField label="最大并发数" error={errors.maxConcurrency} htmlFor="settings-max-concurrency">
            <input id="settings-max-concurrency" type="number" min={1} max={32} className="knowledge-input" value={maxConcurrency} onChange={(e) => { setMaxConcurrency(Number(e.target.value)); mark(); }} />
          </FormField>
          <FormField label="自动保存间隔（秒）" error={errors.autoSaveInterval} htmlFor="settings-autosave">
            <input id="settings-autosave" type="number" min={0} step={60} className="knowledge-input" value={autoSaveInterval} onChange={(e) => { setAutoSaveInterval(Number(e.target.value)); mark(); }} />
          </FormField>
        </div>
        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, paddingTop: 12, borderTop: '1px solid var(--color-divider)' }}>
          <Button variant="primary" icon={<Save size={14} />} loading={saving} onClick={save}>保存配置</Button>
        </div>
      </div>
    </div>
  );
}

function AuditForm({ settings, saving, onSave, onDirty }: { settings: SettingsResponse; saving: boolean; onSave: (p: UpdateSettingsRequest) => void; onDirty: (d: boolean) => void }) {
  const [retentionDays, setRetentionDays] = useState(settings.audit.retention_days);
  const [error, setError] = useState('');
  useEffect(() => { setRetentionDays(settings.audit.retention_days); }, [settings.audit]);
  const options = Array.from(new Set([7, 30, 90, 365, retentionDays])).sort((a, b) => a - b);
  return (
    <div className="rr-panel rr-panel--lg">
      <h2 className="rr-section-title" style={{ marginBottom: 4 }}>审计与安全</h2>
      <p className="rr-muted" style={{ marginBottom: 16 }}>系统操作审计日志的保留策略；超过保留期的审计记录将被自动清理。</p>
      <FormField label="日志保留期" error={error} help="建议至少保留 30 天以满足审计追溯。" htmlFor="settings-retention">
        <select id="settings-retention" className="knowledge-select" style={{ width: '100%', maxWidth: 260 }} value={retentionDays} onChange={(e) => { setRetentionDays(Number(e.target.value)); setError(''); onDirty(true); }}>
          {options.map((d) => <option key={d} value={d}>{d} 天</option>)}
        </select>
      </FormField>
      <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, marginTop: 16, paddingTop: 12, borderTop: '1px solid var(--color-divider)' }}>
        <Button variant="primary" icon={<Save size={14} />} loading={saving} onClick={() => { if (!Number.isFinite(retentionDays) || retentionDays < 1) { setError('保留期必须大于 0 天'); return; } onSave({ audit: { retention_days: retentionDays } }); }}>保存配置</Button>
      </div>
    </div>
  );
}
