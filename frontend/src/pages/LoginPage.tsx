import { useState, useEffect, type FormEvent } from 'react';
import { useNavigate } from 'react-router-dom';
import { isAxiosError } from 'axios';
import { message } from 'antd';
import { Eye, EyeOff } from 'lucide-react';
import { useAuth } from '@/context/AuthContext';
import Button from '@/components/ui/Button';
import CognitionNebula from '@/components/login/CognitionNebula';
import '@/components/login/login.css';
import type { ApiError } from '@/types';

export default function LoginPage() {
  const { login } = useAuth();
  const navigate = useNavigate();
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [rememberMe, setRememberMe] = useState(false);
  const [loading, setLoading] = useState(false);

  // 加载时回填已记住的用户名
  useEffect(() => {
    const saved = localStorage.getItem('remembered_username');
    if (saved) {
      setUsername(saved);
      setRememberMe(true);
    }
  }, []);

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    // 防止登录过程中重复提交
    if (loading) return;

    // 输入校验：空值 / 纯空白均视为未输入
    if (!username.trim()) {
      message.warning('请输入用户名');
      return;
    }
    if (!password.trim()) {
      message.warning('请输入密码');
      return;
    }

    setLoading(true);
    try {
      await login(username, password);
      // 登录成功后根据勾选状态保存/清除用户名
      if (rememberMe) {
        localStorage.setItem('remembered_username', username.trim());
      } else {
        localStorage.removeItem('remembered_username');
      }
      message.success('登录成功');
      navigate('/dashboard');
    } catch (err) {
      // 修复：不吞异常，打日志并按错误类型展示具体友好提示
      console.error('登录失败:', err);
      message.error(getLoginErrorMessage(err));
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="rr-login-page">
      {/* 左面板：项目认知星云 */}
      <CognitionNebula />

      {/* 右面板：登录表单 */}
      <section className="rr-login-panel" aria-label="登录">
        <div className="rr-login-shell">
          <div className="rr-login-mobile-brand" aria-hidden="true">
            <svg viewBox="0 0 32 32" fill="none">
              <circle cx="16" cy="16" r="12.5" stroke="#7C9DFF" strokeWidth="1.4" opacity="0.7" />
              <circle cx="16" cy="16" r="8" stroke="#2BB8AE" strokeWidth="1.2" opacity="0.5" />
              <circle cx="16" cy="16" r="2.2" fill="#1E293B" />
              <circle cx="24.6" cy="9.8" r="1.4" fill="#20B6AC" />
            </svg>
            <span>ReqRadar</span>
          </div>

          <h1 className="rr-login-heading">登录</h1>

          <form onSubmit={handleSubmit} noValidate>
            {/* 用户名 */}
            <div className="rr-login-field">
              <label className="rr-login-label" htmlFor="login-username">
                用户名
              </label>
              <input
                id="login-username"
                type="text"
                autoComplete="username"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                placeholder="输入用户名"
                className="rr-login-input"
              />
            </div>

            {/* 密码 */}
            <div className="rr-login-field">
              <label className="rr-login-label" htmlFor="login-password">
                密码
              </label>
              <div className="rr-password-wrap">
                <input
                  id="login-password"
                  type={showPassword ? 'text' : 'password'}
                  autoComplete="current-password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="输入密码"
                  className="rr-login-input"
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

            {/* 记住我 */}
            <label className="rr-remember">
              <input
                type="checkbox"
                checked={rememberMe}
                onChange={(e) => setRememberMe(e.target.checked)}
              />
              记住我
            </label>

            {/* 登录按钮 */}
            <Button
              variant="primary"
              htmlType="submit"
              disabled={loading}
              style={{ width: '100%', height: '45px', borderRadius: '9px', fontSize: '13.5px', letterSpacing: '0.04em' }}
            >
              {loading ? '登录中...' : '登录'}
            </Button>
          </form>

          <p className="rr-login-footer">ReqRadar v2.0 · 项目认知运行时</p>
        </div>
      </section>
    </div>
  );
}

/**
 * 根据登录失败的错误对象，返回对用户友好的具体提示。
 * 区分网络错误、认证失败与服务端异常，避免吞掉异常细节。
 */
function getLoginErrorMessage(err: unknown): string {
  if (isAxiosError<ApiError>(err)) {
    // 无 response：请求未送达服务器（断网 / DNS 失败 / 超时）
    if (!err.response) {
      if (err.code === 'ECONNABORTED') {
        return '登录请求超时，请检查网络后重试';
      }
      return '网络错误，无法连接到服务器，请检查网络连接';
    }
    const { status, data } = err.response;
    // 认证失败：用户名 / 密码错误
    if (status === 401 || status === 403) {
      return data?.error?.message ?? '用户名或密码错误';
    }
    // 服务端业务错误：优先展示后端返回的具体信息
    if (data?.error?.message) {
      return data.error.message;
    }
    if (status >= 500) {
      return '服务器暂时不可用，请稍后重试';
    }
    return `请求失败（${status}）`;
  }
  if (err instanceof Error && err.message) {
    return err.message;
  }
  return '登录失败，请检查用户名和密码';
}
