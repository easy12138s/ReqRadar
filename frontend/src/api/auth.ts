import client from './client';
import type { LoginRequest, LoginResponse, VerifyTokenResponse } from '@/types';

export interface ProjectRolesResponse {
  user_id: string;
  is_admin: boolean;
  project_roles: Record<string, string> | null;
  project_scope: string[] | null;
}

export async function login(data: LoginRequest): Promise<LoginResponse> {
  const response = await client.post<LoginResponse>('/auth/login', data);
  return response.data;
}

export async function verifyToken(token: string): Promise<VerifyTokenResponse> {
  const response = await client.get<VerifyTokenResponse>('/auth/verify', {
    headers: { Authorization: `Bearer ${token}` },
  });
  return response.data;
}

/** 从 API service 读取当前用户真实项目角色（auth-service 不持有项目成员关系）。 */
export async function getMyProjectRoles(): Promise<ProjectRolesResponse> {
  const response = await client.get<ProjectRolesResponse>('/me/project-roles');
  return response.data;
}
