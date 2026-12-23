import { useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Empty, Spin, Switch } from 'antd';
import { getProjectKnowledge } from '@/api/knowledge';

export default function ProjectModulesPage() {
  const { projectId } = useParams<{ projectId: string }>();
  const [includeCodeDirs, setIncludeCodeDirs] = useState(false);
  const { data, isLoading } = useQuery({
    queryKey: ['project-modules', projectId],
    queryFn: () => getProjectKnowledge(projectId!, { types: 'module_profile', limit: 200 }),
    enabled: !!projectId,
  });

  if (isLoading) return <Spin />;
  const items = (data?.items ?? []).filter((item) => {
    const props = item.properties ?? {};
    if (includeCodeDirs) return true;
    return props.module_kind !== 'code_directory';
  });

  return (
    <div>
      <div style={{ marginBottom: '10px', display: 'flex', alignItems: 'center', gap: '8px' }}>
        <Switch checked={includeCodeDirs} onChange={setIncludeCodeDirs} />
        <span style={{ fontSize: '13px' }}>显示代码目录</span>
      </div>
      {items.length === 0 ? (
        <Empty description="暂无模块画像" />
      ) : (
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(260px, 1fr))', gap: '12px' }}>
          {items.map((item) => {
            const props = item.properties ?? {};
            const nodeId = item.knowledge_id ?? item.id;
            return (
              <Link
                key={nodeId}
                to={`/projects/${projectId}/cognition/modules/${nodeId}`}
                style={{ border: '1px solid var(--color-border)', borderRadius: '8px', padding: '12px', textDecoration: 'none', color: 'inherit', background: 'var(--color-surface)' }}
              >
                <div style={{ fontWeight: 600 }}>{String(props.module_name ?? item.title ?? '模块')}</div>
                <div style={{ fontSize: '12px', color: 'var(--color-text-tertiary)', marginTop: '4px' }}>
                  {String(props.business_domain ?? props.module_kind ?? 'business')}
                </div>
                <p style={{ fontSize: '13px', margin: '8px 0 0' }}>{item.content}</p>
              </Link>
            );
          })}
        </div>
      )}
    </div>
  );
}
