import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const getKnowledgeDetailMock = vi.fn();
const getKnowledgeSubgraphMock = vi.fn();
vi.mock('@/api/knowledge', () => ({
  getKnowledgeDetail: (...args: unknown[]) => getKnowledgeDetailMock(...args),
  getKnowledgeSubgraph: (...args: unknown[]) => getKnowledgeSubgraphMock(...args),
}));

import NodeDetailDrawer, { nodeDetailPath } from '@/components/knowledge/NodeDetailDrawer';
import NodeDetailPage from '@/pages/NodeDetailPage';

vi.mock('@/components/knowledge/NodeDetailPanel', () => ({ default: () => <div data-testid="full-node-panel">完整详情</div> }));

function wrap(ui: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>{ui}</MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('node detail interaction', () => {
  beforeEach(() => {
    getKnowledgeDetailMock.mockReset();
    getKnowledgeSubgraphMock.mockReset();
    getKnowledgeDetailMock.mockResolvedValue({
      knowledge_id: 'k-1',
      project_id: 'p-1',
      knowledge_type: 'Glossary',
      node_type: 'Glossary',
      topic: '退费规则',
      title: '退费规则',
      content: '退费必须校验处方状态与结算渠道。',
      freshness: 'active',
      confidence: 0.9,
      created_at: '2026-12-01T00:00:00Z',
      properties: { module: '收费', definition: '退费定义' },
      tags: ['业务'],
      vector_ready: true,
    });
    getKnowledgeSubgraphMock.mockResolvedValue({
      nodes: [{ knowledge_id: 'k-1', topic: '退费规则', knowledge_type: 'Glossary' }, { knowledge_id: 'k-2', topic: '收费模块', knowledge_type: 'ModuleProfile' }],
      edges: [{ source: 'k-1', target: 'k-2', edge_type: 'relates_to' }],
    });
  });

  it('drawer only renders quick preview with full detail entry', async () => {
    wrap(<NodeDetailDrawer projectId="p-1" nodeId="k-1" open onClose={() => {}} />);
    expect(await screen.findByText('退费规则')).toBeInTheDocument();
    expect(screen.getByText('节点预览')).toBeInTheDocument();
    const link = screen.getByRole('link', { name: /查看完整详情/ });
    expect(link).toHaveAttribute('href', '/projects/p-1/cognition/nodes/k-1');
    expect(screen.queryByRole('button', { name: '编辑' })).not.toBeInTheDocument();
    expect(screen.queryByText('历史版本')).not.toBeInTheDocument();
  });

  it('routes module previews to module detail page', () => {
    expect(nodeDetailPath('p-1', 'm-1', 'ModuleProfile')).toBe('/projects/p-1/cognition/structure/modules/m-1');
    expect(nodeDetailPath('p-1', 'k-1', 'Glossary')).toBe('/projects/p-1/cognition/nodes/k-1');
  });

  it('full node detail page renders complete panel without same-node drawer', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={['/projects/p-1/cognition/nodes/k-1']}>
          <Routes>
            <Route path="/projects/:projectId/cognition/nodes/:nodeId" element={<NodeDetailPage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(await screen.findByTestId('full-node-panel')).toBeInTheDocument();
    expect(document.querySelector('.ant-drawer')).toBeNull();
  });
});
