import { describe, expect, it } from 'vitest';
import type { ReactNode } from 'react';
import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { LegacyKnowledgeRedirect, LegacyProfileRedirect } from '@/App';

function LocationDisplay() {
  const location = useLocation();
  return <div data-testid="location">{`${location.pathname}${location.search}${location.hash}`}</div>;
}

function renderLegacy(entry: string, routePath: string, element: ReactNode) {
  return render(
    <MemoryRouter initialEntries={[entry]}>
      <Routes>
        <Route path={routePath} element={element} />
        <Route path="*" element={<LocationDisplay />} />
      </Routes>
    </MemoryRouter>,
  );
}

describe('legacy route redirects', () => {
  it('redirects old knowledge graph route to cognition graph and preserves query/hash', () => {
    renderLegacy('/knowledge/p-1/graph?q=login#top', '/knowledge/:projectId/*', <LegacyKnowledgeRedirect />);
    expect(screen.getByTestId('location')).toHaveTextContent('/projects/p-1/cognition/graph?q=login#top');
  });

  it('redirects old entries route to knowledge assets cards view and preserves node', () => {
    renderLegacy('/knowledge/p-1/entries?node=n-1', '/knowledge/:projectId/*', <LegacyKnowledgeRedirect />);
    expect(screen.getByTestId('location')).toHaveTextContent('/projects/p-1/knowledge/assets?view=cards&node=n-1');
  });

  it('redirects old manage route to knowledge assets table view', () => {
    renderLegacy('/knowledge/p-1/manage?type=Requirement', '/knowledge/:projectId/*', <LegacyKnowledgeRedirect />);
    expect(screen.getByTestId('location')).toHaveTextContent('/projects/p-1/knowledge/assets?view=table&type=Requirement');
  });

  it('redirects /projects/:projectId/profile to cognition blueprint route with query/hash', () => {
    renderLegacy('/projects/p-2/profile?tab=scan#identity', '/projects/:projectId/profile', <LegacyProfileRedirect />);
    expect(screen.getByTestId('location')).toHaveTextContent('/projects/p-2/cognition/blueprint?tab=scan#identity');
  });
});
