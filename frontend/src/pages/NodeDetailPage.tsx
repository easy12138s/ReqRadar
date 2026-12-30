import { useNavigate, useParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { getKnowledgeDetail } from '@/api/knowledge';
import NodeDetailPanel from '@/components/knowledge/NodeDetailPanel';
import PageHeader from '@/components/ui/PageHeader';
import { sanitizeDisplayText } from '@/utils/format';

export default function NodeDetailPage() {
  const { projectId = '', nodeId = '' } = useParams<{ projectId: string; nodeId: string }>();
  const navigate = useNavigate();
  const detailQuery = useQuery({
    queryKey: ['knowledge-detail', projectId, nodeId],
    queryFn: () => getKnowledgeDetail(projectId, nodeId),
    enabled: !!projectId && !!nodeId,
    retry: false,
  });

  return (
    <div className="rr-page cognition-view">
      <PageHeader
        level={2}
        title={sanitizeDisplayText(detailQuery.data?.topic, 48) || '节点详情'}
        subtitle="完整节点内容、属性、关系、证据与历史版本。"
        back
        backTo={`/projects/${projectId}/cognition/knowledge`}
        backLabel="返回知识"
      />
      <NodeDetailPanel
        projectId={projectId}
        nodeId={nodeId}
        onSelectNode={(nextId) => navigate(`/projects/${projectId}/cognition/nodes/${nextId}`)}
      />
    </div>
  );
}
