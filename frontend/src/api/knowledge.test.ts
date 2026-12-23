import { beforeEach, describe, expect, it, vi } from 'vitest';

const getMock = vi.fn();
const postMock = vi.fn();
const putMock = vi.fn();

vi.mock('@/api/client', () => ({
  default: {
    get: (...args: unknown[]) => getMock(...args),
    post: (...args: unknown[]) => postMock(...args),
    put: (...args: unknown[]) => putMock(...args),
  },
}));

import {
  approveKnowledgeBatch,
  getPendingKnowledge,
  processKnowledgeBatches,
  rejectKnowledgeBatch,
  verifyKnowledge,
} from '@/api/knowledge';

describe('knowledge API approval/verify clients', () => {
  beforeEach(() => {
    getMock.mockReset();
    postMock.mockReset();
    putMock.mockReset();
  });

  it('fetches pending queue for project', async () => {
    getMock.mockResolvedValue({ data: { batches: [], total: 0, summary: {} } });
    const result = await getPendingKnowledge('p-1', { limit: 20, offset: 0 });
    expect(getMock).toHaveBeenCalledWith('/projects/p-1/knowledge/pending', {
      params: { limit: 20, offset: 0 },
    });
    expect(result.total).toBe(0);
  });

  it('approves and rejects batches with review comments', async () => {
    postMock.mockResolvedValue({ data: { batch_id: 'b-1', status: 'approved' } });
    await approveKnowledgeBatch('p-1', 'b-1', 'ok');
    expect(postMock).toHaveBeenCalledWith(
      '/projects/p-1/knowledge/batches/b-1/approve',
      { review_comment: 'ok' },
      { timeout: 120_000 },
    );

    postMock.mockResolvedValue({ data: { batch_id: 'b-1', status: 'rejected' } });
    await rejectKnowledgeBatch('p-1', 'b-1', '证据不足');
    expect(postMock).toHaveBeenCalledWith(
      '/projects/p-1/knowledge/batches/b-1/reject',
      { review_comment: '证据不足' },
      { timeout: 120_000 },
    );
  });

  it('processes batches and verifies knowledge node', async () => {
    postMock.mockResolvedValue({ data: { processed: 1, items: [] } });
    await processKnowledgeBatches('p-1', {
      action: 'approve',
      batch_ids: ['b-1', 'b-2'],
    });
    expect(postMock).toHaveBeenCalledWith(
      '/projects/p-1/knowledge/batches/process',
      {
        action: 'approve',
        batch_ids: ['b-1', 'b-2'],
      },
      { timeout: 300_000 },
    );

    postMock.mockResolvedValue({ data: { knowledge_id: 'k-1', confidence: 0.9 } });
    await verifyKnowledge('p-1', 'k-1', '人工复核');
    expect(postMock).toHaveBeenCalledWith('/projects/p-1/knowledge/k-1/verify', {
      note: '人工复核',
    });
  });
});
