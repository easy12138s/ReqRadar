import { useParams, useSearchParams } from 'react-router-dom';
import { Boxes, FileCode2, GitBranch, Network } from 'lucide-react';
import PageHeader from '@/components/ui/PageHeader';
import Segmented from '@/components/ui/Segmented';
import ProjectModulesPage from '@/pages/ProjectModulesPage';
import KnowledgeGraphPage from '@/pages/KnowledgeGraphPage';

type StructureView = 'modules' | 'code' | 'deps' | 'graph';

const VIEWS: Array<{ value: StructureView; label: string; icon: React.ReactNode }> = [
  { value: 'modules', label: '业务模块', icon: <Boxes size={13} /> },
  { value: 'code', label: '代码结构', icon: <FileCode2 size={13} /> },
  { value: 'deps', label: '模块依赖', icon: <GitBranch size={13} /> },
  { value: 'graph', label: '关系图谱', icon: <Network size={13} /> },
];

export default function CognitionStructurePage() {
  const { projectId = '' } = useParams<{ projectId: string }>();
  const [searchParams, setSearchParams] = useSearchParams();
  const raw = searchParams.get('view');
  const view: StructureView = raw === 'code' || raw === 'deps' || raw === 'graph' ? raw : 'modules';

  const setView = (next: StructureView) => {
    const params = new URLSearchParams(searchParams);
    if (next === 'modules') params.delete('view');
    else params.set('view', next);
    // 图谱保留自身 mode/node 等参数；从其它视图进入不继承无关参数。
    setSearchParams(params, { replace: true });
  };

  return (
    <div className="rr-page cognition-view">
      <PageHeader
        level={2}
        title="结构与关系"
        subtitle="从业务模块、代码结构、模块依赖到关系图谱，统一理解项目结构。"
        actions={
          <Segmented<StructureView>
            ariaLabel="结构与关系视图"
            value={view}
            onChange={setView}
            options={VIEWS}
          />
        }
      />
      {view === 'graph' ? (
        <KnowledgeGraphPage />
      ) : (
        <ProjectModulesPage key={`${projectId}-${view}`} embedded />
      )}
    </div>
  );
}
