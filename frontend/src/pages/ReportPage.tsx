import { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { useMutation, useQuery } from '@tanstack/react-query';
import { message } from 'antd';
import { Download, FileText, RefreshCw } from 'lucide-react';
import { generateReport, getReportContent, getReportStatus } from '@/api/reports';
import { getDimensions, getSession } from '@/api/sessions';
import { getAllSessionEvidence } from '@/api/evidence';
import { dimensionDefs, reportStatusConfig } from '@/constants/statusMappings';
import { formatDateTime, sanitizeDisplayText } from '@/utils/format';
import { extractErrorMessage } from '@/utils/errors';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';
import StatusBadge from '@/components/ui/StatusBadge';
import MarkdownContent, { extractMarkdownHeadings } from '@/components/ui/MarkdownContent';
import EvidenceList from '@/components/evidence/EvidenceList';
import Skeleton from '@/components/ui/Skeleton';
import ErrorState from '@/components/ui/ErrorState';
import EmptyState from '@/components/ui/EmptyState';
import DefinitionList from '@/components/ui/DefinitionList';
import SessionViewTabs from '@/components/analysis/SessionViewTabs';
import AnalysisContextBar from '@/components/analysis/AnalysisContextBar';
import ExecutionTracePanel from '@/components/analysis/ExecutionTracePanel';
import { useAnalysisScope } from '@/context/AnalysisContext';
import { analysisPaths } from '@/utils/analysisContext';

function storageKey(sessionId: string) {
  return `rr-report-task:${sessionId}`;
}

function readStoredTaskId(sessionId: string): string | null {
  try {
    return localStorage.getItem(storageKey(sessionId));
  } catch {
    return null;
  }
}

/** 报告正文中的 ISO 时间与英文可信度仅在渲染层本地化，不改动存储内容或代码块。 */
export function localizeReportMarkdown(content: string): string {
  const confMap: Record<string, string> = { high: '高', medium: '中', low: '低' };
  const localizeText = (text: string) => text
    .replace(/\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})/g, (m) => formatDateTime(m))
    .replace(/(内容可信度\s*[:：]?\s*)(high|medium|low)\b/gi, (_m, p1: string, p2: string) => `${p1}${confMap[p2.toLowerCase()] ?? p2}`)
    .replace(/(可信度\s*[:：]\s*)(high|medium|low)\b/gi, (_m, p1: string, p2: string) => `${p1}${confMap[p2.toLowerCase()] ?? p2}`);
  return content
    .split(/(```[\s\S]*?```)/g)
    .map((part) => (part.startsWith('```') ? part : localizeText(part)))
    .join('');
}

function errorStatus(err: unknown): number | undefined {
  return (err as { response?: { status?: number } } | null)?.response?.status;
}

export default function ReportPage() {
  const { sessionId = '' } = useParams<{ sessionId: string }>();
  const navigate = useNavigate();
  const scope = useAnalysisScope();
  const paths = analysisPaths(scope);
  const isProjectScope = scope.kind === 'project';
  const [taskId, setTaskId] = useState<string | null>(() => (sessionId ? readStoredTaskId(sessionId) : null));
  const [discardedEmbeddedTask, setDiscardedEmbeddedTask] = useState(false);
  const [highlightCode, setHighlightCode] = useState<string | null>(null);
  const markdownRef = useRef<HTMLDivElement>(null);

  const sessionQuery = useQuery({ queryKey: ['session', sessionId], queryFn: () => getSession(sessionId), enabled: !!sessionId });
  const evidenceQuery = useQuery({ queryKey: ['session-evidence', sessionId], queryFn: () => getAllSessionEvidence(sessionId), enabled: !!sessionId });
  const dimensionsQuery = useQuery({ queryKey: ['session-dimensions', sessionId], queryFn: () => getDimensions(sessionId), enabled: !!sessionId });

  // 兼容 session.report_data 中已有 task_id/content（不新增接口）
  const embeddedReport = sessionQuery.data?.report_data as Record<string, unknown> | null | undefined;
  const embeddedTaskId = typeof embeddedReport?.task_id === 'string' ? embeddedReport.task_id : null;
  const embeddedContent = typeof embeddedReport?.content === 'string' ? embeddedReport.content : null;
  const effectiveTaskId = taskId ?? (discardedEmbeddedTask ? null : embeddedTaskId);

  useEffect(() => {
    if (!taskId && embeddedTaskId && !discardedEmbeddedTask) setTaskId(embeddedTaskId);
  }, [taskId, embeddedTaskId, discardedEmbeddedTask]);

  const generateMutation = useMutation({
    mutationFn: () => generateReport(sessionId),
    onSuccess: (res) => {
      setTaskId(res.task_id);
      try { localStorage.setItem(storageKey(sessionId), res.task_id); } catch { /* ignore */ }
      message.success('已开始生成报告');
    },
  });

  const statusQuery = useQuery({
    queryKey: ['report-status', effectiveTaskId],
    queryFn: () => getReportStatus(effectiveTaskId!),
    enabled: !!effectiveTaskId,
    refetchInterval: (q) => {
      const st = q.state.data?.status;
      return st === 'pending' || st === 'running' ? 3000 : false;
    },
    retry: false,
  });
  const status = effectiveTaskId ? statusQuery.data?.status : undefined;
  const contentQuery = useQuery({
    queryKey: ['report-content', effectiveTaskId],
    queryFn: () => getReportContent(effectiveTaskId!),
    enabled: !!effectiveTaskId && status === 'completed',
    retry: false,
  });
  const rawContent = embeddedContent ?? contentQuery.data?.content ?? null;
  const content = useMemo(() => (rawContent ? localizeReportMarkdown(rawContent) : null), [rawContent]);
  const headings = useMemo(() => (content ? extractMarkdownHeadings(content) : []), [content]);
  const session = sessionQuery.data;
  const evidenceItems = evidenceQuery.data?.items ?? [];
  const statusErrorStatus = statusQuery.isError ? errorStatus(statusQuery.error) : undefined;
  const statusError = statusQuery.isError && statusErrorStatus !== 404;
  const statusCfg = status
    ? reportStatusConfig[status]
    : statusError
      ? { label: '状态获取失败', tone: 'warning' as const }
      : reportStatusConfig.not_generated;
  const generating = generateMutation.isPending || status === 'pending' || status === 'running';
  const failed = status === 'failed' || generateMutation.isError;
  const contentError = contentQuery.isError && !content;
  const sessionStatus = String(session?.status ?? '').toUpperCase();
  const reportable = ['COMPLETED', 'FAILED', 'CANCELLED', 'TIMEOUT', 'ABORTED'].includes(sessionStatus);
  const canonicalTaskId = effectiveTaskId;

  // 本地存储/内嵌的旧 task id 返回 404 时视为未生成，避免误报失败或重复生成。
  useEffect(() => {
    if (!statusQuery.isError || statusErrorStatus !== 404 || !effectiveTaskId) return;
    try { localStorage.removeItem(storageKey(sessionId)); } catch { /* ignore */ }
    if (taskId === effectiveTaskId) setTaskId(null);
    if (embeddedTaskId === effectiveTaskId) setDiscardedEmbeddedTask(true);
  }, [statusQuery.isError, statusErrorStatus, effectiveTaskId, taskId, embeddedTaskId, sessionId]);

  const dimensionCompleteness = (() => {
    const dims = dimensionsQuery.data?.dimensions as Record<string, unknown> | undefined;
    if (!dims || typeof dims.status === 'string') return '—';
    const evaluated = dimensionDefs.filter((def) => {
      const val = dims[def.id];
      const st = typeof val === 'string' ? val : val && typeof val === 'object' ? String((val as Record<string, unknown>).status ?? 'pending') : 'pending';
      return st && st !== 'pending';
    }).length;
    return `${evaluated}/${dimensionDefs.length} · ${Math.round((evaluated / dimensionDefs.length) * 100)}%`;
  })();

  const handleCitation = (code: string) => {
    setHighlightCode(code);
    window.setTimeout(() => {
      document.getElementById(`evidence-${code}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }, 30);
    if (!evidenceItems[Number(code.slice(1)) - 1]) message.info(`未在当前证据清单中找到 ${code}`);
  };

  const handleDownload = () => {
    if (!rawContent) return;
    const blob = new Blob([rawContent], { type: 'text/markdown;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `reqradar-report-${sessionId.slice(0, 8)}.md`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const infoItems = [
    { label: '需求摘要', value: sanitizeDisplayText(session?.requirement_text) || '—' },
    { label: '分析时间', value: formatDateTime(session?.started_at ?? session?.created_at) },
    { label: '推理步骤', value: session?.total_reasoning_steps ?? '—' },
    { label: '证据数量', value: `${evidenceItems.length} 条` },
    { label: '维度完整度', value: dimensionCompleteness },
    { label: '生成时间', value: statusQuery.data?.completed_at ? formatDateTime(statusQuery.data.completed_at) : '—' },
  ];

  return (
    <div className="rr-page rr-page--workspace">
      <PageHeader
        title="分析报告"
        subtitle={session?.requirement_text ? sanitizeDisplayText(session.requirement_text, 80) : undefined}
        back
        backTo={paths.list}
        backLabel={isProjectScope ? '返回变更分析' : '返回分析中心'}
        actions={
          <>
            <StatusBadge label={statusCfg?.label ?? '未生成'} tone={statusCfg?.tone ?? 'neutral'} />
            <Button variant="secondary" size="sm" icon={<Download size={14} />} disabled={!rawContent} onClick={handleDownload}>下载 Markdown</Button>
          </>
        }
      />

      <AnalysisContextBar />
      <SessionViewTabs sessionId={sessionId} active="report" />

      <div className="rr-layout-toc rr-layout-toc--reading">
        <nav className="rr-toc" aria-label="报告目录">
          {headings.length === 0 ? <span className="rr-muted">报告生成后显示目录</span> : headings.map((h) => (
            <a key={h.id} href={`#${h.id}`} style={{ paddingLeft: 8 + (h.level - 1) * 10 }}>{h.text}</a>
          ))}
        </nav>

        <div style={{ minWidth: 0 }}>
          {content ? (
            <div className="rr-panel rr-panel--lg" ref={markdownRef}>
              <MarkdownContent content={content} onCitationClick={handleCitation} />
            </div>
          ) : statusQuery.isLoading || (generating && !content) ? (
            <div className="rr-panel">
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 12 }}>
                <RefreshCw size={16} style={{ color: 'var(--rr-accent)' }} />
                <strong style={{ fontSize: 'var(--text-sm)' }}>{status === 'pending' ? '报告任务排队中…' : 'AI 正在生成分析报告…'}</strong>
                {canonicalTaskId && <span className="rr-muted">可离开页面，稍后返回继续查看</span>}
              </div>
              <Skeleton rows={8} />
            </div>
          ) : statusError ? (
            <div className="rr-panel">
              <ErrorState
                title="报告状态暂时无法获取"
                description="查询报告生成状态失败，请重试；不会因此自动创建新的生成任务。"
                onRetry={() => void statusQuery.refetch()}
                retryLabel="重试查询"
                extra={<Button variant="ghost" size="sm" onClick={() => navigate(paths.events(sessionId))}>查看事件流</Button>}
              />
            </div>
          ) : contentError ? (
            <div className="rr-panel">
              <ErrorState
                title="报告内容加载失败"
                description="报告已生成但内容加载失败，请重试；不会因此自动创建新的生成任务。"
                onRetry={() => void contentQuery.refetch()}
                retryLabel="重试加载"
                extra={<Button variant="ghost" size="sm" onClick={() => navigate(paths.events(sessionId))}>查看事件流</Button>}
              />
            </div>
          ) : failed ? (
            <div className="rr-panel">
              <ErrorState
                title="报告生成失败"
                description={statusQuery.data?.error || extractErrorMessage(generateMutation.error, '生成报告时出现错误，请重试。')}
                onRetry={() => generateMutation.mutate()}
                retryLabel="重新生成"
                extra={<Button variant="ghost" size="sm" onClick={() => navigate(paths.events(sessionId))}>查看事件流</Button>}
              />
            </div>
          ) : (
            <div className="rr-panel">
              <EmptyState
                icon={<FileText size={24} />}
                title="报告尚未生成"
                description={!reportable && session ? `会话尚未结束（当前状态 ${sessionStatus || 'UNKNOWN'}），分析结束后可生成报告。` : '进入本页不会自动生成报告。点击下方按钮后，AI 将结合会话过程与证据生成结构化报告。'}
                actions={<Button variant="accent" icon={<RefreshCw size={14} />} loading={generateMutation.isPending} disabled={!reportable} onClick={() => generateMutation.mutate()}>生成报告</Button>}
              />
            </div>
          )}
        </div>

        <aside style={{ display: 'flex', flexDirection: 'column', gap: 16, position: 'sticky', top: 0 }}>
          <div className="rr-panel">
            <h2 className="rr-card-title" style={{ marginBottom: 10 }}>报告信息</h2>
            <DefinitionList items={infoItems} />
          </div>
          <div className="rr-panel">
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 8 }}>
              <h2 className="rr-card-title">证据清单</h2>
              <span className="rr-muted">{evidenceItems.length} 条</span>
            </div>
            <EvidenceList
              items={evidenceItems}
              loading={evidenceQuery.isLoading && !evidenceQuery.data}
              error={evidenceQuery.isError && !evidenceQuery.data}
              onRetry={() => void evidenceQuery.refetch()}
              sessionStatus={session?.status}
              highlightCode={highlightCode}
              compact
            />
          </div>
        </aside>
      </div>

      <div style={{ marginTop: 16 }}>
        <ExecutionTracePanel sessionId={sessionId} title="执行追踪与调用记录" />
      </div>
    </div>
  );
}
