import { useMemo, useState } from 'react';
import { useParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Modal, Table, message } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { Eye, Rocket, Send } from 'lucide-react';
import { getSession } from '@/api/sessions';
import { getProject } from '@/api/projects';
import { createRelease, listReleases, publishRelease } from '@/api/releases';
import type { ReleaseRecord } from '@/api/releases';
import { releaseStatusConfig } from '@/constants/statusMappings';
import { formatDateTime } from '@/utils/format';
import { extractErrorMessage } from '@/utils/errors';
import { usePermission } from '@/hooks/usePermission';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';
import StatusBadge from '@/components/ui/StatusBadge';
import ConfirmDialog from '@/components/ui/ConfirmDialog';
import EmptyState from '@/components/ui/EmptyState';
import ErrorState from '@/components/ui/ErrorState';
import Skeleton from '@/components/ui/Skeleton';
import MarkdownContent from '@/components/ui/MarkdownContent';
import FormField from '@/components/ui/FormField';

function buildReleaseCode(sessionId: string): string {
  return `REL-${sessionId.replace(/-/g, '').slice(0, 8).toUpperCase()}`;
}
function nextVersion(releases: ReleaseRecord[]): number {
  return releases.reduce((max, r) => Math.max(max, r.version), 0) + 1;
}

export default function ReleaseControlPage() {
  const { sessionId = '' } = useParams<{ sessionId: string }>();
  const queryClient = useQueryClient();
  const [title, setTitle] = useState('');
  const [content, setContent] = useState('');
  const [titleError, setTitleError] = useState('');
  const [confirmCreate, setConfirmCreate] = useState(false);
  const [publishTarget, setPublishTarget] = useState<ReleaseRecord | null>(null);
  const [viewRecord, setViewRecord] = useState<ReleaseRecord | null>(null);

  const sessionQuery = useQuery({ queryKey: ['session', sessionId], queryFn: () => getSession(sessionId), enabled: !!sessionId });
  const projectId = sessionQuery.data?.project_id ?? null;
  const perm = usePermission(projectId ?? undefined);
  const projectQuery = useQuery({ queryKey: ['project', projectId], queryFn: () => getProject(projectId!), enabled: !!projectId, staleTime: 60_000 });
  const releasesQuery = useQuery({ queryKey: ['releases', projectId], queryFn: () => listReleases(projectId!), enabled: !!projectId, retry: false });
  const releases = useMemo(() => releasesQuery.data?.items ?? [], [releasesQuery.data]);
  const upcomingVersion = useMemo(() => nextVersion(releases), [releases]);
  const upcomingCode = sessionId ? buildReleaseCode(sessionId) : '';

  const createAndPublish = useMutation({
    mutationFn: async () => {
      const created = await createRelease(projectId!, { release_code: upcomingCode, version: upcomingVersion, title: title.trim(), content: content.trim() });
      return publishRelease(created.id);
    },
    onSuccess: () => {
      message.success('版本已发布');
      setTitle('');
      setContent('');
      setConfirmCreate(false);
      void queryClient.invalidateQueries({ queryKey: ['releases', projectId] });
    },
    onError: (err) => message.error(extractErrorMessage(err, '发布失败，请稍后重试')),
  });

  const publishExisting = useMutation({
    mutationFn: (record: ReleaseRecord) => publishRelease(record.id),
    onSuccess: (res) => {
      message.success(`版本 ${res.release_code} 已发布`);
      setPublishTarget(null);
      void queryClient.invalidateQueries({ queryKey: ['releases', projectId] });
    },
    onError: (err) => message.error(extractErrorMessage(err, '发布失败，请稍后重试')),
  });

  const columns: ColumnsType<ReleaseRecord> = [
    { title: '发布标识', dataIndex: 'release_code', key: 'release_code', width: 170, render: (code: string) => <span className="mono">{code}</span> },
    { title: '标题', dataIndex: 'title', key: 'title', render: (t: string) => <span style={{ fontWeight: 500 }}>{t || '—'}</span> },
    { title: '版本', dataIndex: 'version', key: 'version', width: 76, render: (v: number) => <span className="mono">v{v}</span> },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      width: 96,
      render: (s: string) => {
        const cfg = releaseStatusConfig[s] ?? { label: s || '未知', tone: 'neutral' as const };
        return <StatusBadge label={cfg.label} tone={cfg.tone ?? 'neutral'} size="small" />;
      },
    },
    { title: '发布时间', dataIndex: 'published_at', key: 'published_at', width: 148, render: (t: string | null) => <span className="rr-muted">{formatDateTime(t)}</span> },
    {
      title: '操作',
      key: 'action',
      width: 150,
      render: (_: unknown, record) => (
        <div className="rr-inline-actions">
          <Button variant="ghost" size="sm" icon={<Eye size={13} />} onClick={() => setViewRecord(record)}>查看</Button>
          {record.status === 'draft' && perm.canWrite && (
            <Button variant="primary" size="sm" icon={<Send size={13} />} onClick={() => setPublishTarget(record)}>发布</Button>
          )}
        </div>
      ),
    },
  ];

  return (
    <div className="rr-page rr-page--workspace">
      <PageHeader
        title="版本发布"
        subtitle={projectQuery.data?.name ? `项目：${projectQuery.data.name}` : undefined}
        back
        backTo={`/sessions/${sessionId}/report`}
        backLabel="返回分析报告"
      />

      {sessionQuery.isLoading ? (
        <div className="rr-panel"><Skeleton rows={5} /></div>
      ) : sessionQuery.isError ? (
        <div className="rr-panel"><ErrorState title="会话信息加载失败" onRetry={() => void sessionQuery.refetch()} /></div>
      ) : (
        <>
          {perm.canWrite && (
            <div className="rr-panel">
              <h2 className="rr-card-title" style={{ marginBottom: 4 }}>创建并发布新版本</h2>
              <p className="rr-muted" style={{ marginBottom: 12 }}>将基于当前会话的发布标识 {upcomingCode} 创建版本 v{upcomingVersion}，发布后可在发布历史中查看。</p>
              <div style={{ display: 'grid', gap: 12, maxWidth: 760 }}>
                <FormField label="版本标题" required error={titleError} htmlFor="release-title">
                  <input
                    id="release-title"
                    className="knowledge-input"
                    value={title}
                    onChange={(e) => { setTitle(e.target.value); setTitleError(''); }}
                    placeholder="如：医保限价规则改造方案 v1"
                    aria-invalid={!!titleError}
                  />
                </FormField>
                <FormField label="发布说明" help="可选，支持 Markdown；将随版本一起发布。" htmlFor="release-content">
                  <textarea
                    id="release-content"
                    className="knowledge-input"
                    style={{ height: 120, padding: '8px 10px', resize: 'vertical' }}
                    value={content}
                    onChange={(e) => setContent(e.target.value)}
                    placeholder="描述本次发布的范围、风险与验证结论…"
                  />
                </FormField>
                <div>
                  <Button
                    variant="primary"
                    icon={<Rocket size={14} />}
                    onClick={() => {
                      if (!title.trim()) { setTitleError('请填写版本标题'); return; }
                      setConfirmCreate(true);
                    }}
                  >
                    创建并发布版本 v{upcomingVersion}
                  </Button>
                </div>
              </div>
            </div>
          )}

          <div className="rr-panel rr-panel--flush">
            <div style={{ padding: '12px 16px', borderBottom: '1px solid var(--color-border)', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <h2 className="rr-card-title">发布历史</h2>
              <span className="rr-muted">共 {releases.length} 条记录</span>
            </div>
            {releasesQuery.isLoading ? (
              <div style={{ padding: 16 }}><Skeleton variant="table" rows={4} /></div>
            ) : releasesQuery.isError ? (
              <ErrorState title="发布历史加载失败" description="暂时无法获取版本记录，请稍后重试。" onRetry={() => void releasesQuery.refetch()} />
            ) : releases.length === 0 ? (
              <EmptyState icon={<Rocket size={22} />} title="暂无发布版本" description={perm.canWrite ? '填写上方表单创建第一个发布版本。' : '当前角色仅可查看，暂无已发布的版本。'} />
            ) : (
              <Table<ReleaseRecord> dataSource={releases} columns={columns} rowKey="id" size="small" pagination={{ pageSize: 10, showSizeChanger: false }} scroll={{ x: 780 }} />
            )}
          </div>
        </>
      )}

      <ConfirmDialog
        open={confirmCreate}
        title={`确认发布版本 v${upcomingVersion}？`}
        description={`发布标识：${upcomingCode}；标题：${title.trim() || '（未填写）'}。`}
        impact="发布后将生成不可变的发布版本记录并对外可见。"
        confirmText="确认发布"
        loading={createAndPublish.isPending}
        onCancel={() => setConfirmCreate(false)}
        onConfirm={() => createAndPublish.mutate()}
      />
      <ConfirmDialog
        open={!!publishTarget}
        title={`确认发布版本 ${publishTarget?.release_code ?? ''}？`}
        description={`标题：${publishTarget?.title ?? ''}。发布后该草稿版本将变为已发布状态。`}
        impact="发布后版本记录将对外可见。"
        confirmText="确认发布"
        loading={publishExisting.isPending}
        onCancel={() => setPublishTarget(null)}
        onConfirm={() => { if (publishTarget) publishExisting.mutate(publishTarget); }}
      />
      <Modal open={!!viewRecord} title={viewRecord?.title || '版本详情'} footer={null} onCancel={() => setViewRecord(null)} width={680}>
        {viewRecord && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
              <span className="mono">{viewRecord.release_code}</span>
              <span className="mono">v{viewRecord.version}</span>
              <StatusBadge label={releaseStatusConfig[viewRecord.status]?.label ?? viewRecord.status} tone={releaseStatusConfig[viewRecord.status]?.tone ?? 'neutral'} size="small" />
              <span className="rr-muted">{formatDateTime(viewRecord.published_at ?? viewRecord.created_at)}</span>
            </div>
            {viewRecord.content ? <div className="rr-panel"><MarkdownContent content={viewRecord.content} /></div> : <div className="rr-muted">暂无发布说明</div>}
          </div>
        )}
      </Modal>
    </div>
  );
}
