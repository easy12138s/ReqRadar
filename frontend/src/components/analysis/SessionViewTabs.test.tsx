import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import SessionViewTabs from '@/components/analysis/SessionViewTabs';

describe('SessionViewTabs', () => {
  it('uses global paths on session detail root', () => {
    render(
      <MemoryRouter initialEntries={['/sessions/s-1']}>
        <SessionViewTabs sessionId="s-1" active="report" />
      </MemoryRouter>,
    );
    const links = screen.getAllByRole('tab');
    expect(links.map((l) => l.textContent)).toEqual(['报告', '过程', '事件流', '检查点']);
    expect(links[0]).toHaveAttribute('href', '/sessions/s-1');
    expect(links[1]).toHaveAttribute('href', '/sessions/s-1/process');
    expect(links[2]).toHaveAttribute('href', '/sessions/s-1/events');
    expect(links[3]).toHaveAttribute('href', '/sessions/s-1/checkpoints');
    expect(links[0]).toHaveAttribute('aria-selected', 'true');
  });

  it('uses global paths on report route', () => {
    render(
      <MemoryRouter initialEntries={['/sessions/s-1/report']}>
        <SessionViewTabs sessionId="s-1" active="events" />
      </MemoryRouter>,
    );
    const links = screen.getAllByRole('tab');
    expect(links[0]).toHaveAttribute('href', '/sessions/s-1/report');
    expect(links[1]).toHaveAttribute('href', '/sessions/s-1/process');
    expect(links[2]).toHaveAttribute('href', '/sessions/s-1/events');
    expect(links[2]).toHaveAttribute('aria-selected', 'true');
  });
});
