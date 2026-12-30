import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { AnalysisScopeProvider } from '@/context/AnalysisContext';
import { globalAnalysisScope, projectAnalysisScope } from '@/utils/analysisContext';
import SessionViewTabs from '@/components/analysis/SessionViewTabs';

describe('SessionViewTabs', () => {
  it('uses project-bound paths in project context', () => {
    render(
      <MemoryRouter initialEntries={['/projects/p-1/analysis/s-1']}>
        <AnalysisScopeProvider scope={projectAnalysisScope('p-1')}>
          <SessionViewTabs sessionId="s-1" active="report" />
        </AnalysisScopeProvider>
      </MemoryRouter>,
    );
    const links = screen.getAllByRole('tab');
    expect(links.map((l) => l.textContent)).toEqual(['报告', '过程', '事件流', '检查点']);
    expect(links[0]).toHaveAttribute('href', '/projects/p-1/analysis/s-1');
    expect(links[1]).toHaveAttribute('href', '/projects/p-1/analysis/s-1/process');
    expect(links[2]).toHaveAttribute('href', '/projects/p-1/analysis/s-1/events');
    expect(links[3]).toHaveAttribute('href', '/projects/p-1/analysis/s-1/checkpoints');
    expect(links[0]).toHaveAttribute('aria-selected', 'true');
  });

  it('uses global paths in global context', () => {
    render(
      <MemoryRouter initialEntries={['/sessions/s-1/report']}>
        <AnalysisScopeProvider scope={globalAnalysisScope()}>
          <SessionViewTabs sessionId="s-1" active="events" />
        </AnalysisScopeProvider>
      </MemoryRouter>,
    );
    const links = screen.getAllByRole('tab');
    expect(links[0]).toHaveAttribute('href', '/sessions/s-1/report');
    expect(links[1]).toHaveAttribute('href', '/sessions/s-1/process');
    expect(links[2]).toHaveAttribute('href', '/sessions/s-1/events');
    expect(links[2]).toHaveAttribute('aria-selected', 'true');
  });
});
