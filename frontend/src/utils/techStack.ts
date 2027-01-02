/** 去掉技术栈重复项，并把 "TypeScript (89 files)" + "TypeScript (53 files)" 合并为总数。 */
export function normalizeTechStack(raw: unknown, limit = 10): string[] {
  const values: string[] = [];
  if (!raw) return values;
  if (Array.isArray(raw)) values.push(...raw.map(String));
  else if (typeof raw === 'object') {
    for (const value of Object.values(raw as Record<string, unknown>)) {
      if (Array.isArray(value)) values.push(...value.map(String));
    }
  }
  const merged = new Map<string, { label: string; count?: number }>();
  for (const rawValue of values) {
    const text = String(rawValue ?? '').trim();
    if (!text) continue;
    const match = text.match(/^(.+?)\s*\((\d+)\s*files?\)$/i);
    const label = (match ? match[1] : text).trim();
    const key = label.toLowerCase();
    const count = match ? Number(match[2]) : undefined;
    const existing = merged.get(key);
    if (existing) {
      if (existing.count != null && count != null) existing.count += count;
    } else {
      merged.set(key, { label, ...(count != null ? { count } : {}) });
    }
  }
  return Array.from(merged.values())
    .map((entry) => (entry.count != null ? `${entry.label} (${entry.count} files)` : entry.label))
    .slice(0, limit);
}
