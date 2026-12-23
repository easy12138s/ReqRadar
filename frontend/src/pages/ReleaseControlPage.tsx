import { useMemo, useState } from 'react';
import { useParams } from 'react-router-dom';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { Table, Spin, Empty, message, Input, Modal } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { Rocket, Eye, Send, AlertCircle } from 'lucide-react';
import ReactMarkdown from 'react-markdown';
import { getSession } from '@/api/sessions';
import { getProject } from '@/api/projects';
import { listReleases, createRelease, publishRelease } from '@/api/releases';
import type { ReleaseRecord } from '@/api/releases';
import { releaseStatusConfig } from '@/constants/statusMappings';
import { formatDateTime } from '@/utils/format';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';
import StatusTag from '@/components/ui/StatusTag';

/* ===================== 辅助函数 ===================== */

/**
 * 根据当前 session 生成 Release Code
 * 规则：REL-{sessionShortId}，便于在版本列表中追溯到来源会话
 */
function buildReleaseCode(sessionId: string): string {
  const short = sessionId.replace(/-/g, '').slice(0, 8).toUpperCase();
  return `REL-${short}`;
}

/** 根据已有 release 列表计算下一个版本号（取最大 version + 1，无记录则从 1 开始） */
function nextVersion(releases: ReleaseRecord[]): number {
  if (releases.length === 0) return 1;
  return releases.reduce((max, r) => (r.version > max ? r.version : max), 0) + 1;
}

/** 解析 release status 对应的展示配置，未命中时回退为 draft 样式 */
function getReleaseStatusCfg(status: string) {
  return releaseStatusConfig[status] ?? { color: '#6B7280', bg: 'rgba(107,114,128,0.1)', label: status || '未知' };
}

/* ===================== 主组件 ===================== */

/**
 * 版本发布控制页
 * 路由：/sessions/:sessionId/report/release
 * 展示当前会话所属项目的发布历史，并支持基于当前会话创建并发布新版本
 */
export default function ReleaseControlPage() {
  const { sessionId } = useParams<{ sessionId: string }>();
  const queryClient = useQueryClient();
  const [title, setTitle] = useState('');
  const [content, setContent] = useState('');

  // 详情弹窗状态：record 为 null 时表示弹窗关闭
  const [viewModal, setViewModal] = useState<{ open: boolean; record: ReleaseRecord | null }>({
    open: false,
    record: null,
  });

  // 先通过 session 拿到 project_id，再拉取发布列表
  const { data: session, isLoading: sessionLoading, isError: sessionError } = useQuery({
    queryKey: ['session', sessionId],
    queryFn: () => getSession(sessionId!),
    enabled: !!sessionId,
  });

  const projectId = session?.project_id ?? null;
  const { data: project } = useQuery({
    queryKey: ['project', projectId],
    queryFn: () => getProject(projectId!),
    enabled: !!projectId,
    staleTime: 60_000,
  });

  const {
    data: releasesData,
    isLoading: releasesLoading,
    isError: releasesError,
  } = useQuery({
    queryKey: ['releases', projectId],
    queryFn: () => listReleases(projectId!),
    enabled: !!projectId,
  });

  // 包裹 useMemo 避免 ?? [] 在每次渲染生成新数组引用，导致下游 useMemo 失稳
  const releases = useMemo(() => releasesData?.items ?? [], [releasesData]);
  // 下一版本号：基于已有记录自动递增
  const upcomingVersion = useMemo(() => nextVersion(releases), [releases]);
  // Release Code：基于当前会话生成（会话缺失时给空串，输入框显示占位）
  const upcomingReleaseCode = sessionId ? buildReleaseCode(sessionId) : '';

  // 创建 + 发布：先 createRelease 拿到 release_id，再 publishRelease 触发发布
  const publishMutation = useMutation({
    mutationFn: async () => {
      const created = await createRelease(projectId!, {
        release_code: upcomingReleaseCode,
        version: upcomingVersion,
        title: title.trim(),
        content: content.trim(),
      });
      return publishRelease(created.id);
    },
    onSuccess: () => {
      message.success('版本已发布');
      setTitle('');
      setContent('');
      void queryClient.invalidateQueries({ queryKey: ['releases', projectId] });
    },
    onError: (err: unknown) => {
      message.error(err instanceof Error ? err.message : '发布失败，请稍后重试');
    },
  });

  /** 重新发布已存在的草稿 */
  const handlePublishExisting = (record: ReleaseRecord) => {
    publishRelease(record.id)
      .then(() => {
        message.success(`版本 ${record.release_code} 已发布`);
        void queryClient.invalidateQueries({ queryKey: ['releases', projectId] });
      })
      .catch((err: unknown) => {
        message.error(err instanceof Error ? err.message : '发布失败，请稍后重试');
      });
  };

  const canSubmit = !!projectId && title.trim().length > 0 && !publishMutation.isPending;

  // 详情弹窗当前记录的状态展示配置（record 为空时给 null，渲染时跳过）
  const viewStatusCfg = viewModal.record ? getReleaseStatusCfg(viewModal.record.status) : null;

  /* ===================== 表格列定义 ===================== */

  const columns: ColumnsType<ReleaseRecord> = [
    {
      title: 'Release Code',
      dataIndex: 'release_code',
      key: 'release_code',
      width: 180,
      render: (code: string) => (
        <span style={{ fontFamily: 'var(--font-mono)', fontSize: 'var(--text-sm)', color: 'var(--color-text-primary)', fontWeight: 500 }}>
          {code}
        </span>
      ),
    },
    {
      title: '标题',
      dataIndex: 'title',
      key: 'title',
      ellipsis: true,
      render: (t: string) => (
        <span style={{ color: 'var(--color-text-primary)' }}>{t || '-'}</span>
      ),
    },
    {
      title: '版本',
      dataIndex: 'version',
      key: 'version',
      width: 90,
      sorter: (a, b) => a.version - b.version,
      render: (v: number) => (
        <span style={{ fontFamily: 'var(--font-mono)', color: 'var(--color-text-secondary)' }}>v{v}</span>
      ),
    },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      width: 110,
      render: (status: string) => {
        const cfg = getReleaseStatusCfg(status);
        return <StatusTag color={cfg.color} bg={cfg.bg} label={cfg.label} size="small" />;
      },
    },
    {
      title: '发布时间',
      dataIndex: 'published_at',
      key: 'published_at',
      width: 150,
      sorter: (a, b) => {
        const ta = a.published_at ? new Date(a.published_at).getTime() : 0;
        const tb = b.published_at ? new Date(b.published_at).getTime() : 0;
        return ta - tb;
      },
      render: (t: string | null) => (
        <span style={{ color: 'var(--color-text-tertiary)', fontSize: 'var(--text-xs)' }}>
          {formatDateTime(t)}
        </span>
      ),
    },
    {
      title: '操作',
      key: 'action',
      width: 140,
      render: (_: unknown, record: ReleaseRecord) => {
        // 已发布或终态版本只允许查看；草稿状态允许直接发布
        const isDraft = record.status === 'draft';
        return (
          <div style={{ display: 'flex', gap: '8px' }}>
            <Button
              variant="ghost"
              size="small"
              icon={<Eye size={13} />}
              onClick={() => setViewModal({ open: true, record })}
            >
              查看
            </Button>
            {isDraft && (
              <Button
                variant="primary"
                size="small"
                icon={<Send size={13} />}
                onClick={() => handlePublishExisting(record)}
              >
                发布
              </Button>
            )}
          </div>
        );
      },
    },
  ];

  /* ===================== 渲染 ===================== */

  if (sessionLoading) {
    return (
      <div style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', height: '400px' }}>
        <Spin size="large" />
      </div>
    );
  }

  if (sessionError || !sessionId) {
    return (
      <div>
        <PageHeader title="版本发布控制" back backTo={sessionId ? `/sessions/${sessionId}/report` : '/sessions'} />
        <div style={emptyBoxStyle}>
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="加载会话信息失败，请稍后重试" />
        </div>
      </div>
    );
  }

  return (
    <div>
      <PageHeader
        back
        backTo={`/sessions/${sessionId}/report`}
        title="版本发布控制"
        subtitle={project?.name ? `项目：${project.name}` : undefined}
      />

      {/* 发布列表 */}
      <section style={{ marginBottom: '20px' }}>
        <div style={sectionHeaderStyle}>
          <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
            <Rocket size={16} style={{ color: 'var(--color-text-secondary)' }} />
            <h2 style={sectionTitleStyle}>发布历史</h2>
          </div>
          <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>
            共 {releases.length} 条记录
          </span>
        </div>

        <div style={tableBoxStyle}>
          {releasesLoading ? (
            <div style={{ display: 'flex', justifyContent: 'center', padding: '48px 0' }}>
              <Spin />
            </div>
          ) : releasesError ? (
            <div style={{ padding: '48px 0' }}>
              <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="加载发布列表失败，请稍后重试" />
            </div>
          ) : releases.length === 0 ? (
            <div style={{ padding: '48px 0' }}>
              <Empty description="暂无发布记录" />
            </div>
          ) : (
            <Table<ReleaseRecord>
              dataSource={releases}
              columns={columns}
              rowKey="id"
              size="small"
              pagination={{ pageSize: 10, showSizeChanger: false }}
            />
          )}
        </div>
      </section>

      {/* 发布工作流 */}
      <section>
        <div style={sectionHeaderStyle}>
          <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
            <Send size={16} style={{ color: 'var(--color-text-secondary)' }} />
            <h2 style={sectionTitleStyle}>新建发布</h2>
          </div>
        </div>

        <div style={workflowCardStyle}>
          {/* 只读字段：Release Code + 版本 */}
          <div style={readOnlyGridStyle}>
            <div>
              <label style={fieldLabelStyle}>Release Code</label>
              <input
                value={upcomingReleaseCode}
                readOnly
                placeholder="待会话加载..."
                style={readOnlyInputStyle}
              />
            </div>
            <div>
              <label style={fieldLabelStyle}>版本号</label>
              <input
                value={`v${upcomingVersion}`}
                readOnly
                style={readOnlyInputStyle}
              />
            </div>
          </div>

          {/* 标题 */}
          <div style={{ marginBottom: '16px' }}>
            <label style={fieldLabelStyle}>
              标题 <span style={{ color: 'var(--state-error)' }}>*</span>
            </label>
            <Input
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="请输入发布标题，例如：v1.2.0 - 用户中心重构"
              maxLength={120}
              style={textInputStyle}
            />
          </div>

          {/* 发布说明 */}
          <div style={{ marginBottom: '20px' }}>
            <label style={fieldLabelStyle}>发布说明</label>
            <Input.TextArea
              value={content}
              onChange={(e) => setContent(e.target.value)}
              placeholder="请输入发布说明，支持多行描述本次发布的变更内容..."
              autoSize={{ minRows: 4, maxRows: 10 }}
              style={textareaStyle}
            />
          </div>

          {/* 操作区 */}
          <div style={actionBarStyle}>
            {publishMutation.isError && (
              <span style={errorTextStyle}>
                <AlertCircle size={13} style={{ verticalAlign: 'middle' }} />
                {publishMutation.error instanceof Error ? publishMutation.error.message : '发布失败，请重试'}
              </span>
            )}
            <Button
              variant="accent"
              icon={<Send size={14} />}
              disabled={!canSubmit}
              onClick={() => publishMutation.mutate()}
            >
              {publishMutation.isPending ? '发布中...' : '确认发布'}
            </Button>
          </div>
        </div>
      </section>

      {/* 发布详情弹窗：点击"查看"按钮时展示该 release 的完整信息 */}
      <Modal
        title={viewModal.record ? `发布详情 - ${viewModal.record.release_code}` : '发布详情'}
        open={viewModal.open}
        onCancel={() => setViewModal({ open: false, record: null })}
        footer={[
          <Button key="ok" variant="primary" onClick={() => setViewModal({ open: false, record: null })}>
            确定
          </Button>,
        ]}
        width={680}
      >
        {viewModal.record && viewStatusCfg && (
          <div>
            {/* 元信息网格 */}
            <div style={detailGridStyle}>
              <div>
                <div style={detailLabelStyle}>Release Code</div>
                <div style={detailMonoValueStyle}>{viewModal.record.release_code}</div>
              </div>
              <div>
                <div style={detailLabelStyle}>版本</div>
                <div style={detailMonoValueStyle}>v{viewModal.record.version}</div>
              </div>
              <div>
                <div style={detailLabelStyle}>状态</div>
                <div>
                  <StatusTag
                    color={viewStatusCfg.color}
                    bg={viewStatusCfg.bg}
                    label={viewStatusCfg.label}
                    size="small"
                  />
                </div>
              </div>
              <div>
                <div style={detailLabelStyle}>创建时间</div>
                <div style={detailValueStyle}>{formatDateTime(viewModal.record.created_at)}</div>
              </div>
              <div>
                <div style={detailLabelStyle}>发布时间</div>
                <div style={detailValueStyle}>{formatDateTime(viewModal.record.published_at)}</div>
              </div>
            </div>

            {/* 标题 */}
            <div style={detailSectionStyle}>
              <div style={detailLabelStyle}>标题</div>
              <div style={detailValueStyle}>{viewModal.record.title || '-'}</div>
            </div>

            {/* 发布说明：content 为 Markdown 文本，使用 ReactMarkdown 渲染；空内容给出占位提示 */}
            <div style={detailSectionStyle}>
              <div style={detailLabelStyle}>发布说明</div>
              {viewModal.record.content ? (
                <div className="markdown-body" style={markdownBoxStyle}>
                  <ReactMarkdown>{viewModal.record.content}</ReactMarkdown>
                </div>
              ) : (
                <div style={emptyContentStyle}>暂无发布说明</div>
              )}
            </div>
          </div>
        )}
      </Modal>
    </div>
  );
}

/* ===================== 共享样式 ===================== */

const emptyBoxStyle = {
  background: 'var(--color-surface)',
  border: '1px solid var(--color-border)',
  borderRadius: 'var(--radius-lg)',
  padding: '48px 0',
  textAlign: 'center',
} as const;

const sectionHeaderStyle = {
  display: 'flex',
  alignItems: 'center',
  justifyContent: 'space-between',
  marginBottom: '12px',
} as const;

const sectionTitleStyle = {
  fontSize: 'var(--text-base)',
  fontWeight: 600,
  color: 'var(--color-text-primary)',
  margin: 0,
} as const;

const tableBoxStyle = {
  background: 'var(--color-surface)',
  border: '1px solid var(--color-border)',
  borderRadius: 'var(--radius-lg)',
  overflow: 'hidden',
} as const;

const workflowCardStyle = {
  background: 'var(--color-surface)',
  border: '1px solid var(--color-border)',
  borderRadius: 'var(--radius-lg)',
  padding: '24px',
} as const;

const readOnlyGridStyle = {
  display: 'grid',
  gridTemplateColumns: '1fr 1fr',
  gap: '16px',
  marginBottom: '16px',
} as const;

const fieldLabelStyle = {
  display: 'block',
  fontSize: 'var(--text-xs)',
  fontWeight: 500,
  color: 'var(--color-text-secondary)',
  marginBottom: '6px',
} as const;

const readOnlyInputStyle = {
  width: '100%',
  height: '32px',
  padding: '0 12px',
  fontSize: 'var(--text-sm)',
  fontFamily: 'var(--font-mono)',
  color: 'var(--color-text-secondary)',
  background: 'var(--color-bg-secondary)',
  border: '1px solid var(--color-border)',
  borderRadius: 'var(--radius-sm)',
  outline: 'none',
  boxSizing: 'border-box',
} as const;

const textInputStyle = {
  width: '100%',
  height: '36px',
} as const;

const textareaStyle = {
  width: '100%',
  fontFamily: 'inherit',
} as const;

const actionBarStyle = {
  display: 'flex',
  alignItems: 'center',
  justifyContent: 'flex-end',
  gap: '12px',
  paddingTop: '16px',
  borderTop: '1px solid var(--color-divider)',
} as const;

const errorTextStyle = {
  display: 'inline-flex',
  alignItems: 'center',
  gap: '4px',
  fontSize: 'var(--text-xs)',
  color: 'var(--state-error)',
  marginRight: 'auto',
} as const;

/* ===================== 详情弹窗样式 ===================== */

const detailGridStyle = {
  display: 'grid',
  gridTemplateColumns: '1fr 1fr',
  gap: '16px',
  marginBottom: '20px',
} as const;

const detailLabelStyle = {
  fontSize: 'var(--text-xs)',
  fontWeight: 500,
  color: 'var(--color-text-tertiary)',
  marginBottom: '4px',
} as const;

const detailValueStyle = {
  fontSize: 'var(--text-sm)',
  color: 'var(--color-text-primary)',
} as const;

const detailMonoValueStyle = {
  fontFamily: 'var(--font-mono)',
  fontSize: 'var(--text-sm)',
  color: 'var(--color-text-primary)',
} as const;

const detailSectionStyle = {
  marginBottom: '16px',
} as const;

const markdownBoxStyle = {
  background: 'var(--color-bg-secondary)',
  border: '1px solid var(--color-border)',
  borderRadius: 'var(--radius-sm)',
  padding: '16px',
  fontSize: 'var(--text-sm)',
  lineHeight: 1.625,
  maxHeight: '400px',
  overflow: 'auto',
} as const;

const emptyContentStyle = {
  fontSize: 'var(--text-sm)',
  color: 'var(--color-text-tertiary)',
  fontStyle: 'italic',
} as const;
