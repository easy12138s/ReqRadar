import { useMemo, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Modal, Select, message } from 'antd';
import { ArrowRight, Clock3, Flag, Plus, RefreshCw } from 'lucide-react';
import { createWatermark, getCognition, getCognitionChanges, listWatermarks, type ChangeItem } from '@/api/cognition';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';
import StatusBadge from '@/components/ui/StatusBadge';
import FormField from '@/components/ui/FormField';
import Skeleton from '@/components/ui/Skeleton';
import ErrorState from '@/components/ui/ErrorState';
import EmptyState from '@/components/ui/EmptyState';
import { usePermission } from '@/hooks/usePermission';
import { extractErrorMessage } from '@/utils/errors';
import { formatDateTime, formatTimeAgo } from '@/utils/format';
import { auditActionConfig, freshnessConfig } from '@/constants/statusMappings';
import type { FreshnessStatus } from '@/types/knowledge';

const CHANGE_SECTIONS = [
  ['added', '新增'],
  ['updated', '变更'],
  ['stale', '过期'],
  ['archived', '归档'],
  ['superseded', '替代'],
  ['restored', '恢复'],
] as const;

function localizedAction(action: string): string {
  const map: Record<string, string> = { create: '创建', write: '写入', update: '更新', archive: '归档', restore: '恢复', supersede: '替代', stale: '过期', verify: '验证', reject: '拒绝', submit: '提交' };
  return auditActionConfig[action]?.label ?? map[action] ?? action;
}

export default function ProjectActivityPage({ embedded = false }: { embedded?: boolean } = {}) {
  const { projectId = '' } = useParams<{ projectId: string }>();
  const queryClient = useQueryClient();
  const perm = usePermission(projectId);
  const [fromId, setFromId] = useState('');
  const [toId, setToId] = useState('latest');
  const [createOpen, setCreateOpen] = useState(false);
  const [label, setLabel] = useState('');
  const [labelError, setLabelError] = useState('');

  const cognitionQuery = useQuery({ queryKey: ['project-cognition', projectId], queryFn: () => getCognition(projectId), enabled: !!projectId });
  const watermarksQuery = useQuery({ queryKey: ['cognition-watermarks', projectId], queryFn: () => listWatermarks(projectId, { limit: 50 }), enabled: !!projectId, retry: false });
  const wmItems = useMemo(() => watermarksQuery.data?.items ?? [], [watermarksQuery.data]);
  const orderedWatermarks = useMemo(() => [...wmItems].sort((a, b) => (b.created_at ?? '').localeCompare(a.created_at ?? '')), [wmItems]);
  const effectiveFrom = fromId || orderedWatermarks[orderedWatermarks.length - 1]?.id || '';
  const changesQuery = useQuery({
    queryKey: ['cognition-changes', projectId, effectiveFrom, toId],
    queryFn: () => getCognitionChanges(projectId, { from: effectiveFrom, to: toId }),
    enabled: !!projectId && !!effectiveFrom,
    retry: false,
  });

  const createMutation = useMutation({
    mutationFn: () => createWatermark(projectId, {
      label: label.trim(),
      source_revisions: Object.fromEntries((cognitionQuery.data?.sources ?? []).filter((s) => s.revision).map((s) => [s.source_id, String(s.revision)])),
    }),
    onSuccess: () => {
      message.success('认知水位已创建');
      setLabel('');
      setCreateOpen(false);
      void queryClient.invalidateQueries({ queryKey: ['cognition-watermarks', projectId] });
    },
    onError: (err) => message.error(extractErrorMessage(err, '创建水位失败')),
  });

  if (watermarksQuery.isLoading || cognitionQuery.isLoading) {
    return (
      <div className="rr-page">
        <Skeleton rows={2} />
        <div className="rr-two-col"><Skeleton rows={5} /><Skeleton rows={5} /></div>
      </div>
    );
  }

  const activities = cognitionQuery.data?.recent_activity ?? [];
  const changes = changesQuery.data;

  const actions = (
    <>
      <Button variant="secondary" size="sm" icon={<RefreshCw size={13} />} onClick={() => { void watermarksQuery.refetch(); void cognitionQuery.refetch(); }}>刷新</Button>
      {perm.canManage && <Button variant="primary" size="sm" icon={<Plus size={13} />} onClick={() => { setLabel(''); setLabelError(''); setCreateOpen(true); }}>创建认知水位</Button>}
    </>
  );

  return (
    <div className={embedded ? '' : 'rr-page'}>
      {!embedded ? (
        <PageHeader
          level={2}
          title="认知演进"
          subtitle="通过认知水位与差异对比，查看项目认知如何随时间变化。"
          actions={actions}
        />
      ) : (
        <div className="rr-toolbar" style={{ marginBottom: 12, justifyContent: 'flex-end' }}>{actions}</div>
      )}

      {watermarksQuery.isError ? (
        <div className="rr-panel"><ErrorState title="认知水位加载失败" description="暂时无法获取水位记录，请稍后重试。" onRetry={() => void watermarksQuery.refetch()} /></div>
      ) : orderedWatermarks.length === 0 ? (
        <div className="rr-panel"><EmptyState icon={<Flag size={22} />} title="暂无认知水位" description={perm.canManage ? '创建认知水位后，可对比不同时间点的认知变化。' : '项目尚未创建认知水位。'} actions={perm.canManage ? <Button variant="primary" size="sm" icon={<Plus size={13} />} onClick={() => setCreateOpen(true)}>创建认知水位</Button> : undefined} /></div>
      ) : (
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(230px, 1fr))', gap: 10 }}>
          {orderedWatermarks.slice(0, 6).map((wm) => (
            <div key={wm.id} className="rr-panel" style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 6, justifyContent: 'space-between' }}>
                <strong style={{ fontSize: 'var(--text-sm)' }}>{wm.label}</strong>
                <StatusBadge label={`序号 #${wm.revision_seq}`} tone="neutral" size="small" />
              </div>
              <div className="rr-muted">{wm.created_by || '系统'} · {wm.created_at ? formatDateTime(wm.created_at) : '—'}</div>
              <div className="rr-muted">{wm.indexed_revision ? `索引版本 ${String(wm.indexed_revision).slice(0, 10)}` : '未关联索引版本'}</div>
            </div>
          ))}
        </div>
      )}

      <div className="rr-two-col">
        <div className="rr-panel" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div>
            <h3 className="rr-card-title" style={{ marginBottom: 4 }}>水位差异对比</h3>
            <p className="rr-muted">选择起始水位与目标水位，查看认知节点的变化清单。</p>
          </div>
          <div className="rr-toolbar">
            <label className="rr-field-label" htmlFor="watermark-from">起始水位</label>
            <Select id="watermark-from" aria-label="起始水位" style={{ width: 220 }} value={effectiveFrom || undefined} onChange={setFromId} options={orderedWatermarks.map((wm) => ({ value: wm.id, label: `${wm.label} (#${wm.revision_seq})` }))} />
            <span className="rr-muted">→</span>
            <label className="rr-field-label" htmlFor="watermark-to">目标水位</label>
            <Select id="watermark-to" aria-label="目标水位" style={{ width: 220 }} value={toId} onChange={setToId} options={[{ value: 'latest', label: '最新（当前）' }, ...orderedWatermarks.map((wm) => ({ value: wm.id, label: `${wm.label} (#${wm.revision_seq})` }))]} />
          </div>

          {!effectiveFrom ? <div className="rr-muted">创建认知水位后可进行差异对比。</div> : changesQuery.isLoading ? <Skeleton rows={4} /> : changesQuery.isError ? (
            <ErrorState compact title="差异对比加载失败" description="暂时无法获取水位差异。" onRetry={() => void changesQuery.refetch()} />
          ) : changes ? (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
              <div className="rr-banner info">总变化 <strong>{changes.summary.total ?? 0}</strong> 条</div>
              {CHANGE_SECTIONS.map(([key, title]) => {
                const items = changes[key] ?? [];
                if (items.length === 0) return null;
                return (
                  <div key={key}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 4 }}>
                      <strong style={{ fontSize: 'var(--text-sm)' }}>{title}</strong>
                      <span className="rr-muted">{items.length}</span>
                    </div>
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                      {items.map((item: ChangeItem) => {
                        const fresh = freshnessConfig[item.freshness as FreshnessStatus];
                        return (
                          <Link key={`${item.node_id}-${item.version}`} to={`/projects/${projectId}/cognition/nodes/${item.node_id}`} className="rr-list-row" style={{ textDecoration: 'none', color: 'inherit', padding: '7px 0' }}>
                            <div className="rr-list-row-main">
                              <div className="rr-truncate" style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-primary)' }}>{item.title}</div>
                              <div className="rr-muted">v{item.version} · {localizedAction(item.action)} · {item.actor || '系统'}</div>
                            </div>
                            <StatusBadge label={fresh?.label ?? item.freshness} tone={fresh?.tone ?? 'neutral'} size="small" />
                            <ArrowRight size={13} style={{ color: 'var(--color-text-tertiary)' }} />
                          </Link>
                        );
                      })}
                    </div>
                  </div>
                );
              })}
              {CHANGE_SECTIONS.every(([key]) => (changes[key] ?? []).length === 0) && <div className="rr-muted">所选水位之间没有认知节点变化。</div>}
            </div>
          ) : null}
        </div>

        <div className="rr-panel">
          <h3 className="rr-card-title" style={{ marginBottom: 10 }}>近期活动</h3>
          {cognitionQuery.isError ? (
            <ErrorState compact title="近期活动加载失败" onRetry={() => void cognitionQuery.refetch()} />
          ) : activities.length === 0 ? (
            <EmptyState compact icon={<Clock3 size={20} />} title="暂无活动记录" description="认知节点更新、水位创建等操作会显示在这里。" />
          ) : (
            <div>
              {activities.slice(0, 12).map((a, idx) => (
                <div key={`${a.kind}-${idx}`} className="rr-list-row" style={{ padding: '8px 0' }}>
                  <div className="rr-list-row-main">
                    <div style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-primary)' }}>{a.title}</div>
                    <div className="rr-muted">{a.actor || '系统'}{a.at ? ` · ${formatDateTime(a.at)}` : ''}</div>
                  </div>
                  {a.at && <span className="rr-muted" title={formatDateTime(a.at)}>{formatTimeAgo(a.at)}</span>}
                </div>
              ))}
            </div>
          )}
        </div>
      </div>

      <Modal open={createOpen} title="创建认知水位" okText="创建" cancelText="取消" confirmLoading={createMutation.isPending} onCancel={() => setCreateOpen(false)} onOk={() => { if (!label.trim()) { setLabelError('请填写水位标签'); return; } createMutation.mutate(); }}>
        <FormField label="水位标签" required error={labelError} help="例如：发布前、需求冻结、医保改造基线" htmlFor="watermark-label">
          <input id="watermark-label" className="knowledge-input" value={label} onChange={(e) => { setLabel(e.target.value); setLabelError(''); }} placeholder="如：发布前" />
        </FormField>
      </Modal>
    </div>
  );
}
