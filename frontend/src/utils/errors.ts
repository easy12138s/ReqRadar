/** 从 Axios/FastAPI 错误提取用户可读消息（不暴露堆栈）。 */
export function extractErrorMessage(err: unknown, fallback: string): string {
  const anyErr = err as { response?: { data?: { detail?: unknown; message?: string } }; message?: string };
  const detail = anyErr?.response?.data?.detail;
  if (typeof detail === 'string' && detail.trim()) return detail;
  if (Array.isArray(detail) && detail.length > 0) {
    const first = detail[0] as { msg?: string };
    if (first?.msg) return first.msg;
  }
  if (detail && typeof detail === 'object' && 'error' in detail) {
    const inner = (detail as { error?: { message?: string } }).error;
    if (inner?.message) return inner.message;
  }
  if (anyErr?.response?.data?.message) return anyErr.response.data.message;
  if (typeof anyErr?.message === 'string' && anyErr.message.trim() && !/status code|network error|timeout/i.test(anyErr.message)) {
    return anyErr.message;
  }
  return fallback;
}
