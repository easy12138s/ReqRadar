import { useMemo, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Modal, message } from 'antd';
import { ArrowRight, Boxes, Copy, FileCode2, History, Search } from 'lucide-react';
import { getKnowledgeDetail, getProjectKnowledge } from '@/api/knowledge';
import { getModuleCode, listCodeModules, listNodeRevisions, updateKnowledgeNode, type CodeModuleItem } from '@/api/cognition';
import type { KnowledgeEntry } from '@/types/knowledge';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';
import StatusBadge from '@/components/ui/StatusBadge';
import FormField from '@/components/ui/FormField';
import Skeleton from '@/components/ui/Skeleton';
import ErrorState from '@/components/ui/ErrorState';
import EmptyState from '@/components/ui/EmptyState';
import { usePermission } from '@/hooks/usePermission';
import { extractErrorMessage } from '@/utils/errors';
import { formatConfidence, formatDateTime, formatTimeAgo, isLikelyUuid, summarizeValue } from '@/utils/format';
import { freshnessConfig, knowledgeStatusLabels, knowledgeTypeConfig } from '@/constants/statusMappings';

function entryType(entry: KnowledgeEntry): string {
  return String(entry.node_type ?? entry.knowledge_type ?? '');
}

export default function ProjectModuleDetailPage() {
  const { projectId = '', nodeId = '' } = useParams<{ projectId: string; nodeId: string }>();
  const queryClient = useQueryClient();
  const perm = usePermission(projectId);
  const navigate = useNavigate();
  const [codeKeyword, setCodeKeyword] = useState('');
  const [showAllEdges, setShowAllEdges] = useState(false);
  const [editOpen, setEditOpen] = useState(false);
  const [editForm, setEditForm] = useState({ name: '', responsibility: '', boundary: '', domain: '' });
  const [editError, setEditError] = useState('');

  const nodeQuery = useQuery({ queryKey: ['knowledge-detail', projectId, nodeId], queryFn: () => getKnowledgeDetail(projectId, nodeId), enabled: !!projectId && !!nodeId, retry: false });
  const codeQuery = useQuery({ queryKey: ['module-code', projectId, nodeId], queryFn: () => getModuleCode(projectId, nodeId, { limit: 200 }), enabled: !!projectId && !!nodeId, retry: false });
  const allCodeQuery = useQuery({ queryKey: ['code-modules', projectId], queryFn: () => listCodeModules(projectId, { limit: 500 }), enabled: !!projectId, retry: false });
  const knowledgeQuery = useQuery({ queryKey: ['project-knowledge-module-detail', projectId], queryFn: () => getProjectKnowledge(projectId, { limit: 200 }), enabled: !!projectId, retry: false });
  const revisionsQuery = useQuery({ queryKey: ['node-revisions', projectId, nodeId], queryFn: () => listNodeRevisions(projectId, nodeId, { limit: 20 }), enabled: !!projectId && !!nodeId, retry: false });

  const node = nodeQuery.data;
  const props = node?.properties ?? {};
  const source = (node?.source ?? {}) as Record<string, unknown>;
  const moduleName = String(props.module_name ?? node?.title ?? node?.topic ?? '');

  const relatedRequirementsKeys = useMemo(
    () => (Array.isArray(props.related_requirements) ? props.related_requirements.map(String).filter(Boolean) : []),
    [props.related_requirements],
  );
  const entries = useMemo(() => knowledgeQuery.data?.items ?? [], [knowledgeQuery.data]);
  const relatedRequirementEntries = useMemo(() => {
    if (relatedRequirementsKeys.length === 0) return [];
    return entries.filter((entry) => {
      if (entryType(entry) !== 'Requirement') return false;
      const src = (entry.source ?? {}) as Record<string, unknown>;
      const p = entry.properties ?? {};
      const reqKey = String(entry.requirement_key ?? '');
      const values = [reqKey, src.document_id, p.external_id, p.source_doc].filter(Boolean).map(String);
      return relatedRequirementsKeys.some((key) => values.some((value) => value === key || (reqKey && (reqKey.startsWith(`${key}:`) || value.startsWith(`${key}:`)))));
    });
  }, [entries, relatedRequirementsKeys]);
  const relatedKnowledge = useMemo(() => {
    if (!moduleName) return [];
    return entries.filter((entry) => {
      if (entryType(entry) === 'ModuleProfile') return false;
      const p = entry.properties ?? {};
      const affected = Array.isArray(p.affected_modules) ? p.affected_modules.map(String) : [];
      const rel = Array.isArray(p.related_modules) ? p.related_modules.map(String) : [];
      return affected.includes(moduleName) || rel.includes(moduleName) || affected.includes(nodeId) || rel.includes(nodeId);
    });
  }, [entries, moduleName, nodeId]);

  const codeItems = useMemo(() => codeQuery.data?.items ?? [], [codeQuery.data]);
  const filteredCode = useMemo(() => {
    const kw = codeKeyword.trim().toLowerCase();
    return codeItems.filter((m) => !kw || `${m.qualified_name} ${m.short_name} ${m.file_path} ${m.module_type}`.toLowerCase().includes(kw));
  }, [codeItems, codeKeyword]);
  const codeNameById = useMemo(() => {
    const map = new Map<string, CodeModuleItem>();
    (allCodeQuery.data?.items ?? []).forEach((m) => map.set(m.id, m));
    codeItems.forEach((m) => map.set(m.id, m));
    return map;
  }, [allCodeQuery.data, codeItems]);

  const codeRefs = useMemo(() => {
    const raw = Array.isArray(source.code_refs) ? source.code_refs : [];
    return raw.filter((r): r is Record<string, unknown> => !!r && typeof r === 'object');
  }, [source.code_refs]);

  const updateMutation = useMutation({
    mutationFn: () => updateKnowledgeNode(projectId, nodeId, {
      base_version: Number(node?.version ?? 1),
      operation_id: `ui-module-update:${nodeId}:${Date.now()}`,
      title: editForm.name.trim(),
      content: editForm.responsibility.trim(),
      properties: { ...(node?.properties ?? {}), module_name: editForm.name.trim(), responsibility: editForm.responsibility.trim(), boundary: editForm.boundary.trim(), business_domain: editForm.domain.trim() },
      tags: node?.tags ?? ['module', 'business'],
    }),
    onSuccess: (res) => {
      message.success(`模块修正已提交（${res.status === 'pending_review' ? '待审批' : '已保存'}）`);
      setEditOpen(false);
      void queryClient.invalidateQueries({ queryKey: ['knowledge-detail', projectId, nodeId] });
      void queryClient.invalidateQueries({ queryKey: ['project-modules', projectId] });
    },
    onError: (err) => message.error(extractErrorMessage(err, '保存模块失败')),
  });

  if (nodeQuery.isLoading) {
    return (
      <div className="rr-page">
        <Skeleton rows={2} />
        <div className="rr-two-col"><Skeleton rows={6} /><Skeleton rows={4} /></div>
      </div>
    );
  }
  const isNotFound = !node && (nodeQuery.isError || nodeQuery.isFetched);
  if (isNotFound && !nodeQuery.isLoading) {
    const status = (nodeQuery.error as { response?: { status?: number } } | null)?.response?.status;
    if (status === 404 || !nodeQuery.isError) {
      return (
        <div className="rr-page">
          <PageHeader level={2} title="模块详情" back backTo={`/projects/${projectId}/cognition/structure`} backLabel="返回模块与代码" />
          <div className="rr-panel">
            <EmptyState icon={<Boxes size={22} />} title="模块不存在或已删除" description="该模块可能已被归档或删除，请返回模块列表重新选择。" actions={<Link to={`/projects/${projectId}/cognition/structure`}><Button variant="primary">返回模块与代码</Button></Link>} />
          </div>
        </div>
      );
    }
    return (
      <div className="rr-page">
        <PageHeader level={2} title="模块详情" back backTo={`/projects/${projectId}/cognition/structure`} backLabel="返回模块与代码" />
        <div className="rr-panel"><ErrorState title="模块详情加载失败" description="暂时无法获取模块信息，请稍后重试。" onRetry={() => void nodeQuery.refetch()} /></div>
      </div>
    );
  }
  if (!node) {
    return (
      <div className="rr-page">
        <PageHeader level={2} title="模块详情" back backTo={`/projects/${projectId}/cognition/structure`} backLabel="返回模块与代码" />
        <div className="rr-panel"><EmptyState icon={<Boxes size={22} />} title="模块不存在或已删除" description="请返回模块与代码重新选择。" actions={<Link to={`/projects/${projectId}/cognition/structure`}><Button variant="primary">返回模块与代码</Button></Link>} /></div>
      </div>
    );
  }

  const fresh = freshnessConfig[node.freshness];
  const typeCfg = knowledgeTypeConfig[entryType(node) as keyof typeof knowledgeTypeConfig];
  const inputs = Array.isArray(props.inputs) ? props.inputs.map(String) : [];
  const outputs = Array.isArray(props.outputs) ? props.outputs.map(String) : [];

  return (
    <div className="rr-page">
      <PageHeader
        level={2}
        title={moduleName || '模块详情'}
        subtitle={`领域：${String(props.business_domain || '—')} · 职责与边界、代码实现、关联需求与知识`}
        back
        backTo={`/projects/${projectId}/cognition/structure`}
        backLabel="返回模块与代码"
        actions={
          <>
            <StatusBadge label={typeCfg?.label ?? entryType(node)} tone={typeCfg?.tone ?? 'neutral'} />
            <StatusBadge label={fresh?.label ?? node.freshness} tone={fresh?.tone ?? 'neutral'} dot />
            <StatusBadge label={knowledgeStatusLabels[node.status ?? 'approved'] ?? node.status ?? '—'} tone={node.status === 'approved' ? 'success' : 'neutral'} />
            {perm.canWrite && (
              <Button
                variant="primary"
                size="sm"
                onClick={() => {
                  setEditForm({ name: moduleName, responsibility: String(props.responsibility ?? node.content ?? ''), boundary: String(props.boundary ?? ''), domain: String(props.business_domain ?? '') });
                  setEditError('');
                  setEditOpen(true);
                }}
              >
                编辑
              </Button>
            )}
          </>
        }
      />

      <div className="rr-panel">
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          <div>
            <div className="rr-field-label">职责</div>
            <p style={{ marginTop: 4, fontSize: 'var(--text-sm)', color: 'var(--color-text-primary)', lineHeight: 1.65 }}>{String(props.responsibility ?? node.content ?? '—')}</p>
          </div>
          <div>
            <div className="rr-field-label">边界</div>
            <p style={{ marginTop: 4, fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)', lineHeight: 1.65 }}>{String(props.boundary ?? '—')}</p>
          </div>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <StatusBadge label={`输入：${inputs.length ? inputs.join('、') : '—'}`} tone="neutral" />
            <StatusBadge label={`输出：${outputs.length ? outputs.join('、') : '—'}`} tone="neutral" />
            <StatusBadge label={`置信度 ${formatConfidence(node.confidence_score ?? node.confidence)}`} tone="accent" />
          </div>
        </div>
      </div>

      <div className="rr-two-col">
        <div className="rr-panel rr-panel--flush">
          <div style={{ padding: '12px 16px', borderBottom: '1px solid var(--color-border)', display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
              <FileCode2 size={16} /><h3 className="rr-card-title">代码实现位置</h3>
              <span className="rr-muted">
                {codeRefs.length} 条代码引用 · {codeQuery.data?.total ?? codeItems.length} 个代码模块
                {codeQuery.data && codeQuery.data.total > codeItems.length ? `（展示前 ${codeItems.length} 个）` : ''}
              </span>
            </div>
            <div style={{ position: 'relative' }}>
              <Search size={13} style={{ position: 'absolute', left: 8, top: '50%', transform: 'translateY(-50%)', color: 'var(--color-text-tertiary)' }} />
              <input className="knowledge-input" style={{ height: 30, paddingLeft: 26, width: 200 }} placeholder="搜索代码路径或符号…" value={codeKeyword} onChange={(e) => setCodeKeyword(e.target.value)} aria-label="搜索代码模块" />
            </div>
          </div>
          {codeRefs.length > 0 && (
            <div style={{ padding: '10px 16px', borderBottom: '1px solid var(--color-divider)', display: 'flex', flexDirection: 'column', gap: 6 }}>
              {codeRefs.map((ref, idx) => (
                <div key={idx} style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 'var(--text-sm)' }}>
                  <StatusBadge label={String(ref.symbol_kind ?? '路径')} tone="info" size="small" />
                  <code className="mono" style={{ flex: 1, wordBreak: 'break-all' }} title={String(ref.file_path ?? '')}>{String(ref.file_path ?? '—')}</code>
                  <button type="button" className="rr-copy-btn" aria-label="复制代码路径" onClick={() => { void navigator.clipboard?.writeText(String(ref.file_path ?? '')); message.success('路径已复制'); }}><Copy size={12} /></button>
                </div>
              ))}
            </div>
          )}
          {codeQuery.isLoading ? (
            <div style={{ padding: 16 }}><Skeleton variant="table" rows={6} /></div>
          ) : codeQuery.isError ? (
            <ErrorState compact title="代码实现加载失败" onRetry={() => void codeQuery.refetch()} />
          ) : filteredCode.length === 0 ? (
            <EmptyState compact icon={<FileCode2 size={20} />} title={codeItems.length === 0 ? '暂无聚合代码模块' : '没有匹配的代码模块'} description={codeItems.length === 0 ? '该模块尚未关联或索引代码模块。' : '可清除搜索查看全部代码模块。'} />
          ) : (
            <div style={{ maxHeight: 420, overflowY: 'auto' }}>
              {filteredCode.map((m) => (
                <div key={m.id} style={{ padding: '8px 16px', borderBottom: '1px solid var(--color-divider)', display: 'flex', alignItems: 'center', gap: 10 }}>
                  <div style={{ minWidth: 0, flex: 1 }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                      <strong style={{ fontSize: 'var(--text-sm)' }}>{m.short_name || m.qualified_name}</strong>
                      <StatusBadge label={m.module_type} tone="neutral" size="small" />
                      <span className="mono" style={{ color: 'var(--color-text-tertiary)' }}>L{m.line_start}{m.line_end ? `-${m.line_end}` : ''}</span>
                    </div>
                    <div className="mono rr-truncate" style={{ marginTop: 2, color: 'var(--color-text-secondary)' }} title={m.file_path}>{m.file_path}</div>
                  </div>
                  <button type="button" className="rr-copy-btn" aria-label={`复制 ${m.file_path}`} title="复制路径" onClick={() => { void navigator.clipboard?.writeText(`${m.file_path}:${m.line_start}`); message.success('路径与行号已复制'); }}><Copy size={13} /></button>
                </div>
              ))}
            </div>
          )}
          {codeQuery.data && codeQuery.data.edges.length > 0 && (
            <div style={{ padding: '10px 16px', borderTop: '1px solid var(--color-border)' }}>
              <div className="rr-field-label" style={{ marginBottom: 6 }}>依赖边（{codeQuery.data.edges.length}）</div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 4, maxHeight: showAllEdges ? 420 : 180, overflowY: 'auto' }}>
                {(showAllEdges ? codeQuery.data.edges : codeQuery.data.edges.slice(0, 30)).map((edge, idx) => {
                  const from = edge.from_name || codeNameById.get(edge.from_id)?.qualified_name || codeNameById.get(edge.from_id)?.short_name || edge.from_id.slice(0, 8);
                  const to = edge.to_name || codeNameById.get(edge.to_id)?.qualified_name || codeNameById.get(edge.to_id)?.short_name || edge.to_id.slice(0, 8);
                  return (
                    <div key={`${edge.from_id}-${edge.to_id}-${idx}`} style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)', flexWrap: 'wrap' }}>
                      <code title={edge.from_path || from}>{summarizeValue(from, 32)}</code><ArrowRight size={11} /><StatusBadge label={edge.dep_type} tone="info" size="small" /><code title={edge.to_path || to}>{summarizeValue(to, 32)}</code>
                    </div>
                  );
                })}
                {codeQuery.data.edges.length > 30 && (
                  <button
                    type="button"
                    className="knowledge-link-btn"
                    style={{ alignSelf: 'flex-start', marginTop: 4 }}
                    onClick={() => setShowAllEdges((v) => !v)}
                  >
                    {showAllEdges ? '收起依赖边' : `查看全部 ${codeQuery.data.edges.length} 条依赖边`}
                  </button>
                )}
              </div>
            </div>
          )}
        </div>

        <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          <div className="rr-panel">
            <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 8 }}><h3 className="rr-card-title">关联需求</h3><span className="rr-muted">{relatedRequirementEntries.length || relatedRequirementsKeys.length} 条</span></div>
            {relatedRequirementEntries.length > 0 ? (
              <div>{relatedRequirementEntries.slice(0, 8).map((req) => {
                const id = req.knowledge_id ?? req.id;
                return <Link key={id} to={`/projects/${projectId}/cognition/nodes/${id}`} className="rr-list-row" style={{ textDecoration: 'none', color: 'inherit' }}><span className="rr-truncate" style={{ flex: 1, fontSize: 'var(--text-sm)' }}>{req.title || req.topic}</span><ArrowRight size={13} /></Link>;
              })}</div>
            ) : relatedRequirementsKeys.length > 0 ? (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                {relatedRequirementsKeys.map((key) => isLikelyUuid(key)
                  ? <Link key={key} to={`/projects/${projectId}/cognition/nodes/${key}`} className="knowledge-link-btn">查看需求节点 {key.slice(0, 8)}…</Link>
                  : <span key={key} className="rr-muted">{key}</span>)}
                <span className="rr-muted">（未在已加载知识资产中匹配到对应需求节点）</span>
              </div>
            ) : <div className="rr-muted">暂无关联需求</div>}
          </div>

          <div className="rr-panel">
            <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 8 }}><h3 className="rr-card-title">关联知识</h3><span className="rr-muted">{relatedKnowledge.length} 条</span></div>
            {relatedKnowledge.length === 0 ? <div className="rr-muted">暂无显式关联知识（仅展示 affected_modules / related_modules 明确指向本模块的节点）。</div> : (
              <div>{relatedKnowledge.slice(0, 8).map((entry) => {
                const id = entry.knowledge_id ?? entry.id;
                const tCfg = knowledgeTypeConfig[entryType(entry) as keyof typeof knowledgeTypeConfig];
                return (
                  <Link key={id} to={`/projects/${projectId}/cognition/nodes/${id}`} className="rr-list-row" style={{ textDecoration: 'none', color: 'inherit', gap: 8 }}>
                    <StatusBadge label={tCfg?.label ?? entryType(entry)} tone={tCfg?.tone ?? 'neutral'} size="small" />
                    <span className="rr-truncate" style={{ flex: 1, fontSize: 'var(--text-sm)' }}>{entry.title || entry.topic}</span>
                    <ArrowRight size={13} />
                  </Link>
                );
              })}</div>
            )}
          </div>

          <details className="rr-panel">
            <summary style={{ cursor: 'pointer', display: 'flex', alignItems: 'center', gap: 6 }}><History size={14} /><strong style={{ fontSize: 'var(--text-sm)' }}>证据与历史版本（{revisionsQuery.data?.items.length ?? 0}）</strong></summary>
            <div style={{ marginTop: 10 }}>
              {revisionsQuery.isLoading ? <Skeleton rows={3} /> : revisionsQuery.isError ? <ErrorState compact title="历史版本加载失败" onRetry={() => void revisionsQuery.refetch()} /> : (revisionsQuery.data?.items.length ?? 0) === 0 ? <div className="rr-muted">暂无历史版本</div> : (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                  {(revisionsQuery.data?.items ?? []).map((rev) => (
                    <div key={`${rev.version}-${rev.action}`} style={{ display: 'flex', justifyContent: 'space-between', gap: 8, fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)' }}>
                      <span>v{rev.version} · {rev.action === 'create' ? '创建' : rev.action === 'update' ? '更新' : rev.action === 'restore' ? '恢复版本' : rev.action} · {rev.actor || '系统'}</span>
                      <span className="rr-muted" title={formatDateTime(rev.created_at)}>{formatDateTime(rev.created_at)}</span>
                    </div>
                  ))}
                </div>
              )}
              {node.created_at && <div className="rr-muted" style={{ marginTop: 8 }}>创建于 {formatDateTime(node.created_at)} · 最近更新 {formatTimeAgo(node.updated_at ?? node.created_at)}</div>}
            </div>
          </details>
        </div>
      </div>

      <Modal open={editOpen} title="编辑业务模块" okText="提交候选" cancelText="取消" confirmLoading={updateMutation.isPending} onCancel={() => setEditOpen(false)} onOk={() => { if (!editForm.name.trim()) { setEditError('模块名称不能为空'); return; } if (!editForm.responsibility.trim()) { setEditError('职责不能为空'); return; } updateMutation.mutate(); }}>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          {editError && <div className="rr-banner error" role="alert">{editError}</div>}
          <FormField label="模块名称" required htmlFor="module-edit-name"><input id="module-edit-name" className="knowledge-input" value={editForm.name} onChange={(e) => setEditForm((f) => ({ ...f, name: e.target.value }))} /></FormField>
          <FormField label="职责" required htmlFor="module-edit-resp"><textarea id="module-edit-resp" className="knowledge-input" style={{ height: 72, padding: '8px 10px' }} value={editForm.responsibility} onChange={(e) => setEditForm((f) => ({ ...f, responsibility: e.target.value }))} /></FormField>
          <FormField label="边界" htmlFor="module-edit-boundary"><textarea id="module-edit-boundary" className="knowledge-input" style={{ height: 56, padding: '8px 10px' }} value={editForm.boundary} onChange={(e) => setEditForm((f) => ({ ...f, boundary: e.target.value }))} /></FormField>
          <FormField label="业务领域" htmlFor="module-edit-domain"><input id="module-edit-domain" className="knowledge-input" value={editForm.domain} onChange={(e) => setEditForm((f) => ({ ...f, domain: e.target.value }))} /></FormField>
        </div>
      </Modal>

    </div>
  );
}
