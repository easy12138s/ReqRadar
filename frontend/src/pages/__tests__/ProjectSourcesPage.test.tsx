import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const getCognitionMock = vi.fn();
const listProjectSourcesMock = vi.fn();
const listCognitionBuildTasksMock = vi.fn();
const scanProjectProfileMock = vi.fn();
const rebuildProjectKnowledgeMock = vi.fn();
const createCognitionBuildTaskMock = vi.fn();

vi.mock('@/api/cognition', () => ({
  getCognition: (...args: unknown[]) => getCognitionMock(...args),
}));
vi.mock('@/api/knowledge', () => ({
  rebuildProjectKnowledge: (...args: unknown[]) => rebuildProjectKnowledgeMock(...args),
}));
vi.mock('@/api/projects', () => ({
  cancelCognitionBuildTask: vi.fn(),
  createCognitionBuildTask: (...args: unknown[]) => createCognitionBuildTaskMock(...args),
  createProjectSource: vi.fn(),
  deleteProjectSource: vi.fn(),
  importRequirementArchive: vi.fn(),
  listCognitionBuildTasks: (...args: unknown[]) => listCognitionBuildTasksMock(...args),
  listProjectSources: (...args: unknown[]) => listProjectSourcesMock(...args),
  previewRequirementArchive: vi.fn(),
  scanProjectProfile: (...args: unknown[]) => scanProjectProfileMock(...args),
}));
vi.mock('@/hooks/usePermission', () => ({
  usePermission: () => ({ canManage: true, canWrite: true, canView: true, canReview: true }),
}));

import ProjectSourcesPage from '@/pages/ProjectSourcesPage';

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/projects/p-1/sources']}>
        <Routes>
          <Route path="/projects/:projectId/sources" element={<ProjectSourcesPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('ProjectSourcesPage', () => {
  beforeEach(() => {
    getCognitionMock.mockReset();
    listProjectSourcesMock.mockReset();
    listCognitionBuildTasksMock.mockReset();
    scanProjectProfileMock.mockReset();
    rebuildProjectKnowledgeMock.mockReset();
    createCognitionBuildTaskMock.mockReset();
    getCognitionMock.mockResolvedValue({ sources: [] });
    listProjectSourcesMock.mockResolvedValue({ items: [] });
    listCognitionBuildTasksMock.mockResolvedValue({ items: [] });
    scanProjectProfileMock.mockResolvedValue({ project_id: 'p-1', scan: {}, warnings: [] });
    rebuildProjectKnowledgeMock.mockResolvedValue({
      project_id: 'p-1',
      created: 2,
      considered: 2,
      total: 2,
      pending: 2,
      batch_id: 'b-1',
      status: 'pending_review',
    });
  });

  it('chains scan with profile rebuild candidates and shows pending feedback', async () => {
    renderPage();
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: '扫描画像' }));

    await waitFor(() => expect(scanProjectProfileMock).toHaveBeenCalledWith('p-1'));
    await waitFor(() => expect(rebuildProjectKnowledgeMock).toHaveBeenCalledWith('p-1'));
    expect(await screen.findByText(/已生成 2 条画像候选，待审批后展示/)).toBeInTheDocument();
  });

  it('no longer hosts requirement archive import', async () => {
    renderPage();
    expect(await screen.findByText('新增数据源')).toBeInTheDocument();
    expect(screen.queryByText('需求归档导入')).not.toBeInTheDocument();
  });

  it('does not offer local directory source import', async () => {
    renderPage();
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: '新增数据源' }));
    expect(await screen.findByRole('option', { name: 'Git 仓库' })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: '项目上传目录' })).toBeInTheDocument();
    expect(screen.queryByRole('option', { name: /本地目录/ })).not.toBeInTheDocument();
  });

  it('updates local build feedback when the queued task reaches a terminal state', async () => {
    listProjectSourcesMock.mockResolvedValue({
      items: [
        {
          id: 's-1',
          project_id: 'p-1',
          source_key: 'main',
          source_type: 'upload',
          location: '/app/data/smoke',
          is_active: true,
          index_git: false,
          include_patterns: [],
          exclude_patterns: [],
          last_indexed_at: null,
          last_indexed_commit: null,
        },
      ],
    });
    createCognitionBuildTaskMock.mockResolvedValue({ task_id: 'task-new', status: 'pending' });
    listCognitionBuildTasksMock
      .mockResolvedValueOnce({ items: [] })
      .mockResolvedValue({
        items: [
          {
            task_id: 'task-new',
            project_id: 'p-1',
            task_type: 'cognition_build',
            trigger: 'manual',
            status: 'succeeded',
            current_step: null,
            options: {},
            stats: {},
            warnings: [],
            error: null,
            actor: 'u-1',
            created_at: '2026-12-29T00:00:00Z',
            updated_at: '2026-12-29T00:00:03Z',
            finished_at: '2026-12-29T00:00:03Z',
            steps: [],
          },
        ],
      });
    renderPage();
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: '启动认知构建' }));
    await waitFor(() =>
      expect(createCognitionBuildTaskMock).toHaveBeenCalledWith('p-1', { trigger: 'manual' }),
    );
    expect(await screen.findByText('认知构建完成')).toBeInTheDocument();
    expect(screen.queryByText(/已进入队列/)).not.toBeInTheDocument();
  });

  it('renders backend cognition build step keys with Chinese labels', async () => {
    listCognitionBuildTasksMock.mockResolvedValue({
      items: [
        {
          task_id: 'task-1',
          project_id: 'p-1',
          task_type: 'cognition_build',
          trigger: 'manual',
          status: 'succeeded',
          current_step: null,
          options: {},
          stats: {},
          warnings: [],
          error: null,
          actor: 'u-1',
          created_at: '2026-12-29T00:00:00Z',
          updated_at: '2026-12-29T00:00:00Z',
          steps: [
            { step_key: 'index_code', step_order: 10, status: 'succeeded', attempts: 1, total: 1, processed: 1, stats: {}, warnings: [], error: null },
            { step_key: 'build_requirement_code_links', step_order: 30, status: 'succeeded', attempts: 1, total: 0, processed: 0, stats: {}, warnings: [], error: null },
          ],
        },
      ],
    });
    renderPage();
    expect(await screen.findByText('代码索引 · 完成')).toBeInTheDocument();
    expect(screen.getByText('需求关联 · 完成')).toBeInTheDocument();
    expect(screen.queryByText('index_code · 完成')).not.toBeInTheDocument();
  });
});
