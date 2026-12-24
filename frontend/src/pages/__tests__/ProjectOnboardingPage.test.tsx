import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import type { UserProfile } from '@/types/auth';

const authUser: { current: UserProfile | null } = { current: null };
vi.mock('@/context/AuthContext', () => ({
  useAuth: () => ({ user: authUser.current, token: 't', loading: false, login: vi.fn(), logout: vi.fn() }),
}));

vi.mock('@/api/projects', () => ({
  createProject: vi.fn(),
  createProjectUpload: vi.fn(),
  indexProject: vi.fn(),
  scanProjectProfile: vi.fn(),
}));
vi.mock('@/api/knowledge', () => ({
  putKnowledgeProfile: vi.fn(),
}));

import ProjectOnboardingPage, { availableSourceTypes } from '@/pages/ProjectOnboardingPage';

function user(overrides: Partial<UserProfile> = {}): UserProfile {
  return {
    user_id: 'u1',
    username: 'tester',
    email: 't@example.com',
    role: 'user',
    is_active: true,
    is_superuser: false,
    ...overrides,
  };
}

function renderPage() {
  return render(
    <MemoryRouter>
      <ProjectOnboardingPage />
    </MemoryRouter>,
  );
}

describe('ProjectOnboardingPage source options', () => {
  beforeEach(() => {
    authUser.current = user();
  });

  it('limits non-admin users to non-code project creation', () => {
    expect(availableSourceTypes(false)).toEqual(['empty']);
    expect(availableSourceTypes(true)).toEqual(['empty', 'upload', 'local', 'git']);
  });

  it('hides admin-only upload/local/git options for non-admin', async () => {
    authUser.current = user();
    renderPage();
    fireEvent.mouseDown(screen.getByRole('combobox'));
    // 下拉渲染后仅存在 non-code 选项（selected 展示 + option 两项）
    expect((await screen.findAllByText(/非代码/)).length).toBeGreaterThan(0);
    expect(screen.queryByText(/压缩包上传/)).not.toBeInTheDocument();
    expect(screen.queryByText(/本地目录/)).not.toBeInTheDocument();
    expect(screen.queryByText(/Git 仓库/)).not.toBeInTheDocument();
  });

  it('shows upload/local/git options for admin', async () => {
    authUser.current = user({ role: 'admin', is_superuser: true });
    renderPage();
    fireEvent.mouseDown(screen.getByRole('combobox'));
    expect(await screen.findByText(/压缩包上传/)).toBeInTheDocument();
    expect(screen.getByText(/本地目录/)).toBeInTheDocument();
    expect(screen.getByText(/Git 仓库/)).toBeInTheDocument();
  });
});
