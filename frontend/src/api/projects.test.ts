import { beforeEach, describe, expect, it, vi } from 'vitest';

const getMock = vi.fn();
const postMock = vi.fn();
const putMock = vi.fn();
const deleteMock = vi.fn();

vi.mock('@/api/client', () => ({
  default: {
    get: (...args: unknown[]) => getMock(...args),
    post: (...args: unknown[]) => postMock(...args),
    put: (...args: unknown[]) => putMock(...args),
    delete: (...args: unknown[]) => deleteMock(...args),
  },
}));

import {
  getProjectProfile,
  rebuildProjectProfile,
  scanProjectProfile,
} from '@/api/projects';

describe('projects profile API clients', () => {
  beforeEach(() => {
    getMock.mockReset();
    postMock.mockReset();
    putMock.mockReset();
    deleteMock.mockReset();
  });

  it('fetches composed project profile', async () => {
    getMock.mockResolvedValue({
      data: {
        project_id: 'p-1',
        scan: { schema_version: 2, scan_meta: { scanner: 'repo_scan' } },
        profile_data: { schema_version: 2, scan_meta: { scanner: 'repo_scan' } },
        knowledge_profile: null,
        derived: { health: { total: 3, active: 3, historical: 0, stale: 0, conflicted: 0, score: 100 }, module_knowledge_counts: { api: 2 } },
        scan_meta: { scanner: 'repo_scan' },
        warnings: [],
      },
    });
    const result = await getProjectProfile('p-1');
    expect(getMock).toHaveBeenCalledWith('/projects/p-1/profile');
    expect(result.scan?.schema_version).toBe(2);
    expect(result.derived?.health?.score).toBe(100);
    expect(result.derived?.module_knowledge_counts?.api).toBe(2);
  });

  it('scans project profile via canonical scan endpoint', async () => {
    postMock.mockResolvedValue({
      data: {
        project_id: 'p-1',
        scan: { schema_version: 2 },
        scan_meta: { warnings: [] },
        warnings: [],
      },
    });
    const result = await scanProjectProfile('p-1');
    expect(postMock).toHaveBeenCalledWith('/projects/p-1/profile/scan');
    expect(result.scan.schema_version).toBe(2);
  });

  it('keeps deprecated rebuild alias calling old endpoint', async () => {
    postMock.mockResolvedValue({
      data: { project_id: 'p-1', profile_data: { schema_version: 2 }, warnings: [] },
    });
    const result = await rebuildProjectProfile('p-1');
    expect(postMock).toHaveBeenCalledWith('/projects/p-1/profile/rebuild');
    expect(result.profile_data.schema_version).toBe(2);
  });
});
