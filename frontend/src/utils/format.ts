/**
 * ReqRadar 通用格式化工具函数
 * 统一处理日期、时间、ID 等的显示格式
 */

/**
 * 格式化日期时间为本地字符串
 * @param iso ISO 8601 时间字符串
 * @returns 格式：2026-01-15 14:30
 */
export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return '-';
  const d = new Date(iso);
  if (isNaN(d.getTime())) return '-';
  const year = d.getFullYear();
  const month = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  const hours = String(d.getHours()).padStart(2, '0');
  const minutes = String(d.getMinutes()).padStart(2, '0');
  return `${year}-${month}-${day} ${hours}:${minutes}`;
}

/**
 * 格式化为相对时间（"x分钟前"）
 * @param iso ISO 8601 时间字符串
 * @returns 格式：3分钟前 / 2小时前 / 1天前
 */
export function formatTimeAgo(iso: string | null | undefined): string {
  if (!iso) return '-';
  const d = new Date(iso);
  if (isNaN(d.getTime())) return '-';
  const seconds = Math.floor((Date.now() - d.getTime()) / 1000);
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

/**
 * 格式化持续时长
 * @param seconds 秒数
 * @returns 格式：2分30秒 / 1时15分 / 45秒
 */
export function formatDuration(seconds: number): string {
  if (seconds < 60) return `${seconds}秒`;
  const minutes = Math.floor(seconds / 60);
  const remainingSeconds = seconds % 60;
  if (minutes < 60) {
    return remainingSeconds > 0 ? `${minutes}分${remainingSeconds}秒` : `${minutes}分`;
  }
  const hours = Math.floor(minutes / 60);
  const remainingMinutes = minutes % 60;
  return remainingMinutes > 0 ? `${hours}时${remainingMinutes}分` : `${hours}时`;
}

/**
 * 截断 UUID / 长字符串
 * @param id 原始字符串
 * @param len 保留前几位，默认 8
 * @returns 截断后的字符串，如 "abc12345..."
 */
export function truncateId(id: string, len = 8): string {
  if (!id) return '';
  if (id.length <= len) return id;
  return `${id.slice(0, len)}...`;
}

/**
 * 格式化数字（千分位）
 * @param num 数字
 * @returns 格式：1,247
 */
export function formatNumber(num: number): string {
  return num.toLocaleString('en-US');
}

/**
 * 格式化置信度为百分比
 * @param confidence 0-1 之间的浮点数
 * @returns 格式：85%
 */
export function formatConfidence(confidence: number): string {
  return `${Math.round(confidence * 100)}%`;
}

/**
 * 获取数字的相对大小颜色
 * 用于置信度等指标的颜色指示
 * @param value 0-1 之间的值
 * @returns CSS 颜色值
 */
export function getConfidenceColor(value: number): string {
  if (value >= 0.8) return 'var(--state-success)';
  if (value >= 0.5) return 'var(--state-warning)';
  return 'var(--state-error)';
}
