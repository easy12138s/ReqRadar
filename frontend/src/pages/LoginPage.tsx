import { useState, useEffect, type FormEvent } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { isAxiosError } from 'axios';
import { message } from 'antd';
import { AlertCircle, Eye, EyeOff } from 'lucide-react';
import { useAuth } from '@/context/AuthContext';
import Button from '@/components/ui/Button';
import CognitionNebula from '@/components/login/CognitionNebula';
import '@/components/login/login.css';
import type { ApiError } from '@/types';

declare const __APP_VERSION__: string;

export default function LoginPage() {
  const { login } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [rememberMe, setRememberMe] = useState(false);
  const [loading, setLoading] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  const version = typeof __APP_VERSION__ !== 'undefined' ? __APP_VERSION__ : '';

  useEffect(() => {
    const saved = localStorage.getItem('remembered_username');
    if (saved) {
      setUsername(saved);
      setRememberMe(true);
    }
  }, []);

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (loading) return;
    if (!username.trim()) {
      setFormError('请输入用户名');
      message.warning('请输入用户名');
      return;
    }
    if (!password.trim()) {
      setFormError('请输入密码');
      message.warning('请输入密码');
      return;
    }
    setFormError(null);
    setLoading(true);
    try {
      await login(username, password);
      if (rememberMe) localStorage.setItem('remembered_username', username.trim());
      else localStorage.removeItem('remembered_username');
      message.success('登录成功');
      const redirect = new URLSearchParams(location.search).get('redirect');
      const target = redirect && redirect.startsWith('/') && !redirect.startsWith('//') ? redirect : '/dashboard';
      navigate(target, { replace: true });
    } catch (err) {
      const msg = getLoginErrorMessage(err);
      setFormError(msg);
      message.error(msg);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="rr-login-page">
      <CognitionNebula />
      <section className="rr-login-panel" aria-label="登录">
        <div className="rr-login-shell">
          <div className="rr-login-mobile-brand" aria-hidden="true">
            <span className="app-logo-mark">R</span>
            <span>ReqRadar</span>
          </div>
          <h1 className="rr-login-heading">登录</h1>

          {formError && (
            <div role="alert" className="rr-banner error" style={{ marginBottom: 14 }}>
              <AlertCircle size={15} /> {formError}
            </div>
          )}

          <form onSubmit={handleSubmit} noValidate>
            <div className="rr-login-field">
              <label className="rr-login-label" htmlFor="login-username">用户名</label>
              <input
                id="login-username"
                type="text"
                autoComplete="username"
                value={username}
                onChange={(e) => { setUsername(e.target.value); setFormError(null); }}
                placeholder="输入用户名"
                className="rr-login-input"
                aria-invalid={Boolean(formError && !username.trim())}
              />
            </div>
            <div className="rr-login-field">
              <label className="rr-login-label" htmlFor="login-password">密码</label>
              <div className="rr-password-wrap">
                <input
                  id="login-password"
                  type={showPassword ? 'text' : 'password'}
                  autoComplete="current-password"
                  value={password}
                  onChange={(e) => { setPassword(e.target.value); setFormError(null); }}
                  placeholder="输入密码"
                  className="rr-login-input"
                  aria-invalid={Boolean(formError && !password.trim())}
                />
                <button
                  type="button"
                  onClick={() => setShowPassword(!showPassword)}
                  className="rr-eye-btn"
                  aria-label={showPassword ? '隐藏密码' : '显示密码'}
                  title={showPassword ? '隐藏密码' : '显示密码'}
                >
                  {showPassword ? <EyeOff size={16} /> : <Eye size={16} />}
                </button>
              </div>
            </div>
            <label className="rr-remember">
              <input type="checkbox" checked={rememberMe} onChange={(e) => setRememberMe(e.target.checked)} />
              记住我
            </label>
            <Button
              variant="primary"
              htmlType="submit"
              loading={loading}
              disabled={loading}
              style={{ width: '100%', height: 40, borderRadius: 8, fontSize: 'var(--text-base)' }}
            >
              {loading ? '登录中...' : '登录'}
            </Button>
          </form>
          <p className="rr-login-footer">{version ? `ReqRadar ${version} · 项目认知运行时` : 'ReqRadar · 项目认知运行时'}</p>
        </div>
      </section>
    </div>
  );
}

function getLoginErrorMessage(err: unknown): string {
  if (isAxiosError<ApiError>(err)) {
    if (!err.response) {
      if (err.code === 'ECONNABORTED') return '登录请求超时，请检查网络后重试';
      return '网络错误，无法连接到服务器，请检查网络连接';
    }
    const { status, data } = err.response;
    if (status === 401 || status === 403) return data?.error?.message ?? '用户名或密码错误';
    if (data?.error?.message) return data.error.message;
    if (status >= 500) return '服务器暂时不可用，请稍后重试';
    return `请求失败（${status}）`;
  }
  if (err instanceof Error && err.message) return err.message;
  return '登录失败，请检查用户名和密码';
}
