import { useState, useEffect, type FormEvent, type CSSProperties } from 'react';
import { useNavigate } from 'react-router-dom';
import { isAxiosError } from 'axios';
import { message } from 'antd';
import { Eye, EyeOff, ShieldCheck, Brain, Plug } from 'lucide-react';
import { useAuth } from '@/context/AuthContext';
import Button from '@/components/ui/Button';
import type { ApiError } from '@/types';

export default function LoginPage() {
  const { login } = useAuth();
  const navigate = useNavigate();
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [rememberMe, setRememberMe] = useState(false);
  const [loading, setLoading] = useState(false);
  const [focusedField, setFocusedField] = useState<'username' | 'password' | null>(null);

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
    <div style={{ display: 'flex', minHeight: '100vh' }}>
      {/* 左面板：品牌展示 */}
      <BrandPanel />

      {/* 右面板：登录表单 */}
      <div style={{
        flex: '45',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        background: '#FAFAFA',
        padding: '40px',
      }}>
        <div style={{ width: '100%', maxWidth: '400px' }}>
          <h1 style={{ fontSize: 'var(--text-2xl)', fontWeight: 600, color: 'var(--color-text-primary)', margin: '0 0 8px 0' }}>
            登录
          </h1>
          <p style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-tertiary)', margin: '0 0 32px 0' }}>
            登录以开始使用 ReqRadar
          </p>

          <form onSubmit={handleSubmit}>
            {/* 用户名 */}
            <div style={{ marginBottom: '20px' }}>
              <label style={{ display: 'block', fontSize: 'var(--text-sm)', fontWeight: 500, color: 'var(--color-text-primary)', marginBottom: '8px' }}>
                用户名
              </label>
              <input
                type="text"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                onFocus={() => setFocusedField('username')}
                onBlur={() => setFocusedField(null)}
                placeholder="输入用户名"
                style={inputStyle(focusedField === 'username')}
              />
            </div>

            {/* 密码 */}
            <div style={{ marginBottom: '20px' }}>
              <label style={{ display: 'block', fontSize: 'var(--text-sm)', fontWeight: 500, color: 'var(--color-text-primary)', marginBottom: '8px' }}>
                密码
              </label>
              <div style={{ position: 'relative' }}>
                <input
                  type={showPassword ? 'text' : 'password'}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  onFocus={() => setFocusedField('password')}
                  onBlur={() => setFocusedField(null)}
                  placeholder="输入密码"
                  style={{ ...inputStyle(focusedField === 'password'), paddingRight: '40px' }}
                />
                <button
                  type="button"
                  onClick={() => setShowPassword(!showPassword)}
                  style={{
                    position: 'absolute',
                    right: '10px',
                    top: '50%',
                    transform: 'translateY(-50%)',
                    border: 'none',
                    background: 'transparent',
                    cursor: 'pointer',
                    color: 'var(--color-text-tertiary)',
                    padding: '4px',
                    display: 'flex',
                    alignItems: 'center',
                  }}
                >
                  {showPassword ? <EyeOff size={16} /> : <Eye size={16} />}
                </button>
              </div>
            </div>

            {/* 记住我 + 忘记密码 */}
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: '24px' }}>
              <label style={{ display: 'flex', alignItems: 'center', gap: '8px', cursor: 'pointer', fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)' }}>
                <input
                  type="checkbox"
                  checked={rememberMe}
                  onChange={(e) => setRememberMe(e.target.checked)}
                  style={{ cursor: 'pointer' }}
                />
                记住我
              </label>
              <a href="#" style={{ fontSize: 'var(--text-sm)', color: '#7C3AED', textDecoration: 'none', fontWeight: 500 }}>
                忘记密码?
              </a>
            </div>

            {/* 登录按钮 */}
            <Button variant="primary" htmlType="submit" disabled={loading} style={{ width: '100%', height: '40px' }}>
              {loading ? '登录中...' : '登录'}
            </Button>
          </form>

          <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)', textAlign: 'center', marginTop: '24px' }}>
            ReqRadar v2.0 — AI 驱动的需求分析平台
          </p>
        </div>
      </div>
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

/** 登录输入框样式：聚焦时以 AI 主色高亮并附带柔光环。 */
function inputStyle(focused: boolean): CSSProperties {
  return {
    width: '100%',
    height: '40px',
    padding: '0 12px',
    fontSize: 'var(--text-sm)',
    fontFamily: 'inherit',
    background: 'var(--color-surface)',
    border: '1px solid',
    borderColor: focused ? '#7C3AED' : 'var(--color-border)',
    borderRadius: 'var(--radius-sm)',
    outline: 'none',
    color: 'var(--color-text-primary)',
    boxSizing: 'border-box',
    transition: 'border-color var(--transition-fast), box-shadow var(--transition-fast)',
    boxShadow: focused ? '0 0 0 3px rgba(124, 58, 237, 0.08)' : 'none',
  };
}

/** 左侧品牌展示面板：暗底 + Logo + 标语 + 特性列表。 */
function BrandPanel() {
  const features = [
    { icon: <Brain size={20} />, title: '结构化需求分析', desc: 'AI 自动拆解需求，提取术语、匹配代码、识别风险' },
    { icon: <ShieldCheck size={20} />, title: '项目记忆系统', desc: '持续积累项目知识，为每次分析提供上下文' },
    { icon: <Plug size={20} />, title: 'MCP 无缝集成', desc: '对接 Trae、Cursor 等 AI 编码工具，提供精准上下文' },
  ];

  return (
    <div style={{
      flex: '55',
      background: '#111111',
      display: 'flex',
      flexDirection: 'column',
      justifyContent: 'center',
      padding: '60px',
      position: 'relative',
    }}>
      {/* Logo */}
      <div style={{ display: 'flex', alignItems: 'center', gap: '10px', marginBottom: '48px' }}>
        <span style={{ color: '#FFFFFF', fontWeight: 600, fontSize: '1.5rem' }}>ReqRadar</span>
        <span style={{
          display: 'inline-flex', alignItems: 'center', justifyContent: 'center',
          background: '#7C3AED', color: '#FFFFFF', fontSize: '10px', fontWeight: 600,
          padding: '2px 6px', borderRadius: '9999px', lineHeight: 1,
        }}>AI</span>
      </div>

      {/* 标语 */}
      <h2 style={{ color: '#FFFFFF', fontSize: '2rem', fontWeight: 600, margin: '0 0 16px 0', lineHeight: 1.3 }}>
        需求透镜
      </h2>
      <p style={{ color: '#AAAAAA', fontSize: 'var(--text-base)', lineHeight: 1.625, margin: '0 0 48px 0', maxWidth: '400px' }}>
        AI 驱动的项目需求分析中间层，统一团队对需求的理解口径，为 AI 编码助手提供一致的项目上下文。
      </p>

      {/* 特性列表 */}
      <div style={{ display: 'flex', flexDirection: 'column', gap: '24px' }}>
        {features.map((f, i) => (
          <div key={i} style={{ display: 'flex', alignItems: 'flex-start', gap: '16px' }}>
            <div style={{
              width: '40px', height: '40px', minWidth: '40px',
              borderRadius: 'var(--radius-md)',
              background: '#1E1E1E',
              display: 'flex', alignItems: 'center', justifyContent: 'center',
              color: '#7C3AED',
            }}>
              {f.icon}
            </div>
            <div>
              <div style={{ color: '#FFFFFF', fontSize: 'var(--text-base)', fontWeight: 500, marginBottom: '4px' }}>
                {f.title}
              </div>
              <div style={{ color: '#888888', fontSize: 'var(--text-sm)', lineHeight: 1.5 }}>
                {f.desc}
              </div>
            </div>
          </div>
        ))}
      </div>

      {/* 底部装饰线 */}
      <div style={{ position: 'absolute', bottom: '40px', left: '60px', width: '200px', height: '1px', background: '#2A2A2A' }} />
    </div>
  );
}
