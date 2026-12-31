import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const getCognitionMock = vi.fn();
const getKnowledgeOverviewMock = vi.fn();
const listSessionsMock = vi.fn();

vi.mock('@/api/cognition', () => ({ getCognition: (...args: unknown[]) => getCognitionMock(...args) }));
vi.mock('@/api/knowledge', () => ({ getKnowledgeOverview: (...args: unknown[]) => getKnowledgeOverviewMock(...args) }));
vi.mock('@/api/sessions', () => ({ listSessions: (...args: unknown[]) => listSessionsMock(...args) }));

import ProjectOverviewPage from '@/pages/ProjectOverviewPage';

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/projects/p-1']}>
        <Routes>
          <Route path="/projects/:projectId" element={<ProjectOverviewPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('ProjectOverviewPage recent analysis summary', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    getCognitionMock.mockResolvedValue({
      project: { id: 'p-1', name: '测试项目', status: 'ready', source_type: 'git' },
      dimensions: [],
      sources: [],
      attention: [],
    });
    getKnowledgeOverviewMock.mockResolvedValue({
      nodes: { total: 0 },
      pending: { batches: 0 },
      recent_changes: [],
    });
  });

  it('shows read-only summary links to global session detail and analysis center filter', async () => {
    listSessionsMock.mockResolvedValue({
      sessions: [
        {
          session_id: 's-1',
          project_id: 'p-1',
          status: 'COMPLETED',
          requirement_text: '分析需求摘要',
          created_at: '2026-12-01T00:00:00Z',
          updated_at: '2026-12-01T00:00:00Z',
        },
      ],
    });
    renderPage();
    expect(await screen.findByText('分析需求摘要')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /全部分析/ })).toHaveAttribute('href', '/analysis?projectId=p-1');
    expect(screen.getByRole('link', { name: /分析需求摘要/ })).toHaveAttribute('href', '/sessions/s-1');
    expect(screen.queryByRole('button', { name: '新建分析' })).not.toBeInTheDocument();
    expect(document.querySelector('a[href*="/analysis/new"]')).toBeNull();
  });

  it('shows read-only empty state guiding to analysis center without direct new link', async () => {
    listSessionsMock.mockResolvedValue({ sessions: [] });
    renderPage();
    expect(await screen.findByText('暂无分析会话')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: '前往分析中心' })).toHaveAttribute('href', '/analysis?projectId=p-1');
    expect(screen.queryByRole('button', { name: '新建分析' })).not.toBeInTheDocument();
    expect(document.querySelector('a[href*="/analysis/new"]')).toBeNull();
  });
});
