import { useEffect } from 'react';
import type { ReactNode } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { useQuery, useMutation } from '@tanstack/react-query';
import { Spin, Empty, message } from 'antd';
import { RefreshCw, FileText, AlertCircle, Download } from 'lucide-react';
import ReactMarkdown from 'react-markdown';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';
import StatusTag from '@/components/ui/StatusTag';
import { generateReport, getReportContent, getReportStatus } from '@/api/reports';
import type { ReportTaskResponse } from '@/api/reports';
import { getSession, getDimensions } from '@/api/sessions';
import { getSessionEvidence } from '@/api/evidence';
import { dimensionDefs } from '@/constants/statusMappings';
import { formatDateTime } from '@/utils/format';

/** 报告任务状态展示配置：内联定义（statusMappings 中无对应映射） */
const reportStatusConfig: Record<ReportTaskResponse['status'], { color: string; bg: string; label: string }> = {
  pending: { color: '#94A3B8', bg: 'rgba(148,163,184,0.1)', label: '等待中' },
  running: { color: '#7C3AED', bg: 'rgba(124,58,237,0.1)', label: '生成中' },
  completed: { color: '#16A34A', bg: 'rgba(22,163,74,0.1)', label: '已完成' },
  failed: { color: '#DC2626', bg: 'rgba(220,38,38,0.1)', label: '失败' },
};

interface MetaRowProps {
  label: string;
  children: ReactNode;
  /** 是否为最后一行（去掉底部分隔线） */
  last?: boolean;
}

/** 元数据行：左侧标签 + 右侧值，行间用分隔线分隔 */
function MetaRow({ label, children, last = false }: MetaRowProps) {
  return (
    <div
      style={{
        display: 'flex',
        justifyContent: 'space-between',
        alignItems: 'center',
        padding: '8px 0',
        fontSize: 'var(--text-sm)',
        borderBottom: last ? 'none' : '1px solid var(--color-divider)',
      }}
    >
      <span style={{ color: 'var(--color-text-tertiary)', whiteSpace: 'nowrap' }}>{label}</span>
      <span
        style={{
          color: 'var(--color-text-primary)',
          fontWeight: 500,
          textAlign: 'right',
          minWidth: 0,
        }}
      >
        {children}
      </span>
    </div>
  );
}

interface MarkdownTableBlock {
  header: string[];
  rows: string[][];
}

type MarkdownBlock = { type: 'markdown'; text: string } | ({ type: 'table' } & MarkdownTableBlock);

function splitTableRow(line: string): string[] {
  return line
    .trim()
    .replace(/^\|/, '')
    .replace(/\|$/, '')
    .split('|')
    .map((cell) => cell.trim());
}

function isTableRow(line: string): boolean {
  const trimmed = line.trim();
  return trimmed.includes('|') && (trimmed.startsWith('|') || trimmed.endsWith('|'));
}

function isTableSeparator(line: string): boolean {
  const trimmed = line.trim();
  if (!trimmed.includes('-')) return false;
  const cells = splitTableRow(trimmed);
  return cells.length > 0 && cells.every((c) => /^:?-{2,}:?$/.test(c));
}

/** 将 Markdown 拆分为普通片段与表格片段（等价 GFM 表格渲染，兼容行间空行） */
function splitMarkdownBlocks(markdown: string): MarkdownBlock[] {
  const lines = markdown.split('\n');
  const blocks: MarkdownBlock[] = [];
  let buffer: string[] = [];
  let inCodeFence = false;
  let i = 0;

  const flush = () => {
    if (buffer.length > 0) {
      blocks.push({ type: 'markdown', text: buffer.join('\n') });
      buffer = [];
    }
  };

  while (i < lines.length) {
    const line = lines[i];
    const trimmed = line.trim();
    if (trimmed.startsWith('```')) {
      inCodeFence = !inCodeFence;
      buffer.push(line);
      i += 1;
      continue;
    }
    if (
      !inCodeFence &&
      isTableRow(line) &&
      i + 1 < lines.length &&
      isTableSeparator(lines[i + 1])
    ) {
      flush();
      const header = splitTableRow(line);
      const columnCount = header.length;
      const rows: string[][] = [];
      i += 2;
      while (i < lines.length) {
        if (isTableRow(lines[i])) {
          const cells = splitTableRow(lines[i]);
          while (cells.length < columnCount) cells.push('');
          rows.push(cells.slice(0, columnCount));
          i += 1;
          continue;
        }
        if (lines[i].trim() === '') {
          // GFM 表格行之间允许出现空行（报告生成器输出格式）：向后找到表格行则并入
          let j = i + 1;
          while (j < lines.length && lines[j].trim() === '') j += 1;
          if (j < lines.length && isTableRow(lines[j])) {
            i += 1;
            continue;
          }
        }
        break;
      }
      blocks.push({ type: 'table', header, rows });
      continue;
    }
    buffer.push(line);
    i += 1;
  }
  flush();
  return blocks;
}

function MarkdownTable({ header, rows }: MarkdownTableBlock) {
  return (
    <div style={{ overflowX: 'auto', margin: '12px 0' }}>
      <table className="markdown-table">
        <thead>
          <tr>
            {header.map((cell, idx) => (
              <th key={idx}>{cell || '\u00A0'}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, rIdx) => (
            <tr key={rIdx}>
              {row.map((cell, cIdx) => (
                <td key={cIdx}>{cell || '\u00A0'}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function ReportMarkdown({ content }: { content: string }) {
  const blocks = splitMarkdownBlocks(content);
  return (
    <>
      {blocks.map((block, idx) =>
        block.type === 'table' ? (
          <MarkdownTable key={idx} header={block.header} rows={block.rows} />
        ) : (
          <ReactMarkdown key={idx}>{block.text}</ReactMarkdown>
        ),
      )}
    </>
  );
}

export default function ReportPage() {
  const { sessionId } = useParams<{ sessionId: string }>();
  const navigate = useNavigate();

  // 触发报告生成（使用 api/reports.ts 中的 generateReport，不直接调用 client）
  const generateMutation = useMutation({
    mutationFn: () => generateReport(sessionId!),
  });

  const {
    data: generateData,
    isPending: isGenerating,
    isError: isGenerateError,
    error: generateError,
    mutate: generateMutate,
  } = generateMutation;
  const taskId = generateData?.task_id;

  // 进入页面自动触发生成报告（修复：补充依赖项，避免 lint 警告）
  useEffect(() => {
    if (sessionId && !generateData && !isGenerating) {
      generateMutate();
    }
  }, [sessionId, generateData, isGenerating, generateMutate]);

  // 轮询报告状态：仅在 taskId 存在时启用，pending/running 时每 3s 轮询
  const { data: reportStatus, isLoading: statusLoading } = useQuery({
    queryKey: ['report-status', taskId],
    queryFn: () => getReportStatus(taskId!),
    enabled: !!taskId,
    refetchInterval: (query) => {
      const st = query.state.data?.status;
      return st === 'pending' || st === 'running' ? 3000 : false;
    },
  });

  // 获取会话信息（用于推理步数、分析时间）
  const { data: session } = useQuery({
    queryKey: ['session', sessionId],
    queryFn: () => getSession(sessionId!),
    enabled: !!sessionId,
  });

  // 获取证据列表（用于证据数量统计；limit 取较大值以近似全量计数）
  const { data: evidenceData } = useQuery({
    queryKey: ['session-evidence-count', sessionId],
    queryFn: () => getSessionEvidence(sessionId!, { limit: 1000 }),
    enabled: !!sessionId,
  });

  // 获取维度状态（用于计算维度完整度）
  const { data: dimensionsData } = useQuery({
    queryKey: ['session-dimensions', sessionId],
    queryFn: () => getDimensions(sessionId!),
    enabled: !!sessionId,
  });

  const { data: reportContent } = useQuery({
    queryKey: ['report-content', taskId],
    queryFn: () => getReportContent(taskId!),
    enabled: !!taskId && reportStatus?.status === 'completed',
  });

  const status = reportStatus?.status;
  const statusCfg = status ? reportStatusConfig[status] : null;
  const content = reportContent?.content ?? null;
  const evidenceCount = evidenceData?.items.length ?? 0;
  const isPolling = status === 'pending' || status === 'running';

  // 计算维度完整度：已评估（非 pending）的维度 / 总维度数，兼容字符串与对象格式
  const dimensionCompleteness = (() => {
    const dims = dimensionsData?.dimensions as Record<string, unknown> | undefined;
    if (!dims || typeof dims.status === 'string') return '-';
    const total = dimensionDefs.length;
    if (total === 0) return '-';
    let evaluated = 0;
    for (const def of dimensionDefs) {
      const val = dims[def.id];
      const status = typeof val === 'string'
        ? val
        : (val && typeof val === 'object' ? String((val as Record<string, unknown>).status ?? 'pending') : 'pending');
      if (status && status !== 'pending') evaluated++;
    }
    return `${Math.round((evaluated / total) * 100)}%`;
  })();

  /** 渲染左列报告内容：根据状态切换不同视图 */
  function renderReportContent(): ReactNode {
    // 生成中：Spin + 进度文本
    if (isGenerating || statusLoading || isPolling) {
      return (
        <div
          style={{
            background: 'var(--color-surface)',
            border: '1px solid var(--color-border)',
            borderRadius: 'var(--radius-md)',
            padding: '60px 24px',
            textAlign: 'center',
          }}
        >
          <Spin size="large" />
          <p
            style={{
              margin: '16px 0 0 0',
              fontSize: 'var(--text-sm)',
              color: 'var(--color-text-tertiary)',
            }}
          >
            {status === 'pending' ? '任务排队中，请稍候...' : 'AI 正在生成分析报告，请稍候...'}
          </p>
        </div>
      );
    }

    // 生成失败：错误信息 + 重新生成按钮
    if (status === 'failed' || isGenerateError) {
      const errorMsg = reportStatus?.error || String(generateError ?? '未知错误');
      return (
        <div
          style={{
            background: 'var(--color-surface)',
            border: '1px solid var(--color-border)',
            borderRadius: 'var(--radius-md)',
            padding: '40px 24px',
            textAlign: 'center',
          }}
        >
          <AlertCircle size={32} style={{ color: 'var(--state-error)', marginBottom: '12px' }} />
          <p
            style={{
              margin: '0 0 8px 0',
              fontSize: 'var(--text-base)',
              fontWeight: 500,
              color: 'var(--color-text-primary)',
            }}
          >
            报告生成失败
          </p>
          <p
            style={{
              margin: '0 0 16px 0',
              fontSize: 'var(--text-sm)',
              color: 'var(--color-text-tertiary)',
              wordBreak: 'break-word',
            }}
          >
            {errorMsg}
          </p>
          <Button variant="ghost" icon={<RefreshCw size={14} />} onClick={() => generateMutate()}>
            重新生成
          </Button>
        </div>
      );
    }

    // 已完成且有内容：渲染 Markdown
    if (status === 'completed' && content) {
      return (
        <div
          style={{
            background: 'var(--color-surface)',
            border: '1px solid var(--color-border)',
            borderRadius: 'var(--radius-md)',
            padding: '24px 28px 28px',
          }}
        >
          <div className="markdown-body" style={{ fontSize: 'var(--text-sm)', lineHeight: 1.625 }}>
            <ReportMarkdown content={content} />
          </div>
        </div>
      );
    }

    // 已完成但内容为空
    if (status === 'completed' && !content) {
      return (
        <div
          style={{
            background: 'var(--color-surface)',
            border: '1px solid var(--color-border)',
            borderRadius: 'var(--radius-md)',
            padding: '40px 24px',
          }}
        >
          <Empty description="报告已生成，但内容为空" />
        </div>
      );
    }

    // 兜底：尚未生成，显示生成按钮
    return (
      <div
        style={{
          background: 'var(--color-surface)',
          border: '1px solid var(--color-border)',
          borderRadius: 'var(--radius-md)',
          padding: '40px 24px',
          textAlign: 'center',
        }}
      >
        <FileText size={32} style={{ color: 'var(--color-text-quaternary)', marginBottom: '12px' }} />
        <p
          style={{
            margin: '0 0 16px 0',
            fontSize: 'var(--text-sm)',
            color: 'var(--color-text-tertiary)',
          }}
        >
          报告尚未生成
        </p>
        <Button variant="primary" icon={<RefreshCw size={14} />} onClick={() => generateMutate()}>
          生成报告
        </Button>
      </div>
    );
  }

  const handleDownload = () => {
    if (!content) {
      message.warning('报告尚未生成完成');
      return;
    }
    const blob = new Blob([content], { type: 'text/markdown;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `reqradar-report-${sessionId ? sessionId.slice(0, 8) : 'session'}.md`;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div>
      <PageHeader
        title="分析报告"
        back
        backTo={sessionId ? `/sessions/${sessionId}` : '/sessions'}
        actions={
          sessionId ? (
            <>
              <Button
                variant="ghost"
                size="small"
                icon={<FileText size={14} />}
                onClick={() => navigate(`/sessions/${sessionId}/report/release`)}
              >
                版本发布
              </Button>
              <Button
                variant="ghost"
                size="small"
                icon={<Download size={14} />}
                disabled={!content}
                onClick={handleDownload}
              >
                下载 Markdown
              </Button>
            </>
          ) : undefined
        }
      />

      {/* 双列布局：左列报告内容 + 右列元数据卡；窄视口下由 .report-layout 媒体查询切为单列 */}
      <div className="report-layout">
        {/* 左列：发布栏（sticky） + 报告内容 */}
        <div style={{ minWidth: 0 }}>
          {/* 发布栏 */}
          <div
            style={{
              position: 'sticky',
              top: 0,
              zIndex: 10,
              background: 'var(--color-surface)',
              border: '1px solid var(--color-border)',
              borderRadius: 'var(--radius-md)',
              padding: '12px 20px',
              marginBottom: '20px',
              display: 'flex',
              alignItems: 'center',
              gap: '12px',
              flexWrap: 'wrap',
            }}
          >
            {statusCfg && (
              <StatusTag color={statusCfg.color} bg={statusCfg.bg} label={statusCfg.label} />
            )}
            {session?.requirement_text && (
              <span
                title={session.requirement_text}
                style={{
                  fontSize: 'var(--text-sm)',
                  color: 'var(--color-text-secondary)',
                  fontWeight: 500,
                  maxWidth: '420px',
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                  whiteSpace: 'nowrap',
                }}
              >
                {session.requirement_text}
              </span>
            )}
            <div style={{ flex: 1 }} />
          </div>

          {renderReportContent()}
        </div>

        {/* 右列：报告元数据卡（sticky） */}
        <div>
          <div
            className="report-meta-sticky"
            style={{
              background: 'var(--color-surface)',
              border: '1px solid var(--color-border)',
              borderRadius: 'var(--radius-md)',
              padding: '16px 20px',
            }}
          >
            <h3
              style={{
                fontSize: 'var(--text-base)',
                fontWeight: 600,
                color: 'var(--color-text-primary)',
                margin: '0 0 12px 0',
              }}
            >
              报告信息
            </h3>

            <MetaRow label="需求摘要">
              <span
                title={session?.requirement_text ?? undefined}
                style={{
                  fontSize: 'var(--text-xs)',
                  color: 'var(--color-text-secondary)',
                  maxWidth: '220px',
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                  whiteSpace: 'nowrap',
                }}
              >
                {session?.requirement_text || '-'}
              </span>
            </MetaRow>
            <MetaRow label="分析时间">{formatDateTime(session?.started_at)}</MetaRow>
            <MetaRow label="推理步骤数">{session?.total_reasoning_steps ?? '-'}</MetaRow>
            <MetaRow label="证据数量">{`${evidenceCount} 条`}</MetaRow>
            <MetaRow label="维度完整度" last>
              {dimensionCompleteness}
            </MetaRow>
          </div>
        </div>
      </div>
    </div>
  );
}
