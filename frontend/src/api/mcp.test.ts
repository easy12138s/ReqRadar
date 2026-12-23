import { beforeEach, describe, expect, it, vi } from 'vitest';

const getMock = vi.fn();
const postMock = vi.fn();

vi.mock('@/api/client', () => ({
  default: {
    get: (...args: unknown[]) => getMock(...args),
    post: (...args: unknown[]) => postMock(...args),
  },
}));

import {
  createMcpKey,
  getMcpAudit,
  getMcpMonitorOverview,
  getMcpMonitorSearchPerformance,
  getMcpTools,
  rotateMcpKey,
} from '@/api/mcp';

describe('mcp API clients', () => {
  beforeEach(() => {
    getMock.mockReset();
    postMock.mockReset();
  });

  it('creates key with dev/read defaults in caller', async () => {
    postMock.mockResolvedValue({ data: { key_id: 'k-1', raw_key: 'rr_mcp_x' } });
    await createMcpKey('agent', 'p-1');
    expect(postMock).toHaveBeenCalledWith('/mcp/keys', {
      name: 'agent',
      project_id: 'p-1',
      scopes: ['read'],
      role: 'dev',
    });
  });

  it('rotates key', async () => {
    postMock.mockResolvedValue({ data: { key_id: 'k-2', raw_key: 'rr_mcp_y' } });
    const result = await rotateMcpKey('k-1');
    expect(postMock).toHaveBeenCalledWith('/mcp/keys/k-1/rotate');
    expect(result.key_id).toBe('k-2');
  });

  it('queries monitor and audit endpoints with params', async () => {
    getMock.mockResolvedValue({ data: { window: '6h' } });
    await getMcpMonitorOverview('6h');
    expect(getMock).toHaveBeenCalledWith('/mcp/monitor/overview', { params: { window: '6h' } });

    await getMcpMonitorSearchPerformance('24h', 15);
    expect(getMock).toHaveBeenCalledWith('/mcp/monitor/search-performance', {
      params: { window: '24h', slow_limit: 15 },
    });

    getMock.mockResolvedValue({ data: { tools: [], total: 0 } });
    await getMcpTools();
    expect(getMock).toHaveBeenCalledWith('/mcp/tools');

    getMock.mockResolvedValue({ data: { entries: [], total: 0 } });
    await getMcpAudit({ tool_name: 'search_knowledge', limit: 20, offset: 40 });
    expect(getMock).toHaveBeenCalledWith('/mcp/audit', {
      params: { tool_name: 'search_knowledge', limit: 20, offset: 40 },
    });
  });
});
