import { Link, useParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Spin } from 'antd';
import { getKnowledgeDetail } from '@/api/knowledge';
import { getModuleCode } from '@/api/cognition';

export default function ProjectModuleDetailPage() {
  const { projectId, nodeId } = useParams<{ projectId: string; nodeId: string }>();
  const { data: node, isLoading } = useQuery({
    queryKey: ['knowledge-detail', projectId, nodeId],
    queryFn: () => getKnowledgeDetail(projectId!, nodeId!),
    enabled: !!projectId && !!nodeId,
  });
  const { data: code } = useQuery({
    queryKey: ['module-code', projectId, nodeId],
    queryFn: () => getModuleCode(projectId!, nodeId!),
    enabled: !!projectId && !!nodeId,
  });

  if (isLoading) return <Spin />;
  if (!node) return null;
  const props = node.properties ?? {};
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}>
      <Link to={`/projects/${projectId}/cognition/modules`} style={{ color: '#7C3AED' }}>← 返回模块列表</Link>
      <h2 style={{ margin: 0 }}>{String(props.module_name ?? node.title ?? '模块详情')}</h2>
      <p style={{ margin: 0 }}>{node.content}</p>
      <section>
        <h3>关联需求</h3>
        <div>{(Array.isArray(props.related_requirements) ? props.related_requirements : []).join(', ') || '暂无'}</div>
      </section>
      <section>
        <h3>代码实现位置</h3>
        {!code || code.items.length === 0 ? (
          <div>暂无聚合代码模块</div>
        ) : (
          <ul>
            {code.items.map((m) => (
              <li key={m.id}><code>{m.file_path}</code> · {m.qualified_name} (L{m.line_start}-{m.line_end ?? '?'})</li>
            ))}
          </ul>
        )}
        {code && code.edges.length > 0 && (
          <div>依赖边：{code.edges.length} 条</div>
        )}
      </section>
    </div>
  );
}
