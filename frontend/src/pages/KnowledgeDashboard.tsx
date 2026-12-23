import { useState, useMemo } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { Spin, Empty, message, Modal, Input } from 'antd';
import { Search, Sparkles, CheckCircle2, XCircle, ShieldCheck } from 'lucide-react';
import {
  getProjectKnowledge,
  rebuildProjectKnowledge,
  getPendingKnowledge,
  approveKnowledgeBatch,
  rejectKnowledgeBatch,
  processKnowledgeBatches,
  verifyKnowledge,
  type PendingKnowledgeBatch,
} from '@/api/knowledge';
import { knowledgeTypeConfig, freshnessConfig } from '@/constants/statusMappings';
import type { KnowledgeType, FreshnessStatus, KnowledgeEntry } from '@/types';
import { formatTimeAgo, formatConfidence } from '@/utils/format';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';

/* ===================== 辅助函数 ===================== */

/**
 * 将 #RRGGBB 颜色附加 10% 透明度，生成类型徽章的浅色背景
 * knowledgeTypeConfig 仅提供 color，背景需据此派生以保持色调一致
 */
function tintBackground(color: string): string {
  return `${color}1A`;
}

/** 截取内容摘要，最长 120 字符 */
function summarizeContent(content: string): string {
  if (!content) return '';
  return content.length > 120 ? `${content.slice(0, 120)}...` : content;
}

function extractErrorMessage(err: unknown, fallback: string): string {
  const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  if (typeof detail === 'string') return detail;
  if (detail && typeof detail === 'object' && 'error' in detail) {
    const inner = (detail as { error?: { message?: string } }).error;
    if (inner?.message) return inner.message;
  }
  return fallback;
}

/* ===================== 统计药丸 ===================== */

interface StatPillProps {
  label: string;
  count: number;
  dotColor: string;
  suffix?: string;
}

function StatPill({ label, count, dotColor, suffix }: StatPillProps) {
  return (
    <span
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        gap: '6px',
        fontSize: 'var(--text-xs)',
        color: 'var(--color-text-secondary)',
        padding: '4px 10px',
        background: 'var(--color-surface)',
        border: '1px solid var(--color-border-light)',
        borderRadius: '9999px',
        whiteSpace: 'nowrap',
        lineHeight: 1.5,
      }}
    >
      <span
        style={{
          width: 6,
          height: 6,
          borderRadius: '50%',
          background: dotColor,
          flexShrink: 0,
        }}
      />
      {label} {count}{suffix}
    </span>
  );
}

/* ===================== 知识卡片 ===================== */

function KnowledgeCard({
  entry,
  onVerify,
  verifying,
}: {
  entry: KnowledgeEntry;
  onVerify?: (entry: KnowledgeEntry) => void;
  verifying?: boolean;
}) {
  const typeCfg = knowledgeTypeConfig[entry.knowledge_type] ?? {
    color: '#6B7280',
    label: entry.node_type ?? entry.knowledge_type ?? '知识',
  };
  const freshCfg = freshnessConfig[entry.freshness] ?? freshnessConfig.active;
  const confidencePct = Math.round(entry.confidence * 100);
  const canVerify = entry.freshness === 'active' || entry.freshness === 'stale';

  return (
    <div
      style={{
        background: 'var(--color-surface)',
        border: '1px solid var(--color-border)',
        borderRadius: 'var(--radius-lg)',
        padding: '16px',
        display: 'flex',
        flexDirection: 'column',
        gap: '10px',
        transition: 'border-color var(--transition-fast), box-shadow var(--transition-fast)',
      }}
    >
      {/* 类型徽章 + 新鲜度指示器 */}
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
        <span
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            fontSize: 'var(--text-xs)',
            fontWeight: 'var(--weight-medium)',
            padding: '2px 8px',
            borderRadius: 'var(--radius-xs)',
            color: typeCfg.color,
            background: tintBackground(typeCfg.color),
            whiteSpace: 'nowrap',
            lineHeight: 1.6,
          }}
        >
          {typeCfg.label}
        </span>
        <span
          title={freshCfg.label}
          style={{
            width: 8,
            height: 8,
            borderRadius: '50%',
            background: freshCfg.color,
            flexShrink: 0,
          }}
        />
      </div>

      {/* 标题 + 内容摘要 */}
      <div>
        <h3
          style={{
            fontSize: 'var(--text-sm)',
            fontWeight: 'var(--weight-medium)',
            color: 'var(--color-text-primary)',
            margin: '0 0 6px 0',
            lineHeight: 'var(--leading-snug)',
          }}
        >
          {entry.topic}
        </h3>
        <p
          style={{
            fontSize: 'var(--text-xs)',
            color: 'var(--color-text-tertiary)',
            margin: 0,
            lineHeight: 'var(--leading-relaxed)',
            overflow: 'hidden',
            display: '-webkit-box',
            WebkitLineClamp: 2,
            WebkitBoxOrient: 'vertical',
          }}
        >
          {summarizeContent(entry.content)}
        </p>
      </div>

      {/* 置信度进度条 + 更新时间 */}
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginTop: 'auto' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
          <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-quaternary)', whiteSpace: 'nowrap' }}>
            置信度 {formatConfidence(entry.confidence)}
          </span>
          <div
            style={{
              width: 48,
              height: 4,
              background: 'var(--color-bg-tertiary)',
              borderRadius: 2,
              overflow: 'hidden',
              flexShrink: 0,
            }}
          >
            <div
              style={{
                height: '100%',
                width: `${confidencePct}%`,
                background: freshCfg.color,
                borderRadius: 2,
                transition: 'width var(--transition-normal)',
              }}
            />
          </div>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
          {onVerify && canVerify && (
            <Button
              variant="ghost"
              size="small"
              disabled={verifying}
              onClick={() => onVerify(entry)}
            >
              {verifying ? '验证中...' : '验证'}
            </Button>
          )}
          <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-quaternary)', whiteSpace: 'nowrap' }}>
            {formatTimeAgo(entry.updated_at)}
          </span>
        </div>
      </div>
    </div>
  );
}

/* ===================== 待审批批次卡片 ===================== */

function PendingBatchCard({
  batch,
  busy,
  onApprove,
  onReject,
  onAuto,
}: {
  batch: PendingKnowledgeBatch;
  busy: boolean;
  onApprove: (batch: PendingKnowledgeBatch) => void;
  onReject: (batch: PendingKnowledgeBatch) => void;
  onAuto: (batch: PendingKnowledgeBatch) => void;
}) {
  const conflict = batch.conflict;
  const duplicates = batch.duplicates;
  const items = batch.items ?? [];
  return (
    <div
      style={{
        background: 'var(--color-surface)',
        border: '1px solid var(--color-border)',
        borderRadius: 'var(--radius-lg)',
        padding: '16px',
        display: 'flex',
        flexDirection: 'column',
        gap: '10px',
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '12px' }}>
        <div style={{ minWidth: 0 }}>
          <div style={{ fontSize: 'var(--text-sm)', fontWeight: 500, color: 'var(--color-text-primary)' }}>
            {batch.title || '知识候选批次'}
          </div>
          <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)', marginTop: 4 }}>
            {batch.batch_type} · {(batch.entity_types ?? []).join(' / ') || '-'} · {batch.item_count ?? items.length} 项
            {batch.submitted_by ? ` · 提交人 ${batch.submitted_by}` : ''}
          </div>
        </div>
        <div style={{ display: 'flex', gap: '6px', flexWrap: 'wrap', justifyContent: 'flex-end' }}>
          {conflict?.has_conflict && (
            <span
              style={{
                fontSize: 'var(--text-xs)',
                padding: '2px 8px',
                borderRadius: 9999,
                background: 'rgba(202,138,4,0.12)',
                color: 'var(--state-warning)',
                whiteSpace: 'nowrap',
              }}
            >
              冲突 {conflict.conflicting_count}
            </span>
          )}
          {duplicates?.exact_content_pending && (
            <span
              style={{
                fontSize: 'var(--text-xs)',
                padding: '2px 8px',
                borderRadius: 9999,
                background: 'rgba(220,38,38,0.10)',
                color: 'var(--state-error)',
                whiteSpace: 'nowrap',
              }}
            >
              重复内容
            </span>
          )}
          {duplicates?.same_title_approved && (
            <span
              style={{
                fontSize: 'var(--text-xs)',
                padding: '2px 8px',
                borderRadius: 9999,
                background: 'rgba(202,138,4,0.12)',
                color: 'var(--state-warning)',
                whiteSpace: 'nowrap',
              }}
            >
              同名已入库
            </span>
          )}
        </div>
      </div>
      {batch.summary && (
        <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)', lineHeight: 1.6 }}>
          {batch.summary}
        </div>
      )}
      {items.length > 0 && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
          {items.slice(0, 3).map((item) => (
            <div key={item.id} style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>
              [{item.action}] {item.entity_type}: {String(item.payload?.title ?? item.payload?.node_id ?? '')}
            </div>
          ))}
          {items.length > 3 && (
            <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-quaternary)' }}>
              还有 {items.length - 3} 项...
            </div>
          )}
        </div>
      )}
      <div style={{ display: 'flex', gap: '8px', justifyContent: 'flex-end', marginTop: 'auto' }}>
        <Button variant="ghost" size="small" disabled={busy} onClick={() => onAuto(batch)}>
          自动判定
        </Button>
        <Button variant="ghost" size="small" disabled={busy} onClick={() => onReject(batch)}>
          拒绝
        </Button>
        <Button variant="accent" size="small" disabled={busy} onClick={() => onApprove(batch)}>
          通过
        </Button>
      </div>
    </div>
  );
}

/* ===================== 主组件 ===================== */

/**
 * 知识库浏览页
 * 路由：/knowledge/:projectId
 * 展示项目知识条目，支持按类型/新鲜度/关键词在客户端过滤
 */
export default function KnowledgeDashboard() {
  const { projectId: projectIdParam } = useParams<{ projectId: string }>();
  // 路由 /knowledge/:projectId；当参数缺失时兜底使用 "default"
  const projectId = projectIdParam ?? 'default';
  const navigate = useNavigate();

  const queryClient = useQueryClient();
  const [view, setView] = useState<'browse' | 'pending'>('browse');
  const [search, setSearch] = useState('');
  const [typeFilter, setTypeFilter] = useState<KnowledgeType | ''>('');
  const [freshFilter, setFreshFilter] = useState<FreshnessStatus | ''>('');
  const [rejectTarget, setRejectTarget] = useState<PendingKnowledgeBatch | null>(null);
  const [rejectReason, setRejectReason] = useState('');
  const [verifyingId, setVerifyingId] = useState<string | null>(null);

  const { data, isLoading } = useQuery({
    queryKey: ['knowledge', projectId],
    queryFn: () => getProjectKnowledge(projectId),
  });

  const rebuildMutation = useMutation({
    mutationFn: () => rebuildProjectKnowledge(projectId),
    onSuccess: (res) => {
      message.success(
        res.pending
          ? `知识候选已提交审批：${res.pending} 条（批次 ${res.batch_id ?? '-'}）`
          : `知识库重建完成：新增 ${res.created} 条（当前共 ${res.total} 条）`,
      );
      void queryClient.invalidateQueries({ queryKey: ['knowledge', projectId] });
      void queryClient.invalidateQueries({ queryKey: ['knowledge-pending', projectId] });
      void queryClient.invalidateQueries({ queryKey: ['projects'] });
    },
    onError: (err: unknown) => {
      message.error(extractErrorMessage(err, '知识库重建失败，请稍后重试'));
    },
  });

  const pendingQuery = useQuery({
    queryKey: ['knowledge-pending', projectId],
    queryFn: () => getPendingKnowledge(projectId, { limit: 50 }),
  });
  const pendingBatches = pendingQuery.data?.batches ?? [];
  const pendingSummary = pendingQuery.data?.summary ?? {};

  const invalidateKnowledge = () => {
    void queryClient.invalidateQueries({ queryKey: ['knowledge', projectId] });
    void queryClient.invalidateQueries({ queryKey: ['knowledge-pending', projectId] });
  };

  const approveMutation = useMutation({
    mutationFn: (batch: PendingKnowledgeBatch) =>
      approveKnowledgeBatch(projectId, batch.batch_id),
    onSuccess: () => {
      message.success('已审批通过并写入知识库');
      invalidateKnowledge();
    },
    onError: (err: unknown) => {
      message.error(extractErrorMessage(err, '审批失败，请稍后重试'));
    },
  });

  const rejectMutation = useMutation({
    mutationFn: (payload: { batchId: string; reason: string }) =>
      rejectKnowledgeBatch(projectId, payload.batchId, payload.reason),
    onSuccess: () => {
      message.success('已拒绝该知识候选');
      setRejectTarget(null);
      setRejectReason('');
      invalidateKnowledge();
    },
    onError: (err: unknown) => {
      message.error(extractErrorMessage(err, '拒绝失败，请稍后重试'));
    },
  });

  const autoMutation = useMutation({
    mutationFn: (batch: PendingKnowledgeBatch) =>
      processKnowledgeBatches(projectId, { action: 'auto', batch_ids: [batch.batch_id] }),
    onSuccess: (res) => {
      const first = (res.items as Array<Record<string, unknown>> | undefined)?.[0] ?? {};
      if (first.status === 'error') {
        message.error(String(first.error ?? '自动判定被拒绝，请人工审批'));
        invalidateKnowledge();
        return;
      }
      const decision = String(first.decision ?? '');
      message.success(
        decision === 'needs_human_review'
          ? '自动判定发现冲突，仍保留在待审队列'
          : decision === 'auto_approved'
            ? '自动判定通过并已入库'
            : '自动判定已完成',
      );
      invalidateKnowledge();
    },
    onError: (err: unknown) => {
      message.error(extractErrorMessage(err, '自动判定失败，请稍后重试'));
    },
  });

  const processAllMutation = useMutation({
    mutationFn: (action: 'approve' | 'reject') =>
      processKnowledgeBatches(projectId, {
        action,
        batch_ids: pendingBatches.map((b) => b.batch_id),
        review_comment: action === 'reject' ? '批量拒绝' : undefined,
      }),
    onSuccess: (res, action) => {
      const items = (res.items as Array<Record<string, unknown>> | undefined) ?? [];
      const errors = items.filter((item) => item.status === 'error');
      if (errors.length > 0) {
        message.warning(
          `${action === 'approve' ? '批量通过' : '批量拒绝'}完成，${errors.length} 个批次失败：${String(errors[0].error ?? '')}`,
        );
      } else {
        message.success(action === 'approve' ? '已批量通过当前队列' : '已批量拒绝当前队列');
      }
      invalidateKnowledge();
    },
    onError: (err: unknown) => {
      message.error(extractErrorMessage(err, '批量处理失败，请稍后重试'));
    },
  });

  const verifyMutation = useMutation({
    mutationFn: (entry: KnowledgeEntry) => verifyKnowledge(projectId, entry.knowledge_id),
    onSuccess: () => {
      message.success('人工验证成功，置信度已提升');
      invalidateKnowledge();
    },
    onError: (err: unknown) => {
      message.error(extractErrorMessage(err, '验证失败，请稍后重试'));
    },
    onSettled: () => setVerifyingId(null),
  });

  const allItems = data?.items ?? [];

  // 客户端过滤：类型 + 新鲜度 + 关键词（匹配 topic 与 content）
  const filteredItems = useMemo(() => {
    const keyword = search.trim().toLowerCase();
    return allItems.filter((entry) => {
      if (typeFilter && entry.knowledge_type !== typeFilter) return false;
      if (freshFilter && entry.freshness !== freshFilter) return false;
      if (keyword) {
        const haystack = `${entry.topic} ${entry.content}`.toLowerCase();
        if (!haystack.includes(keyword)) return false;
      }
      return true;
    });
  }, [allItems, search, typeFilter, freshFilter]);

  // 统计基于全量数据，避免过滤后计数失真
  const stats = useMemo(() => {
    const countBy = (f: FreshnessStatus) => allItems.filter((e) => e.freshness === f).length;
    return {
      total: allItems.length,
      active: countBy('active'),
      superseded: countBy('superseded'),
      deprecated: countBy('deprecated'),
      stale: countBy('stale'),
      conflicted: countBy('conflicted'),
    };
  }, [allItems]);

  if (isLoading) {
    return (
      <div style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', height: '400px' }}>
        <Spin size="large" />
      </div>
    );
  }

  const reviewableCount = stats.stale + stats.conflicted;
  const handleReview = () => {
    setTypeFilter('');
    setFreshFilter('stale');
  };

  return (
    <div>
      <PageHeader
        title="知识库"
        subtitle={`项目 ${projectId}`}
        actions={
          <>
            <Button
              variant="ghost"
              size="small"
              onClick={() => navigate(`/knowledge/${projectId}/manage`)}
            >
              知识管理
            </Button>
            <Button
              variant="accent"
              size="small"
              icon={<Sparkles size={14} />}
              disabled={rebuildMutation.isPending}
              onClick={() => rebuildMutation.mutate()}
            >
              {rebuildMutation.isPending ? '重建中...' : 'AI 重建'}
            </Button>
          </>
        }
      />

      {/* 视图切换 */}
      <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginBottom: '16px' }}>
        <Button
          variant={view === 'browse' ? 'accent' : 'ghost'}
          size="small"
          onClick={() => setView('browse')}
        >
          知识条目
        </Button>
        <Button
          variant={view === 'pending' ? 'accent' : 'ghost'}
          size="small"
          onClick={() => setView('pending')}
        >
          待审队列{pendingBatches.length > 0 ? ` (${pendingBatches.length})` : ''}
        </Button>
      </div>

      {view === 'browse' ? (
        <>
          {/* 统计药丸栏 */}
          <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap', marginBottom: '16px' }}>
            <StatPill label="共" count={stats.total} dotColor="var(--color-text-secondary)" suffix=" 条" />
            <StatPill label="活跃" count={stats.active} dotColor={freshnessConfig.active.color} />
            <StatPill label="已替代" count={stats.superseded} dotColor={freshnessConfig.superseded.color} />
            <StatPill label="已废弃" count={stats.deprecated} dotColor={freshnessConfig.deprecated.color} />
            <StatPill label="过期" count={stats.stale} dotColor={freshnessConfig.stale.color} />
            <StatPill label="冲突" count={stats.conflicted} dotColor={freshnessConfig.conflicted.color} />
          </div>

          {/* 过滤栏 */}
          <div style={filterBarStyle}>
            <div style={{ display: 'flex', alignItems: 'center', gap: '12px' }}>
              <div style={{ position: 'relative', flex: 1, minWidth: 0 }}>
                <Search
                  size={16}
                  style={{
                    position: 'absolute',
                    left: '10px',
                    top: '50%',
                    transform: 'translateY(-50%)',
                    color: 'var(--color-text-tertiary)',
                    pointerEvents: 'none',
                  }}
                />
                <input
                  type="text"
                  placeholder="搜索知识条目..."
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                  style={searchInputStyle}
                  onFocus={(e) => { e.currentTarget.style.borderColor = 'var(--rr-accent)'; }}
                  onBlur={(e) => { e.currentTarget.style.borderColor = 'var(--color-border)'; }}
                />
              </div>
              <select
                value={typeFilter}
                onChange={(e) => setTypeFilter(e.target.value as KnowledgeType | '')}
                style={filterSelectStyle}
              >
                <option value="">全部类型</option>
                {(Object.entries(knowledgeTypeConfig) as [KnowledgeType, { color: string; label: string }][]).map(([key, cfg]) => (
                  <option key={key} value={key}>{cfg.label}</option>
                ))}
              </select>
              <select
                value={freshFilter}
                onChange={(e) => setFreshFilter(e.target.value as FreshnessStatus | '')}
                style={filterSelectStyle}
              >
                <option value="">全部状态</option>
                {(Object.entries(freshnessConfig) as [FreshnessStatus, { color: string; label: string }][]).map(([key, cfg]) => (
                  <option key={key} value={key}>{cfg.label}</option>
                ))}
              </select>
            </div>
          </div>

          {/* 知识卡片网格（2 列） */}
          {filteredItems.length === 0 ? (
            <div style={emptyBoxStyle}>
              <Empty description="暂无知识条目" />
            </div>
          ) : (
            <div style={entryGridStyle}>
              {filteredItems.map((entry) => (
                <KnowledgeCard
                  key={entry.knowledge_id}
                  entry={entry}
                  verifying={verifyingId === entry.knowledge_id}
                  onVerify={(item) => {
                    setVerifyingId(item.knowledge_id);
                    verifyMutation.mutate(item);
                  }}
                />
              ))}
            </div>
          )}

          {/* AI 建议条 */}
          <div style={aiSuggestionStyle}>
            <Sparkles size={16} style={{ color: 'var(--rr-accent)', flexShrink: 0 }} />
            <span style={{ flex: 1, minWidth: 0 }}>
              {reviewableCount > 0
                ? `AI 建议: 发现 ${reviewableCount} 条知识条目已过期或存在冲突，建议审查更新`
                : 'AI 建议: 知识库状态良好，无过期或冲突条目'}
            </span>
            {reviewableCount > 0 && (
              <Button variant="ghost" size="small" onClick={handleReview}>
                批量审查
              </Button>
            )}
          </div>
        </>
      ) : (
        <div>
          <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap', marginBottom: '16px' }}>
            <StatPill label="待审批次" count={pendingBatches.length} dotColor="var(--state-warning)" />
            <StatPill
              label="存在冲突"
              count={Number(pendingSummary.conflict_pending ?? 0)}
              dotColor={freshnessConfig.conflicted.color}
            />
            <StatPill
              label="重复候选组"
              count={Number(pendingSummary.duplicate_groups ?? 0)}
              dotColor="var(--state-warning)"
            />
            <StatPill
              label="同名已入库"
              count={Number(pendingSummary.same_title_approved_batches ?? 0)}
              dotColor="var(--color-text-tertiary)"
            />
          </div>
          {pendingBatches.length > 0 && (
            <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap', marginBottom: '16px' }}>
              <Button
                variant="ghost"
                size="small"
                icon={<CheckCircle2 size={14} />}
                disabled={processAllMutation.isPending}
                onClick={() => processAllMutation.mutate('approve')}
              >
                全部通过
              </Button>
              <Button
                variant="ghost"
                size="small"
                icon={<XCircle size={14} />}
                disabled={processAllMutation.isPending}
                onClick={() => processAllMutation.mutate('reject')}
              >
                全部拒绝
              </Button>
            </div>
          )}
          {pendingQuery.isLoading ? (
            <div style={{ display: 'flex', justifyContent: 'center', padding: '48px 0' }}>
              <Spin />
            </div>
          ) : pendingBatches.length === 0 ? (
            <div style={emptyBoxStyle}>
              <Empty description="暂无待审知识候选" />
            </div>
          ) : (
            <div style={entryGridStyle}>
              {pendingBatches.map((batch) => (
                <PendingBatchCard
                  key={batch.batch_id}
                  batch={batch}
                  busy={
                    approveMutation.isPending ||
                    rejectMutation.isPending ||
                    autoMutation.isPending ||
                    processAllMutation.isPending
                  }
                  onApprove={(item) => approveMutation.mutate(item)}
                  onReject={(item) => {
                    setRejectTarget(item);
                    setRejectReason('');
                  }}
                  onAuto={(item) => autoMutation.mutate(item)}
                />
              ))}
            </div>
          )}
          <div style={aiSuggestionStyle}>
            <ShieldCheck size={16} style={{ color: 'var(--rr-accent)', flexShrink: 0 }} />
            <span style={{ flex: 1, minWidth: 0 }}>
              分析来源候选默认进入人工审批；冲突项不会静默覆盖已有知识，确认替代请使用 supersedes 关系。
            </span>
          </div>
        </div>
      )}

      <Modal
        title="拒绝知识候选"
        open={rejectTarget !== null}
        okText="确认拒绝"
        cancelText="取消"
        confirmLoading={rejectMutation.isPending}
        onCancel={() => {
          setRejectTarget(null);
          setRejectReason('');
        }}
        onOk={() => {
          if (!rejectTarget) return;
          const reason = rejectReason.trim();
          if (!reason) {
            message.warning('请填写拒绝原因');
            return;
          }
          rejectMutation.mutate({ batchId: rejectTarget.batch_id, reason });
        }}
      >
        <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)', marginBottom: '8px' }}>
          拒绝原因会写入审计记录与 review_comment：
        </div>
        <Input.TextArea
          rows={3}
          value={rejectReason}
          onChange={(e) => setRejectReason(e.target.value)}
          placeholder="例如：证据不足 / 与已有知识冲突 / 内容重复"
        />
      </Modal>
    </div>
  );
}

/* ===================== 共享样式 ===================== */

const filterBarStyle = {
  background: 'var(--color-surface)',
  border: '1px solid var(--color-border)',
  borderRadius: 'var(--radius-lg)',
  padding: '16px',
  marginBottom: '20px',
} as const;

const searchInputStyle = {
  width: '100%',
  height: '36px',
  padding: '0 12px 0 34px',
  fontSize: 'var(--text-sm)',
  fontFamily: 'inherit',
  background: 'var(--color-bg)',
  border: '1px solid var(--color-border)',
  borderRadius: 'var(--radius-md)',
  outline: 'none',
  color: 'var(--color-text-primary)',
  boxSizing: 'border-box',
  transition: 'border-color var(--transition-fast)',
} as const;

const filterSelectStyle = {
  height: '32px',
  padding: '0 28px 0 10px',
  fontSize: 'var(--text-xs)',
  fontFamily: 'inherit',
  background: 'var(--color-bg)',
  border: '1px solid var(--color-border)',
  borderRadius: 'var(--radius-sm)',
  outline: 'none',
  color: 'var(--color-text-primary)',
  cursor: 'pointer',
  appearance: 'none',
  flexShrink: 0,
} as const;

const entryGridStyle = {
  display: 'grid',
  gridTemplateColumns: 'repeat(2, 1fr)',
  gap: '16px',
  marginBottom: '20px',
} as const;

const emptyBoxStyle = {
  background: 'var(--color-surface)',
  border: '1px solid var(--color-border)',
  borderRadius: 'var(--radius-lg)',
  padding: '48px 0',
  marginBottom: '20px',
} as const;

const aiSuggestionStyle = {
  background: 'var(--color-surface)',
  border: '1px dashed var(--color-border)',
  borderRadius: 'var(--radius-lg)',
  padding: '14px 18px',
  display: 'flex',
  alignItems: 'center',
  gap: '10px',
  fontSize: 'var(--text-sm)',
  color: 'var(--color-text-secondary)',
} as const;
