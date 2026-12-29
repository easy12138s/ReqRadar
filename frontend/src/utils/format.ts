/** ReqRadar 通用格式化工具函数（时间/数字/ID/证据与枚举辅助）。 */

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '—';
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export function formatDate(iso: string | null | undefined): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '—';
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

export function formatTimeAgo(iso: string | null | undefined): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '—';
  const seconds = Math.floor((Date.now() - d.getTime()) / 1000);
  if (seconds < 0) return formatDateTime(iso);
  if (seconds < 60) return '刚刚';
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}分钟前`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}小时前`;
  const days = Math.floor(hours / 24);
  if (days < 30) return `${days}天前`;
  const months = Math.floor(days / 30);
  if (months < 12) return `${months}个月前`;
  return `${Math.floor(months / 12)}年前`;
}

export function formatDuration(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return '—';
  if (seconds < 1) return '<1 秒';
  if (seconds < 60) return `${Math.round(seconds)} 秒`;
  const minutes = Math.floor(seconds / 60);
  const remainingSeconds = Math.round(seconds % 60);
  if (minutes < 60) {
    return remainingSeconds > 0 ? `${minutes} 分 ${remainingSeconds} 秒` : `${minutes} 分`;
  }
  const hours = Math.floor(minutes / 60);
  const remainingMinutes = minutes % 60;
  return remainingMinutes > 0 ? `${hours} 小时 ${remainingMinutes} 分` : `${hours} 小时`;
}

export function formatDurationMs(ms: number | null | undefined): string {
  if (ms == null || !Number.isFinite(ms)) return '—';
  if (ms < 1000) return `${Math.round(ms)} ms`;
  if (ms < 60_000) return `${(ms / 1000).toFixed(2)} s`;
  return formatDuration(Math.round(ms / 1000));
}

export function truncateId(id: string, len = 8): string {
  if (!id) return '';
  if (id.length <= len) return id;
  return `${id.slice(0, len)}…`;
}

/** 界面不直接展示 UUID；必须展示时短 8 位 + tooltip。 */
export function shortId(id: string | null | undefined, len = 8): string {
  if (!id) return '—';
  return id.length > len ? `${id.slice(0, len)}…` : id;
}

export function formatNumber(num: number): string {
  if (!Number.isFinite(num)) return '—';
  return num.toLocaleString('en-US');
}

export function formatConfidence(confidence: number | null | undefined): string {
  if (confidence == null || !Number.isFinite(confidence)) return '—';
  const value = confidence <= 1 ? confidence * 100 : confidence;
  return `${Math.round(value)}%`;
}

export function getConfidenceColor(value: number): string {
  if (value >= 0.8) return 'var(--state-success)';
  if (value >= 0.5) return 'var(--state-warning)';
  return 'var(--state-error)';
}

/** 0–100 百分比刻度（如 MCP success_rate）。 */
export function formatPercent(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return '—';
  return `${Number(value.toFixed(2))}%`;
}

/** 0–1 比例刻度（如准确率/通过率）。 */
export function formatFractionPercent(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return '—';
  return `${Math.round(value * 100)}%`;
}

export function formatScorePercent(score: unknown): string {
  if (typeof score === 'number' && Number.isFinite(score)) {
    return score >= 0 && score <= 1 ? formatFractionPercent(score) : formatPercent(score);
  }
  if (score && typeof score === 'object') {
    const obj = score as Record<string, unknown>;
    for (const key of ['overall', 'score', 'f1', 'accuracy', 'pass_rate']) {
      if (typeof obj[key] === 'number') return formatScorePercent(obj[key]);
    }
    return '—';
  }
  if (typeof score === 'string' && score.trim()) return score;
  return '—';
}

export function isLikelyUuid(value: string): boolean {
  return /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value.trim());
}

/** 主页/摘要不直接展示裸 UUID 或 ISO 时间；完整内容仍在详情/展开区查看。 */
export function maskTechnicalIds(text: string | null | undefined): string {
  if (!text) return '';
  return String(text)
    .replace(/\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b/gi, '[标识]')
    .replace(/\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})/g, (match) => formatDateTime(match));
}

/** 卡片/列表摘要去除 Markdown 标记，避免星号/反引号等裸符号。 */
export function stripMarkdown(text: string | null | undefined): string {
  if (!text) return '';
  return String(text)
    .replace(/```[a-zA-Z0-9_-]*\s*/g, ' ')
    .replace(/!\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
    .replace(/`([^`\n]*)`/g, '$1')
    .replace(/`/g, '')
    .replace(/\*\*([^*\n]+)\*\*/g, '$1')
    .replace(/\*\*/g, '')
    .replace(/__([^_\n]+)__/g, '$1')
    .replace(/~~([^~\n]+)~~/g, '$1')
    .replace(/\*([^*\n]+)\*/g, '$1')
    .replace(/^#{1,6}\s+/gm, '')
    .replace(/^>\s?/gm, '')
    .replace(/\s+/g, ' ')
    .trim();
}

/** 卡片/标题等展示文本：去除 Markdown 标记并遮罩裸 UUID/ISO。 */
export function sanitizeDisplayText(text: string | null | undefined, maxLength?: number): string {
  const clean = stripMarkdown(maskTechnicalIds(text)).replace(/\s+/g, ' ').trim();
  if (!clean) return '';
  return maxLength != null && clean.length > maxLength ? `${clean.slice(0, maxLength)}…` : clean;
}

/** 将底层异常转换为可读摘要；原始技术信息放在折叠详情中展示。 */
export function humanizeFailureMessage(raw: string | null | undefined): string {
  const text = String(raw ?? '').replace(/\s+/g, ' ').trim();
  if (!text) return '分析未完成，请重试或查看事件流。';
  if (/duplicate key|UniqueViolation|unique constraint/i.test(text)) {
    return '数据写入失败：检测到重复记录（唯一约束冲突），请重试分析或联系管理员。';
  }
  if (/sqlalchemy|IntegrityError|Traceback|INSERT INTO|SELECT |\[SQL:|\[parameters:/i.test(text)) {
    return '分析执行异常，请重试或联系管理员查看技术详情。';
  }
  if (isLikelyUuid(text) || /[{}[\]]/.test(text)) {
    return '分析执行异常，请展开技术详情查看。';
  }
  return text.length > 160 ? `${text.slice(0, 160)}…` : text;
}

export function summarizeValue(value: unknown, maxLength = 120): string {
  if (value == null) return '—';
  if (typeof value === 'string') {
    const clean = value.replace(/\s+/g, ' ').trim();
    return clean.length > maxLength ? `${clean.slice(0, maxLength)}…` : clean;
  }
  if (typeof value === 'number' || typeof value === 'boolean') return String(value);
  try {
    const text = JSON.stringify(value);
    return text.length > maxLength ? `${text.slice(0, maxLength)}…` : text;
  } catch {
    return String(value);
  }
}

export function fileBaseName(path: string | null | undefined): string {
  if (!path) return '—';
  const clean = path.split(/[?#]/)[0];
  const parts = clean.split(/[\\/]/).filter(Boolean);
  return parts[parts.length - 1] ?? clean;
}
