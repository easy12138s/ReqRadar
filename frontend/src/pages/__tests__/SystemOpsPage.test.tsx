import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

const perm = { current: { isGlobalAdmin: true, canView: true, canWrite: true, canManage: true, canReview: true } };
vi.mock('@/hooks/usePermission', () => ({ usePermission: () => perm.current }));

const api = vi.hoisted(() => ({
  listProjects: vi.fn(),
  getKnowledgeReindexTasks: vi.fn(),
  getKnowledgeOutboxStats: vi.fn(),
  listKnowledgeOutbox: vi.fn(),
  createKnowledgeReindex: vi.fn(),
  requeueKnowledgeOutbox: vi.fn(),
  cleanupKnowledgeOutbox: vi.fn(),
}));
vi.mock('@/api/projects', () => ({ listProjects: (...args: unknown[]) => api.listProjects(...args) }));
vi.mock('@/api/knowledge', () => ({
  getKnowledgeReindexTasks: (...args: unknown[]) => api.getKnowledgeReindexTasks(...args),
  getKnowledgeOutboxStats: (...args: unknown[]) => api.getKnowledgeOutboxStats(...args),
  listKnowledgeOutbox: (...args: unknown[]) => api.listKnowledgeOutbox(...args),
  createKnowledgeReindex: (...args: unknown[]) => api.createKnowledgeReindex(...args),
  requeueKnowledgeOutbox: (...args: unknown[]) => api.requeueKnowledgeOutbox(...args),
  cleanupKnowledgeOutbox: (...args: unknown[]) => api.cleanupKnowledgeOutbox(...args),
}));

import SystemOpsPage from '@/pages/SystemOpsPage';

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <SystemOpsPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('SystemOpsPage permissions and content', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    perm.current = { isGlobalAdmin: true, canView: true, canWrite: true, canManage: true, canReview: true };
    api.listProjects.mockResolvedValue({ items: [{ id: 'p-1', name: '医保项目' }] });
    api.getKnowledgeReindexTasks.mockResolvedValue({ items: [] });
    api.getKnowledgeOutboxStats.mockResolvedValue({ stats: { pending: 1, processing: 0, delivered: 5, dead_letter: 2 } });
    api.listKnowledgeOutbox.mockResolvedValue({ items: [] });
  });

  it('denies non-admin users without loading ops data', () => {
    perm.current = { isGlobalAdmin: false, canView: false, canWrite: false, canManage: false, canReview: false };
    renderPage();
    expect(screen.getByText('无权限访问系统运维')).toBeInTheDocument();
    expect(api.getKnowledgeOutboxStats).not.toHaveBeenCalled();
    expect(api.listProjects).not.toHaveBeenCalled();
  });

  it('shows reindex tasks and outbox management for admin', async () => {
    renderPage();
    expect(await screen.findByText('向量重建任务')).toBeInTheDocument();
    expect(screen.getByText('知识沉淀队列（Outbox）')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /重建全部向量/ })).toBeInTheDocument();
    expect(await screen.findByText(/死信 2/)).toBeInTheDocument();
    expect(api.getKnowledgeReindexTasks).toHaveBeenCalledWith('p-1', { limit: 20 });
    expect(api.listKnowledgeOutbox).toHaveBeenCalledWith({ status: undefined, limit: 20 });
  });
});
