import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import ProjectCognitionShell, { COGNITION_NAV_ITEMS, isCognitionNavActive } from '@/pages/ProjectCognitionShell';

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/projects/:projectId/cognition" element={<ProjectCognitionShell />}>
          <Route index element={<div>全景内容</div>} />
          <Route path="structure" element={<div>结构内容</div>} />
          <Route path="knowledge" element={<div>知识内容</div>} />
          <Route path="history" element={<div>历史内容</div>} />
        </Route>
      </Routes>
    </MemoryRouter>,
  );
}

describe('Cognition local side navigation', () => {
  it('exposes only four cognition views and no horizontal tabs', async () => {
    renderAt('/projects/p-1/cognition');
    const nav = screen.getByRole('navigation', { name: '认知局部导航' });
    expect(COGNITION_NAV_ITEMS.map((i) => i.label)).toEqual(['全景', '结构与关系', '知识', '历史']);
    const links = Array.from(nav.querySelectorAll('a'));
    expect(links).toHaveLength(4);
    expect(links.map((a) => a.textContent)).toEqual([
      expect.stringContaining('全景'),
      expect.stringContaining('结构与关系'),
      expect.stringContaining('知识'),
      expect.stringContaining('历史'),
    ]);
    expect(links[0]).toHaveAttribute('aria-current', 'page');
    expect(screen.queryByRole('tablist')).not.toBeInTheDocument();
    expect(await screen.findByText('全景内容')).toBeInTheDocument();
  });

  it('highlights structure including module detail paths', () => {
    const base = '/projects/p-1/cognition';
    expect(isCognitionNavActive(`${base}/structure`, base, '/structure')).toBe(true);
    expect(isCognitionNavActive(`${base}/structure/modules/m1`, base, '/structure')).toBe(true);
    expect(isCognitionNavActive(`${base}/knowledge`, base, '/structure')).toBe(false);
    expect(isCognitionNavActive(base, base, '')).toBe(true);
  });
});
