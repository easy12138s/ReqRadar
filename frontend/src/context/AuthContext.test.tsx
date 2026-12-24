import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';

const verifyTokenMock = vi.fn();
const getMyProjectRolesMock = vi.fn();
const loginMock = vi.fn();

vi.mock('@/api/auth', () => ({
  verifyToken: (...args: unknown[]) => verifyTokenMock(...args),
  getMyProjectRoles: (...args: unknown[]) => getMyProjectRolesMock(...args),
  login: (...args: unknown[]) => loginMock(...args),
}));

import { AuthProvider, useAuth } from '@/context/AuthContext';

function Probe() {
  const { user, loading } = useAuth();
  return (
    <div>
      <span data-testid="loading">{String(loading)}</span>
      <span data-testid="roles">{JSON.stringify(user?.project_roles ?? null)}</span>
      <span data-testid="scope">{JSON.stringify(user?.project_scope ?? null)}</span>
    </div>
  );
}

describe('AuthContext project role hydration', () => {
  beforeEach(() => {
    localStorage.clear();
    verifyTokenMock.mockReset();
    getMyProjectRolesMock.mockReset();
  });

  it('merges API project roles into user after verify', async () => {
    localStorage.setItem('access_token', 'token-1');
    verifyTokenMock.mockResolvedValue({
      valid: true,
      user: {
        user_id: 'u1',
        username: 'pm-user',
        email: 'pm@example.com',
        role: 'user',
        is_active: true,
        is_superuser: false,
      },
    });
    getMyProjectRolesMock.mockResolvedValue({
      user_id: 'u1',
      is_admin: false,
      project_roles: { 'p-1': 'pm' },
      project_scope: ['p-1'],
    });

    render(
      <AuthProvider>
        <Probe />
      </AuthProvider>,
    );

    await waitFor(() => expect(screen.getByTestId('loading')).toHaveTextContent('false'));
    expect(screen.getByTestId('roles')).toHaveTextContent('{"p-1":"pm"}');
    expect(screen.getByTestId('scope')).toHaveTextContent('["p-1"]');
  });

  it('keeps verified user when role hydration fails', async () => {
    localStorage.setItem('access_token', 'token-2');
    verifyTokenMock.mockResolvedValue({
      valid: true,
      user: {
        user_id: 'u1',
        username: 'pm-user',
        email: 'pm@example.com',
        role: 'user',
        is_active: true,
        is_superuser: false,
      },
    });
    getMyProjectRolesMock.mockRejectedValue(new Error('network'));

    render(
      <AuthProvider>
        <Probe />
      </AuthProvider>,
    );

    await waitFor(() => expect(screen.getByTestId('loading')).toHaveTextContent('false'));
    expect(screen.getByTestId('roles')).toHaveTextContent('null');
  });
});
