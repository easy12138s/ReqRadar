import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const listSessionsMock = vi.fn();
const listProjectsMock = vi.fn();
const getPortfolioMock = vi.fn();
const getRecentKnowledgeMock = vi.fn();
const getHotTopicsMock = vi.fn();

vi.mock('@/api/sessions', () => ({
  listSessions: (...args: unknown[]) => listSessionsMock(...args),
  startSession: vi.fn(),
}));
vi.mock('@/api/projects', () => ({
  listProjects: (...args: unknown[]) => listProjectsMock(...args),
}));
vi.mock('@/api/cognition', () => ({
  getPortfolio: (...args: unknown[]) => getPortfolioMock(...args),
}));
vi.mock('@/api/knowledge', () => ({
  getRecentKnowledge: (...args: unknown[]) => getRecentKnowledgeMock(...args),
  getHotTopics: (...args: unknown[]) => getHotTopicsMock(...args),
}));

vi.mock('@/context/AuthContext', () => ({
  useAuth: () => ({ user: { user_id: 'u1', username: 'admin', email: '', role: 'admin', is_active: true, is_superuser: true }, token: 't', loading: false, login: vi.fn(), logout: vi.fn() }),
}));

import DashboardPage from '@/pages/DashboardPage';

function LocationDisplay() {
  const location = useLocation();
  return <div data-testid="location">{`${location.pathname}${location.search}`}</div>;
}

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/dashboard']}>
        <Routes>
          <Route path="/dashboard" element={<DashboardPage />} />
          <Route path="*" element={<LocationDisplay />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const attention = (prefix: string, count: number) =>
  Array.from({ length: count }, (_, index) => ({
    kind: `${prefix}-${index}`,
    count: 1,
    message: `${prefix} 关注事项 ${index + 1}`,
  }));

describe('DashboardPage attention count', () => {
  beforeEach(() => {
    listSessionsMock.mockReset();
    listProjectsMock.mockReset();
    getPortfolioMock.mockReset();
    getRecentKnowledgeMock.mockReset();
    getHotTopicsMock.mockReset();
    listSessionsMock.mockResolvedValue({ sessions: [] });
    listProjectsMock.mockResolvedValue({ items: [], total: 0, stats: {} });
    getRecentKnowledgeMock.mockResolvedValue([]);
    getHotTopicsMock.mockResolvedValue([]);
    getPortfolioMock.mockResolvedValue({
      items: [
        { id: 'p-1', name: '项目一', pending_reviews: 0, attention: attention('项目一', 5) },
        { id: 'p-2', name: '项目二', pending_reviews: 0, attention: attention('项目二', 3) },
      ],
      total: 2,
      summary: { total: 2, ready: 0, attention_required: 2, indexing: 0, no_cognition: 0 },
    });
  });

  it('uses the full attention total instead of the 6-item display slice', async () => {
    renderPage();
    const card = await screen.findByText('需要关注的认知');
    await waitFor(() => expect(card.closest('button')).toHaveTextContent('8'));
    expect(screen.getByText(/需要关注的认知 · 8/)).toBeInTheDocument();
  });

  it('guides empty analysis state to analysis center instead of direct new analysis', async () => {
    renderPage();
    const action = await screen.findByRole('button', { name: '前往分析中心' }, { timeout: 5000 });
    expect(screen.queryByRole('button', { name: '新建分析' })).not.toBeInTheDocument();
    fireEvent.click(action);
    expect(await screen.findByTestId('location')).toHaveTextContent('/analysis');
  });
});
