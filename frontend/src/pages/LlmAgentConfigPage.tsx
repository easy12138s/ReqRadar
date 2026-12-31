import { useState } from 'react';
import LlmAgentsPage from '@/pages/LlmAgentsPage';
import LlmProfilesPage from '@/pages/LlmProfilesPage';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';

export default function LlmAgentConfigPage({ embedded = false }: { embedded?: boolean }) {
  const [tab, setTab] = useState<'agents' | 'profiles'>('agents');
  return (
    <div className={embedded ? '' : 'rr-page'}>
      {!embedded && (
        <PageHeader
          title="Agent 配置"
          subtitle="在一个页面中配置 Agent 指令、工具白名单与 Profile 模型策略。"
        />
      )}
      <div className="rr-panel rr-panel--lg" style={{ marginBottom: 16 }}>
        <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap' }}>
          <div>
            <h2 className="rr-section-title" style={{ marginBottom: 4 }}>Agent 配置</h2>
            <p className="rr-muted" style={{ margin: 0 }}>
              Agent 负责指令与工具白名单，Profile 负责主备模型、预算与重试策略；修改均生成不可变版本。
            </p>
          </div>
          <div role="tablist" aria-label="Agent 配置视图" style={{ display: 'flex', gap: 8 }}>
            <Button role="tab" aria-selected={tab === 'agents'} variant={tab === 'agents' ? 'primary' : 'secondary'} size="sm" onClick={() => setTab('agents')}>Agent</Button>
            <Button role="tab" aria-selected={tab === 'profiles'} variant={tab === 'profiles' ? 'primary' : 'secondary'} size="sm" onClick={() => setTab('profiles')}>Profile 策略</Button>
          </div>
        </div>
      </div>
      {tab === 'agents' ? <LlmAgentsPage embedded /> : <LlmProfilesPage embedded />}
    </div>
  );
}
