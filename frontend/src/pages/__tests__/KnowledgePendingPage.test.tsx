import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { UserProfile } from '@/types/auth';

const authUser: { current: UserProfile | null } = { current: null };
vi.mock('@/context/AuthContext', () => ({
  useAuth: () => ({ user: authUser.current, token: 't', loading: false, login: vi.fn(), logout: vi.fn() }),
}));

const getPendingMock = vi.fn();
const approveMock = vi.fn();
const rejectMock = vi.fn();
const processMock = vi.fn();
const getKnowledgeBatchMock = vi.fn();

vi.mock('@/api/knowledge', () => ({
  getPendingKnowledge: (...args: unknown[]) => getPendingMock(...args),
  approveKnowledgeBatch: (...args: unknown[]) => approveMock(...args),
  rejectKnowledgeBatch: (...args: unknown[]) => rejectMock(...args),
  processKnowledgeBatches: (...args: unknown[]) => processMock(...args),
  getKnowledgeBatch: (...args: unknown[]) => getKnowledgeBatchMock(...args),
  getKnowledgeDetail: vi.fn(),
  getKnowledgeSubgraph: vi.fn().mockResolvedValue({ nodes: [], edges: [] }),
  getKnowledgeChangelog: vi.fn().mockResolvedValue({ items: [] }),
  listKnowledgeNodeRevisions: vi.fn().mockResolvedValue({ items: [] }),
  verifyKnowledge: vi.fn(),
  createKnowledgeReindex: vi.fn(),
  deprecateKnowledge: vi.fn(),
}));
vi.mock('@/utils/knowledgeQuery', () => ({ invalidateProjectKnowledge: vi.fn() }));

import KnowledgePendingPage from '@/pages/KnowledgePendingPage';

function user(role: string): UserProfile {
  return {
    user_id: 'u1',
    username: 'tester',
    email: 't@example.com',
    role: 'user',
    is_active: true,
    is_superuser: false,
    project_scope: ['p-1'],
    project_roles: { 'p-1': role },
  };
}

const batch = {
  batch_id: 'b-1',
  batch_type: 'submit_knowledge',
  status: 'pending_review',
  title: '待审候选',
  summary: '候选摘要',
  submitted_by: 'u1',
  submitted_at: '2026-12-23T00:00:00+00:00',
  entity_types: ['Glossary'],
  item_count: 1,
  items: [],
  conflict: { has_conflict: false, conflicting_count: 0 },
  duplicates: {},
};

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/projects/p-1/cognition/knowledge?section=pending']}>
        <Routes>
          <Route path="/projects/:projectId/cognition/knowledge" element={<KnowledgePendingPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('KnowledgePendingPage review capability gating', () => {
  beforeEach(() => {
    getPendingMock.mockReset();
    approveMock.mockReset();
    rejectMock.mockReset();
    processMock.mockReset();
    getKnowledgeBatchMock.mockReset();
    getKnowledgeBatchMock.mockResolvedValue(batch);
    getPendingMock.mockResolvedValue({
      batches: [batch],
      total: 1,
      summary: { pending_total: 1 },
    });
  });

  it.each(['viewer', 'dev'])('hides review actions for %s role', async (role) => {
    authUser.current = user(role);
    renderPage();
    expect(await screen.findByText('待审候选')).toBeInTheDocument();
    expect(screen.queryByText('通过并入库')).not.toBeInTheDocument();
    expect(screen.queryByText('批量通过')).not.toBeInTheDocument();
    expect(screen.getByText(/当前项目角色无可用的审批操作/)).toBeInTheDocument();
    expect(screen.getByText('查看详情')).toBeInTheDocument();
    expect(screen.queryByText('查看并审批')).not.toBeInTheDocument();
  });

  it('localizes profile_rebuild batch type in card and filter', async () => {
    authUser.current = user('pm');
    getPendingMock.mockResolvedValue({
      batches: [{ ...batch, batch_id: 'b-profile', batch_type: 'profile_rebuild', title: '画像重建批次' }],
      total: 1,
      summary: { pending_total: 1 },
    });
    renderPage();
    expect(await screen.findByText('画像重建批次')).toBeInTheDocument();
    expect(screen.getByRole('option', { name: '画像重建' })).toBeInTheDocument();
    expect(screen.getAllByText('画像重建').length).toBeGreaterThan(0);
    expect(screen.queryByText('profile_rebuild')).not.toBeInTheDocument();
  });

  it('shows single primary entry and review actions inside the single-level drawer for pm', async () => {
    authUser.current = user('pm');
    renderPage();
    expect(await screen.findByText('待审候选')).toBeInTheDocument();
    expect(screen.queryByText('通过并入库')).not.toBeInTheDocument();
    expect(screen.getByText('查看并审批')).toBeInTheDocument();
    expect(screen.getByText('全选本页')).toBeInTheDocument();
    expect(screen.queryByText(/当前项目角色无可用的审批操作/)).not.toBeInTheDocument();
    const userEventSetup = userEvent.setup();
    await userEventSetup.click(screen.getByRole('button', { name: /查看并审批/ }));
    await waitFor(() => expect(screen.getByText('通过并入库')).toBeInTheDocument());
    expect(screen.getByText('拒绝')).toBeInTheDocument();
  });
});
