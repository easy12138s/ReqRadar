import { useMemo } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { getProject } from '@/api/projects';
import { getSession } from '@/api/sessions';
import { buildBreadcrumbItems } from '@/utils/routes';
import { sanitizeDisplayText } from '@/utils/format';

/** 内容区面包屑：只表达当前对象层级，不占用壳层横向堆叠。 */
export default function AppBreadcrumb({ className = '' }: { className?: string }) {
  const location = useLocation();
  const projectMatch = /^\/projects\/([^/]+)/.exec(location.pathname);
  const projectId = projectMatch && projectMatch[1] !== 'new' ? projectMatch[1] : null;
  const sessionMatch = /^\/sessions\/([^/]+)/.exec(location.pathname);
  const projectSessionMatch = /^\/projects\/[^/]+\/analysis\/([^/]+)/.exec(location.pathname);
  const sessionId = sessionMatch?.[1] ?? (projectSessionMatch && projectSessionMatch[1] !== 'new' ? projectSessionMatch[1] : null);

  const projectQuery = useQuery({
    queryKey: ['project', projectId],
    queryFn: () => getProject(projectId!),
    enabled: !!projectId,
    staleTime: 60_000,
    retry: false,
  });
  const sessionQuery = useQuery({
    queryKey: ['session', sessionId],
    queryFn: () => getSession(sessionId!),
    enabled: !!sessionId,
    staleTime: 60_000,
    retry: false,
  });

  const items = useMemo(
    () =>
      buildBreadcrumbItems(location.pathname, {
        projectName: projectQuery.data?.name,
        sessionTitle: sanitizeDisplayText(sessionQuery.data?.requirement_text, 28),
      }),
    [location.pathname, projectQuery.data?.name, sessionQuery.data?.requirement_text],
  );

  if (items.length <= 1) return null;

  return (
    <nav className={`app-breadcrumb ${className}`.trim()} aria-label="面包屑">
      {items.map((item, idx) => {
        const last = idx === items.length - 1;
        return (
          <span key={`${item.label}-${idx}`} className="app-breadcrumb-part">
            {idx > 0 && <span className="crumb-sep" aria-hidden>/</span>}
            {item.to && !last ? (
              <Link to={item.to}>{item.label}</Link>
            ) : (
              <span className={last ? 'crumb-current' : undefined} aria-current={last ? 'page' : undefined} title={item.label}>
                {item.label}
              </span>
            )}
          </span>
        );
      })}
    </nav>
  );
}
