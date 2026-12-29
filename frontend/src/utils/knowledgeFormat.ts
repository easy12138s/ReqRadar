import type { KnowledgeAuditItem } from '@/types/knowledge';
import { auditActionConfig, batchTypeConfig, edgeTypeConfig, knowledgeTypeConfig } from '@/constants/statusMappings';

export function getKnowledgeTypeLabel(type?: string | null): string {
  if (!type) return '知识';
  return knowledgeTypeConfig[type as keyof typeof knowledgeTypeConfig]?.label ?? type;
}

export function getKnowledgeTypeColor(type?: string | null): string {
  if (!type) return 'var(--color-text-secondary)';
  return knowledgeTypeConfig[type as keyof typeof knowledgeTypeConfig]?.color ?? 'var(--color-text-secondary)';
}

export function getEdgeTypeLabel(type: string): string {
  return edgeTypeConfig[type]?.label ?? type;
}

export function getEdgeTypeColor(type: string): string {
  return edgeTypeConfig[type]?.color ?? 'var(--color-text-tertiary)';
}

export function getBatchTypeLabel(type?: string | null): string {
  if (!type) return '知识批次';
  return batchTypeConfig[type]?.label ?? type;
}

export function getAuditActionLabel(action?: string | null): string {
  if (!action) return '变更';
  return auditActionConfig[action]?.label ?? action;
}

export function auditItemSummary(item: KnowledgeAuditItem): string {
  const detail = item.detail ?? {};
  const title = typeof detail.title === 'string' ? detail.title : '';
  const nodeType = item.node_type || (typeof detail.node_type === 'string' ? detail.node_type : '');
  const batchType = typeof detail.batch_type === 'string' ? detail.batch_type : '';
  const reason = item.reason || (typeof detail.reason === 'string' ? detail.reason : '');
  const reviewComment = typeof detail.review_comment === 'string' ? detail.review_comment : '';
  switch (item.action) {
    case 'write':
      return title ? `${getKnowledgeTypeLabel(nodeType)}「${title}」` : getKnowledgeTypeLabel(nodeType);
    case 'submit':
      return `${getBatchTypeLabel(batchType)} · ${String(detail.summary ?? `${detail.item_count ?? 0} 项`)}`;
    case 'approve':
      return `${getBatchTypeLabel(batchType)} 审批通过${detail.item_count ? ` · ${String(detail.item_count)} 项` : ''}`;
    case 'reject':
      return `${getBatchTypeLabel(batchType)} 已拒绝${reviewComment ? ` · ${reviewComment}` : ''}`;
    case 'verify':
      return `${getKnowledgeTypeLabel(nodeType)} 人工验证通过`;
    case 'archive':
      return `${getKnowledgeTypeLabel(nodeType)} 归档${reason ? ` · ${reason}` : ''}`;
    case 'supersede':
      return `${getKnowledgeTypeLabel(nodeType)} 标记为已替代`;
    case 'update':
      if (detail.trigger === 'reindex') return '向量重新生成';
      return title ? `更新「${title}」` : '更新知识节点';
    case 'archive_project':
      return `项目知识归档${reason ? ` · ${reason}` : ''}`;
    default:
      return title || batchType || nodeType || '知识变更';
  }
}

export function formatScore(value?: number | null, digits = 3): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '-';
  return Number(value).toFixed(digits);
}
