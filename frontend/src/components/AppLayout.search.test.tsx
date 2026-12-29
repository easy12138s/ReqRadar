import { describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes, useNavigate } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const globalSearchMock = vi.fn();
vi.mock('@/api/search', () => ({
  globalSearch: (...args: unknown[]) => globalSearchMock(...args),
}));

import { SearchBox } from './AppLayout';

function ResultsStub() {
  const navigate = useNavigate();
  return <button type="button" onClick={() => navigate('/search?q=新词')}>改词</button>;
}

function renderSearch(path: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <SearchBox />
        <Routes>
          <Route path="/search" element={<ResultsStub />} />
          <Route path="/dashboard" element={<div>dashboard</div>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('AppLayout SearchBox', () => {
  it('does not duplicate the page search request on /search and syncs query from URL', async () => {
    globalSearchMock.mockReset();
    globalSearchMock.mockResolvedValue({
      query: '',
      projects: [],
      sessions: [],
      knowledge: [],
      counts: { projects: 0, sessions: 0, knowledge: 0 },
    });
    const user = userEvent.setup();
    renderSearch('/search?q=医保');

    const input = screen.getByRole('combobox', { name: '全局搜索项目、需求、知识、会话' });
    expect(input).toHaveValue('医保');
    await new Promise((resolve) => setTimeout(resolve, 320));
    expect(globalSearchMock).not.toHaveBeenCalled();

    await user.click(screen.getByRole('button', { name: '改词' }));
    await waitFor(() => expect(input).toHaveValue('新词'));
    await new Promise((resolve) => setTimeout(resolve, 320));
    expect(globalSearchMock).not.toHaveBeenCalled();
  });

  it('still queries topbar preview outside /search', async () => {
    globalSearchMock.mockReset();
    globalSearchMock.mockResolvedValue({
      query: '医保',
      projects: [],
      sessions: [],
      knowledge: [],
      counts: { projects: 0, sessions: 0, knowledge: 0 },
    });
    const user = userEvent.setup();
    renderSearch('/dashboard');

    const input = screen.getByRole('combobox', { name: '全局搜索项目、需求、知识、会话' });
    await user.type(input, '医保');
    await waitFor(() => expect(globalSearchMock).toHaveBeenCalledWith({ q: '医保', limit: 6 }));
  });
});
