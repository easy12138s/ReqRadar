import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { LegacyKnowledgeRedirect, LegacyProfileRedirect } from '@/App';

function LocationDisplay() {
  const location = useLocation();
  return <div data-testid="location">{`${location.pathname}${location.search}${location.hash}`}</div>;
}

describe('legacy route redirects', () => {
  it('redirects /knowledge/:projectId/* to project workspace knowledge route', () => {
    render(
      <MemoryRouter initialEntries={['/knowledge/p-1/graph?q=login#top']}>
        <Routes>
          <Route path="/knowledge/:projectId/*" element={<LegacyKnowledgeRedirect />} />
          <Route path="*" element={<LocationDisplay />} />
        </Routes>
      </MemoryRouter>,
    );
    expect(screen.getByTestId('location')).toHaveTextContent('/projects/p-1/knowledge/graph?q=login#top');
  });

  it('redirects /projects/:projectId/profile to cognition blueprint route', () => {
    render(
      <MemoryRouter initialEntries={['/projects/p-2/profile']}>
        <Routes>
          <Route path="/projects/:projectId/profile" element={<LegacyProfileRedirect />} />
          <Route path="*" element={<LocationDisplay />} />
        </Routes>
      </MemoryRouter>,
    );
    expect(screen.getByTestId('location')).toHaveTextContent('/projects/p-2/cognition/profile');
  });
});
