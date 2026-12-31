import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const globalSearchMock = vi.fn();
vi.mock('@/api/search', () => ({
  globalSearch: (...args: unknown[]) => globalSearchMock(...args),
}));

import GlobalSearchDialog from './GlobalSearchDialog';

function LocationDisplay() {
  const location = useLocation();
  return <div data-testid="location">{`${location.pathname}${location.search}`}</div>;
}

function renderDialog(onClose = vi.fn(), admin = true, path = '/dashboard') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <GlobalSearchDialog open onClose={onClose} admin={admin} />
        <Routes>
          <Route path="*" element={<LocationDisplay />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return { onClose };
}

function searchResult() {
  return {
    query: '测试',
    projects: [{ id: 'p-1', name: '项目甲', description: '项目描述' }],
    sessions: [{ session_id: 's-1', project_id: 'p-1', project_name: '项目甲', requirement_text: '会话摘要', status: 'COMPLETED', created_at: '2026-12-01T00:00:00Z' }],
    knowledge: [
      { knowledge_id: 'k-req', project_id: 'p-1', project_name: '项目甲', knowledge_type: 'Requirement', topic: '需求乙', content: '需求内容' },
      { knowledge_id: 'k-1', project_id: 'p-1', project_name: '项目甲', knowledge_type: 'Glossary', topic: '知识丙', content: '知识内容' },
    ],
    counts: { projects: 1, sessions: 1, knowledge: 2 },
  };
}

function optionTexts() {
  return screen.getAllByRole('option').map((el) => el.textContent ?? '');
}

describe('GlobalSearchDialog', () => {
  beforeEach(() => {
    localStorage.clear();
    globalSearchMock.mockReset();
    globalSearchMock.mockResolvedValue(searchResult());
  });

  it('focuses input and shows recent visits plus common entries before typing', async () => {
    localStorage.setItem('rr-recent-visits', JSON.stringify([{ path: '/projects/p-1/cognition/knowledge', label: '知识', at: 1 }]));
    renderDialog();
    const input = await screen.findByRole('combobox', { name: '全局搜索' });
    await waitFor(() => expect(input).toHaveFocus());
    expect(screen.getByText('最近访问')).toBeInTheDocument();
    expect(screen.getAllByText('常用入口').length).toBeGreaterThanOrEqual(1);
    expect(optionTexts()).toEqual(expect.arrayContaining([
      expect.stringContaining('知识'),
      expect.stringContaining('工作台'),
    ]));
    expect(screen.getByRole('tab', { name: '全部' })).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByRole('tab', { name: '页面' })).toBeInTheDocument();
    expect(globalSearchMock).not.toHaveBeenCalled();
  });

  it('shows grouped results, supports scope switching and empty state', async () => {
    const user = userEvent.setup();
    renderDialog();
    const input = await screen.findByRole('combobox', { name: '全局搜索' });
    await user.type(input, '测试');
    await waitFor(() => expect(globalSearchMock).toHaveBeenCalledWith({ q: '测试', limit: 8 }));
    expect((await screen.findAllByText('项目甲')).length).toBeGreaterThan(0);
    expect(screen.getByText('需求乙')).toBeInTheDocument();
    expect(screen.getByText('知识丙')).toBeInTheDocument();
    expect(screen.getAllByText('知识条目').length).toBeGreaterThanOrEqual(1);

    await user.click(screen.getByRole('tab', { name: '需求' }));
    expect(screen.getByText('需求乙')).toBeInTheDocument();
    expect(screen.queryByText('项目描述')).not.toBeInTheDocument();
    expect(screen.queryByText('知识丙')).not.toBeInTheDocument();

    await user.click(screen.getByRole('tab', { name: '知识' }));
    expect(screen.getByText('知识丙')).toBeInTheDocument();
    expect(screen.queryByText('需求乙')).not.toBeInTheDocument();

    await user.click(screen.getByRole('tab', { name: '页面' }));
    expect(await screen.findByText(/未找到与「测试」匹配的结果/)).toBeInTheDocument();
  });

  it('navigates selected result with ArrowDown/Enter and closes', async () => {
    const user = userEvent.setup();
    const { onClose } = renderDialog();
    const input = await screen.findByRole('combobox', { name: '全局搜索' });
    await user.type(input, '测试');
    expect(await screen.findByText('需求乙')).toBeInTheDocument();
    await waitFor(() => expect(screen.getAllByRole('option')[0]).toHaveAttribute('aria-selected', 'true'));
    await user.keyboard('{ArrowDown}');
    await waitFor(() => expect(screen.getAllByRole('option')[1]).toHaveAttribute('aria-selected', 'true'));
    await user.keyboard('{Enter}');
    expect(onClose).toHaveBeenCalled();
    expect(screen.getByTestId('location')).toHaveTextContent('/projects/p-1/cognition/nodes/k-req');
  });

  it('closes on Escape and shows empty prompt when nothing matches', async () => {
    globalSearchMock.mockResolvedValue({ query: '', projects: [], sessions: [], knowledge: [], counts: { projects: 0, sessions: 0, knowledge: 0 } });
    const user = userEvent.setup();
    const { onClose } = renderDialog();
    const input = await screen.findByRole('combobox', { name: '全局搜索' });
    await user.type(input, '不存在');
    expect(await screen.findByText(/未找到与「不存在」匹配的结果/)).toBeInTheDocument();
    await user.keyboard('{Escape}');
    expect(onClose).toHaveBeenCalled();
  });

  it('removes legacy new analysis and project analysis entries while keeping analysis center and evaluation', async () => {
    const user = userEvent.setup();
    renderDialog(vi.fn(), true, '/projects/p-1');
    await user.click(await screen.findByRole('tab', { name: '页面' }));
    const input = screen.getByRole('combobox', { name: '全局搜索' });

    await user.type(input, '新建分析');
    expect(await screen.findByText(/未找到与「新建分析」匹配的结果/)).toBeInTheDocument();

    await user.clear(input);
    await user.type(input, '变更分析');
    expect(await screen.findByText(/未找到与「变更分析」匹配的结果/)).toBeInTheDocument();

    await user.clear(input);
    await user.type(input, '分析中心');
    expect(await screen.findByRole('option', { name: /分析中心/ })).toBeInTheDocument();

    await user.clear(input);
    await user.type(input, '评测与验证');
    expect(await screen.findByRole('option', { name: /评测与验证/ })).toBeInTheDocument();
  });
});
