import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { ProjectSettingsIndexRedirect, SettingsIndexRedirect } from '@/App';
import { buildBreadcrumbItems } from '@/utils/routes';

function LocationDisplay() {
  const location = useLocation();
  return <div data-testid="location">{`${location.pathname}${location.search}${location.hash}`}</div>;
}

function renderRoute(entry: string, routePath: string, element: React.ReactNode) {
  return render(
    <MemoryRouter initialEntries={[entry]}>
      <Routes>
        <Route path={routePath} element={element} />
        <Route path="*" element={<LocationDisplay />} />
      </Routes>
    </MemoryRouter>,
  );
}

describe('settings redirects', () => {
  it('redirects project settings evaluation tab to general settings (removed jump-only section)', () => {
    renderRoute('/projects/p-2/settings?tab=evaluation', '/projects/:projectId/settings', <ProjectSettingsIndexRedirect />);
    expect(screen.getByTestId('location')).toHaveTextContent('/projects/p-2/settings/general');
  });

  it('redirects project settings danger tab and keeps query/hash', () => {
    renderRoute('/projects/p-2/settings?tab=danger#delete', '/projects/:projectId/settings', <ProjectSettingsIndexRedirect />);
    expect(screen.getByTestId('location')).toHaveTextContent('/projects/p-2/settings/danger');
  });

  it('supports system ops settings section', () => {
    renderRoute('/settings?tab=ops', '/settings', <SettingsIndexRedirect />);
    expect(screen.getByTestId('location')).toHaveTextContent('/settings/ops');
  });

  it('falls back to general for unknown system settings tab', () => {
    renderRoute('/settings?tab=unknown', '/settings', <SettingsIndexRedirect />);
    expect(screen.getByTestId('location')).toHaveTextContent('/settings/general');
  });
});

describe('shell breadcrumb mapping', () => {
  it('keeps the requested compact object hierarchy examples', () => {
    expect(buildBreadcrumbItems('/projects/p-1/cognition/structure', { projectName: '云 HIS' }).map((i) => i.label)).toEqual(['项目', '云 HIS', '认知', '结构与关系']);
    expect(buildBreadcrumbItems('/requirements/p-1/12').map((i) => i.label)).toEqual(['需求库', '需求详情']);
  });
});
