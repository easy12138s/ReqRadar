import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { message } from 'antd';
import LoginPage from '../LoginPage';

const mockLogin = vi.fn();

vi.mock('@/context/AuthContext', () => ({
  useAuth: () => ({ login: mockLogin, user: null, token: null, loading: false, logout: vi.fn() }),
}));

vi.mock('antd', () => ({
  message: {
    warning: vi.fn(),
    success: vi.fn(),
    error: vi.fn(),
  },
}));

function renderLogin(initialPath = '/login') {
  return render(
    <MemoryRouter initialEntries={[initialPath]}>
      <Routes>
        <Route path="/login" element={<LoginPage />} />
        <Route path="/dashboard" element={<div>项目工作台</div>} />
      </Routes>
    </MemoryRouter>,
  );
}

describe('LoginPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    // jsdom 无 2D Canvas 实现：验证星云组件在无 context 环境下安全降级
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(null);
    vi.spyOn(console, 'error').mockImplementation(() => {});
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('渲染星云品牌标题与登录表单，不显示已移除的副标题与特性列表', () => {
    renderLogin();
    expect(screen.getByText('让项目拥有')).toBeInTheDocument();
    expect(screen.getByText('持续演进的认知')).toBeInTheDocument();
    expect(screen.getByLabelText('用户名')).toBeInTheDocument();
    expect(screen.getByLabelText('密码')).toBeInTheDocument();
    expect(screen.queryByText('登录以开始使用 ReqRadar')).not.toBeInTheDocument();
    expect(screen.queryByText('需求透镜')).not.toBeInTheDocument();
  });

  it('输入用户名密码后调用 login，勾选记住我时持久化用户名并跳转工作台', async () => {
    mockLogin.mockResolvedValueOnce(undefined);
    renderLogin();

    fireEvent.change(screen.getByLabelText('用户名'), { target: { value: 'admin' } });
    fireEvent.change(screen.getByLabelText('密码'), { target: { value: 'fixture-input' } });
    fireEvent.click(screen.getByLabelText('记住我'));
    fireEvent.click(screen.getByRole('button', { name: '登录' }));

    await waitFor(() => {
      expect(mockLogin).toHaveBeenCalledWith('admin', 'fixture-input');
      expect(screen.getByText('项目工作台')).toBeInTheDocument();
    });
    expect(localStorage.getItem('remembered_username')).toBe('admin');
    expect(message.success).toHaveBeenCalledWith('登录成功');
  });

  it('回填已记住用户名时自动勾选记住我，取消勾选后登录成功会清除记录', async () => {
    localStorage.setItem('remembered_username', 'old_user');
    mockLogin.mockResolvedValueOnce(undefined);
    renderLogin();

    const rememberCheckbox = screen.getByLabelText('记住我') as HTMLInputElement;
    expect(rememberCheckbox.checked).toBe(true);
    fireEvent.click(rememberCheckbox); // 取消勾选

    fireEvent.change(screen.getByLabelText('密码'), { target: { value: 'updated-input' } });
    fireEvent.click(screen.getByRole('button', { name: '登录' }));

    await waitFor(() => {
      expect(mockLogin).toHaveBeenCalledWith('old_user', 'updated-input');
      expect(localStorage.getItem('remembered_username')).toBeNull();
    });
  });

  it('用户名或密码为空时只展示内联提示且不发起登录请求', () => {
    renderLogin();
    fireEvent.click(screen.getByRole('button', { name: '登录' }));
    expect(screen.getByRole('alert')).toHaveTextContent('请输入用户名');
    expect(message.warning).not.toHaveBeenCalled();

    fireEvent.change(screen.getByLabelText('用户名'), { target: { value: 'admin' } });
    fireEvent.click(screen.getByRole('button', { name: '登录' }));
    expect(screen.getByRole('alert')).toHaveTextContent('请输入密码');
    expect(message.warning).not.toHaveBeenCalled();
    expect(mockLogin).not.toHaveBeenCalled();
  });

  it('支持切换密码可见性', () => {
    renderLogin();
    const passwordInput = screen.getByLabelText('密码') as HTMLInputElement;
    expect(passwordInput.type).toBe('password');

    fireEvent.click(screen.getByRole('button', { name: '显示密码' }));
    expect(passwordInput.type).toBe('text');

    fireEvent.click(screen.getByRole('button', { name: '隐藏密码' }));
    expect(passwordInput.type).toBe('password');
  });

  it('登录失败时展示错误提示且不跳转、不保存记住我', async () => {
    mockLogin.mockRejectedValueOnce(new Error('用户名或密码错误'));
    renderLogin();

    fireEvent.change(screen.getByLabelText('用户名'), { target: { value: 'admin' } });
    fireEvent.change(screen.getByLabelText('密码'), { target: { value: 'invalid-input' } });
    fireEvent.click(screen.getByLabelText('记住我'));
    fireEvent.click(screen.getByRole('button', { name: '登录' }));

    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent('用户名或密码错误');
    });
    expect(message.error).not.toHaveBeenCalled();
    expect(localStorage.getItem('remembered_username')).toBeNull();
    expect(screen.queryByText('项目工作台')).not.toBeInTheDocument();
  });
});
