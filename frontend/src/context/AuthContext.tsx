import { createContext, useContext, useState, useEffect, useCallback, type ReactNode } from 'react';
import { getMyProjectRoles, login as apiLogin, verifyToken } from '@/api/auth';
import type { UserProfile } from '@/types';

interface AuthState {
  user: UserProfile | null;
  token: string | null;
  loading: boolean;
  login: (username: string, password: string) => Promise<void>;
  logout: () => void;
}

const AuthContext = createContext<AuthState | null>(null);

async function enrichWithProjectRoles(user: UserProfile): Promise<UserProfile> {
  try {
    const roles = await getMyProjectRoles();
    return {
      ...user,
      project_roles: roles.project_roles ?? user.project_roles,
      project_scope: roles.project_scope ?? user.project_scope,
    };
  } catch {
    // 能力补充失败不阻断登录；后端仍会对所有操作做真实授权校验。
    return user;
  }
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<UserProfile | null>(null);
  const [token, setToken] = useState<string | null>(localStorage.getItem('access_token'));
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    if (!token) {
      setLoading(false);
      return;
    }
    verifyToken(token)
      .then(async (res) => {
        if (res.valid && res.user) {
          setUser(await enrichWithProjectRoles(res.user));
        } else {
          localStorage.removeItem('access_token');
          setToken(null);
        }
      })
      .catch(() => {
        localStorage.removeItem('access_token');
        setToken(null);
      })
      .finally(() => setLoading(false));
  }, [token]);

  const login = useCallback(async (username: string, password: string) => {
    const res = await apiLogin({ username, password });
    localStorage.setItem('access_token', res.access_token);
    setToken(res.access_token);
    // 立即验证 token 获取用户信息，避免 navigate 时 user 仍为 null 被守卫弹回登录页
    const verifyRes = await verifyToken(res.access_token);
    if (verifyRes.valid && verifyRes.user) {
      setUser(await enrichWithProjectRoles(verifyRes.user));
    } else {
      throw new Error('Token 验证失败');
    }
  }, []);

  const logout = useCallback(() => {
    localStorage.removeItem('access_token');
    setToken(null);
    setUser(null);
  }, []);

  return (
    <AuthContext.Provider value={{ user, token, loading, login, logout }}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth must be used within AuthProvider');
  return ctx;
}
