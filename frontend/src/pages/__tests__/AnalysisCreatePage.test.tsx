import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const authUser: { current: unknown } = { current: null };
vi.mock('@/context/AuthContext', () => ({
  useAuth: () => ({ user: authUser.current, token: 't', loading: false, login: vi.fn(), logout: vi.fn() }),
}));

const apiMocks = vi.hoisted(() => ({
  listProjects: vi.fn(),
  listProjectRequirements: vi.fn(),
  getProjectRequirement: vi.fn(),
  parseRequirementDocument: vi.fn(),
  createRequirementTextDraft: vi.fn(),
  getProjectProfile: vi.fn(),
  ingestDocument: vi.fn(),
}));
vi.mock('@/api/projects', () => apiMocks);

const sessionMocks = vi.hoisted(() => ({
  createSession: vi.fn(),
  startSession: vi.fn(),
  cancelSession: vi.fn(),
}));
vi.mock('@/api/sessions', () => sessionMocks);

vi.mock('@/api/cognition', () => ({
  getCognition: vi.fn().mockResolvedValue({ dimensions: [], sources: [] }),
}));
vi.mock('@/api/knowledge', () => ({
  getKnowledgeOverview: vi.fn().mockResolvedValue({ nodes: { total: 0 }, pending: { batches: 0 } }),
  getProjectKnowledge: vi.fn().mockResolvedValue({ items: [], total: 0 }),
}));

import AnalysisCreatePage from '@/pages/AnalysisCreatePage';

function renderPage() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={['/analysis/new?projectId=p1']}>
        <AnalysisCreatePage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('AnalysisCreatePage requirement input split', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    authUser.current = {
      user_id: 'u1',
      username: 'pm',
      email: 'pm@example.com',
      role: 'admin',
      is_active: true,
      is_superuser: true,
    };
    apiMocks.listProjects.mockResolvedValue({ items: [{ id: 'p1', name: '测试项目' }] });
    apiMocks.listProjectRequirements.mockResolvedValue({ items: [], total: 0 });
    apiMocks.getProjectProfile.mockResolvedValue({ profile_data: { modules: [], constraints: [] } });
    sessionMocks.createSession.mockResolvedValue({ session_id: 's1', project_id: 'p1' });
    sessionMocks.startSession.mockResolvedValue({ session_id: 's1' });
  });

  it('submits pasted original requirement separately from analysis focus and saves text draft', async () => {
    apiMocks.createRequirementTextDraft.mockResolvedValue({
      requirement_document_id: 9,
      document: { id: 9, title: '新需求', release_code: 'REQ-1', source_files: [] },
      markdown_text: '# 原始需求正文\n\n必须按目录限价',
      title: '新需求',
    });
    renderPage();
    fireEvent.click(screen.getByRole('radio', { name: '直接填写需求正文' }));
    fireEvent.change(screen.getByLabelText(/需求标题/), { target: { value: '新需求' } });
    fireEvent.change(screen.getByLabelText(/原始需求正文/), { target: { value: '# 原始需求正文\n\n必须按目录限价' } });
    fireEvent.change(screen.getByLabelText(/分析重点/), { target: { value: '重点看退费和医保结算' } });
    fireEvent.click(screen.getByRole('button', { name: '提交并开始分析' }));
    await waitFor(() => expect(sessionMocks.createSession).toHaveBeenCalled());
    expect(apiMocks.createRequirementTextDraft).toHaveBeenCalledWith('p1', {
      title: '新需求',
      content: '# 原始需求正文\n\n必须按目录限价',
      requirement_document_id: undefined,
    });
    const createArg = sessionMocks.createSession.mock.calls[0][0];
    expect(createArg.requirement_text).toContain('原始需求正文');
    expect(createArg.requirement_text).not.toContain('重点看退费');
    expect(createArg.config.requirement_document_id).toBe(9);
    expect(createArg.config.analysis_focus).toBe('重点看退费和医保结算');
    expect(createArg.config.requirement_draft.content).toContain('原始需求正文');
  });

  it('parses uploaded main document and shows preview', async () => {
    apiMocks.parseRequirementDocument.mockResolvedValue({
      project_id: 'p1',
      role: 'requirement',
      requirement_document_id: 15,
      raw_context_id: 'raw-15',
      title: '上传需求',
      markdown_preview: '# 上传需求\n\n解析预览',
      markdown_text: '# 上传需求\n\n解析后的原始需求正文',
      chunk_count: 2,
      section_count: 1,
      assets: [{ asset_id: 'a'.repeat(24) }],
      warnings: ['image_ocr_not_configured'],
      document: { id: 15, title: '上传需求', source_files: [{ raw_context_id: 'raw-15', filename: 'req.docx' }] },
    });
    const { container } = renderPage();
    const fileInput = container.querySelector('input[type="file"]') as HTMLInputElement;
    const file = new File(['doc'], 'req.docx', { type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' });
    fireEvent.change(fileInput, { target: { files: [file] } });
    expect(await screen.findByText(/解析完成：2 chunks/)).toBeInTheDocument();
    expect(screen.getAllByText('上传需求').length).toBeGreaterThan(0);
    expect(screen.getByText(/image_ocr_not_configured/)).toBeInTheDocument();
    expect(apiMocks.parseRequirementDocument).toHaveBeenCalledWith('p1', file, expect.objectContaining({ role: 'requirement' }));
  });
});
