import { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Drawer, Dropdown, Input, Modal, Select, Spin, message } from 'antd';
import ReactMarkdown from 'react-markdown';
import {
  ArrowDownLeft,
  ArrowUpRight,
  CheckCircle2,
  Clock3,
  Database,
  GitBranch,
  Hash,
  Link2,
  RefreshCw,
  Sparkles,
  Tag,
  Trash2,
} from 'lucide-react';
import {
  createKnowledgeEdge,
  createKnowledgeReindex,
  deprecateKnowledge,
  getKnowledgeChangelog,
  getKnowledgeDetail,
  getKnowledgeNodeRevision,
  getKnowledgeSubgraph,
  getProjectKnowledge,
  listKnowledgeNodeRevisions,
  restoreKnowledgeNodeRevision,
  verifyKnowledge,
} from '@/api/knowledge';
import { updateKnowledgeNode } from '@/api/cognition';
import type { KnowledgeEntry } from '@/types/knowledge';
import {
  auditActionConfig,
  edgeTypeConfig,
  freshnessConfig,
  knowledgeTypeConfig,
} from '@/constants/statusMappings';
import { formatConfidence, formatDateTime, formatTimeAgo, isLikelyUuid, shortId, truncateId } from '@/utils/format';
import { invalidateProjectKnowledge } from '@/utils/knowledgeQuery';
import Button from '@/components/ui/Button';
import StatusTag from '@/components/ui/StatusTag';
import { useAuth } from '@/context/AuthContext';
import { getProjectCapabilities } from '@/utils/projectCapabilities';

interface NodeDetailDrawerProps {
  projectId: string;
  nodeId: string | null;
  open: boolean;
  onClose: () => void;
  /** 点击关联节点/邻居时切换当前抽屉节点 */
  onSelectNode?: (nodeId: string) => void;
  /** 图谱页：将当前节点的一跳邻居展开到画布 */
  onExpandNeighbors?: (nodeId: string) => void | Promise<void>;
  expanding?: boolean;
}

const trustLabels: Record<string, { label: string; color: string; bg: string }> = {
  verified: { label: '已验证', color: 'var(--state-success)', bg: 'var(--state-success-bg)' },
  sourced: { label: '有来源', color: 'var(--state-info)', bg: 'var(--state-info-bg)' },
  candidate: { label: '候选', color: 'var(--state-warning)', bg: 'var(--state-warning-bg)' },
  needs_review: { label: '待复核', color: 'var(--state-error)', bg: 'var(--state-error-bg)' },
};
const provenanceLabels: Record<string, string> = {
  code_fact: '代码事实',
  document_fact: '文档事实',
  human_confirmed: '人工确认',
  ai_inferred: 'AI 推断',
  manual_curation: '人工整理',
  benchmark_prep: '基准数据准备',
};

const propertyLabels: Record<string, string> = {
  module_name: '模块名称', responsibility: '职责', boundary: '边界', business_domain: '业务领域',
  module_kind: '模块类型', inputs: '输入', outputs: '输出', related_requirements: '关联需求',
  paths: '代码路径', code_refs: '代码引用', tech_stack: '技术栈', architecture: '架构风格',
  description: '描述', affected_modules: '影响模块', related_modules: '关联模块', priority: '优先级',
  module: '所属模块', source_doc: '来源文档', external_id: '外部标识', term: '术语', definition: '定义',
  origin: '来源', user: '创建者', created_by: '创建者', updated_by: '更新者', project_id: '项目',
  source_id: '数据源', evidence_ids: '证据引用', session_id: '会话', revision: '版本', version: '版本',
  entry_points: '入口点', code_ref: '代码引用', source: '来源', source_ref: '来源引用', evidence: '证据', tags: '标签',
};
const moduleKindLabels: Record<string, string> = {
  business: '业务模块',
  code_directory: '代码目录',
  code_module: '代码模块',
};
const impactLabels: Record<string, string> = {
  normal: '普通',
  important: '重要',
  critical: '关键',
};

const sectionStyle = {
  marginBottom: '20px',
} as const;

const sectionTitleStyle = {
  fontSize: 'var(--text-xs)',
  fontWeight: 600,
  color: 'var(--color-text-tertiary)',
  textTransform: 'uppercase',
  letterSpacing: '0.04em',
  marginBottom: '8px',
  display: 'flex',
  alignItems: 'center',
  gap: '6px',
} as const;

function extractErrorMessage(err: unknown, fallback: string): string {
  const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  if (typeof detail === 'string') return detail;
  if (detail && typeof detail === 'object' && 'error' in detail) {
    const inner = (detail as { error?: { message?: string } }).error;
    if (inner?.message) return inner.message;
  }
  return fallback;
}

function renderPropertyValue(value: unknown, key?: string) {
  if (value === null || value === undefined || value === '') {
    return <span style={{ color: 'var(--color-text-quaternary)' }}>—</span>;
  }
  if (key === 'module_kind' && typeof value === 'string') {
    return <span>{moduleKindLabels[value] ?? value}</span>;
  }
  if (typeof value === 'string' && isLikelyUuid(value)) {
    return <span className="mono" style={{ wordBreak: 'break-word' }} title="标识已省略">{shortId(value, 8)}</span>;
  }
  if (typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean') {
    return <span style={{ wordBreak: 'break-word' }}>{String(value)}</span>;
  }
  return (
    <code
      style={{
        display: 'block',
        whiteSpace: 'pre-wrap',
        wordBreak: 'break-word',
        fontFamily: 'var(--font-mono)',
        fontSize: 'var(--text-xs)',
        color: 'var(--color-text-secondary)',
        background: 'var(--color-bg)',
        padding: '4px 6px',
        borderRadius: 4,
      }}
    >
      {JSON.stringify(value)}
    </code>
  );
}

export default function NodeDetailDrawer({
  projectId,
  nodeId,
  open,
  onClose,
  onSelectNode,
  onExpandNeighbors,
  expanding,
}: NodeDetailDrawerProps) {
  const queryClient = useQueryClient();
  const { user } = useAuth();
  const capabilities = getProjectCapabilities(user, projectId);
  const [deprecateOpen, setDeprecateOpen] = useState(false);
  const [deprecateReason, setDeprecateReason] = useState('');
  const [selectedRevision, setSelectedRevision] = useState<number | null>(null);
  const [restoreTarget, setRestoreTarget] = useState<number | null>(null);
  const [editOpen, setEditOpen] = useState(false);
  const [editTitle, setEditTitle] = useState('');
  const [editContent, setEditContent] = useState('');
  const [editProperties, setEditProperties] = useState('{}');
  const [editTags, setEditTags] = useState('');
  const [relationOpen, setRelationOpen] = useState(false);
  const [relationTarget, setRelationTarget] = useState('');
  const [relationType, setRelationType] = useState('relates_to');

  useEffect(() => {
    if (!open) {
      setDeprecateOpen(false);
      setDeprecateReason('');
      setSelectedRevision(null);
      setRestoreTarget(null);
      setEditOpen(false);
      setRelationOpen(false);
    }
  }, [open]);

  const detailQuery = useQuery({
    queryKey: ['knowledge-detail', projectId, nodeId],
    queryFn: () => getKnowledgeDetail(projectId, nodeId!),
    enabled: open && !!nodeId,
  });
  const relationOptionsQuery = useQuery({
    queryKey: ['project-knowledge-overview', projectId],
    queryFn: () => getProjectKnowledge(projectId, { limit: 200 }),
    enabled: open && relationOpen,
    retry: false,
  });

  const subgraphQuery = useQuery({
    queryKey: ['knowledge-subgraph', projectId, nodeId],
    queryFn: () => getKnowledgeSubgraph(projectId, nodeId!, { depth: 1, max_nodes: 60 }),
    enabled: open && !!nodeId,
  });

  const auditQuery = useQuery({
    queryKey: ['knowledge-audit', projectId, 'node', nodeId],
    queryFn: () =>
      getKnowledgeChangelog(projectId, { knowledge_id: nodeId!, limit: 12, scope: 'node' }),
    enabled: open && !!nodeId,
  });

  const revisionsQuery = useQuery({
    queryKey: ['node-revisions', projectId, nodeId],
    queryFn: () => listKnowledgeNodeRevisions(projectId, nodeId!, { limit: 20 }),
    enabled: open && !!nodeId,
    retry: false,
  });

  const snapshotQuery = useQuery({
    queryKey: ['node-revision', projectId, nodeId, selectedRevision],
    queryFn: () => getKnowledgeNodeRevision(projectId, nodeId!, selectedRevision!),
    enabled: open && !!nodeId && selectedRevision != null,
    retry: false,
  });

  const restoreMutation = useMutation({
    mutationFn: (version: number) =>
      restoreKnowledgeNodeRevision(projectId, nodeId!, {
        version,
        operation_id: `ui-restore:${nodeId}:${version}:${Date.now()}`,
      }),
    onSuccess: () => {
      message.success('已恢复到该历史版本（生成新版本，状态不变）');
      setRestoreTarget(null);
      invalidateProjectKnowledge(queryClient, projectId);
      void queryClient.invalidateQueries({ queryKey: ['node-revisions', projectId, nodeId] });
      void queryClient.invalidateQueries({ queryKey: ['node-revision', projectId, nodeId] });
    },
    onError: (err: unknown) => message.error(extractErrorMessage(err, '恢复历史版本失败')),
  });

  const verifyMutation = useMutation({
    mutationFn: () => verifyKnowledge(projectId, nodeId!),
    onSuccess: () => {
      message.success('人工验证成功，置信度已提升');
      invalidateProjectKnowledge(queryClient, projectId);
    },
    onError: (err: unknown) => message.error(extractErrorMessage(err, '验证失败，请稍后重试')),
  });

  const deprecateMutation = useMutation({
    mutationFn: (reason: string) =>
      deprecateKnowledge(
        projectId,
        nodeId!,
        detailQuery.data?.knowledge_type ?? 'Glossary',
        reason,
      ),
    onSuccess: () => {
      message.success('知识已废弃并归档');
      setDeprecateOpen(false);
      setDeprecateReason('');
      invalidateProjectKnowledge(queryClient, projectId);
      onClose();
    },
    onError: (err: unknown) => message.error(extractErrorMessage(err, '废弃失败，请稍后重试')),
  });

  const editMutation = useMutation({
    mutationFn: async () => {
      let properties: Record<string, unknown>;
      try {
        const parsed = JSON.parse(editProperties || '{}');
        if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
          throw new Error('properties 必须为 JSON 对象');
        }
        properties = parsed as Record<string, unknown>;
      } catch (err) {
        throw new Error(err instanceof Error ? `属性 JSON 不合法: ${err.message}` : '属性 JSON 不合法');
      }
      return updateKnowledgeNode(projectId, nodeId!, {
        base_version: detailQuery.data?.version ?? 1,
        title: editTitle.trim(),
        content: editContent.trim(),
        properties,
        tags: editTags
          .split(',')
          .map((tag) => tag.trim())
          .filter(Boolean),
        operation_id: `ui-update:${nodeId}:${Date.now()}`,
      });
    },
    onSuccess: () => {
      message.success('知识更新候选已提交');
      setEditOpen(false);
      invalidateProjectKnowledge(queryClient, projectId);
    },
    onError: (err: unknown) => message.error(extractErrorMessage(err, '提交更新候选失败')),
  });

  const relationMutation = useMutation({
    mutationFn: () =>
      createKnowledgeEdge(projectId, {
        from_ref: nodeId!,
        to_ref: relationTarget.trim(),
        edge_type: relationType,
        operation_id: `ui-edge:${nodeId}:${Date.now()}`,
      }),
    onSuccess: () => {
      message.success('关系候选已提交');
      setRelationOpen(false);
      setRelationTarget('');
      invalidateProjectKnowledge(queryClient, projectId);
    },
    onError: (err: unknown) => message.error(extractErrorMessage(err, '提交关系候选失败')),
  });

  const reindexMutation = useMutation({
    mutationFn: () => createKnowledgeReindex(projectId, { node_ids: [nodeId!] }),
    onSuccess: () => {
      message.success('已提交重新嵌入任务');
      invalidateProjectKnowledge(queryClient, projectId);
    },
    onError: (err: unknown) =>
      message.error(extractErrorMessage(err, '提交重新嵌入任务失败')),
  });

  const detail = detailQuery.data;
  const subgraph = subgraphQuery.data;
  const subgraphNodes = useMemo(() => {
    const map = new Map<string, KnowledgeEntry>();
    for (const n of subgraph?.nodes ?? []) {
      map.set(n.knowledge_id, n);
    }
    return map;
  }, [subgraph]);

  const relations = useMemo(() => {
    if (!nodeId || !subgraph) return [];
    return (subgraph.edges ?? [])
      .filter((e) => e.source === nodeId || e.target === nodeId)
      .map((e, index) => {
        const outgoing = e.source === nodeId;
        const otherId = outgoing ? e.target : e.source;
        const other = subgraphNodes.get(otherId);
        return {
          key: `${e.source}-${e.target}-${e.edge_type}-${index}`,
          outgoing,
          otherId,
          otherTitle: other?.topic || truncateId(otherId),
          otherType: other?.knowledge_type,
          edgeType: e.edge_type,
        };
      });
  }, [nodeId, subgraph, subgraphNodes]);

  const typeCfg = detail
    ? knowledgeTypeConfig[detail.knowledge_type] ?? { color: 'var(--color-text-tertiary)', label: detail.node_type ?? detail.knowledge_type }
    : null;
  const freshCfg = detail ? freshnessConfig[detail.freshness] ?? freshnessConfig.active : null;
  const quality = detail?.quality ?? {};
  const lastVerifiedAt =
    typeof quality.last_verified_at === 'string' && quality.last_verified_at
      ? formatDateTime(quality.last_verified_at)
      : null;
  const lastVerifiedBy =
    typeof quality.last_verified_by === 'string' && quality.last_verified_by
      ? quality.last_verified_by
      : null;
  const canVerify =
    detail && capabilities.canReview && (detail.freshness === 'active' || detail.freshness === 'stale');
  const canDeprecate =
    detail && capabilities.canManage && detail.status !== 'archived' && !detail.is_deleted;

  const propertyEntries = useMemo(() => {
    const props = detail?.properties ?? {};
    return Object.entries(props).filter(([, value]) => value !== undefined && value !== null && value !== '');
  }, [detail]);

  const sourceEntries = useMemo(() => {
    const source = detail?.source ?? {};
    return Object.entries(source).filter(
      ([key, value]) =>
        key !== 'evidence' &&
        key !== 'code_ref' &&
        key !== 'code_refs' &&
        value !== undefined &&
        value !== null &&
        value !== '',
    );
  }, [detail]);

  const evidenceList = useMemo(() => {
    const source = (detail?.source ?? {}) as Record<string, unknown>;
    const raw = source.evidence;
    if (Array.isArray(raw)) {
      return raw.filter((item): item is Record<string, unknown> => !!item && typeof item === 'object');
    }
    return [];
  }, [detail]);

  const codeRefs = useMemo(() => {
    const source = (detail?.source ?? {}) as Record<string, unknown>;
    const refs: Record<string, unknown>[] = [];
    if (source.code_ref && typeof source.code_ref === 'object') refs.push(source.code_ref as Record<string, unknown>);
    if (Array.isArray(source.code_refs)) {
      for (const ref of source.code_refs) {
        if (ref && typeof ref === 'object') refs.push(ref as Record<string, unknown>);
      }
    }
    return refs;
  }, [detail]);

  return (
    <>
      <Drawer
        title={
          <div style={{ display: 'flex', alignItems: 'center', gap: '8px', minWidth: 0 }}>
            <span style={{ fontSize: 'var(--text-base)', fontWeight: 600, color: 'var(--color-text-primary)' }}>
              知识详情
            </span>
            {detail?.requirement_key && (
              <code style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-quaternary)', fontWeight: 400 }}>
                {detail.requirement_key}
              </code>
            )}
          </div>
        }
        placement="right"
        width={560}
        open={open}
        onClose={onClose}
      >
        {detailQuery.isLoading ? (
          <div style={{ display: 'flex', justifyContent: 'center', padding: '80px 0' }}>
            <Spin />
          </div>
        ) : detailQuery.isError || !detail ? (
          <div style={{ padding: '40px 0', textAlign: 'center', color: 'var(--color-text-secondary)' }}>
            <p>加载知识详情失败</p>
            <Button variant="ghost" size="small" onClick={() => void detailQuery.refetch()}>
              重试
            </Button>
          </div>
        ) : (
          <div>
            <div style={{ marginBottom: '16px' }}>
              <h2
                style={{
                  margin: '0 0 10px 0',
                  fontSize: 18,
                  fontWeight: 600,
                  lineHeight: 1.35,
                  color: 'var(--color-text-primary)',
                  wordBreak: 'break-word',
                }}
              >
                {detail.topic}
              </h2>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: '6px', alignItems: 'center' }}>
                <StatusTag
                  color={typeCfg?.color ?? 'var(--color-text-tertiary)'}
                  bg="var(--color-bg-secondary)"
                  label={typeCfg?.label ?? detail.knowledge_type}
                  size="small"
                />
                <StatusTag
                  color={freshCfg?.color ?? 'var(--state-success)'}
                  bg={freshCfg?.bg ?? 'var(--state-success-bg)'}
                  label={freshCfg?.label ?? detail.freshness}
                  size="small"
                />
                {detail.trust_level && trustLabels[detail.trust_level] && (
                  <StatusTag
                    color={trustLabels[detail.trust_level].color}
                    bg={trustLabels[detail.trust_level].bg}
                    label={trustLabels[detail.trust_level].label}
                    size="small"
                  />
                )}
                {detail.provenance_type && provenanceLabels[detail.provenance_type] && (
                  <span
                    style={{
                      fontSize: 'var(--text-xs)',
                      color: 'var(--color-text-secondary)',
                      border: '1px solid var(--color-border)',
                      borderRadius: 9999,
                      padding: '1px 8px',
                    }}
                  >
                    {provenanceLabels[detail.provenance_type]}
                  </span>
                )}
                {detail.impact_level && detail.impact_level !== 'normal' && (
                  <span
                    style={{
                      fontSize: 'var(--text-xs)',
                      color: detail.impact_level === 'critical' ? 'var(--state-error)' : 'var(--state-warning)',
                      border: '1px solid currentColor',
                      borderRadius: 9999,
                      padding: '1px 8px',
                    }}
                  >
                    {impactLabels[detail.impact_level] ?? detail.impact_level}
                  </span>
                )}
                {detail.status && (
                  <span
                    style={{
                      fontSize: 'var(--text-xs)',
                      color: 'var(--color-text-secondary)',
                      border: '1px solid var(--color-border)',
                      borderRadius: 9999,
                      padding: '1px 8px',
                    }}
                  >
                    {detail.status === 'approved' ? '已生效' : detail.status === 'archived' ? '已归档' : detail.status}
                  </span>
                )}
                {detail.version != null && (
                  <span
                    style={{
                      fontSize: 'var(--text-xs)',
                      color: 'var(--color-text-secondary)',
                      border: '1px solid var(--color-border)',
                      borderRadius: 9999,
                      padding: '1px 8px',
                    }}
                  >
                    v{detail.version}
                  </span>
                )}
                {quality.human_verified === true && (
                  <span
                    style={{
                      fontSize: 'var(--text-xs)',
                      color: 'var(--state-success)',
                      border: '1px solid var(--state-success)',
                      borderRadius: 9999,
                      padding: '1px 8px',
                    }}
                  >
                    已人工确认
                  </span>
                )}
                <span
                  title={detail.vector_ready ? '向量已就绪' : '向量未生成/待补全'}
                  style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: 4,
                    fontSize: 'var(--text-xs)',
                    color: detail.vector_ready ? 'var(--state-success)' : 'var(--color-text-tertiary)',
                  }}
                >
                  <span
                    style={{
                      width: 6,
                      height: 6,
                      borderRadius: '50%',
                      background: detail.vector_ready ? 'var(--state-success)' : 'var(--color-text-quaternary)',
                    }}
                  />
                  {detail.vector_ready ? '向量就绪' : '向量未生成'}
                </span>
              </div>
            </div>

            <div
              style={{
                display: 'flex',
                flexWrap: 'wrap',
                gap: '8px',
                padding: '12px 0',
                borderTop: '1px solid var(--color-divider)',
                borderBottom: '1px solid var(--color-divider)',
                marginBottom: '18px',
                fontSize: 'var(--text-xs)',
                color: 'var(--color-text-secondary)',
              }}
            >
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                <Sparkles size={12} color="var(--rr-accent)" />
                置信度 {formatConfidence(detail.confidence)}
              </span>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                <Clock3 size={12} />
                {formatDateTime(detail.created_at)}
              </span>
              {detail.requirement_key && (
                <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }} className="mono">
                  <Hash size={11} />
                  {detail.requirement_key}
                </span>
              )}
              {lastVerifiedAt && (
                <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                  <CheckCircle2 size={12} />
                  人工确认 {lastVerifiedAt}
                  {lastVerifiedBy ? ` · ${lastVerifiedBy}` : ''}
                </span>
              )}
            </div>

            <div style={{ display: 'flex', flexWrap: 'wrap', gap: '8px', marginBottom: '20px', alignItems: 'center' }}>
                {canVerify && (
                  <Button
                    variant="primary"
                    size="small"
                    icon={<CheckCircle2 size={13} />}
                    loading={verifyMutation.isPending}
                    onClick={() => verifyMutation.mutate()}
                  >
                    人工验证
                  </Button>
                )}
                {capabilities.canWrite && (
                  <Button
                    variant="secondary"
                    size="small"
                    onClick={() => {
                      setEditTitle(detail.topic || '');
                      setEditContent(detail.content || '');
                      setEditProperties(JSON.stringify(detail.properties ?? {}, null, 2));
                      setEditTags((detail.tags ?? []).join(', '));
                      setEditOpen(true);
                    }}
                  >
                    编辑
                  </Button>
                )}
                <Dropdown
                  trigger={['click']}
                  menu={{
                    items: [
                      ...(onExpandNeighbors ? [{ key: 'expand', icon: <GitBranch size={13} />, label: expanding ? '展开中…' : '在图中展开邻居', disabled: expanding, onClick: () => void onExpandNeighbors(detail.knowledge_id) }] : []),
                      ...(capabilities.canWrite ? [{ key: 'relation', label: '添加关系', onClick: () => setRelationOpen(true) }] : []),
                      { key: 'copy', icon: <Link2 size={13} />, label: '复制链接', onClick: () => {
                        const url = `${window.location.origin}${import.meta.env.BASE_URL}projects/${projectId}/knowledge/assets?node=${detail.knowledge_id}`;
                        if (navigator.clipboard?.writeText) {
                          navigator.clipboard.writeText(url).then(() => message.success('节点链接已复制')).catch(() => message.warning('复制失败，请手动复制浏览器地址'));
                        } else {
                          message.warning('当前环境不支持剪贴板，请手动复制浏览器地址');
                        }
                      } },
                      ...(capabilities.canManage ? [{ key: 'reindex', icon: <RefreshCw size={13} />, label: reindexMutation.isPending ? '提交中…' : '重新嵌入', disabled: reindexMutation.isPending, onClick: () => reindexMutation.mutate() }] : []),
                      ...(canDeprecate ? [{ type: 'divider' as const }, { key: 'deprecate', danger: true, icon: <Trash2 size={13} />, label: '废弃', onClick: () => setDeprecateOpen(true) }] : []),
                    ],
                  }}
                >
                  <Button variant="ghost" size="small">更多操作 ▾</Button>
                </Dropdown>
              </div>

            <div style={sectionStyle}>
              <div style={sectionTitleStyle}>正文</div>
              {detail.content ? (
                <div className="knowledge-markdown">
                  <ReactMarkdown>{detail.content}</ReactMarkdown>
                </div>
              ) : (
                <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-quaternary)' }}>暂无正文</div>
              )}
            </div>

            {detail.tags && detail.tags.length > 0 && (
              <div style={sectionStyle}>
                <div style={sectionTitleStyle}>
                  <Tag size={12} /> 标签
                </div>
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                  {detail.tags.map((tag) => (
                    <span
                      key={tag}
                      style={{
                        fontSize: 'var(--text-xs)',
                        color: 'var(--color-text-secondary)',
                        background: 'var(--color-bg)',
                        border: '1px solid var(--color-border-light)',
                        borderRadius: 9999,
                        padding: '2px 9px',
                      }}
                    >
                      {tag}
                    </span>
                  ))}
                </div>
              </div>
            )}

            <div style={sectionStyle}>
              <div style={sectionTitleStyle}>
                <GitBranch size={12} /> 关联关系
                <span style={{ fontWeight: 400, textTransform: 'none', letterSpacing: 0 }}>
                  ({relations.length})
                </span>
                {subgraph?.truncated && (
                  <span style={{ fontWeight: 400, color: 'var(--state-warning)', textTransform: 'none' }}>
                    仅展示部分
                  </span>
                )}
              </div>
              {subgraphQuery.isLoading ? (
                <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>加载关系中...</div>
              ) : relations.length === 0 ? (
                <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-quaternary)' }}>
                  暂无关联关系（孤立节点）
                </div>
              ) : (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                  {relations.map((rel) => {
                    const edgeCfg = edgeTypeConfig[rel.edgeType] ?? { color: 'var(--color-text-tertiary)', label: rel.edgeType };
                    const otherTypeCfg = rel.otherType
                      ? knowledgeTypeConfig[rel.otherType] ?? { color: 'var(--color-text-tertiary)', label: rel.otherType }
                      : null;
                    return (
                      <button
                        key={rel.key}
                        type="button"
                        onClick={() => onSelectNode?.(rel.otherId)}
                        disabled={!onSelectNode}
                        style={{
                          display: 'flex',
                          alignItems: 'center',
                          gap: 8,
                          width: '100%',
                          textAlign: 'left',
                          padding: '7px 9px',
                          background: 'var(--color-bg)',
                          border: '1px solid var(--color-border-light)',
                          borderRadius: 'var(--radius-sm)',
                          cursor: onSelectNode ? 'pointer' : 'default',
                          color: 'var(--color-text-primary)',
                          fontSize: 'var(--text-xs)',
                        }}
                      >
                        <span
                          style={{
                            display: 'inline-flex',
                            alignItems: 'center',
                            gap: 4,
                            color: edgeCfg.color,
                            fontWeight: 500,
                            flexShrink: 0,
                            minWidth: 62,
                          }}
                        >
                          {rel.outgoing ? <ArrowUpRight size={12} /> : <ArrowDownLeft size={12} />}
                          {rel.edgeType === 'supersedes' && !rel.outgoing ? '被替代' : edgeCfg.label}
                        </span>
                        <span style={{ flex: 1, minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                          {rel.otherTitle}
                        </span>
                        {otherTypeCfg && (
                          <span
                            style={{
                              flexShrink: 0,
                              fontSize: 'var(--text-xs)',
                              color: otherTypeCfg.color,
                              background: 'var(--color-bg-secondary)',
                              borderRadius: 4,
                              padding: '1px 6px',
                            }}
                          >
                            {otherTypeCfg.label}
                          </span>
                        )}
                      </button>
                    );
                  })}
                </div>
              )}
            </div>

            <div style={sectionStyle}>
              <div style={sectionTitleStyle}>
                <Database size={12} /> 属性
              </div>
              {propertyEntries.length === 0 ? (
                <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-quaternary)' }}>暂无属性</div>
              ) : (
                <div
                  style={{
                    border: '1px solid var(--color-border-light)',
                    borderRadius: 'var(--radius-sm)',
                    overflow: 'hidden',
                  }}
                >
                  {propertyEntries.map(([key, value], index) => (
                    <div
                      key={key}
                      style={{
                        display: 'grid',
                        gridTemplateColumns: '130px minmax(0, 1fr)',
                        gap: 8,
                        padding: '6px 10px',
                        fontSize: 'var(--text-xs)',
                        borderTop: index === 0 ? 'none' : '1px solid var(--color-divider)',
                      }}
                    >
                      <span title={key} style={{ color: 'var(--color-text-tertiary)', wordBreak: 'break-word' }}>
                        {propertyLabels[key] ?? key}
                      </span>
                      {Array.isArray(value) ? (
                        <span style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
                          {value.map((item, i) => (
                            <span key={i} style={{ fontSize: 'var(--text-xs)', padding: '1px 7px', borderRadius: 999, background: 'var(--color-bg)', border: '1px solid var(--color-border-light)', color: 'var(--color-text-secondary)' }}>
                              {typeof item === 'object' ? '复杂属性已省略' : typeof item === 'string' && isLikelyUuid(item) ? shortId(item, 12) : String(item)}
                            </span>
                          ))}
                        </span>
                      ) : <span style={{ color: 'var(--color-text-secondary)' }}>{renderPropertyValue(value, key)}</span>}
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div style={sectionStyle}>
              <div style={sectionTitleStyle}>证据</div>
              {evidenceList.length > 0 ? (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                  {evidenceList.map((ev, idx) => (
                    <div
                      key={`${String(ev.evidence_id ?? idx)}-${idx}`}
                      style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)', border: '1px solid var(--color-border-light)', borderRadius: 6, padding: '6px 8px' }}
                    >
                      <div>
                        <strong>{String(ev.kind ?? 'evidence')}</strong>
                        {' · '}
                        {String(ev.source_uri ?? '')}
                      </div>
                      <div style={{ whiteSpace: 'pre-wrap' }}>{String(ev.excerpt ?? '')}</div>
                      <div style={{ color: 'var(--color-text-quaternary)' }}>
                        {ev.observed_at ? formatDateTime(String(ev.observed_at)) : ''} {ev.session_id ? `· 会话 ${truncateId(String(ev.session_id), 8)}` : ''}
                      </div>
                    </div>
                  ))}
                </div>
              ) : (
                <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-quaternary)' }}>
                  {(() => {
                    const source = (detail.source ?? {}) as Record<string, unknown>;
                    const ref = source.source_ref ?? source.evidence_id;
                    return ref ? `引用：${String(ref)}` : '暂无证据摘要';
                  })()}
                </div>
              )}
            </div>

            <div style={sectionStyle}>
              <div style={sectionTitleStyle}>代码引用</div>
              {codeRefs.length === 0 ? (
                <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-quaternary)' }}>暂无代码引用</div>
              ) : (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                  {codeRefs.map((ref, idx) => {
                    const path = String(ref.file_path ?? '');
                    return (
                      <div key={`${path}-${idx}`} style={{ fontSize: 'var(--text-xs)', display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                        <code>{path}</code>
                        <span>{String(ref.symbol_kind ?? '')}</span>
                        {ref.qualified_name ? <span>{String(ref.qualified_name)}</span> : null}
                        {ref.line_start != null ? (
                          <span>L{String(ref.line_start)}-{String(ref.line_end ?? '?')}</span>
                        ) : null}
                        {path && (
                          <button
                            type="button"
                            style={{ border: 'none', background: 'transparent', color: 'var(--rr-accent)', cursor: 'pointer', fontSize: 'var(--text-xs)', padding: 0 }}
                            onClick={() => {
                              navigator.clipboard?.writeText(path).then(
                                () => message.success('代码路径已复制'),
                                () => message.warning('复制失败'),
                              );
                            }}
                          >
                            复制路径
                          </button>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
            </div>

            <div style={sectionStyle}>
              <div style={sectionTitleStyle}>
                历史版本
                <Link
                  to={`/projects/${projectId}/cognition/evolution`}
                  style={{ marginLeft: '8px', fontWeight: 400, textTransform: 'none', letterSpacing: 0, color: 'var(--rr-accent)' }}
                  onClick={onClose}
                >
                  查看历史
                </Link>
              </div>
              {revisionsQuery.isLoading ? (
                <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>加载版本...</div>
              ) : (revisionsQuery.data?.items ?? []).length === 0 ? (
                <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-quaternary)' }}>暂无历史版本</div>
              ) : (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                  {(revisionsQuery.data?.items ?? []).map((rev) => (
                    <div key={`${rev.version}-${rev.action}`} style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 'var(--text-xs)', flexWrap: 'wrap' }}>
                      <span>v{rev.version}</span>
                      <span>{rev.action}</span>
                      <span style={{ color: 'var(--color-text-tertiary)' }}>{rev.actor ?? '—'}</span>
                      <span style={{ color: 'var(--color-text-quaternary)' }}>{rev.created_at ? formatTimeAgo(rev.created_at) : '—'}</span>
                      <button
                        type="button"
                        style={{ border: 'none', background: 'transparent', color: 'var(--rr-accent)', cursor: 'pointer', fontSize: 'var(--text-xs)', padding: 0 }}
                        onClick={() => setSelectedRevision(rev.version)}
                      >
                        查看快照
                      </button>
                      {capabilities.canManage && (
                        <button
                          type="button"
                          style={{ border: 'none', background: 'transparent', color: 'var(--rr-accent)', cursor: 'pointer', fontSize: 'var(--text-xs)', padding: 0 }}
                          onClick={() => setRestoreTarget(rev.version)}
                        >
                          恢复到此版本
                        </button>
                      )}
                    </div>
                  ))}
                </div>
              )}
              {selectedRevision != null && (
                <div style={{ marginTop: 8, padding: '8px', border: '1px solid var(--color-border-light)', borderRadius: 6, fontSize: 'var(--text-xs)' }}>
                  <div style={{ fontWeight: 600, marginBottom: 4 }}>v{selectedRevision} 快照</div>
                  {snapshotQuery.isLoading ? (
                    <Spin size="small" />
                  ) : snapshotQuery.data ? (
                    <div style={{ whiteSpace: 'pre-wrap' }}>{snapshotQuery.data.content}</div>
                  ) : (
                    <div style={{ color: 'var(--color-text-quaternary)' }}>快照加载失败</div>
                  )}
                </div>
              )}
            </div>

            {sourceEntries.length > 0 && (
              <div style={sectionStyle}>
                <div style={sectionTitleStyle}>来源 / 溯源</div>
                <div
                  style={{
                    display: 'grid',
                    gridTemplateColumns: '110px minmax(0, 1fr)',
                    gap: '4px 8px',
                    fontSize: 'var(--text-xs)',
                    color: 'var(--color-text-secondary)',
                  }}
                >
                  {sourceEntries.map(([key, value]) => (
                    <div key={key} style={{ display: 'contents' }}>
                      <span style={{ color: 'var(--color-text-tertiary)' }}>
                        {propertyLabels[key] ?? key}
                      </span>
                      <span style={{ wordBreak: 'break-all' }}>{renderPropertyValue(value, key)}</span>
                    </div>
                  ))}
                </div>
              </div>
            )}

            <div style={sectionStyle}>
              <div style={sectionTitleStyle}>
                <Clock3 size={12} /> 变更历史
              </div>
              {auditQuery.isLoading ? (
                <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>加载历史...</div>
              ) : (auditQuery.data?.items ?? []).length === 0 ? (
                <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-quaternary)' }}>暂无变更记录</div>
              ) : (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                  {(auditQuery.data?.items ?? []).slice(0, 8).map((item) => {
                    const cfg = auditActionConfig[item.action] ?? { color: 'var(--color-text-tertiary)', label: item.action };
                    return (
                      <div
                        key={item.id}
                        style={{
                          display: 'flex',
                          alignItems: 'center',
                          gap: 8,
                          fontSize: 'var(--text-xs)',
                          padding: '4px 0',
                        }}
                      >
                        <span
                          style={{
                            width: 6,
                            height: 6,
                            borderRadius: '50%',
                            background: cfg.color,
                            flexShrink: 0,
                          }}
                        />
                        <span style={{ color: 'var(--color-text-primary)', fontWeight: 500 }}>{cfg.label}</span>
                        <span style={{ color: 'var(--color-text-tertiary)', flex: 1, minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                          {item.actor || '系统'}
                        </span>
                        <span style={{ color: 'var(--color-text-quaternary)', flexShrink: 0 }}>
                          {formatTimeAgo(item.created_at)}
                        </span>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          </div>
        )}
      </Drawer>

      <Modal
        title="恢复到此历史版本"
        open={restoreTarget != null}
        okText="确认恢复"
        cancelText="取消"
        confirmLoading={restoreMutation.isPending}
        onCancel={() => setRestoreTarget(null)}
        onOk={() => {
          if (restoreTarget != null) restoreMutation.mutate(restoreTarget);
        }}
      >
        <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)' }}>
          确认恢复到 v{restoreTarget}？恢复会生成一个新版本，且不改变当前节点的 status / freshness / quality。
        </div>
      </Modal>

      <Modal
        title="编辑知识候选"
        open={editOpen}
        okText="提交候选"
        cancelText="取消"
        confirmLoading={editMutation.isPending}
        onCancel={() => setEditOpen(false)}
        onOk={() => editMutation.mutate()}
        width={640}
      >
        <div style={{ display: 'grid', gap: 8 }}>
          <label style={{ display: 'grid', gap: 4, fontSize: 12 }}>
            标题
            <Input size="small" value={editTitle} onChange={(e) => setEditTitle(e.target.value)} />
          </label>
          <label style={{ display: 'grid', gap: 4, fontSize: 12 }}>
            正文
            <Input.TextArea rows={5} value={editContent} onChange={(e) => setEditContent(e.target.value)} />
          </label>
          <label style={{ display: 'grid', gap: 4, fontSize: 12 }}>
            属性 JSON
            <Input.TextArea rows={4} value={editProperties} onChange={(e) => setEditProperties(e.target.value)} />
          </label>
          <label style={{ display: 'grid', gap: 4, fontSize: 12 }}>
            标签（逗号分隔）
            <Input size="small" value={editTags} onChange={(e) => setEditTags(e.target.value)} />
          </label>
        </div>
      </Modal>

      <Modal
        title="添加知识关系候选"
        open={relationOpen}
        okText="提交候选"
        cancelText="取消"
        confirmLoading={relationMutation.isPending}
        onCancel={() => setRelationOpen(false)}
        onOk={() => {
          if (!relationTarget.trim()) {
            message.warning('请选择目标知识节点');
            return;
          }
          relationMutation.mutate();
        }}
      >
        <div style={{ display: 'grid', gap: 12 }}>
          <div className="rr-field">
            <label className="rr-field-label" htmlFor="relation-type">关系类型</label>
            <select id="relation-type" className="knowledge-select" value={relationType} onChange={(e) => setRelationType(e.target.value)}>
              {Object.entries(edgeTypeConfig).map(([key, cfg]) => <option key={key} value={key}>{cfg.label || key}</option>)}
            </select>
          </div>
          <div className="rr-field">
            <label className="rr-field-label" htmlFor="relation-target">目标节点</label>
            <Select
              id="relation-target"
              showSearch
              optionFilterProp="label"
              loading={relationOptionsQuery.isLoading}
              placeholder="按标题或类型搜索并选择目标节点"
              value={relationTarget || undefined}
              onChange={setRelationTarget}
              style={{ width: '100%' }}
              options={(relationOptionsQuery.data?.items ?? [])
                .filter((item) => (item.knowledge_id ?? item.id) !== nodeId)
                .map((item) => ({
                  value: item.knowledge_id ?? item.id ?? '',
                  label: `${knowledgeTypeConfig[item.knowledge_type]?.label ?? item.knowledge_type} · ${item.title || item.topic}`,
                }))}
              notFoundContent={relationOptionsQuery.isError ? '节点列表加载失败' : '没有匹配节点'}
            />
            {relationOptionsQuery.isError && <div className="rr-field-error">节点列表加载失败，请稍后重试。</div>}
            <div className="rr-field-help">无需手动输入节点 ID；列表来自当前项目知识资产。</div>
          </div>
        </div>
      </Modal>

      <Modal
        title="废弃知识"
        open={deprecateOpen}
        okText="确认废弃"
        cancelText="取消"
        okButtonProps={{ danger: true, loading: deprecateMutation.isPending }}
        onCancel={() => setDeprecateOpen(false)}
        onOk={() => {
          const reason = deprecateReason.trim();
          if (!reason) {
            message.warning('请填写废弃原因');
            return;
          }
          deprecateMutation.mutate(reason);
        }}
      >
        <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)', marginBottom: 8 }}>
          废弃后知识将归档并保留审计记录，不再参与检索与图谱默认视图：
        </div>
        <Input.TextArea
          rows={3}
          value={deprecateReason}
          onChange={(e) => setDeprecateReason(e.target.value)}
          placeholder="例如：内容已过期 / 被新版本替代 / 手动清理"
        />
      </Modal>
    </>
  );
}
