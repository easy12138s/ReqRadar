import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const perm = { current: { isGlobalAdmin: true } };
vi.mock('@/hooks/usePermission', () => ({ usePermission: () => perm.current }));
vi.mock('@/pages/McpPage', () => ({ default: () => <div data-testid="mcp-page">MCP 管理</div> }));
vi.mock('@/pages/SystemOpsPage', () => ({ default: () => <div data-testid="system-ops-page">系统运维内容</div> }));
vi.mock('@/api/settings', () => ({
  getSettings: vi.fn().mockResolvedValue({
    basic: { system_name: 'ReqRadar', data_path: '', log_level: 'INFO', max_concurrency: 1, auto_save_interval: 0 },
    llm: { provider: 'openai', model: 'gpt', base_url: '', api_key_set: false },
    audit: { retention_days: 30, enabled: true },
  }),
  updateSettings: vi.fn(),
  testLlmConnection: vi.fn(),
}));

import SettingsPage from '@/pages/SettingsPage';

function renderPage(path: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/settings/:section" element={<SettingsPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('SettingsPage system ops access', () => {
  beforeEach(() => { perm.current = { isGlobalAdmin: true }; });

  it('denies non-admin users from any system settings route including ops', () => {
    perm.current = { isGlobalAdmin: false };
    renderPage('/settings/ops');
    expect(screen.getByText('无权限访问系统设置')).toBeInTheDocument();
    expect(screen.queryByTestId('system-ops-page')).not.toBeInTheDocument();
  });

  it('denies non-admin users from observability route', () => {
    perm.current = { isGlobalAdmin: false };
    renderPage('/settings/observability');
    expect(screen.getByText('无权限访问系统设置')).toBeInTheDocument();
  });

  it('shows system ops navigation entry and page for admin', () => {
    renderPage('/settings/ops');
    const nav = screen.getByRole('navigation', { name: '系统设置分区' });
    expect(Array.from(nav.querySelectorAll('button')).map((b) => b.textContent?.trim())).toEqual(['基础配置', '模型配置', 'Agent 配置', '执行观测', '平台与 Agent 集成', '系统运维', '审计与安全']);
    expect(screen.getByTestId('system-ops-page')).toBeInTheDocument();
  });
});
