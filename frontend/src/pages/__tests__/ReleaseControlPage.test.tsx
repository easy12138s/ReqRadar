import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const apiMocks = vi.hoisted(() => ({
  getProject: vi.fn(),
  getProjectRequirement: vi.fn(),
  publishRequirement: vi.fn(),
  listProjectRequirements: vi.fn(),
  parseRequirementDocument: vi.fn(),
  createRequirementTextDraft: vi.fn(),
  getProjectProfile: vi.fn(),
}));
vi.mock('@/api/projects', () => apiMocks);
vi.mock('@/api/sessions', () => ({
  getSession: vi.fn(),
}));
vi.mock('@/api/evidence', () => ({
  getSessionEvidence: vi.fn(),
}));
vi.mock('@/hooks/usePermission', () => ({
  usePermission: () => ({ canWrite: true, canManage: true, role: 'pm' }),
}));

import { getSession } from '@/api/sessions';
import { getSessionEvidence } from '@/api/evidence';
import ReleaseControlPage from '@/pages/ReleaseControlPage';

const ORIGINAL_CONTENT = '# 原始需求\n\n原始需求正文，不能替换成分析报告';

function renderPage() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={['/sessions/s1/report/release']}>
        <Routes>
          <Route path="/sessions/:sessionId/report/release" element={<ReleaseControlPage />} />
          <Route path="/sessions/:sessionId/report" element={<div>报告页</div>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('ReleaseControlPage requirement publishing', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(getSession).mockResolvedValue({
      session_id: 's1',
      project_id: 'p1',
      user_id: 'u1',
      requirement_text: '分析报告摘要不应作为需求正文',
      status: 'COMPLETED',
      config: {
        requirement_document_id: 5,
        base_release_id: 101,
        requirement_draft: {
          title: '原始需求标题',
          content: ORIGINAL_CONTENT,
          priority: 'P1',
          module: '医保服务',
          acceptance_criteria: '规则可配置',
        },
      },
      created_at: '2026-12-29T00:00:00Z',
      started_at: null,
      finished_at: null,
      error_message: null,
      total_reasoning_steps: 1,
      last_checkpoint_version: 0,
    } as never);
    vi.mocked(getSessionEvidence).mockResolvedValue({
      items: [
        {
          evidence_id: 'ev-1',
          evidence_type: 'code_evidence',
          content: '历史代码证据',
          source_uri: 'service.py',
        },
      ],
    } as never);
    apiMocks.getProject.mockResolvedValue({ id: 'p1', name: '测试项目' });
    apiMocks.getProjectRequirement.mockResolvedValue({
      id: 5,
      project_id: 'p1',
      title: '原始需求标题',
      content: ORIGINAL_CONTENT,
      release_code: 'REQ-001',
      status: 'ready',
      version: 1,
      source_files: [],
      latest_release_id: 101,
      latest_version: 1,
      latest_release_status: 'published',
      latest_published_at: '2026-12-28T00:00:00Z',
      updated_at: null,
      releases: [
        {
          id: 101,
          project_id: 'p1',
          release_code: 'REQ-001',
          version: 1,
          title: '原始需求标题',
          content: ORIGINAL_CONTENT,
          status: 'published',
          context_json: { priority: 'P1', module: '医保服务' },
          published_at: '2026-12-28T00:00:00Z',
          created_at: null,
          updated_at: null,
        },
      ],
      latest_release: {
        id: 101,
        project_id: 'p1',
        release_code: 'REQ-001',
        version: 1,
        title: '原始需求标题',
        content: ORIGINAL_CONTENT,
        status: 'published',
        context_json: { priority: 'P1', module: '医保服务' },
        published_at: '2026-12-28T00:00:00Z',
        created_at: null,
        updated_at: null,
      },
    });
    apiMocks.publishRequirement.mockResolvedValue({
      id: 102,
      release_code: 'REQ-001',
      version: 2,
      knowledge_sync_operation_id: 'op-1',
      requirement_key: 'REQ-001:v2',
      base_release_id: 101,
    });
  });

  it('publishes original requirement as new version and keeps analysis summary separate', async () => {
    renderPage();
    expect(await screen.findByRole('heading', { name: '发布需求新版本 v2' })).toBeInTheDocument();
    expect((screen.getByLabelText(/原始需求正文/) as HTMLTextAreaElement).value).toBe(ORIGINAL_CONTENT);
    fireEvent.change(screen.getByLabelText(/分析结论摘要/), { target: { value: '分析结论摘要内容' } });
    const checkbox = await screen.findByRole('checkbox');
    fireEvent.click(checkbox);
    fireEvent.click(screen.getByRole('button', { name: '发布为新版本 v2' }));
    fireEvent.click(await screen.findByRole('button', { name: '确认发布' }));
    await waitFor(() => expect(apiMocks.publishRequirement).toHaveBeenCalled());
    const payload = apiMocks.publishRequirement.mock.calls[0][1];
    expect(payload.requirement_document_id).toBe(5);
    expect(payload.session_id).toBe('s1');
    expect(payload.base_release_id).toBe(101);
    expect(payload.content).toBe(ORIGINAL_CONTENT);
    expect(payload.content).not.toContain('分析报告摘要');
    expect(payload.analysis_summary).toBe('分析结论摘要内容');
    expect(payload.confirmed_evidence).toHaveLength(1);
    expect(payload.confirmed_evidence[0].evidence_id).toBe('ev-1');
  });

  it('allows saving analysis without publishing requirement', async () => {
    renderPage();
    expect(await screen.findByRole('heading', { name: '发布需求新版本 v2' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '仅保存分析（不发布）' }));
    expect(await screen.findByText('报告页')).toBeInTheDocument();
    expect(apiMocks.publishRequirement).not.toHaveBeenCalled();
  });
});
