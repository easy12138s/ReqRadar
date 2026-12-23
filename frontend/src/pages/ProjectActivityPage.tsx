import { useMemo, useState } from 'react';
import { useParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Empty, Input, Select, Spin, message } from 'antd';
import { getCognition, getCognitionChanges, listWatermarks, createWatermark } from '@/api/cognition';
import Button from '@/components/ui/Button';
import { useAuth } from '@/context/AuthContext';
import { getProjectCapabilities } from '@/utils/projectCapabilities';
import { formatTimeAgo } from '@/utils/format';

export default function ProjectActivityPage() {
  const { projectId } = useParams<{ projectId: string }>();
  const queryClient = useQueryClient();
  const { user } = useAuth();
  const capabilities = getProjectCapabilities(user, projectId);
  const [fromId, setFromId] = useState<string>('');
  const [toId, setToId] = useState<string>('latest');
  const [label, setLabel] = useState('');

  const { data: cognition, isLoading } = useQuery({
    queryKey: ['project-cognition', projectId],
    queryFn: () => getCognition(projectId!),
    enabled: !!projectId,
  });
  const { data: watermarks } = useQuery({
    queryKey: ['cognition-watermarks', projectId],
    queryFn: () => listWatermarks(projectId!, { limit: 50 }),
    enabled: !!projectId,
    retry: false,
  });
  const wmItems = watermarks?.items ?? [];
  const effectiveFrom = fromId || wmItems[wmItems.length - 1]?.id || '';
  const { data: changes } = useQuery({
    queryKey: ['cognition-changes', projectId, effectiveFrom, toId],
    queryFn: () => getCognitionChanges(projectId!, { from: effectiveFrom, to: toId }),
    enabled: !!projectId && !!effectiveFrom,
    retry: false,
  });
  const createMutation = useMutation({
    mutationFn: () =>
      createWatermark(projectId!, {
        label: label.trim(),
        source_revisions: Object.fromEntries(
          (cognition?.sources ?? [])
            .filter((s) => s.revision)
            .map((s) => [s.source_id, String(s.revision)]),
        ),
      }),
    onSuccess: () => {
      message.success('认知水位已创建');
      setLabel('');
      void queryClient.invalidateQueries({ queryKey: ['cognition-watermarks', projectId] });
    },
    onError: () => message.error('创建水位失败'),
  });

  const sections = useMemo(
    () =>
      [
        ['新增', changes?.added ?? []],
        ['变更', changes?.updated ?? []],
        ['过期', changes?.stale ?? []],
        ['归档', changes?.archived ?? []],
        ['替代', changes?.superseded ?? []],
        ['恢复', changes?.restored ?? []],
      ] as const,
    [changes],
  );

  if (isLoading) return <Spin />;
  const activities = cognition?.recent_activity ?? [];

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '14px' }}>
      <h2 style={{ margin: 0 }}>活动与认知历史</h2>

      {capabilities.canManage && (
        <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
          <Input
            placeholder="水位标签（如 发布前）"
            value={label}
            onChange={(e) => setLabel(e.target.value)}
            style={{ width: 220 }}
          />
          <Button
            variant="ghost"
            size="small"
            disabled={!label.trim() || createMutation.isPending}
            onClick={() => createMutation.mutate()}
          >
            创建认知水位
          </Button>
        </div>
      )}

      <section>
        <h3>水位时间线</h3>
        {wmItems.length === 0 ? (
          <Empty description="暂无认知水位" />
        ) : (
          <ul>
            {wmItems.map((wm) => (
              <li key={wm.id}>
                {wm.label} · seq {wm.revision_seq} · {wm.created_by ?? 'system'} ·{' '}
                {wm.created_at ? formatTimeAgo(wm.created_at) : '—'}
              </li>
            ))}
          </ul>
        )}
      </section>

      <section>
        <h3>水位差异对比</h3>
        <div style={{ display: 'flex', gap: '8px', alignItems: 'center', flexWrap: 'wrap' }}>
          <Select
            aria-label="起始水位"
            style={{ width: 220 }}
            value={effectiveFrom || undefined}
            onChange={setFromId}
            options={wmItems.map((wm) => ({ value: wm.id, label: `${wm.label} (#${wm.revision_seq})` }))}
          />
          <span>→</span>
          <Select
            aria-label="目标水位"
            style={{ width: 220 }}
            value={toId}
            onChange={setToId}
            options={[
              { value: 'latest', label: '最新（当前）' },
              ...wmItems.map((wm) => ({ value: wm.id, label: `${wm.label} (#${wm.revision_seq})` })),
            ]}
          />
        </div>
        {changes && (
          <div style={{ marginTop: '10px' }}>
            <div style={{ fontSize: '13px', marginBottom: '6px' }}>
              总变化 {changes.summary.total ?? 0} 条
            </div>
            {sections.map(([title, items]) =>
              items.length === 0 ? null : (
                <div key={title} style={{ marginBottom: '8px' }}>
                  <strong>{title}（{items.length}）</strong>
                  <ul>
                    {items.map((item) => (
                      <li key={`${item.node_id}-${item.version}`}>
                        {item.title} · v{item.version} · {item.action} · {item.actor ?? '—'}
                      </li>
                    ))}
                  </ul>
                </div>
              ),
            )}
          </div>
        )}
      </section>

      <section>
        <h3>近期活动</h3>
        {activities.length === 0 ? (
          <Empty description="暂无活动记录" />
        ) : (
          <ul>
            {activities.map((a, idx) => (
              <li key={`${a.kind}-${idx}`}>
                {a.title} {a.at ? `· ${a.at}` : ''} {a.actor ? `· ${a.actor}` : ''}
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
