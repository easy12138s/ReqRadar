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
  createCognitionBuildTask: vi.fn(),
  scanProjectProfile: vi.fn(),
}));
vi.mock('@/api/knowledge', () => ({
  rebuildProjectKnowledge: vi.fn(),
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

async function goToStep2() {
  renderPage();
  fireEvent.change(screen.getByLabelText(/项目名称/), { target: { value: '测试项目' } });
  fireEvent.click(screen.getByRole('button', { name: /下一步：接入资料/ }));
  expect(await screen.findByRole('heading', { name: '接入资料' })).toBeInTheDocument();
}

describe('ProjectOnboardingPage source options', () => {
  beforeEach(() => {
    authUser.current = user();
  });

  it('limits non-admin users to non-code project creation', () => {
    expect(availableSourceTypes(false)).toEqual(['empty']);
    expect(availableSourceTypes(true)).toEqual(['empty', 'upload', 'git']);
  });

  it('hides admin-only upload/local/git options for non-admin', async () => {
    authUser.current = user();
    await goToStep2();
    expect(screen.getByText(/暂不接入/)).toBeInTheDocument();
    expect(screen.queryByText(/压缩包上传/)).not.toBeInTheDocument();
    expect(screen.queryByText(/本地目录/)).not.toBeInTheDocument();
    expect(screen.queryByText(/Git 仓库/)).not.toBeInTheDocument();
  });

  it('shows upload/git options for admin without local import', async () => {
    authUser.current = user({ role: 'admin', is_superuser: true });
    await goToStep2();
    expect(await screen.findByText(/压缩包上传/)).toBeInTheDocument();
    expect(screen.queryByText(/本地目录/)).not.toBeInTheDocument();
    expect(screen.getByText(/Git 仓库/)).toBeInTheDocument();
  });
});
