import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { AnalysisScopeProvider } from '@/context/AnalysisContext';
import { projectAnalysisScope } from '@/utils/analysisContext';

const authUser: { current: unknown } = { current: null };
vi.mock('@/context/AuthContext', () => ({
  useAuth: () => ({ user: authUser.current, token: 't', loading: false, login: vi.fn(), logout: vi.fn() }),
}));

const apiMocks = vi.hoisted(() => ({
  listProjects: vi.fn(),
  listProjectRequirements: vi.fn(),
  getProjectRequirement: vi.fn(),
  getRequirementReleaseChunks: vi.fn(),
  parseRequirementDocument: vi.fn(),
  createRequirementTextDraft: vi.fn(),
  getProjectProfile: vi.fn(),
  getRequirementReleaseChunksCount: vi.fn(),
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

function renderPage(path = '/analysis/new?projectId=p1') {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[path]}>
        <AnalysisCreatePage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('AnalysisCreatePage requirement inputs', () => {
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

  it('requires manual project selection before analysis', async () => {
    renderPage('/analysis/new');
    fireEvent.click(screen.getByRole('button', { name: '提交并开始分析' }));
    expect(await screen.findByText('请选择要分析的项目')).toBeInTheDocument();
    expect(sessionMocks.createSession).not.toHaveBeenCalled();
  });

  it('saves new text requirement draft and sends it as full draft input', async () => {
    apiMocks.createRequirementTextDraft.mockResolvedValue({
      requirement_document_id: 9,
      document: { id: 9, title: '新需求', release_code: 'REQ-1', source_files: [{ role: 'requirement_text' }] },
      markdown_text: '# 原始需求正文\n\n必须按目录限价',
      title: '新需求',
    });
    renderPage();
    fireEvent.click(screen.getByRole('radio', { name: '直接填写需求正文' }));
    fireEvent.change(screen.getByLabelText(/新需求标题/), { target: { value: '新需求' } });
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
    expect(createArg.config.analysis_focus).toBe('重点看退费和医保结算');
    expect(createArg.config.requirement_inputs).toEqual([
      expect.objectContaining({
        kind: 'draft',
        requirement_document_id: 9,
        title: '新需求',
        content: '# 原始需求正文\n\n必须按目录限价',
      }),
    ]);
    expect(createArg.config.requirement_document_id).toBeUndefined();
    expect(createArg.config.requirement_draft).toBeUndefined();
    expect(createArg.config.requirement_raw_context_ids).toBeUndefined();
  });

  it('explicitly saves text requirement draft from analysis page', async () => {
    apiMocks.createRequirementTextDraft.mockResolvedValue({
      requirement_document_id: 11,
      document: { id: 11, title: '草稿', source_files: [] },
      markdown_text: '足够长的草稿正文内容',
      title: '草稿',
    });
    renderPage();
    fireEvent.click(screen.getByRole('radio', { name: '直接填写需求正文' }));
    fireEvent.change(screen.getByLabelText(/新需求标题/), { target: { value: '草稿' } });
    fireEvent.change(screen.getByLabelText(/原始需求正文/), { target: { value: '足够长的草稿正文内容' } });
    fireEvent.click(screen.getByRole('button', { name: '保存需求草稿' }));
    await waitFor(() => expect(apiMocks.createRequirementTextDraft).toHaveBeenCalledWith('p1', {
      title: '草稿',
      content: '足够长的草稿正文内容',
      requirement_document_id: undefined,
    }));
    expect(await screen.findByText(/已保存草稿/)).toBeInTheDocument();
    expect(sessionMocks.createSession).not.toHaveBeenCalled();
  });

  it('requires explicit published version and manually checked chunks, defaulting chunks unchecked', async () => {
    apiMocks.listProjectRequirements.mockResolvedValue({
      items: [
        {
          id: 12,
          title: '已发布需求',
          content: '需求正文',
          release_code: 'REQ-1',
          status: 'ready',
          version: 1,
          source_files: [],
          latest_release_id: 34,
          latest_version: 2,
          latest_release_status: 'published',
          latest_published_at: '2026-12-01T00:00:00Z',
          updated_at: '2026-12-01T00:00:00Z',
        },
      ],
      total: 1,
    });
    apiMocks.getProjectRequirement.mockResolvedValue({
      id: 12,
      title: '已发布需求',
      release_code: 'REQ-1',
      releases: [
        { id: 34, release_code: 'REQ-1', version: 2, title: '已发布需求', content: '需求正文', status: 'published', context_json: {}, published_at: null, created_at: null, updated_at: null },
      ],
    });
    apiMocks.getRequirementReleaseChunks.mockResolvedValue({
      project_id: 'p1',
      requirement_document_id: 12,
      release_id: 34,
      release_code: 'REQ-1',
      version: 2,
      chunker_version: 'v2',
      chunk_count: 2,
      chunks: [
        { position: 0, chunk_type: 'paragraph', section_path: '范围', content: '第一段内容', content_hash: 'h1', offset_start: 0, offset_end: 5, chunker_version: 'v2' },
        { position: 1, chunk_type: 'paragraph', section_path: '规则', content: '第二段内容', content_hash: 'h2', offset_start: 5, offset_end: 10, chunker_version: 'v2' },
      ],
    });
    renderPage();
    await waitFor(() => expect(screen.getByRole('option', { name: /^已发布需求 ·/ })).toBeInTheDocument());
    fireEvent.change(screen.getByLabelText('添加已发布需求'), { target: { value: '12' } });
    expect(await screen.findByText('已发布需求')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '提交并开始分析' }));
    expect(await screen.findByText(/请为需求「已发布需求」选择发布版本/)).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('已发布需求 版本'), { target: { value: '34' } });
    const chunkOne = await screen.findByLabelText('已发布需求 chunk 1');
    expect(chunkOne).not.toBeChecked();
    fireEvent.click(screen.getByRole('button', { name: '提交并开始分析' }));
    expect(await screen.findByText(/请为需求「已发布需求」至少勾选一个 RAG chunk/)).toBeInTheDocument();

    fireEvent.click(chunkOne);
    fireEvent.click(screen.getByRole('button', { name: '提交并开始分析' }));
    await waitFor(() => expect(sessionMocks.createSession).toHaveBeenCalled());
    const createArg = sessionMocks.createSession.mock.calls[0][0];
    expect(createArg.config.requirement_inputs).toEqual([
      expect.objectContaining({
        kind: 'published',
        requirement_document_id: 12,
        release_id: 34,
        release_code: 'REQ-1',
        version: 2,
        requirement_key: 'REQ-1:v2',
        selected_chunks: [expect.objectContaining({ position: 0, content: '第一段内容', chunker_version: 'v2' })],
      }),
    ]);
    expect(createArg.requirement_text).toContain('第一段内容');
  });

  it('project context binds current project automatically and limits requirement candidates to it', async () => {
    apiMocks.createRequirementTextDraft.mockResolvedValue({
      requirement_document_id: 21,
      document: { id: 21, title: '绑定项目草稿', source_files: [] },
      markdown_text: '当前项目下的新需求正文',
      title: '绑定项目草稿',
    });
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={['/projects/p1/analysis/new']}>
          <AnalysisScopeProvider scope={projectAnalysisScope('p1')}>
            <Routes>
              <Route path="/projects/:projectId/analysis/new" element={<AnalysisCreatePage />} />
              <Route path="*" element={<div>detail</div>} />
            </Routes>
          </AnalysisScopeProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(await screen.findByText('已绑定当前项目')).toBeInTheDocument();
    expect(screen.queryByText('请选择项目')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('radio', { name: '直接填写需求正文' }));
    fireEvent.change(screen.getByLabelText(/新需求标题/), { target: { value: '绑定项目草稿' } });
    fireEvent.change(screen.getByLabelText(/原始需求正文/), { target: { value: '当前项目下的新需求正文' } });
    fireEvent.click(screen.getByRole('button', { name: '提交并开始分析' }));
    await waitFor(() => expect(sessionMocks.createSession).toHaveBeenCalled());
    expect(apiMocks.listProjectRequirements).toHaveBeenCalledWith('p1');
    expect(apiMocks.createRequirementTextDraft).toHaveBeenCalledWith('p1', expect.objectContaining({ title: '绑定项目草稿' }));
    expect(sessionMocks.createSession.mock.calls[0][0].project_id).toBe('p1');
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
