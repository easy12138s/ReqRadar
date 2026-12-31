import { useState } from 'react';
import { useParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { message } from 'antd';
import { Clock3, RotateCcw } from 'lucide-react';
import { getCheckpoints, restoreCheckpoint } from '@/api/checkpoints';
import { getSession } from '@/api/sessions';
import { checkpointTypeConfig } from '@/constants/statusMappings';
import type { CheckpointRecord } from '@/types';
import { formatDateTime, sanitizeDisplayText, summarizeValue } from '@/utils/format';
import { extractErrorMessage } from '@/utils/errors';
import { usePermission } from '@/hooks/usePermission';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';
import StatusBadge from '@/components/ui/StatusBadge';
import ConfirmDialog from '@/components/ui/ConfirmDialog';
import EmptyState from '@/components/ui/EmptyState';
import ErrorState from '@/components/ui/ErrorState';
import Skeleton from '@/components/ui/Skeleton';
import JsonViewer from '@/components/ui/JsonViewer';
import SessionViewTabs from '@/components/analysis/SessionViewTabs';
import AnalysisContextBar from '@/components/analysis/AnalysisContextBar';
import { useAnalysisScope } from '@/context/AnalysisContext';
import { analysisPaths } from '@/utils/analysisContext';

const stateKeyLabels: Record<string, string> = {
  current_step: '当前步骤',
  total_steps: '总步骤数',
  evidence_count: '证据数量',
  dimension_status: '维度状态',
  context_usage: '上下文使用',
  completed_step: '已完成步骤',
};

export default function CheckpointsPage() {
  const { sessionId = '' } = useParams<{ sessionId: string }>();
  const scope = useAnalysisScope();
  const paths = analysisPaths(scope);
  const queryClient = useQueryClient();
  const [restoreTarget, setRestoreTarget] = useState<CheckpointRecord | null>(null);
  const sessionQuery = useQuery({ queryKey: ['session', sessionId], queryFn: () => getSession(sessionId), enabled: !!sessionId, staleTime: 30_000 });
  const perm = usePermission(sessionQuery.data?.project_id);
  const checkpointsQuery = useQuery({ queryKey: ['checkpoints', sessionId], queryFn: () => getCheckpoints(sessionId), enabled: !!sessionId, retry: false });

  const restoreMutation = useMutation({
    mutationFn: (version: number) => restoreCheckpoint(sessionId, version),
    onSuccess: (res, version) => {
      message.success(res.message || `已恢复到检查点 v${version}`);
      setRestoreTarget(null);
      void queryClient.invalidateQueries({ queryKey: ['checkpoints', sessionId] });
      void queryClient.invalidateQueries({ queryKey: ['session', sessionId] });
      void queryClient.invalidateQueries({ queryKey: ['session-dimensions', sessionId] });
      void queryClient.invalidateQueries({ queryKey: ['session-events', sessionId] });
    },
    onError: (err) => message.error(extractErrorMessage(err, '恢复检查点失败，请稍后重试')),
  });

  const sorted = [...(checkpointsQuery.data?.items ?? [])].sort((a, b) => b.version - a.version);
  const latestVersion = sorted[0]?.version;
  const sessionTitle = sanitizeDisplayText(sessionQuery.data?.requirement_text);

  return (
    <div className="rr-page rr-page--workspace">
      <PageHeader
        title="检查点历史"
        subtitle={sessionTitle ? `会话：${sessionTitle.slice(0, 60)}` : undefined}
        back
        backTo={paths.detail(sessionId)}
        backLabel="返回分析详情"
        actions={<StatusBadge label={`${sorted.length} 个检查点`} tone="neutral" />}
      />

      <AnalysisContextBar />
      <SessionViewTabs sessionId={sessionId} active="checkpoints" />

      {checkpointsQuery.isLoading ? (
        <div className="rr-panel"><Skeleton rows={6} /></div>
      ) : checkpointsQuery.isError ? (
        <div className="rr-panel"><ErrorState title="检查点加载失败" description="暂时无法获取检查点历史，请稍后重试。" onRetry={() => void checkpointsQuery.refetch()} /></div>
      ) : sorted.length === 0 ? (
        <div className="rr-panel"><EmptyState icon={<Clock3 size={22} />} title="暂无检查点" description="会话运行过程中完成步骤或触发快照后，这里会出现可恢复的历史版本。" /></div>
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          {sorted.map((cp) => {
            const cfg = checkpointTypeConfig[cp.checkpoint_type] ?? { color: 'var(--color-text-secondary)', label: cp.checkpoint_type };
            const isLatest = cp.version === latestVersion;
            const summary = cp.state_summary ?? {};
            const entries = Object.entries(summary);
            const compactEntries = entries.filter(([k]) => typeof summary[k] !== 'object' || summary[k] === null);
            const complexEntries = entries.filter(([k]) => typeof summary[k] === 'object' && summary[k] !== null);
            return (
              <article key={cp.checkpoint_id} className="rr-panel" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                  <strong className="mono" style={{ fontSize: 'var(--text-base)' }}>v{cp.version}</strong>
                  <StatusBadge label={cfg.label} tone={cp.checkpoint_type === 'STEP_COMPLETE' ? 'success' : cp.checkpoint_type === 'TOOL_PRE' || cp.checkpoint_type === 'TOOL_POST' ? 'info' : cp.checkpoint_type === 'MANUAL' ? 'neutral' : 'accent'} size="small" />
                  {isLatest && <StatusBadge label="最新版本 · 不可恢复" tone="neutral" size="small" />}
                  <span className="rr-muted" style={{ marginLeft: 'auto' }}>{formatDateTime(cp.created_at)}</span>
                  {isLatest ? (
                    <span className="rr-muted" style={{ fontSize: 'var(--text-xs)' }}>当前版本</span>
                  ) : perm.canWrite ? (
                    <Button variant="secondary" size="sm" icon={<RotateCcw size={13} />} onClick={() => setRestoreTarget(cp)}>恢复到此版本</Button>
                  ) : null}
                </div>
                {compactEntries.length > 0 ? (
                  <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(150px, 1fr))', gap: 8 }}>
                    {compactEntries.map(([key, value]) => (
                      <div key={key} style={{ background: 'var(--color-bg)', border: '1px solid var(--color-border-light)', borderRadius: 'var(--radius-md)', padding: '8px 10px' }}>
                        <div className="rr-muted">{stateKeyLabels[key] ?? key}</div>
                        <div style={{ marginTop: 2, fontSize: 'var(--text-sm)', fontWeight: 500 }}>{summarizeValue(value, 48)}</div>
                      </div>
                    ))}
                  </div>
                ) : <div className="rr-muted">无结构化状态摘要</div>}
                {entries.length > 0 && <JsonViewer value={summary} summary="查看完整状态 JSON" maxLines={6} />}
                {complexEntries.length === 0 && entries.length === 0 && <span className="rr-muted">无状态摘要</span>}
              </article>
            );
          })}
        </div>
      )}

      <ConfirmDialog
        open={!!restoreTarget}
        title={`确认恢复到检查点 v${restoreTarget?.version ?? ''}？`}
        description="恢复后会话将回退到该检查点的推理进度、维度评估与证据状态；已生成的报告与知识候选不会被删除。"
        impact="该操作会覆盖当前进行中的推理状态，请确认目标版本。"
        confirmText="确认恢复"
        danger
        loading={restoreMutation.isPending}
        onCancel={() => setRestoreTarget(null)}
        onConfirm={() => { if (restoreTarget) restoreMutation.mutate(restoreTarget.version); }}
      />
    </div>
  );
}
