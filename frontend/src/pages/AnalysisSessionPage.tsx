import { useQuery } from '@tanstack/react-query';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { getAnalysisSession } from '@/api/analysis';
import AnalysisWorkspaceView from '@/components/analysis/AnalysisWorkspaceView';
import AnalysisReadOnlyView from '@/components/analysis/AnalysisReadOnlyView';
import PageHeader from '@/components/ui/PageHeader';
import ErrorState from '@/components/ui/ErrorState';
import Skeleton from '@/components/ui/Skeleton';

export default function AnalysisSessionPage() {
  const { sessionId } = useParams<{ sessionId: string }>();
  const [searchParams] = useSearchParams();
  const view = searchParams.get('view') ?? 'artifact';
  const query = useQuery({
    queryKey: ['analysis-session', sessionId],
    queryFn: () => getAnalysisSession(sessionId!),
    enabled: !!sessionId,
    retry: false,
    refetchInterval: (q) => {
      const status = q.state.data?.status;
      return status === 'FINALIZING' ? 2000 : false;
    },
  });

  if (query.isLoading) return <div className="rr-page"><Skeleton rows={5} /></div>;
  if (query.isError || !query.data) {
    return (
      <div className="rr-page">
        <ErrorState title="加载分析会话失败" description="会话不存在或无权访问。" onRetry={() => void query.refetch()} />
        <Link to="/analysis">返回分析中心</Link>
      </div>
    );
  }
  const session = query.data;
  const terminal = session.status === 'COMPLETED' || session.status === 'CANCELLED';
  return (
    <div className="rr-page rr-page--workspace">
      <PageHeader
        title={terminal ? '分析结果（只读）' : '分析工作空间'}
        back
        backTo={`/analysis?projectId=${session.project_id}`}
        backLabel="返回分析中心"
      />
      {terminal ? <AnalysisReadOnlyView session={session} /> : <AnalysisWorkspaceView session={session} initialView={view} />}
    </div>
  );
}
