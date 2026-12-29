import type { UserProfile } from '@/types/auth';

export interface ProjectCapabilities {
  role: string | null;
  canView: boolean;
  canWrite: boolean;
  canReview: boolean;
  canManage: boolean;
}

function normalizeRole(raw: unknown): string | null {
  const value = String(raw ?? '').trim().toLowerCase();
  if (!value) return null;
  if (value === 'member' || value === 'user') return 'pm';
  if (['owner', 'admin', 'pm', 'dev', 'viewer'].includes(value)) return value;
  return value;
}

/** 从登录用户 payload 的 project_roles/project_scope 推导项目能力（不新建 RBAC）。 */
export function getProjectCapabilities(
  user: UserProfile | null | undefined,
  projectId: string | undefined,
): ProjectCapabilities {
  if (!user || !projectId) {
    return { role: null, canView: false, canWrite: false, canReview: false, canManage: false };
  }
  const isAdmin = Boolean(user.is_superuser) || String(user.role ?? '').toLowerCase() === 'admin';
  if (isAdmin) {
    return { role: 'admin', canView: true, canWrite: true, canReview: true, canManage: true };
  }
  let role = normalizeRole(user.project_roles?.[projectId]);
  if (!role && Array.isArray(user.project_scope) && user.project_scope.includes(projectId)) {
    role = 'pm';
  }
  if (!role) {
    return { role: null, canView: false, canWrite: false, canReview: false, canManage: false };
  }
  const canManage = ['owner', 'admin', 'pm'].includes(role);
  const canWrite = canManage || role === 'dev';
  const canReview = canManage;
  const canView = role !== 'unknown';
  return { role, canView, canWrite, canReview, canManage };
}

/** 任意项目具备写权限（含 admin）时允许全局“新建分析”入口。 */
export function hasAnyProjectWrite(user: UserProfile | null | undefined): boolean {
  if (!user) return false;
  if (Boolean(user.is_superuser) || String(user.role ?? '').toLowerCase() === 'admin') return true;
  const roles = Object.values(user.project_roles ?? {}).map((r) => String(r).toLowerCase());
  if (roles.some((r) => ['owner', 'admin', 'pm', 'dev', 'member', 'user'].includes(r))) return true;
  return Array.isArray(user.project_scope) && user.project_scope.length > 0 && roles.length === 0;
}
