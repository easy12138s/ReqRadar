export interface RecentVisit {
  path: string;
  label: string;
  at: number;
}

const KEY = 'rr-recent-visits';
const MAX = 8;

export function readRecentVisits(): RecentVisit[] {
  try {
    const raw = localStorage.getItem(KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw) as unknown;
    if (!Array.isArray(parsed)) return [];
    return parsed
      .filter((item): item is RecentVisit => Boolean(item && typeof item === 'object' && typeof (item as RecentVisit).path === 'string' && typeof (item as RecentVisit).label === 'string'))
      .slice(0, MAX);
  } catch {
    return [];
  }
}

export function recordRecentVisit(path: string, label: string): void {
  if (!path || path.startsWith('/login')) return;
  const next: RecentVisit[] = [
    { path, label: label.trim() || path, at: Date.now() },
    ...readRecentVisits().filter((item) => item.path !== path),
  ].slice(0, MAX);
  try {
    localStorage.setItem(KEY, JSON.stringify(next));
  } catch {
    /* ignore quota / private mode */
  }
}
