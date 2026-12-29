import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const globalSearchMock = vi.fn();
vi.mock('@/api/search', () => ({
  globalSearch: (...args: unknown[]) => globalSearchMock(...args),
}));

import SearchResultsPage from '@/pages/SearchResultsPage';

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/search?q=支付']}>
        <Routes>
          <Route path="/search" element={<SearchResultsPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('SearchResultsPage', () => {
  beforeEach(() => {
    globalSearchMock.mockReset();
    globalSearchMock.mockResolvedValue({
      query: '支付',
      projects: [{ id: 'p-1', name: '支付平台', description: '统一支付' }],
      sessions: [
        {
          session_id: 's-1',
          project_id: 'p-1',
          requirement_text: '统一支付登录改造',
          status: 'COMPLETED',
          created_at: '2026-12-24T00:00:00Z',
        },
      ],
      knowledge: [
        {
          knowledge_id: 'k-1',
          project_id: 'p-1',
          project_name: '支付平台',
          knowledge_type: 'Requirement',
          topic: '登录需求',
          title: '登录需求',
          content_preview: '支持 OAuth 登录',
        },
      ],
      counts: { projects: 1, sessions: 1, knowledge: 1 },
    });
  });

  it('renders projects, sessions and cross-project knowledge from /search', async () => {
    renderPage();
    expect((await screen.findAllByText('支付平台')).length).toBeGreaterThan(0);
    expect(screen.getByText('统一支付登录改造')).toBeInTheDocument();
    expect(screen.getByText('登录需求')).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: /知识 0/ })).toBeInTheDocument();
    expect(globalSearchMock).toHaveBeenCalledWith({ q: '支付', limit: 50 });
  });
});
