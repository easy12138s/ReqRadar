import type { ReactNode } from 'react';
import { Link, Navigate, useParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Spin } from 'antd';
import { useAuth } from '@/context/AuthContext';
import { getProject } from '@/api/projects';
import { getProjectCapabilities } from '@/utils/projectCapabilities';

interface ProjectGuardProps {
  children: ReactNode;
}

/**
 * 项目级访问守卫：
 * 1. 登录状态与项目能力加载完成前不渲染受保护子页面；
 * 2. canView=false 时不请求项目详情，直接显示无权限空状态；
 * 3. 有权限时才加载项目身份，校验项目存在性；
 * 4. 前端守卫只做体验保护，最终授权仍由后端 API 执行。
 */
export default function ProjectGuard({ children }: ProjectGuardProps) {
  const { user, loading } = useAuth();
  const { projectId } = useParams<{ projectId: string }>();
  const capabilities = getProjectCapabilities(user, projectId ?? '');
  const allowed = Boolean(projectId) && capabilities.canView;

  const projectQuery = useQuery({
    queryKey: ['project', projectId],
    queryFn: () => getProject(projectId!),
    enabled: allowed,
    retry: false,
    staleTime: 30_000,
  });

  if (loading) {
    return (
      <div style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', height: '60vh' }}>
        <Spin size="large" />
      </div>
    );
  }

  if (!user) {
    return <Navigate to="/login" replace />;
  }

  if (!allowed) {
    return (
      <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', gap: 12, minHeight: '60vh' }}>
        <h2 style={{ margin: 0, fontSize: 18 }}>无该项目访问权限</h2>
        <p style={{ margin: 0, color: 'var(--color-text-tertiary)', fontSize: 13 }}>
          当前账号无权访问此项目，或项目不存在。
        </p>
        <Link to="/projects" style={{ color: 'var(--rr-accent, #7C3AED)', fontSize: 13 }}>
          返回项目列表
        </Link>
      </div>
    );
  }

  if (projectQuery.isLoading) {
    return (
      <div style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', height: '60vh' }}>
        <Spin size="large" />
      </div>
    );
  }

  if (projectQuery.isError || !projectQuery.data) {
    return (
      <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', gap: 12, minHeight: '60vh' }}>
        <h2 style={{ margin: 0, fontSize: 18 }}>项目不存在或无法访问</h2>
        <p style={{ margin: 0, color: 'var(--color-text-tertiary)', fontSize: 13 }}>
          请检查项目链接，或返回项目列表重新选择。
        </p>
        <Link to="/projects" style={{ color: 'var(--rr-accent, #7C3AED)', fontSize: 13 }}>
          返回项目列表
        </Link>
      </div>
    );
  }

  return <>{children}</>;
}
