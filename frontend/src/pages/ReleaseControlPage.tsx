import { useEffect, useMemo, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Modal, Table, message } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { AlertTriangle, Eye, FileText, Rocket, Save, Send } from 'lucide-react';
import { getSession } from '@/api/sessions';
import { getProject } from '@/api/projects';
import {
  getProjectRequirement,
  publishRequirement,
  type RequirementReleaseRecord,
} from '@/api/projects';
import { getSessionEvidence } from '@/api/evidence';
import { releaseStatusConfig } from '@/constants/statusMappings';
import { formatDateTime } from '@/utils/format';
import { extractErrorMessage } from '@/utils/errors';
import { usePermission } from '@/hooks/usePermission';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';
import StatusBadge from '@/components/ui/StatusBadge';
import EmptyState from '@/components/ui/EmptyState';
import ErrorState from '@/components/ui/ErrorState';
import Skeleton from '@/components/ui/Skeleton';
import MarkdownContent from '@/components/ui/MarkdownContent';
import FormField from '@/components/ui/FormField';

const PRIORITIES = ['P0', 'P1', 'P2', 'P3'];

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

export default function ReleaseControlPage() {
  const { sessionId = '' } = useParams<{ sessionId: string }>();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [title, setTitle] = useState('');
  const [content, setContent] = useState('');
  const [priority, setPriority] = useState('P2');
  const [moduleName, setModuleName] = useState('');
  const [acceptanceCriteria, setAcceptanceCriteria] = useState('');
  const [analysisSummary, setAnalysisSummary] = useState('');
  const [knowledgeNodeIds, setKnowledgeNodeIds] = useState('');
  const [selectedEvidence, setSelectedEvidence] = useState<Set<string>>(new Set());
  const [titleError, setTitleError] = useState('');
  const [contentError, setContentError] = useState('');
  const [confirmPublish, setConfirmPublish] = useState(false);
  const [viewRecord, setViewRecord] = useState<RequirementReleaseRecord | null>(null);
  const [initializedKey, setInitializedKey] = useState('');

  const sessionQuery = useQuery({ queryKey: ['session', sessionId], queryFn: () => getSession(sessionId), enabled: !!sessionId });
  const projectId = sessionQuery.data?.project_id ?? null;
  const perm = usePermission(projectId ?? undefined);
  const projectQuery = useQuery({ queryKey: ['project', projectId], queryFn: () => getProject(projectId!), enabled: !!projectId, staleTime: 60_000 });

  const sessionConfig = asRecord(sessionQuery.data?.config);
  const draftSnapshot = asRecord(sessionConfig.requirement_draft);
  const documentIdRaw = sessionConfig.requirement_document_id;
  const requirementDocumentId = typeof documentIdRaw === 'number'
    ? documentIdRaw
    : typeof documentIdRaw === 'string' && /^\d+$/.test(documentIdRaw) ? Number(documentIdRaw) : null;
  const baseReleaseIdRaw = sessionConfig.base_release_id;
  const baseReleaseId = typeof baseReleaseIdRaw === 'number'
    ? baseReleaseIdRaw
    : typeof baseReleaseIdRaw === 'string' && /^\d+$/.test(baseReleaseIdRaw) ? Number(baseReleaseIdRaw) : null;

  const requirementQuery = useQuery({
    queryKey: ['project-requirement', projectId, requirementDocumentId],
    queryFn: () => getProjectRequirement(projectId!, requirementDocumentId!),
    enabled: !!projectId && requirementDocumentId != null,
    retry: false,
  });
  const evidenceQuery = useQuery({
    queryKey: ['session-evidence', sessionId],
    queryFn: () => getSessionEvidence(sessionId, { limit: 50 }),
    enabled: !!sessionId,
    retry: false,
  });

  const latestRelease = requirementQuery.data?.latest_release ?? null;
  const releases = requirementQuery.data?.releases ?? [];

  // 根据 session 草稿快照/需求文档初始化表单（仅初始化一次，避免覆盖用户编辑）
  const initKey = `${sessionId}:${requirementDocumentId ?? 'none'}:${requirementQuery.data?.id ?? 'loading'}:${requirementQuery.data?.latest_version ?? 0}`;
  useEffect(() => {
    if (!sessionQuery.data || initializedKey === initKey) return;
    if (requirementDocumentId == null) {
      setTitle(sessionQuery.data.requirement_text || '');
      setContent(sessionQuery.data.requirement_text || '');
      setInitializedKey(initKey);
      return;
    }
    if (requirementQuery.data) {
      const snapshotTitle = String(draftSnapshot.title || '');
      const snapshotContent = String(draftSnapshot.content || '');
      const fallbackTitle = latestRelease?.title || requirementQuery.data.title || sessionQuery.data.requirement_text || '';
      const fallbackContent = latestRelease?.content || requirementQuery.data.content || sessionQuery.data.requirement_text || '';
      setTitle(snapshotTitle || fallbackTitle);
      setContent(snapshotContent || fallbackContent);
      setPriority(String(draftSnapshot.priority || asRecord(latestRelease?.context_json).priority || 'P2'));
      setModuleName(String(draftSnapshot.module || asRecord(latestRelease?.context_json).module || ''));
      setAcceptanceCriteria(String(draftSnapshot.acceptance_criteria || asRecord(latestRelease?.context_json).acceptance_criteria || ''));
      setInitializedKey(initKey);
    }
    // draftSnapshot/latestRelease 由 session/requirement 数据派生；initKey 已包含版本维度
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initKey, initializedKey, requirementDocumentId, requirementQuery.data, sessionQuery.data]);

  const isVersionUpdate = Boolean(latestRelease);
  const nextVersion = useMemo(() => (latestRelease ? Number(latestRelease.version) + 1 : 1), [latestRelease]);
  const isCurrentBaselineOutdated = Boolean(
    latestRelease && (baseReleaseId == null || baseReleaseId !== latestRelease.id),
  );

  const publishMutation = useMutation({
    mutationFn: async () => {
      if (requirementDocumentId == null) {
        throw new Error('当前分析会话未绑定需求文档，请返回分析页重新发起');
      }
      const evidenceById = new Map(
        (evidenceQuery.data?.items ?? []).map((item) => [item.evidence_id || item.id || '', item]),
      );
      const confirmedEvidence = Array.from(selectedEvidence)
        .map((id) => evidenceById.get(id))
        .filter(Boolean)
        .map((item) => ({
          evidence_id: item!.evidence_id || item!.id,
          kind: item!.evidence_type || 'session_evidence',
          source_uri: item!.source_uri || undefined,
          excerpt: (item!.content || '').slice(0, 500),
          session_id: sessionId,
          observed_at: item!.observed_at || undefined,
          confidence: typeof item!.confidence_score === 'number' ? item!.confidence_score : undefined,
        }));
      const nodeIds = knowledgeNodeIds
        .split(/[\s,，]+/)
        .map((item) => item.trim())
        .filter(Boolean);
      return publishRequirement(projectId!, {
        requirement_document_id: requirementDocumentId,
        session_id: sessionId,
        base_release_id: isVersionUpdate ? (baseReleaseId ?? latestRelease?.id ?? null) : null,
        title: title.trim(),
        content,
        priority,
        module: moduleName.trim() || undefined,
        acceptance_criteria: acceptanceCriteria.trim() || undefined,
        analysis_summary: analysisSummary.trim() || undefined,
        confirmed_evidence: confirmedEvidence,
        confirmed_knowledge_node_ids: nodeIds,
      });
    },
    onSuccess: (res) => {
      message.success(
        isVersionUpdate
          ? `需求新版本 ${res.release_code} v${res.version} 已发布`
          : `需求 ${res.release_code} v${res.version} 已发布`,
      );
      setConfirmPublish(false);
      void queryClient.invalidateQueries({ queryKey: ['project-requirement', projectId, requirementDocumentId] });
      void queryClient.invalidateQueries({ queryKey: ['project-requirements', projectId] });
      void queryClient.invalidateQueries({ queryKey: ['releases', projectId] });
    },
    onError: (err) => message.error(extractErrorMessage(err, '需求发布失败，请稍后重试')),
  });

  const handleSaveAnalysisOnly = () => {
    message.success('已保留分析结果与需求草稿，未发布需求节点');
    navigate(`/sessions/${sessionId}/report`);
  };

  const evidenceItems = evidenceQuery.data?.items ?? [];

  const columns: ColumnsType<RequirementReleaseRecord> = [
    { title: '发布标识', dataIndex: 'release_code', key: 'release_code', width: 180, render: (code: string) => <span className="mono">{code}</span> },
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
    { title: '发布时间', dataIndex: 'published_at', key: 'published_at', width: 148, render: (t: string | null) => formatDateTime(t) },
    {
      title: '操作',
      key: 'action',
      width: 90,
      render: (_: unknown, record) => (
        <div className="rr-inline-actions">
          <Button variant="ghost" size="sm" icon={<Eye size={13} />} onClick={() => setViewRecord(record)}>查看</Button>
        </div>
      ),
    },
  ];

  const body = (
    <>
      <div className="rr-panel">
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginBottom: 4 }}>
          <h2 className="rr-card-title" style={{ margin: 0 }}>{isVersionUpdate ? `发布需求新版本 v${nextVersion}` : '发布需求 v1'}</h2>
          {latestRelease ? <StatusBadge label={`当前最新 v${latestRelease.version}`} tone="neutral" size="small" /> : null}
          {isCurrentBaselineOutdated && isVersionUpdate ? <StatusBadge label="基线可能已过期" tone="warning" size="small" /> : null}
        </div>
        <p className="rr-muted" style={{ marginBottom: 12 }}>
          发布内容以原始需求正文为准；分析报告与发布说明单独保存，不覆盖需求正文。发布阶段不会自动挂靠研发资产或代码。
        </p>
        {requirementDocumentId == null && (
          <div className="rr-banner warning" style={{ marginBottom: 12 }}>
            <AlertTriangle size={14} /> 当前分析会话未绑定需求文档，无法使用新版需求发布；请返回分析页重新发起，或使用旧版本发布接口。
          </div>
        )}
        {isCurrentBaselineOutdated && isVersionUpdate && (
          <div className="rr-banner warning" style={{ marginBottom: 12 }}>
            当前草稿基于较早版本创建，最新已发布版本已更新；发布可能返回版本冲突，请刷新后重试。
          </div>
        )}
        {perm.canWrite && requirementDocumentId != null && (
          <div style={{ display: 'grid', gap: 12, maxWidth: 860 }}>
            <FormField label="原始需求标题" required error={titleError} htmlFor="release-title">
              <input
                id="release-title"
                className="knowledge-input"
                value={title}
                onChange={(e) => { setTitle(e.target.value); setTitleError(''); }}
                aria-invalid={!!titleError}
              />
            </FormField>
            <FormField label="原始需求正文" required error={contentError} help="默认来自分析页主需求文档/需求正文，可校对；不是分析报告" htmlFor="release-content">
              <textarea
                id="release-content"
                className="knowledge-input"
                style={{ minHeight: 180, padding: '8px 10px', resize: 'vertical', fontFamily: 'inherit' }}
                value={content}
                onChange={(e) => { setContent(e.target.value); setContentError(''); }}
                aria-invalid={!!contentError}
              />
            </FormField>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, minmax(0, 1fr))', gap: 10 }}>
              <FormField label="优先级" htmlFor="release-priority">
                <select id="release-priority" className="knowledge-select" value={priority} onChange={(e) => setPriority(e.target.value)}>
                  {PRIORITIES.map((p) => <option key={p} value={p}>{p}</option>)}
                </select>
              </FormField>
              <FormField label="业务模块" htmlFor="release-module">
                <input id="release-module" className="knowledge-input" value={moduleName} onChange={(e) => setModuleName(e.target.value)} placeholder="如：医保服务" />
              </FormField>
              <FormField label="验收标准（可选）" htmlFor="release-acceptance">
                <input id="release-acceptance" className="knowledge-input" value={acceptanceCriteria} onChange={(e) => setAcceptanceCriteria(e.target.value)} />
              </FormField>
            </div>
            <FormField label="分析结论摘要 / 发布说明（可选）" help="单独保存为发布说明，不写入 Requirement 正文" htmlFor="release-summary">
              <textarea
                id="release-summary"
                className="knowledge-input"
                style={{ minHeight: 80, padding: '8px 10px', resize: 'vertical' }}
                value={analysisSummary}
                onChange={(e) => setAnalysisSummary(e.target.value)}
                placeholder="本次分析结论、范围与验证建议…"
              />
            </FormField>

            <div className="rr-panel" style={{ background: 'var(--color-bg)', padding: 12 }}>
              <div className="rr-field-label" style={{ marginBottom: 6 }}>确认引用的历史证据（可选）</div>
              <div className="rr-muted" style={{ fontSize: 'var(--text-xs)', marginBottom: 8 }}>仅勾选的证据会随需求记录，不勾选则不挂靠。</div>
              {evidenceQuery.isLoading ? <Skeleton rows={2} /> : evidenceItems.length === 0 ? (
                <div className="rr-muted" style={{ fontSize: 'var(--text-xs)' }}>本次分析暂无证据记录，可跳过。</div>
              ) : (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 6, maxHeight: 180, overflow: 'auto' }}>
                  {evidenceItems.slice(0, 50).map((item) => {
                    const id = item.evidence_id || item.id || '';
                    return (
                      <label key={id} style={{ display: 'flex', gap: 6, alignItems: 'flex-start', fontSize: 'var(--text-xs)', lineHeight: 1.5 }}>
                        <input
                          type="checkbox"
                          checked={selectedEvidence.has(id)}
                          onChange={(e) => {
                            setSelectedEvidence((prev) => {
                              const next = new Set(prev);
                              if (e.target.checked) next.add(id); else next.delete(id);
                              return next;
                            });
                          }}
                        />
                        <span className="rr-truncate" title={`${item.content || ''}\n${item.source_uri || ''}`}>
                          <strong>{item.evidence_type || '证据'}</strong>：{item.content || '—'}
                          {item.source_uri ? <span className="rr-muted"> · {item.source_uri}</span> : null}
                        </span>
                      </label>
                    );
                  })}
                </div>
              )}
              <FormField label="确认关联的历史知识节点 ID（可选，逗号分隔）" htmlFor="release-knowledge-ids">
                <input
                  id="release-knowledge-ids"
                  className="knowledge-input"
                  value={knowledgeNodeIds}
                  onChange={(e) => setKnowledgeNodeIds(e.target.value)}
                  placeholder="由分析结果确认后填写；只允许当前项目 approved 节点"
                  style={{ marginTop: 6 }}
                />
              </FormField>
            </div>

            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', paddingTop: 4, borderTop: '1px solid var(--color-divider)' }}>
              <Button variant="secondary" icon={<Save size={14} />} onClick={handleSaveAnalysisOnly}>
                仅保存分析（不发布）
              </Button>
              <Button
                variant="primary"
                icon={isVersionUpdate ? <Rocket size={14} /> : <Send size={14} />}
                loading={publishMutation.isPending}
                onClick={() => {
                  if (!title.trim()) { setTitleError('请填写原始需求标题'); return; }
                  if (!content.trim()) { setContentError('请填写原始需求正文'); return; }
                  setConfirmPublish(true);
                }}
              >
                {isVersionUpdate ? `发布为新版本 v${nextVersion}` : '发布为新需求 v1'}
              </Button>
            </div>
          </div>
        )}
        {!perm.canWrite && <div className="rr-banner info">当前角色仅可查看需求发布历史，发布/保存需项目写权限。</div>}
      </div>

      {requirementDocumentId != null && (
        <div className="rr-panel">
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8 }}>
            <FileText size={15} />
            <h2 className="rr-card-title" style={{ margin: 0 }}>发布后需求正文预览</h2>
          </div>
          <div style={{ maxHeight: 260, overflow: 'auto', border: '1px solid var(--color-border-light)', borderRadius: 6, padding: 10 }}>
            <MarkdownContent content={content || '_暂无需求正文_'} projectId={projectId ?? undefined} />
          </div>
        </div>
      )}

      <div className="rr-panel rr-panel--flush">
        <div style={{ padding: '12px 16px', borderBottom: '1px solid var(--color-border)', display: 'flex', alignItems: 'center', gap: 8 }}>
          <h2 className="rr-card-title" style={{ margin: 0 }}>需求发布历史</h2>
          <span className="rr-muted">共 {releases.length} 条记录</span>
        </div>
        {requirementQuery.isLoading ? <div style={{ padding: 16 }}><Skeleton variant="table" rows={4} /></div> : requirementQuery.isError ? (
          <ErrorState title="发布历史加载失败" description="暂时无法获取需求版本记录。" onRetry={() => void requirementQuery.refetch()} />
        ) : releases.length === 0 ? (
          <EmptyState icon={<Rocket size={22} />} title="暂无发布版本" description="发布原始需求后将在此展示版本历史。" />
        ) : (
          <Table<RequirementReleaseRecord> dataSource={releases} columns={columns} rowKey="id" size="small" pagination={{ pageSize: 10, showSizeChanger: false }} scroll={{ x: 780 }} />
        )}
      </div>
    </>
  );

  return (
    <div className="rr-page rr-page--workspace">
      <PageHeader
        title="需求发布"
        subtitle={projectQuery.data?.name ? `项目：${projectQuery.data.name}` : undefined}
        back
        backTo={`/sessions/${sessionId}/report`}
        backLabel="返回分析报告"
      />

      {sessionQuery.isLoading || (requirementDocumentId != null && requirementQuery.isLoading) ? (
        <div className="rr-panel"><Skeleton rows={5} /></div>
      ) : sessionQuery.isError ? (
        <div className="rr-panel"><ErrorState title="会话信息加载失败" onRetry={() => void sessionQuery.refetch()} /></div>
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          {body}
        </div>
      )}

      <Modal
        open={confirmPublish}
        title={isVersionUpdate ? `确认发布需求新版本 v${nextVersion}？` : '确认发布新需求 v1？'}
        okText="确认发布"
        cancelText="取消"
        confirmLoading={publishMutation.isPending}
        onCancel={() => setConfirmPublish(false)}
        onOk={() => publishMutation.mutate()}
      >
        <p style={{ fontSize: 'var(--text-sm)', lineHeight: 1.7 }}>
          发布标识：{requirementQuery.data?.release_code || '将在发布时生成'}；标题：{title.trim() || '（未填写）'}。
        </p>
        <p className="rr-muted" style={{ fontSize: 'var(--text-xs)' }}>
          发布的是原始需求正文，不会自动挂靠研发资产或代码模块；历史版本将保留并标记为已替代。
        </p>
      </Modal>

      <Modal
        open={!!viewRecord}
        title={viewRecord ? `${viewRecord.release_code} · v${viewRecord.version}` : '发布版本'}
        footer={null}
        onCancel={() => setViewRecord(null)}
        width={760}
      >
        {viewRecord ? (
          <div>
            <div style={{ fontWeight: 600, marginBottom: 8 }}>{viewRecord.title}</div>
            <MarkdownContent content={viewRecord.content || ''} projectId={projectId ?? undefined} />
          </div>
        ) : null}
      </Modal>
    </div>
  );
}
