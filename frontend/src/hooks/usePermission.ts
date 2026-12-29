import { useMemo } from 'react';
import { useAuth } from '@/context/AuthContext';
import { getProjectCapabilities } from '@/utils/projectCapabilities';

export function isGlobalAdmin(user: Parameters<typeof getProjectCapabilities>[0]): boolean {
  return Boolean(user?.is_superuser) || String(user?.role ?? '').toLowerCase() === 'admin';
}

/** 统一权限入口：项目能力 + 全局管理员，对齐后端 authz。 */
export function usePermission(projectId?: string) {
  const { user } = useAuth();
  const capabilities = useMemo(() => getProjectCapabilities(user, projectId), [user, projectId]);
  const isAdmin = isGlobalAdmin(user);
  return {
    user,
    isGlobalAdmin: isAdmin,
    ...capabilities,
    canView: capabilities.canView || isAdmin,
    canWrite: capabilities.canWrite || isAdmin,
    canReview: capabilities.canReview || isAdmin,
    canManage: capabilities.canManage || isAdmin,
  };
}
