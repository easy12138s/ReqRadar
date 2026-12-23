import { useEffect, useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Drawer, Input, Modal, Spin, message } from 'antd';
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
  createKnowledgeReindex,
  deprecateKnowledge,
  getKnowledgeChangelog,
  getKnowledgeDetail,
  getKnowledgeSubgraph,
  verifyKnowledge,
} from '@/api/knowledge';
import type { KnowledgeEntry } from '@/types/knowledge';
import {
  auditActionConfig,
  edgeTypeConfig,
  freshnessConfig,
  knowledgeTypeConfig,
} from '@/constants/statusMappings';
import { formatConfidence, formatDateTime, formatTimeAgo, truncateId } from '@/utils/format';
import { invalidateProjectKnowledge } from '@/utils/knowledgeQuery';
import Button from '@/components/ui/Button';
import StatusTag from '@/components/ui/StatusTag';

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

function renderPropertyValue(value: unknown) {
  if (value === null || value === undefined || value === '') {
    return <span style={{ color: 'var(--color-text-quaternary)' }}>—</span>;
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
  const [deprecateOpen, setDeprecateOpen] = useState(false);
  const [deprecateReason, setDeprecateReason] = useState('');

  useEffect(() => {
    if (!open) {
      setDeprecateOpen(false);
      setDeprecateReason('');
    }
  }, [open]);

  const detailQuery = useQuery({
    queryKey: ['knowledge-detail', projectId, nodeId],
    queryFn: () => getKnowledgeDetail(projectId, nodeId!),
    enabled: open && !!nodeId,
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
    ? knowledgeTypeConfig[detail.knowledge_type] ?? { color: '#6B7280', label: detail.node_type ?? detail.knowledge_type }
    : null;
  const freshCfg = detail ? freshnessConfig[detail.freshness] ?? freshnessConfig.active : null;
  const canVerify = detail && (detail.freshness === 'active' || detail.freshness === 'stale');
  const canDeprecate = detail && detail.status !== 'archived' && !detail.is_deleted;

  const propertyEntries = useMemo(() => {
    const props = detail?.properties ?? {};
    return Object.entries(props).filter(([, value]) => value !== undefined && value !== null && value !== '');
  }, [detail]);

  const sourceEntries = useMemo(() => {
    const source = detail?.source ?? {};
    return Object.entries(source).filter(([, value]) => value !== undefined && value !== null && value !== '');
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
              <code style={{ fontSize: 11, color: 'var(--color-text-quaternary)', fontWeight: 400 }}>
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
                  color={typeCfg?.color ?? '#6B7280'}
                  bg={`${typeCfg?.color ?? '#6B7280'}1A`}
                  label={typeCfg?.label ?? detail.knowledge_type}
                  size="small"
                />
                <StatusTag
                  color={freshCfg?.color ?? '#16A34A'}
                  bg={freshCfg?.bg ?? 'rgba(22,163,74,0.1)'}
                  label={freshCfg?.label ?? detail.freshness}
                  size="small"
                />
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
            </div>

            <div style={{ display: 'flex', flexWrap: 'wrap', gap: '8px', marginBottom: '20px' }}>
                {canVerify && (
                  <Button
                    variant="accent"
                    size="small"
                    icon={<CheckCircle2 size={13} />}
                    disabled={verifyMutation.isPending}
                    onClick={() => verifyMutation.mutate()}
                  >
                    {verifyMutation.isPending ? '验证中...' : '人工验证'}
                  </Button>
                )}
                {onExpandNeighbors && (
                  <Button
                    variant="ghost"
                    size="small"
                    icon={<GitBranch size={13} />}
                    disabled={expanding}
                    onClick={() => void onExpandNeighbors(detail.knowledge_id)}
                  >
                    {expanding ? '展开中...' : '在图中展开邻居'}
                  </Button>
                )}
                <Button
                  variant="ghost"
                  size="small"
                  icon={<RefreshCw size={13} />}
                  disabled={reindexMutation.isPending}
                  onClick={() => reindexMutation.mutate()}
                >
                  {reindexMutation.isPending ? '提交中...' : '重新嵌入'}
                </Button>
                <Button
                  variant="ghost"
                  size="small"
                  icon={<Link2 size={13} />}
                  onClick={() => {
                    const url = `${window.location.origin}/app/v2/knowledge/${projectId}/entries?node=${detail.knowledge_id}`;
                    if (navigator.clipboard?.writeText) {
                      navigator.clipboard
                        .writeText(url)
                        .then(() => message.success('节点链接已复制'))
                        .catch(() => message.warning('复制失败，请手动复制浏览器地址'));
                    } else {
                      message.warning('当前环境不支持剪贴板，请手动复制浏览器地址');
                    }
                  }}
                >
                  复制链接
                </Button>
                {canDeprecate && (
                  <Button
                    variant="danger"
                    size="small"
                    icon={<Trash2 size={13} />}
                    onClick={() => setDeprecateOpen(true)}
                  >
                    废弃
                  </Button>
                )}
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
                    const edgeCfg = edgeTypeConfig[rel.edgeType] ?? { color: '#6B7280', label: rel.edgeType };
                    const otherTypeCfg = rel.otherType
                      ? knowledgeTypeConfig[rel.otherType] ?? { color: '#6B7280', label: rel.otherType }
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
                              fontSize: 10,
                              color: otherTypeCfg.color,
                              background: `${otherTypeCfg.color}14`,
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
                      <span className="mono" style={{ color: 'var(--color-text-tertiary)', wordBreak: 'break-all' }}>
                        {key}
                      </span>
                      <span style={{ color: 'var(--color-text-secondary)' }}>{renderPropertyValue(value)}</span>
                    </div>
                  ))}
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
                      <span className="mono" style={{ color: 'var(--color-text-tertiary)' }}>
                        {key}
                      </span>
                      <span style={{ wordBreak: 'break-all' }}>{renderPropertyValue(value)}</span>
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
                    const cfg = auditActionConfig[item.action] ?? { color: '#6B7280', label: item.action };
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
