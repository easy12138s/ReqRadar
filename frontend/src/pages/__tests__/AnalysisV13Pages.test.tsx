import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { UserProfile } from '@/types/auth';

const authUser: { current: UserProfile | null } = { current: null };
vi.mock('@/context/AuthContext', () => ({
  AuthProvider: ({ children }: { children: React.ReactNode }) => children,
  useAuth: () => ({ user: authUser.current, token: 't', loading: false, login: vi.fn(), logout: vi.fn() }),
}));

const apiMocks = vi.hoisted(() => ({
  getAnalysisSession: vi.fn(),
  listAnalysisMessages: vi.fn(),
  listAnalysisRuns: vi.fn(),
  listArtifactRevisions: vi.fn(),
  getSessionEvidence: vi.fn(),
  getRevisionQuality: vi.fn(),
  overrideQualityWarning: vi.fn(),
  sendAnalysisMessage: vi.fn(),
  finalizeAnalysisSession: vi.fn(),
  cancelAnalysisSession: vi.fn(),
  createArtifactRevision: vi.fn(),
  listNominations: vi.fn(),
  validateMessagePayload: vi.fn((type: string, payload: Record<string, unknown> | undefined) => {
    const required: Record<string, string[]> = {
      TEXT: [], RUN_STATUS: ['status'], TOOL_CALL: ['tool_name', 'input'], TOOL_RESULT: ['tool_name', 'result'],
      ARTIFACT_CREATED: ['artifact_id', 'revision_id'], ARTIFACT_DIFF: ['artifact_id', 'from_revision_id', 'to_revision_id'],
      VALIDATION_RESULT: ['run_id', 'run_result'], KNOWLEDGE_SUGGESTION: ['title', 'content'], KNOWLEDGE_NOMINATION: ['title', 'content'],
      ACTION_REQUEST: ['action'], USAGE_SUMMARY: ['usage'], SESSION_STATUS: ['status'],
    };
    const schema = required[type];
    if (!schema) return { valid: false, missing: ['message_type'] };
    const data = payload ?? {};
    const missing = schema.filter((f) => data[f] === undefined || data[f] === null || data[f] === '');
    return { valid: missing.length === 0, missing };
  }),
}));
vi.mock('@/api/analysis', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/analysis')>();
  return { ...actual, ...apiMocks };
});

const streamMock = vi.hoisted(() => ({
  messages: [] as Array<Record<string, unknown>>,
  setMessages: vi.fn(),
  connected: true,
  reconnecting: false,
  error: null,
  runState: null,
  reconnect: vi.fn(),
}));
vi.mock('@/hooks/useAnalysisStream', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/hooks/useAnalysisStream')>();
  return { ...actual, useAnalysisStream: () => streamMock };
});

import { validateMessagePayload } from '@/api/analysis';
import { parseRevisionContent, diffLines } from '@/components/analysis/ArtifactWorkspace';
import { MessageCard } from '@/components/analysis/AnalysisMessageCards';
import AnalysisWorkspaceView from '@/components/analysis/AnalysisWorkspaceView';
import AnalysisReadOnlyView from '@/components/analysis/AnalysisReadOnlyView';
import { parseSseBlocks } from '@/hooks/useAnalysisStream';
import App from '@/App';

const admin: UserProfile = {
  user_id: 'u1', username: 'admin', email: 'admin@example.com', role: 'admin',
  is_active: true, is_superuser: true, project_scope: ['p1'], project_roles: { p1: 'owner' },
};

const baseSession = {
  session_id: 's1', project_id: 'p1', status: 'ACTIVE', title: '登录改造分析',
  input_snapshot: { depth: 'deep', analysis_focus: '登录安全', requirement_inputs: [{ kind: 'draft', title: '需求', content: '正文' }] },
  artifacts: [{
    id: 'a1', session_id: 's1', artifact_type: 'REPORT', status: 'ACTIVE', current_revision_id: 'r1',
    current_revision: {
      id: 'r1', artifact_id: 'a1', revision_no: 1, content: '---\ntemplate_key: REQUIREMENT_ANALYSIS\ntemplate_version: v1\ntitle: 报告\nstatus: draft\nevidence_ids: [ev-1]\nrisks: 2\n---\n\n# 报告\n\n## 结论\n- 结论一 {{evidence:ev-1}}\n',
      quality_status: 'PASS', template_key: 'REQUIREMENT_ANALYSIS', template_version: 'v1',
    },
  }],
  runs: [{ id: 'run1', session_id: 's1', run_type: 'FULL_ANALYSIS', status: 'SUCCESS', rounds_used: 2, tool_calls_used: 1 }],
  finalization: { id: 'f1', session_id: 's1', status: 'SUCCEEDED', operation_id: 'op-1', stages: [{ stage: 'SESSION_COMPLETION', status: 'SUCCEEDED' }] },
};

function wrap(ui: React.ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>{ui}</MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('Analysis v1.3 frontend contracts', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    authUser.current = admin;
    apiMocks.getAnalysisSession.mockResolvedValue(baseSession);
    apiMocks.listAnalysisMessages.mockResolvedValue({ messages: [] });
    apiMocks.listAnalysisRuns.mockResolvedValue({ runs: baseSession.runs });
    apiMocks.listArtifactRevisions.mockResolvedValue({ revisions: [baseSession.artifacts[0].current_revision] });
    apiMocks.getSessionEvidence.mockResolvedValue({ items: [{ evidence_id: 'ev-1', evidence_type: 'code_evidence', content: '证据内容' }] });
    apiMocks.getRevisionQuality.mockResolvedValue({ checks: [{ id: 'q1', layer: 'DETERMINISTIC', status: 'PASS', findings: [] }], quality_status: 'PASS' });
    apiMocks.listNominations.mockResolvedValue({ items: [{ id: 'n1', project_id: 'p1', title: '规则提名', content: 'x', status: 'submitted' }] });
    streamMock.messages = [];
  });

  it('parses SSE blocks, frontmatter revision and diff', () => {
    const { events, rest } = parseSseBlocks('id: 11\nevent: TEXT\ndata: {"sequence":11}\n\nid: 12\n');
    expect(events).toHaveLength(1);
    expect(events[0]).toMatchObject({ id: '11', event: 'TEXT' });
    expect(rest).toContain('id: 12');
    const parsed = parseRevisionContent(baseSession.artifacts[0].current_revision.content);
    expect(parsed.frontmatter.template_key).toBe('REQUIREMENT_ANALYSIS');
    expect(parsed.body).toContain('## 结论');
    const diff = diffLines('a\nb', 'a\nc');
    expect(diff.map((d) => d.type)).toEqual(['same', 'removed', 'added']);
  });

  it('renders message cards with payload schema and degraded card; action cards require operation_id', () => {
    expect(validateMessagePayload('TOOL_CALL', { tool_name: 'read_file' }).valid).toBe(false);
    wrap(<MessageCard message={{ id: 'm1', sequence: 1, role: 'assistant', message_type: 'TOOL_CALL', content: '', payload: { tool_name: 'read_file', input: { path: 'a.py' } } }} />);
    expect(screen.getByTestId('message-card-TOOL_CALL')).toHaveTextContent('read_file');
    const onAction = vi.fn();
    wrap(<MessageCard message={{ id: 'm2', sequence: 2, role: 'assistant', message_type: 'ACTION_REQUEST', content: '需要确认', payload: { action: 'ARTIFACT_EDIT' }, operation_id: 'op-9' }} onAction={onAction} />);
    fireEvent.click(screen.getByRole('button', { name: '查看操作' }));
    expect(onAction).toHaveBeenCalledWith('op-9', 'ARTIFACT_EDIT');
    wrap(<MessageCard message={{ id: 'm3', sequence: 3, role: 'assistant', message_type: 'ACTION_REQUEST', content: '缺少标识', payload: { action: 'ARTIFACT_EDIT' } }} onAction={onAction} />);
    expect(screen.getByText(/缺少后端操作标识/)).toBeInTheDocument();
    wrap(<MessageCard message={{ id: 'm4', sequence: 4, role: 'assistant', message_type: 'TOOL_CALL', content: '缺少字段', payload: { tool_name: 'read_file' } }} />);
    expect(screen.getByTestId('message-card-degraded-TOOL_CALL')).toHaveTextContent(/降级/);
  });

  it('renders three-column active workspace with collapse controls and evidence_id resolution', async () => {
    streamMock.messages = [{ id: 'm1', sequence: 1, role: 'assistant', message_type: 'TOOL_CALL', content: '', payload: { tool_name: 'search_code', input: { q: '登录' } } }];
    wrap(<AnalysisWorkspaceView session={baseSession as never} />);
    expect(screen.getByTestId('analysis-workspace')).toBeInTheDocument();
    expect(screen.getByLabelText('左侧导航')).toBeInTheDocument();
    expect(screen.getByLabelText('对话区')).toBeInTheDocument();
    expect(screen.getByTestId('artifact-workspace')).toBeInTheDocument();
    expect(await screen.findByTestId('message-card-TOOL_CALL')).toHaveTextContent('search_code');
    expect(screen.getByLabelText('发送消息')).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText('收起左栏'));
    expect(screen.getByLabelText('展开左栏')).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText('收缩对话'));
    expect(screen.getByLabelText('展开对话')).toBeInTheDocument();
    expect(await screen.findByText(/ev-1:已解析/)).toBeInTheDocument();
    expect(document.querySelector('[data-evidence-id="ev-1"]')).toBeTruthy();
    expect(screen.getByRole('button', { name: '完成分析' })).toBeInTheDocument();
  });

  it('renders completed read-only page without input/continue/edit and with new-analysis link', async () => {
    const readOnlySession = { ...baseSession, status: 'COMPLETED', artifacts: [{ ...baseSession.artifacts[0], status: 'FROZEN' }] };
    wrap(<AnalysisReadOnlyView session={readOnlySession as never} />);
    expect(screen.getByTestId('analysis-readonly')).toBeInTheDocument();
    expect(screen.queryByLabelText('发送消息')).not.toBeInTheDocument();
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
    expect(screen.queryByText(/继续分析/)).not.toBeInTheDocument();
    expect(screen.queryByText(/修改 Report/)).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '完成分析' })).not.toBeInTheDocument();
    const link = screen.getByRole('link', { name: '新建分析' });
    expect(link.getAttribute('href')).toContain('/analysis/new?projectId=p1&sourceSessionId=s1');
    expect(link.getAttribute('href')).toContain('sourceArtifactRevisionId=r1');
    expect(await screen.findByText('规则提名')).toBeInTheDocument();
    expect(screen.getByText(/Token 与成本用量/)).toBeInTheDocument();
  });

  it('redirects legacy events bookmark to new workspace execution view and create page shows source notice', async () => {
    apiMocks.getAnalysisSession.mockResolvedValue(baseSession);
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter initialEntries={['/sessions/s1/events?highlight=3']}>
          <App />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    await waitFor(() => expect(screen.getByText(/执行记录与检查点视图/)).toBeInTheDocument(), { timeout: 5000 });
    expect(screen.queryByText(/事件流/)).not.toBeInTheDocument();
  });
});
