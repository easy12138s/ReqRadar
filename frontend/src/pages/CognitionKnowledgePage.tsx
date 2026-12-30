import { useState } from 'react';
import { useParams, useSearchParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Drawer } from 'antd';
import { RefreshCw, ShieldCheck } from 'lucide-react';
import { getKnowledgeOverview } from '@/api/knowledge';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';
import Segmented from '@/components/ui/Segmented';
import KnowledgeAssetsPage from '@/pages/KnowledgeAssetsPage';
import KnowledgePendingPage from '@/pages/KnowledgePendingPage';
import KnowledgeQualityPanel from '@/components/knowledge/KnowledgeQualityPanel';
import { invalidateProjectKnowledge } from '@/utils/knowledgeQuery';

type KnowledgeSection = 'assets' | 'pending';

export default function CognitionKnowledgePage() {
  const { projectId = '' } = useParams<{ projectId: string }>();
  const queryClient = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();
  const section: KnowledgeSection = searchParams.get('section') === 'pending' ? 'pending' : 'assets';
  const [qualityOpen, setQualityOpen] = useState(false);
  const overviewQuery = useQuery({
    queryKey: ['knowledge-overview', projectId],
    queryFn: () => getKnowledgeOverview(projectId),
    enabled: !!projectId,
    staleTime: 15_000,
    retry: false,
  });
  const pendingCount = overviewQuery.data?.pending.batches ?? 0;

  const setSection = (next: KnowledgeSection) => {
    const params = new URLSearchParams(searchParams);
    if (next === 'assets') params.delete('section');
    else params.set('section', next);
    params.delete('page');
    params.delete('type');
    params.delete('q');
    setSearchParams(params, { replace: true });
  };

  return (
    <div className="rr-page cognition-view">
      <PageHeader
        level={2}
        title="知识"
        subtitle="统一管理知识资产、待审批候选与知识质量。"
        actions={
          <>
            <Segmented<KnowledgeSection>
              ariaLabel="知识视图"
              value={section}
              onChange={setSection}
              options={[
                { value: 'assets', label: '知识资产' },
                { value: 'pending', label: '待审批', count: pendingCount > 0 ? pendingCount : undefined },
              ]}
            />
            <Button
              variant="secondary"
              size="sm"
              icon={<RefreshCw size={13} />}
              onClick={() => {
                invalidateProjectKnowledge(queryClient, projectId);
                void queryClient.invalidateQueries({ queryKey: ['knowledge-pending', projectId] });
                void queryClient.invalidateQueries({ queryKey: ['knowledge-overview', projectId] });
              }}
            >
              刷新
            </Button>
            <Button variant="secondary" size="sm" icon={<ShieldCheck size={13} />} onClick={() => setQualityOpen(true)}>
              质量检查
            </Button>
          </>
        }
      />
      {section === 'assets' ? <KnowledgeAssetsPage embedded /> : <KnowledgePendingPage embedded />}
      <Drawer open={qualityOpen} onClose={() => setQualityOpen(false)} title="质量检查" width={760} destroyOnClose>
        <KnowledgeQualityPanel projectId={projectId} />
      </Drawer>
    </div>
  );
}
