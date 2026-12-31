import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const listTasksMock = vi.fn();
const listRunsMock = vi.fn();
const getReportMock = vi.fn();
vi.mock('@/api/evaluation', () => ({
  createEvaluationTask: vi.fn(),
  exportEvaluationPack: vi.fn(),
  getEvaluationReport: (...args: unknown[]) => getReportMock(...args),
  importEvaluationPack: vi.fn(),
  listEvaluationRuns: (...args: unknown[]) => listRunsMock(...args),
  listEvaluationTasks: (...args: unknown[]) => listTasksMock(...args),
  lockEvaluationTask: vi.fn(),
  updateEvaluationTask: vi.fn(),
}));
vi.mock('@/hooks/usePermission', () => ({
  usePermission: () => ({ canManage: true, canWrite: true, canView: true, canReview: true, isGlobalAdmin: true }),
}));

import EvaluationCenterPage from '@/pages/EvaluationCenterPage';

function LocationDisplay() {
  const location = useLocation();
  return <div data-testid="location">{`${location.pathname}${location.search}`}</div>;
}

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/projects/p-1/evaluation']}>
        <Routes>
          <Route path="/projects/:projectId/evaluation" element={<EvaluationCenterPage />} />
          <Route path="*" element={<LocationDisplay />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('EvaluationCenterPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    listTasksMock.mockResolvedValue({ items: [], total: 0 });
    listRunsMock.mockResolvedValue({ items: [], total: 0 });
    getReportMock.mockResolvedValue({ arms: {} });
  });

  it('returns to analysis center with project filter context', async () => {
    renderPage();
    const back = await screen.findByRole('button', { name: '返回分析中心' });
    fireEvent.click(back);
    expect(await screen.findByTestId('location')).toHaveTextContent('/analysis?projectId=p-1');
  });
});
