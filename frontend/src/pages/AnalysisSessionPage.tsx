import { useQuery } from '@tanstack/react-query';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { getAnalysisSession } from '@/api/analysis';
import AnalysisWorkspaceView from '@/components/analysis/AnalysisWorkspaceView';
import AnalysisReadOnlyView from '@/components/analysis/AnalysisReadOnlyView';
import ErrorState from '@/components/ui/ErrorState';
import Button from '@/components/ui/Button';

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
      return status && status !== 'COMPLETED' && status !== 'CANCELLED' ? 2000 : false;
    },
  });

  if (query.isLoading) {
    return (
      <div style={{ padding: 24, display: 'flex', flexDirection: 'column', gap: 12 }} aria-busy="true">
        <div className="ws-skeleton-bar" style={{ height: 52, borderRadius: 10, background: '#fff' }} />
        <div style={{ display: 'grid', gridTemplateColumns: '240px 1fr 340px', gap: 12 }}>
          <div style={{ height: '70vh', borderRadius: 10, background: '#fff' }} />
          <div style={{ height: '70vh', borderRadius: 10, background: '#fff' }} />
          <div style={{ height: '70vh', borderRadius: 10, background: '#fff' }} />
        </div>
      </div>
    );
  }
  if (query.isError || !query.data) {
    const detail = (query.error as { response?: { data?: { detail?: { message?: string }; message?: string } } })?.response?.data?.detail;
    const msg = typeof detail === 'string' ? detail : detail?.message || (query.error as Error)?.message || '会话不存在或无权访问';
    return (
      <div className="rr-page rr-page--workspace">
        <ErrorState title="无法打开分析会话" description={String(msg)} onRetry={() => void query.refetch()} />
        <div><Link to="/analysis"><Button variant="secondary">返回分析中心</Button></Link></div>
      </div>
    );
  }
  const session = query.data;
  const terminal = session.status === 'COMPLETED' || session.status === 'CANCELLED';
  return terminal ? <AnalysisReadOnlyView session={session} /> : <AnalysisWorkspaceView session={session} initialView={view} />;
}
