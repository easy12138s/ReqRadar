import type { SessionResponse, CreateSessionRequest, StartSessionRequest } from '@/types';
import { cancelAnalysisSession, createAnalysisRun, createAnalysisSession, getAnalysisSession, listAnalysisSessions } from './analysis';

/** 旧页面（Dashboard/分析列表/面包屑）到 v1.3 分析 API 的薄适配层。 */

function toLegacy(session: Record<string, unknown>): SessionResponse {
  const snapshot = (session.input_snapshot ?? ((session.config as Record<string, unknown> | undefined)?.input_snapshot ?? {})) as Record<string, unknown>;
  const rawTitle = String(session.title ?? '').trim();
  return {
    session_id: String(session.session_id ?? ''),
    project_id: String(session.project_id ?? ''),
    user_id: String(session.user_id ?? ''),
    title: rawTitle || null,
    requirement_text: String(snapshot.requirement_text ?? session.requirement_text ?? ''),
    status: String(session.status ?? 'CREATED') as SessionResponse['status'],
    config: (session.config as Record<string, unknown>) ?? {},
    created_at: String(session.created_at ?? ''),
    started_at: (session.started_at as string | null) ?? null,
    finished_at: (session.finished_at as string | null) ?? null,
    error_message: (session.error_message as string | null) ?? null,
    total_reasoning_steps: Number(session.total_reasoning_steps ?? 0),
    total_tool_calls: Number(session.total_tool_calls ?? 0),
    last_checkpoint_version: Number(session.last_checkpoint_version ?? 0),
    report_data: (session.report_data as Record<string, unknown> | null) ?? null,
  };
}

export async function createSession(req: CreateSessionRequest): Promise<SessionResponse> {
  const cfg = (req.config ?? {}) as Record<string, unknown>;
  const snapshot: Record<string, unknown> = {
    requirement_text: req.requirement_text ?? '',
    requirement_inputs: cfg.requirement_inputs ?? [],
    analysis_focus: cfg.analysis_focus ?? '',
    depth: cfg.depth ?? 'standard',
    attachments: cfg.attachments ?? [],
    raw_context_ids: cfg.raw_context_ids ?? [],
    source_session_id: cfg.source_session_id ?? null,
    source_artifact_revision_id: cfg.source_artifact_revision_id ?? null,
  };
  const fallbackTitle = String(cfg.title || req.requirement_text || '').trim().split('\n')[0]?.slice(0, 60) || undefined;
  const created = await createAnalysisSession({
    project_id: req.project_id,
    title: fallbackTitle,
    requirement_text: req.requirement_text,
    config: cfg,
    input_snapshot: snapshot as never,
    source_session_id: cfg.source_session_id as string | undefined,
    source_artifact_revision_id: cfg.source_artifact_revision_id as string | undefined,
  });
  return toLegacy(created as unknown as Record<string, unknown>);
}

export async function startSession(sessionId: string, _req?: StartSessionRequest): Promise<SessionResponse> {
  // v1.3: 创建即 ACTIVE；旧页面“启动分析”语义映射为创建 FULL_ANALYSIS Run，由后端生产 worker 消费执行
  await createAnalysisRun(sessionId, 'FULL_ANALYSIS');
  return getSession(sessionId);
}

export async function getSession(sessionId: string): Promise<SessionResponse> {
  const data = await getAnalysisSession(sessionId);
  return toLegacy(data as unknown as Record<string, unknown>);
}

export async function cancelSession(sessionId: string): Promise<SessionResponse> {
  const data = await cancelAnalysisSession(sessionId);
  return toLegacy(data as unknown as Record<string, unknown>);
}

export async function listSessions(params?: { project_id?: string; status?: string; limit?: number }): Promise<{ sessions: SessionResponse[] }> {
  const data = await listAnalysisSessions(params);
  return { sessions: (data.sessions ?? []).map((s) => toLegacy(s as unknown as Record<string, unknown>)) };
}
