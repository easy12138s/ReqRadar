import { useSearchParams } from 'react-router-dom';
import PageHeader from '@/components/ui/PageHeader';
import Segmented from '@/components/ui/Segmented';
import KnowledgeAuditPage from '@/pages/KnowledgeAuditPage';
import ProjectActivityPage from '@/pages/ProjectActivityPage';

type HistoryView = 'changes' | 'evolution';

export default function CognitionHistoryPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const view: HistoryView = searchParams.get('view') === 'evolution' ? 'evolution' : 'changes';

  const setView = (next: HistoryView) => {
    const params = new URLSearchParams(searchParams);
    if (next === 'changes') params.delete('view');
    else params.set('view', next);
    params.delete('page');
    setSearchParams(params, { replace: true });
  };

  return (
    <div className="rr-page cognition-view">
      <PageHeader
        level={2}
        title="历史"
        subtitle="追溯知识变更记录，并通过认知水位对比查看项目认知的演进。"
        actions={
          <Segmented<HistoryView>
            ariaLabel="历史视图"
            value={view}
            onChange={setView}
            options={[
              { value: 'changes', label: '变更记录' },
              { value: 'evolution', label: '认知演进' },
            ]}
          />
        }
      />
      {view === 'changes' ? <KnowledgeAuditPage embedded /> : <ProjectActivityPage embedded />}
    </div>
  );
}
