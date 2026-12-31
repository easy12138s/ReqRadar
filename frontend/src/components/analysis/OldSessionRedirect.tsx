import type { ReactNode } from 'react';
import { Navigate, useLocation, useParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { getSession } from '@/api/sessions';

type SessionView = 'report' | 'process' | 'events' | 'checkpoints';

/** 旧书签路由 `/sessions/:sessionId*`：会话属于项目时重定向到项目空间，否则保持全局上下文渲染。 */
export default function OldSessionRedirect({ view, children }: { view?: SessionView; children: ReactNode }) {
  const { sessionId = '' } = useParams<{ sessionId: string }>();
  const location = useLocation();
  const sessionQuery = useQuery({
    queryKey: ['session', sessionId],
    queryFn: () => getSession(sessionId),
    enabled: !!sessionId,
    retry: false,
  });
  if (sessionQuery.isLoading) return null;
  const projectId = sessionQuery.data?.project_id;
  if (projectId) {
    const suffix = view ? `/${view}` : '';
    return <Navigate replace to={`/projects/${projectId}/analysis/${sessionId}${suffix}${location.search}${location.hash}`} />;
  }
  return <>{children}</>;
}
