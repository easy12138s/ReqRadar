import { beforeEach, describe, expect, it, vi } from 'vitest';

const getMock = vi.fn();
vi.mock('./client', () => ({
  default: { get: (...args: unknown[]) => getMock(...args) },
}));

import { EVIDENCE_PAGE_SIZE, getAllSessionEvidence } from './evidence';

function makeItems(prefix: string, count: number) {
  return Array.from({ length: count }, (_, index) => ({
    evidence_id: `${prefix}-${index}`,
    evidence_type: 'inference',
    content: `content-${index}`,
  }));
}

describe('getAllSessionEvidence', () => {
  beforeEach(() => getMock.mockReset());

  it('loads all pages beyond the backend 200-item page cap', async () => {
    getMock
      .mockResolvedValueOnce({ data: { items: makeItems('p1', 200), total: 250, offset: 0 } })
      .mockResolvedValueOnce({ data: { items: makeItems('p2', 50), total: 250, offset: 200 } });

    const result = await getAllSessionEvidence('session-1');

    expect(EVIDENCE_PAGE_SIZE).toBe(200);
    expect(getMock).toHaveBeenCalledTimes(2);
    expect(getMock.mock.calls[0][1]).toMatchObject({ params: { limit: 200, offset: 0 } });
    expect(getMock.mock.calls[1][1]).toMatchObject({ params: { limit: 200, offset: 200 } });
    expect(result.items).toHaveLength(250);
    expect(result.total).toBe(250);
    expect(result.items[249].evidence_id).toBe('p2-49');
  });
});
