import { Link, useParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Spin, Tag } from 'antd';
import { getKnowledgeDetail, getProjectKnowledge } from '@/api/knowledge';
import { getModuleCode, listCodeModules, listNodeRevisions } from '@/api/cognition';

export default function ProjectModuleDetailPage() {
  const { projectId, nodeId } = useParams<{ projectId: string; nodeId: string }>();
  const { data: node, isLoading } = useQuery({
    queryKey: ['knowledge-detail', projectId, nodeId],
    queryFn: () => getKnowledgeDetail(projectId!, nodeId!),
    enabled: !!projectId && !!nodeId,
  });
  const { data: code } = useQuery({
    queryKey: ['module-code', projectId, nodeId],
    queryFn: () => getModuleCode(projectId!, nodeId!, { limit: 200 }),
    enabled: !!projectId && !!nodeId,
  });
  const { data: allCode } = useQuery({
    queryKey: ['code-modules', projectId],
    queryFn: () => listCodeModules(projectId!, { limit: 500 }),
    enabled: !!projectId,
  });
  const { data: allKnowledge } = useQuery({
    queryKey: ['project-knowledge-overview', projectId],
    queryFn: () => getProjectKnowledge(projectId!, { limit: 200 }),
    enabled: !!projectId,
  });
  const { data: revisions } = useQuery({
    queryKey: ['node-revisions', projectId, nodeId],
    queryFn: () => listNodeRevisions(projectId!, nodeId!, { limit: 20 }),
    enabled: !!projectId && !!nodeId,
    retry: false,
  });

  if (isLoading) return <Spin />;
  if (!node) return null;
  const props = node.properties ?? {};
  const source = (node.source ?? {}) as Record<string, unknown>;
  const relatedRequirements = Array.isArray(props.related_requirements)
    ? props.related_requirements.map(String)
    : [];
  const entries = allKnowledge?.items ?? [];
  const requirementNodes = entries.filter((entry) => {
    if ((entry.node_type ?? entry.knowledge_type) !== 'Requirement') return false;
    const source = (entry.source ?? {}) as Record<string, unknown>;
    const props = entry.properties ?? {};
    const keys = [
      source.document_id,
      entry.requirement_key,
      props.external_id,
      props.source_doc,
      entry.title,
    ]
      .filter((v) => v !== undefined && v !== null && String(v).trim())
      .map(String);
    return keys.some((key) => relatedRequirements.includes(key));
  });
  const codePathById = new Map((allCode?.items ?? []).map((m) => [m.id, m]));
  for (const m of code?.items ?? []) codePathById.set(m.id, m);
  const moduleName = String(props.module_name ?? node.title ?? '');
  const relatedKnowledge = entries.filter((entry) => {
    if ((entry.node_type ?? entry.knowledge_type) === 'ModuleProfile') return false;
    const p = entry.properties ?? {};
    if (Array.isArray(p.affected_modules) && p.affected_modules.map(String).includes(moduleName)) return true;
    const text = `${entry.title ?? ''} ${entry.content ?? ''}`;
    return moduleName.length >= 2 && text.includes(moduleName);
  });

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '14px' }}>
      <Link to={`/projects/${projectId}/cognition/modules`} style={{ color: '#7C3AED' }}>← 返回模块列表</Link>
      <h2 style={{ margin: 0 }}>{moduleName || '模块详情'}</h2>
      <section>
        <h3>职责与边界</h3>
        <p style={{ margin: '4px 0' }}>{String(props.responsibility ?? node.content ?? '—')}</p>
        <div style={{ fontSize: '13px' }}>边界：{String(props.boundary || '—')}</div>
        <div style={{ fontSize: '13px' }}>领域：{String(props.business_domain || '—')}</div>
        <div style={{ fontSize: '13px' }}>
          输入：{Array.isArray(props.inputs) ? props.inputs.join(', ') : '—'} · 输出：
          {Array.isArray(props.outputs) ? props.outputs.join(', ') : '—'}
        </div>
      </section>

      <section>
        <h3>代码实现位置</h3>
        {Array.isArray(source.code_refs) && source.code_refs.length > 0 && (
          <div style={{ fontSize: '12px', marginBottom: '6px' }}>
            code_refs：{(source.code_refs as Record<string, unknown>[]).map((r) => `${String(r.file_path)} (${String(r.symbol_kind)})`).join(', ')}
          </div>
        )}
        {!code || code.items.length === 0 ? (
          <div style={{ color: 'var(--color-text-tertiary)' }}>暂无聚合代码模块</div>
        ) : (
          <>
            <div style={{ fontSize: '12px', marginBottom: '4px' }}>CodeModule：{code.items.length} 条</div>
            <ul>
              {code.items.map((m) => (
                <li key={m.id}><code>{m.file_path}</code> · {m.qualified_name} (L{m.line_start}-{m.line_end ?? '?'})</li>
              ))}
            </ul>
          </>
        )}
        {code && code.edges.length > 0 && (
          <div>
            <div style={{ fontSize: '12px' }}>依赖边：{code.edges.length} 条</div>
            <ul>
              {code.edges.map((edge, idx) => (
                <li key={`${edge.from_id}-${edge.to_id}-${idx}`} style={{ fontSize: '12px' }}>
                  {codePathById.get(edge.from_id)?.qualified_name ?? edge.from_id} →{' '}
                  {codePathById.get(edge.to_id)?.qualified_name ?? edge.to_id} ({edge.dep_type})
                </li>
              ))}
            </ul>
          </div>
        )}
      </section>

      <section>
        <h3>关联需求</h3>
        {requirementNodes.length === 0 ? (
          <div style={{ color: 'var(--color-text-tertiary)' }}>
            {relatedRequirements.length > 0 ? relatedRequirements.join(', ') : '暂无关联需求'}
          </div>
        ) : (
          <ul>
            {requirementNodes.map((req) => (
              <li key={req.knowledge_id ?? req.id}>
                {req.title} <Tag>{req.freshness}</Tag>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section>
        <h3>关联知识</h3>
        {relatedKnowledge.length === 0 ? (
          <div style={{ color: 'var(--color-text-tertiary)' }}>暂无关联知识</div>
        ) : (
          <ul>
            {relatedKnowledge.slice(0, 10).map((entry) => (
              <li key={entry.knowledge_id ?? entry.id}>
                {entry.title} · {entry.node_type ?? entry.knowledge_type} <Tag>{entry.freshness}</Tag>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section>
        <h3>证据与历史</h3>
        {revisions && revisions.items.length > 0 ? (
          <ul>
            {revisions.items.map((rev) => (
              <li key={`${rev.version}-${rev.action}`} style={{ fontSize: '12px' }}>
                v{rev.version} · {rev.action} · {rev.actor ?? '—'} · {rev.created_at ?? '—'}
              </li>
            ))}
          </ul>
        ) : (
          <div style={{ color: 'var(--color-text-tertiary)' }}>暂无历史版本</div>
        )}
      </section>
    </div>
  );
}
