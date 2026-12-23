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
  cleanupKnowledgeOutbox,
  createKnowledgeReindex,
  getKnowledgeChangelog,
  getKnowledgeGraph,
  getKnowledgeGraphTree,
  getKnowledgeOverview,
  getKnowledgeReindexTasks,
  getPendingKnowledge,
  listKnowledgeOutbox,
  processKnowledgeBatches,
  queryKnowledge,
  rejectKnowledgeBatch,
  requeueKnowledgeOutbox,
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

  it('fetches overview, graph pages and requirement tree', async () => {
    getMock.mockResolvedValue({ data: { project_id: 'p-1', nodes: { total: 1 } } });
    const overview = await getKnowledgeOverview('p-1');
    expect(getMock).toHaveBeenCalledWith('/projects/p-1/knowledge/overview');
    expect(overview.project_id).toBe('p-1');

    getMock.mockResolvedValue({ data: { nodes: [], edges: [], total: 0 } });
    await getKnowledgeGraph('p-1', {
      node_types: ['Requirement', 'Risk'],
      status: 'approved',
      freshness: 'active',
      q: '登录',
      limit: 200,
      offset: 0,
    });
    expect(getMock).toHaveBeenCalledWith(
      '/projects/p-1/graph?node_types=Requirement%2CRisk&status=approved&freshness=active&q=%E7%99%BB%E5%BD%95&limit=200&offset=0',
    );

    getMock.mockResolvedValue({ data: { requirements: [], assets: [], links: [], total: 0 } });
    await getKnowledgeGraphTree('p-1', { q: '登录', limit: 50 });
    expect(getMock).toHaveBeenCalledWith('/projects/p-1/graph/tree', {
      params: { q: '登录', limit: 50 },
    });
  });

  it('supports hybrid search, audit timeline and reindex APIs', async () => {
    postMock.mockResolvedValue({ data: { items: [], total: 0 } });
    await queryKnowledge({
      project_id: 'p-1',
      query: '登录',
      knowledge_types: ['Requirement'],
      freshness: 'active',
      top_k: 50,
    });
    expect(postMock).toHaveBeenCalledWith('/projects/p-1/knowledge', {
      query: '登录',
      knowledge_types: ['Requirement'],
      freshness: 'active',
      top_k: 50,
    });

    getMock.mockResolvedValue({ data: { items: [], total: 0 } });
    await getKnowledgeChangelog('p-1', { scope: 'all', actor: 'u-1', limit: 200 });
    expect(getMock).toHaveBeenCalledWith('/projects/p-1/knowledge/changelog', {
      params: { scope: 'all', actor: 'u-1', limit: 200 },
    });

    getMock.mockResolvedValue({ data: { items: [], limit: 20, offset: 0 } });
    await getKnowledgeReindexTasks('p-1', { limit: 20 });
    expect(getMock).toHaveBeenCalledWith('/projects/p-1/knowledge/reindex', {
      params: { limit: 20 },
    });

    postMock.mockResolvedValue({ data: { task_id: 't-1', project_id: 'p-1' } });
    await createKnowledgeReindex('p-1', { node_ids: ['k-1'] });
    expect(postMock).toHaveBeenCalledWith('/projects/p-1/knowledge/reindex', {
      node_ids: ['k-1'],
    });
  });

  it('supports outbox list, requeue and cleanup APIs', async () => {
    getMock.mockResolvedValue({ data: { items: [], total: 0 } });
    await listKnowledgeOutbox({ status: 'dead_letter', limit: 20 });
    expect(getMock).toHaveBeenCalledWith('/knowledge/outbox', {
      params: { status: 'dead_letter', limit: 20 },
    });

    postMock.mockResolvedValue({ data: { status: 'pending' } });
    await requeueKnowledgeOutbox('o-1');
    expect(postMock).toHaveBeenCalledWith('/knowledge/outbox/o-1/requeue');

    await cleanupKnowledgeOutbox();
    expect(postMock).toHaveBeenCalledWith('/knowledge/outbox/cleanup');
  });
});
