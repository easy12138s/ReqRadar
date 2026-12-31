import { useState } from 'react';
import LlmModelsPage from '@/pages/LlmModelsPage';
import LlmProvidersPage from '@/pages/LlmProvidersPage';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';

export default function LlmModelConfigPage({ embedded = false }: { embedded?: boolean }) {
  const [tab, setTab] = useState<'models' | 'providers'>('models');
  return (
    <div className={embedded ? '' : 'rr-page'}>
      {!embedded && (
        <PageHeader
          title="模型配置"
          subtitle="供应商与模型在同一页面配置；新增模型时可直接填写接口、密钥并测试连接。"
        />
      )}
      <div className="rr-panel rr-panel--lg" style={{ marginBottom: 16 }}>
        <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap' }}>
          <div>
            <h2 className="rr-section-title" style={{ marginBottom: 4 }}>模型配置</h2>
            <p className="rr-muted" style={{ margin: 0 }}>
              新增模型时可直接创建 OpenAI 兼容供应商并测试连接；凭据加密保存，列表仅显示后 4 位。
            </p>
          </div>
          <div role="tablist" aria-label="模型配置视图" style={{ display: 'flex', gap: 8 }}>
            <Button role="tab" aria-selected={tab === 'models'} variant={tab === 'models' ? 'primary' : 'secondary'} size="sm" onClick={() => setTab('models')}>模型</Button>
            <Button role="tab" aria-selected={tab === 'providers'} variant={tab === 'providers' ? 'primary' : 'secondary'} size="sm" onClick={() => setTab('providers')}>供应商连接</Button>
          </div>
        </div>
      </div>
      {tab === 'models' ? <LlmModelsPage embedded /> : <LlmProvidersPage embedded />}
    </div>
  );
}
