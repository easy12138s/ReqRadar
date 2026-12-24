import { useState } from 'react';
import { useParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Spin, Empty, Button, Modal, message } from 'antd';
import { getCheckpoints, restoreCheckpoint } from '@/api/checkpoints';
import { getSession } from '@/api/sessions';
import { checkpointTypeConfig } from '@/constants/statusMappings';
import type { CheckpointRecord } from '@/types';
import { formatDateTime } from '@/utils/format';
import PageHeader from '@/components/ui/PageHeader';

/**
 * 将 #RRGGBB 颜色附加 10% 透明度，生成类型标签的浅色背景
 * checkpointTypeConfig 仅提供 color，背景需据此派生以保持色调一致
 */
function tintBackground(color: string): string {
  return `${color}1A`;
}

/** 格式化状态摘要的值：对象/数组转 JSON 字符串，其他转字符串 */
function formatStateValue(value: unknown): string {
  if (value === null || value === undefined) return '-';
  if (typeof value === 'object') return JSON.stringify(value);
  return String(value);
}

/* ===================== 检查点节点 ===================== */

interface CheckpointNodeProps {
  checkpoint: CheckpointRecord;
  isLatest: boolean;
  isLast: boolean;
  restoring: boolean;
  restoreDisabled: boolean;
  onRestore: (version: number) => void;
}

function CheckpointNode({ checkpoint, isLatest, isLast, restoring, restoreDisabled, onRestore }: CheckpointNodeProps) {
  const typeCfg =
    checkpointTypeConfig[checkpoint.checkpoint_type] ?? { color: '#6B7280', label: checkpoint.checkpoint_type || '未知' };
  const entries = Object.entries(checkpoint.state_summary ?? {});

  return (
    <div style={{ marginBottom: isLast ? 0 : '24px', position: 'relative' }}>
      {/* 节点圆点（覆盖在垂直连接线上） */}
      <div
        style={{
          position: 'absolute',
          left: '-36px',
          top: '4px',
          width: '14px',
          height: '14px',
          borderRadius: '50%',
          background: 'var(--color-surface)',
          border: `2px solid ${typeCfg.color}`,
          zIndex: 1,
        }}
      />

      {/* 头部：版本号 + 类型标签 + 最新标记 + 时间 */}
      <div style={{ display: 'flex', alignItems: 'center', gap: '10px', marginBottom: '10px', flexWrap: 'wrap' }}>
        <span style={{ fontFamily: 'var(--font-mono)', fontSize: 'var(--text-sm)', fontWeight: 600, color: 'var(--color-text-primary)' }}>
          v{checkpoint.version}
        </span>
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
          }}
        >
          {typeCfg.label}
        </span>
        {isLatest && (
          <span
            style={{
              fontSize: 'var(--text-xs)',
              color: 'var(--state-success)',
              fontWeight: 'var(--weight-medium)',
            }}
          >
            最新
          </span>
        )}
        <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)', marginLeft: 'auto' }}>
          {formatDateTime(checkpoint.created_at)}
        </span>
        <Button
          size="small"
          loading={restoring}
          disabled={restoreDisabled}
          onClick={() => onRestore(checkpoint.version)}
        >
          恢复到此版本
        </Button>
      </div>

      {/* 状态摘要：JSON 展开为 key-value 列表 */}
      <div
        style={{
          background: 'var(--color-bg)',
          border: '1px solid var(--color-divider)',
          borderRadius: 'var(--radius-md)',
          padding: '12px 14px',
        }}
      >
        {entries.length === 0 ? (
          <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-quaternary)' }}>无状态摘要</span>
        ) : (
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(200px, 1fr))', gap: '8px 16px' }}>
            {entries.map(([key, value]) => (
              <div key={key} style={{ display: 'flex', gap: '8px', fontSize: 'var(--text-xs)', minWidth: 0 }}>
                <span style={{ color: 'var(--color-text-tertiary)', flexShrink: 0 }}>{key}:</span>
                <span
                  title={formatStateValue(value)}
                  style={{
                    color: 'var(--color-text-primary)',
                    fontFamily: 'var(--font-mono)',
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                    whiteSpace: 'nowrap',
                    minWidth: 0,
                  }}
                >
                  {formatStateValue(value)}
                </span>
              </div>
            ))}
          </div>
        )}
      </div>

    </div>
  );
}

/* ===================== 主组件 ===================== */

/**
 * 检查点历史页
 * 路由：/sessions/:sessionId/checkpoints
 * 以垂直时间线展示会话的所有检查点，支持恢复到指定历史版本
 */
export default function CheckpointsPage() {
  const { sessionId } = useParams<{ sessionId: string }>();
  const queryClient = useQueryClient();
  const [restoringVersion, setRestoringVersion] = useState<number | null>(null);
  const { data, isLoading } = useQuery({
    queryKey: ['checkpoints', sessionId],
    queryFn: () => getCheckpoints(sessionId!),
    enabled: !!sessionId,
  });
  const { data: session } = useQuery({
    queryKey: ['session', sessionId],
    queryFn: () => getSession(sessionId!),
    enabled: !!sessionId,
    staleTime: 60_000,
  });
  const sessionTitle = session?.requirement_text
    ? (session.requirement_text.length > 40
      ? `${session.requirement_text.slice(0, 40)}...`
      : session.requirement_text)
    : undefined;

  const handleRestore = async (version: number) => {
    if (!sessionId || restoringVersion !== null) return;
    setRestoringVersion(version);
    try {
      const res = await restoreCheckpoint(sessionId, version);
      message.success(res.message || `已恢复到检查点 v${version}`);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['checkpoints', sessionId] }),
        queryClient.invalidateQueries({ queryKey: ['session', sessionId] }),
        queryClient.invalidateQueries({ queryKey: ['session-dimensions', sessionId] }),
        queryClient.invalidateQueries({ queryKey: ['session-events', sessionId] }),
      ]);
    } catch (err: unknown) {
      const detail =
        (err as { response?: { data?: { detail?: { error?: { message?: string } } | string } } })?.response?.data
          ?.detail;
      const msg =
        typeof detail === 'string'
          ? detail
          : detail?.error?.message || (err instanceof Error ? err.message : '恢复失败，请稍后重试');
      message.error(msg);
    } finally {
      setRestoringVersion(null);
    }
  };

  const confirmRestore = (version: number) => {
    if (!sessionId || restoringVersion !== null) return;
    Modal.confirm({
      title: `确认恢复到检查点 v${version}？`,
      content: `恢复后会话将回退到检查点 v${version} 的状态：当前推理进度、维度评估与证据状态可能回退，已完成会话也可能重新变为就绪。已生成的报告/知识候选不会被删除。`,
      okText: '确认恢复',
      cancelText: '取消',
      okButtonProps: { danger: true },
      onOk: () => handleRestore(version),
    });
  };

  const checkpoints = data?.items ?? [];
  // 按 version 升序展示（旧 → 新），最新版本为最大 version
  const sorted = [...checkpoints].sort((a, b) => a.version - b.version);
  const latestVersion = sorted.length > 0 ? sorted[sorted.length - 1].version : -1;

  if (isLoading) {
    return (
      <div style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', height: '400px' }}>
        <Spin size="large" />
      </div>
    );
  }

  return (
    <div>
      <PageHeader
        title="检查点历史"
        subtitle={sessionTitle ? `会话：${sessionTitle}` : undefined}
        back
        backTo={sessionId ? `/sessions/${sessionId}` : '/sessions'}
      />

      {sorted.length === 0 ? (
        <div style={emptyBoxStyle}>
          <Empty description="暂无检查点" />
        </div>
      ) : (
        <div style={timelineBoxStyle}>
          <div style={{ position: 'relative', paddingLeft: '36px' }}>
            {/* 左侧垂直连接线 */}
            <div
              style={{
                position: 'absolute',
                left: '15px',
                top: '8px',
                bottom: '8px',
                width: '1px',
                background: 'var(--color-border)',
              }}
            />
            {sorted.map((cp, idx) => (
              <CheckpointNode
                key={cp.checkpoint_id}
                checkpoint={cp}
                isLatest={cp.version === latestVersion}
                isLast={idx === sorted.length - 1}
                restoring={restoringVersion === cp.version}
                restoreDisabled={restoringVersion !== null}
                onRestore={confirmRestore}
              />
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

/* ===================== 共享样式 ===================== */

const timelineBoxStyle = {
  background: 'var(--color-surface)',
  border: '1px solid var(--color-border)',
  borderRadius: 'var(--radius-lg)',
  padding: '24px',
} as const;

const emptyBoxStyle = {
  background: 'var(--color-surface)',
  border: '1px solid var(--color-border)',
  borderRadius: 'var(--radius-lg)',
  padding: '48px 0',
} as const;
