import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { AnalysisScopeProvider } from '@/context/AnalysisContext';
import { globalAnalysisScope, projectAnalysisScope } from '@/utils/analysisContext';
import AnalysisContextBar from '@/components/analysis/AnalysisContextBar';
import OldSessionRedirect from '@/components/analysis/OldSessionRedirect';

const getProjectMock = vi.fn();
const getSessionMock = vi.fn();
vi.mock('@/api/projects', () => ({ getProject: (...args: unknown[]) => getProjectMock(...args) }));
vi.mock('@/api/sessions', () => ({ getSession: (...args: unknown[]) => getSessionMock(...args) }));

function LocationDisplay() {
  const location = useLocation();
  return <div data-testid="location">{`${location.pathname}${location.search}${location.hash}`}</div>;
}

function wrap(node: React.ReactNode, scope = globalAnalysisScope()) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <AnalysisScopeProvider scope={scope}>{node}</AnalysisScopeProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('AnalysisContextBar', () => {
  beforeEach(() => {
    getProjectMock.mockReset();
    getProjectMock.mockResolvedValue({ id: 'p-1', name: '医保项目' });
  });

  it('shows current project name and link back to project in project scope', async () => {
    wrap(<AnalysisContextBar />, projectAnalysisScope('p-1'));
    expect(await screen.findByText('当前项目：医保项目')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: '返回项目' })).toHaveAttribute('href', '/projects/p-1');
  });

  it('shows back to analysis center in global scope without project names', () => {
    wrap(<AnalysisContextBar />, globalAnalysisScope());
    expect(screen.getByRole('link', { name: '返回分析中心' })).toHaveAttribute('href', '/analysis');
    expect(screen.queryByText(/当前项目/)).not.toBeInTheDocument();
  });
});

describe('OldSessionRedirect', () => {
  beforeEach(() => {
    getSessionMock.mockReset();
  });

  function renderBookmark(entry: string) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={[entry]}>
          <Routes>
            <Route path="/sessions/:sessionId/events" element={<OldSessionRedirect view="events"><div>global-events</div></OldSessionRedirect>} />
            <Route path="/sessions/:sessionId" element={<OldSessionRedirect><div>global-report</div></OldSessionRedirect>} />
            <Route path="/projects/:projectId/analysis/:sessionId/events" element={<LocationDisplay />} />
            <Route path="/projects/:projectId/analysis/:sessionId" element={<LocationDisplay />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );
  }

  it('redirects project session bookmark preserving query and hash', async () => {
    getSessionMock.mockResolvedValue({ session_id: 's-1', project_id: 'p-1' });
    renderBookmark('/sessions/s-1/events?highlight=3#top');
    expect(await screen.findByTestId('location')).toHaveTextContent('/projects/p-1/analysis/s-1/events?highlight=3#top');
  });

  it('keeps global rendering for session without project', async () => {
    getSessionMock.mockResolvedValue({ session_id: 's-2', project_id: null });
    renderBookmark('/sessions/s-2');
    expect(await screen.findByText('global-report')).toBeInTheDocument();
  });
});
