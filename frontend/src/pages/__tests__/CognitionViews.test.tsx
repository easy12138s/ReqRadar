import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const getKnowledgeOverviewMock = vi.fn();
vi.mock('@/api/knowledge', () => ({
  getKnowledgeOverview: (...args: unknown[]) => getKnowledgeOverviewMock(...args),
}));

vi.mock('@/pages/ProjectModulesPage', () => ({
  default: ({ embedded }: { embedded?: boolean }) => <div data-testid="modules-view">{embedded ? 'embedded' : 'standalone'}</div>,
}));
vi.mock('@/pages/KnowledgeGraphPage', () => ({ default: () => <div data-testid="graph-view">关系图谱能力</div> }));
vi.mock('@/pages/KnowledgeAssetsPage', () => ({ default: () => <div data-testid="assets-view">知识资产列表</div> }));
vi.mock('@/pages/KnowledgePendingPage', () => ({ default: () => <div data-testid="pending-view">待审批队列</div> }));
vi.mock('@/components/knowledge/KnowledgeQualityPanel', () => ({ default: () => <div data-testid="quality-panel">孤儿与重复检查</div> }));
vi.mock('@/pages/KnowledgeAuditPage', () => ({ default: () => <div data-testid="audit-view">变更记录列表</div> }));
vi.mock('@/pages/ProjectActivityPage', () => ({ default: () => <div data-testid="activity-view">认知水位与差异</div> }));

import CognitionStructurePage from '@/pages/CognitionStructurePage';
import CognitionKnowledgePage from '@/pages/CognitionKnowledgePage';
import CognitionHistoryPage from '@/pages/CognitionHistoryPage';

function wrap(path: string, routePath: string, element: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path={routePath} element={element} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('Cognition views', () => {
  beforeEach(() => {
    getKnowledgeOverviewMock.mockReset();
    getKnowledgeOverviewMock.mockResolvedValue({ pending: { batches: 2 } });
  });

  it('structure view switches modules/code/deps/graph in page', async () => {
    wrap('/projects/p-1/cognition/structure', '/projects/:projectId/cognition/structure', <CognitionStructurePage />);
    expect(screen.getByTestId('modules-view')).toHaveTextContent('embedded');
    const user = userEvent.setup();
    await user.click(screen.getByRole('tab', { name: /关系图谱/ }));
    expect(screen.getByTestId('graph-view')).toBeInTheDocument();
  });

  it('knowledge view defaults to assets, exposes pending badge and quality drawer', async () => {
    wrap('/projects/p-9/cognition/knowledge', '/projects/:projectId/cognition/knowledge', <CognitionKnowledgePage />);
    expect(screen.getByTestId('assets-view')).toBeInTheDocument();
    const pendingTab = await screen.findByRole('tab', { name: /待审批/ });
    await waitFor(() => expect(pendingTab).toHaveTextContent('2'));
    const user = userEvent.setup();
    await user.click(pendingTab);
    expect(screen.getByTestId('pending-view')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '质量检查' }));
    expect(await screen.findByTestId('quality-panel')).toBeInTheDocument();
  });

  it('history view switches between change log and evolution', async () => {
    wrap('/projects/p-1/cognition/history', '/projects/:projectId/cognition/history', <CognitionHistoryPage />);
    expect(screen.getByTestId('audit-view')).toBeInTheDocument();
    const user = userEvent.setup();
    await user.click(screen.getByRole('tab', { name: '认知演进' }));
    expect(screen.getByTestId('activity-view')).toBeInTheDocument();
  });
});
