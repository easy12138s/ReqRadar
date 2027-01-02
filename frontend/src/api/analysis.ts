import client from './client';
import type { EvidenceItem } from './evidence';

export type AnalysisSessionStatus =
  | 'CREATED'
  | 'ACTIVE'
  | 'REVIEWABLE'
  | 'NEEDS_ATTENTION'
  | 'FINALIZING'
  | 'COMPLETED'
  | 'FINALIZATION_FAILED'
  | 'CANCELLED';

export type RunStatus = 'PENDING' | 'RUNNING' | 'WAITING_USER' | 'SUCCESS' | 'PARTIAL' | 'FAILED' | 'CANCELLED';
export type RunType = 'FULL_ANALYSIS' | 'INCREMENTAL_EXPLORATION' | 'LOCAL_VALIDATION' | 'PLAN_GENERATION';
export type MessageType =
  | 'TEXT' | 'RUN_STATUS' | 'TOOL_CALL' | 'TOOL_RESULT' | 'ARTIFACT_CREATED'
  | 'ARTIFACT_DIFF' | 'VALIDATION_RESULT' | 'KNOWLEDGE_SUGGESTION'
  | 'KNOWLEDGE_NOMINATION' | 'ACTION_REQUEST' | 'USAGE_SUMMARY' | 'SESSION_STATUS';

export interface AnalysisInputSnapshot {
  schema_version?: string;
  requirement_inputs?: Array<Record<string, unknown>>;
  requirement_text?: string;
  attachments?: Array<Record<string, unknown>>;
  raw_context_ids?: string[];
  analysis_focus?: string;
  depth?: string;
  source_session_id?: string | null;
  source_artifact_revision_id?: string | null;
}

export interface AnalysisSession {
  session_id: string;
  project_id: string;
  user_id?: string | null;
  status: AnalysisSessionStatus;
  title?: string | null;
  requirement_text?: string | null;
  error_message?: string | null;
  config?: Record<string, unknown>;
  input_snapshot?: AnalysisInputSnapshot;
  source_session_id?: string | null;
  source_artifact_revision_id?: string | null;
  initial_cognition_version?: number;
  created_at?: string;
  updated_at?: string;
  conversation_id?: string;
  artifacts?: Artifact[];
  runs?: Run[];
  finalization?: Finalization | null;
  latest_run?: { id: string; run_type: RunType; status: RunStatus; rounds_used?: number; tool_calls_used?: number; created_at?: string | null } | null;
  report_summary?: { artifact_type?: string; revision_no?: number | null; quality_status?: string | null } | null;
}

export interface Message {
  id: string;
  conversation_id?: string;
  sequence: number;
  role: string;
  message_type: MessageType | string;
  content: string;
  payload: Record<string, unknown>;
  payload_schema_version?: string;
  operation_id?: string | null;
  run_id?: string | null;
  artifact_refs?: string[];
  status?: string;
  created_at?: string;
}

export interface Run {
  id: string;
  session_id: string;
  run_type: RunType;
  status: RunStatus;
  termination_reason?: string | null;
  error_message?: string | null;
  result_artifact_ids?: string[];
  budget?: Record<string, number>;
  rounds_used?: number;
  tool_calls_used?: number;
  created_at?: string;
  finished_at?: string | null;
}

export interface ArtifactRevision {
  id: string;
  artifact_id: string;
  revision_no: number;
  parent_revision_id?: string | null;
  content: string;
  metadata?: Record<string, unknown>;
  source_run_id?: string | null;
  source_type?: string;
  validation_status?: string;
  quality_status?: string;
  template_key?: string | null;
  template_version?: string | null;
  created_by?: string | null;
  created_at?: string;
  frozen_at?: string | null;
}

export interface Artifact {
  id: string;
  session_id: string;
  artifact_type: 'REPORT' | 'PLAN';
  status: string;
  current_revision_id?: string | null;
  current_revision?: ArtifactRevision;
}

export interface QualityCheck {
  id: string;
  layer: 'DETERMINISTIC' | 'SEMANTIC';
  status: string;
  findings: Array<Record<string, unknown>>;
  model_meta?: Record<string, unknown>;
  created_at?: string;
}

export interface FinalizationStage {
  stage: string;
  status: string;
  attempt?: number;
  error?: string | null;
  output?: Record<string, unknown>;
}

export interface Finalization {
  id: string;
  session_id: string;
  status: string;
  operation_id: string;
  stages?: FinalizationStage[];
}

export interface NotificationItem {
  notification_id: string;
  recipient_user_id?: string | null;
  project_id?: string | null;
  session_id?: string | null;
  run_id?: string | null;
  notification_type: string;
  payload: Record<string, unknown>;
  created_at?: string;
  read_at?: string | null;
  action_required?: boolean;
}

export interface Nomination {
  id: string;
  project_id: string;
  title: string;
  content: string;
  status: string;
  knowledge_type?: string;
  sources?: Array<Record<string, unknown>>;
  processing_status?: Record<string, unknown>;
}

export interface CreateAnalysisInput {
  project_id: string;
  title?: string;
  requirement_text?: string;
  input_snapshot?: AnalysisInputSnapshot;
  config?: Record<string, unknown>;
  source_session_id?: string;
  source_artifact_revision_id?: string;
}

export const MESSAGE_TYPE_SCHEMAS: Record<string, { required: string[] }> = {
  TEXT: { required: [] },
  RUN_STATUS: { required: ['status'] },
  TOOL_CALL: { required: ['tool_name', 'input'] },
  TOOL_RESULT: { required: ['tool_name', 'result'] },
  ARTIFACT_CREATED: { required: ['artifact_id', 'revision_id'] },
  ARTIFACT_DIFF: { required: ['artifact_id', 'from_revision_id', 'to_revision_id'] },
  VALIDATION_RESULT: { required: ['run_id', 'run_result'] },
  KNOWLEDGE_SUGGESTION: { required: ['title', 'content'] },
  KNOWLEDGE_NOMINATION: { required: ['title', 'content'] },
  ACTION_REQUEST: { required: ['action'] },
  USAGE_SUMMARY: { required: ['usage'] },
  SESSION_STATUS: { required: ['status'] },
};

export function validateMessagePayload(messageType: string, payload: Record<string, unknown> | undefined) {
  const schema = MESSAGE_TYPE_SCHEMAS[messageType];
  if (!schema) return { valid: false, missing: ['message_type'] as string[] };
  const data = payload ?? {};
  const missing = schema.required.filter((field) => data[field] === undefined || data[field] === null || data[field] === '');
  return { valid: missing.length === 0, missing };
}

export interface ExecutionToolItem {
  id: string;
  run_id?: string | null;
  tool_name: string;
  tool_tier?: string;
  status: string;
  summary?: string;
  arguments?: Record<string, unknown>;
  duration_ms?: number;
  error?: string | null;
  created_at?: string;
}

export interface ExecutionCheckpointItem {
  id: string;
  run_id: string;
  version: number;
  stage: string;
  created_at?: string;
  summary?: { rounds?: number | null; tool_calls?: number | null; last_summary?: string };
}

export interface ExecutionUsageSummary {
  call_count: number;
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  cost_total: Record<string, { estimated?: number; provider_reported?: number } | number>;
  by_role?: Record<string, number>;
  recorded: boolean;
}

export interface ExecutionSummary {
  runs: Run[];
  tools: ExecutionToolItem[];
  checkpoints: ExecutionCheckpointItem[];
  usage: ExecutionUsageSummary;
}

export async function listAnalysisSessions(params?: { project_id?: string; status?: string; q?: string; limit?: number; offset?: number }): Promise<{ sessions: AnalysisSession[]; total?: number; limit?: number; offset?: number }> {
  const { data } = await client.get('/analysis/sessions', { params });
  return data;
}

export async function getSessionExecutionSummary(sessionId: string): Promise<ExecutionSummary> {
  const { data } = await client.get(`/analysis/sessions/${sessionId}/execution-summary`);
  return data;
}

export async function cancelAnalysisRun(sessionId: string, runId: string): Promise<Run> {
  const { data } = await client.post(`/analysis/sessions/${sessionId}/runs/${runId}/cancel`);
  return data;
}

export async function createAnalysisSession(body: CreateAnalysisInput): Promise<AnalysisSession> {
  const { data } = await client.post('/analysis/sessions', body);
  return data;
}

export async function getAnalysisSession(sessionId: string): Promise<AnalysisSession> {
  const { data } = await client.get(`/analysis/sessions/${sessionId}`);
  return data;
}

export async function cancelAnalysisSession(sessionId: string): Promise<AnalysisSession> {
  const { data } = await client.post(`/analysis/sessions/${sessionId}/cancel`);
  return data;
}

export async function finalizeAnalysisSession(sessionId: string, idempotencyKey?: string): Promise<Finalization> {
  const { data } = await client.post(`/sessions/${sessionId}/finalize`, {}, { headers: idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined });
  return data;
}

export async function sendAnalysisMessage(
  sessionId: string,
  content: string,
  idempotencyKey?: string,
): Promise<{ message?: Message; assistant_message?: Message; intent?: Record<string, unknown> | null; dispatch?: Record<string, unknown>; replayed?: boolean }> {
  const { data } = await client.post(
    `/analysis/sessions/${sessionId}/conversation/messages`,
    { content },
    { headers: idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined },
  );
  return data;
}

export async function listAnalysisMessages(sessionId: string, afterSequence = 0): Promise<{ messages: Message[] }> {
  const { data } = await client.get(`/analysis/sessions/${sessionId}/conversation/messages`, { params: { after_sequence: afterSequence } });
  return data;
}

export async function listAnalysisRuns(sessionId: string): Promise<{ runs: Run[] }> {
  const { data } = await client.get(`/analysis/sessions/${sessionId}/runs`);
  return data;
}

export async function createAnalysisRun(sessionId: string, runType: RunType = 'FULL_ANALYSIS', idempotencyKey?: string): Promise<Run> {
  const { data } = await client.post(
    `/analysis/sessions/${sessionId}/runs`,
    { run_type: runType },
    { headers: idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined },
  );
  return data;
}

export async function listArtifactRevisions(artifactId: string): Promise<{ revisions: ArtifactRevision[] }> {
  const { data } = await client.get(`/artifacts/${artifactId}/revisions`);
  return data;
}

export async function createArtifactRevision(artifactId: string, body: { content: string; expected_parent_revision_id?: string; template_key?: string; template_version?: string }): Promise<{ revision: ArtifactRevision; quality?: { status?: string; quality_status?: string } }> {
  const { data } = await client.post(`/artifacts/${artifactId}/revisions`, body);
  return data;
}

export async function getRevisionQuality(revisionId: string): Promise<{ checks: QualityCheck[]; quality_status: string }> {
  const { data } = await client.get(`/revisions/${revisionId}/quality`);
  return data;
}

export async function overrideQualityWarning(revisionId: string, reason: string): Promise<Record<string, unknown>> {
  const { data } = await client.post(`/revisions/${revisionId}/quality/override`, { reason });
  return data;
}

export async function getSessionEvidence(sessionId: string): Promise<{ items: EvidenceItem[]; total?: number }> {
  const { data } = await client.get(`/sessions/${sessionId}/evidence`);
  return data;
}

export async function listNominations(projectId: string): Promise<{ items: Nomination[] }> {
  const { data } = await client.get(`/projects/${projectId}/knowledge/nominations`);
  return data;
}

export async function createNomination(
  projectId: string,
  body: { title: string; content: string; knowledge_type?: string; session_id?: string; source_refs?: string[] },
): Promise<Nomination> {
  const { data } = await client.post(`/projects/${projectId}/knowledge/nominations`, body);
  return data;
}

export async function submitNomination(projectId: string, nominationId: string): Promise<Nomination> {
  const { data } = await client.post(`/projects/${projectId}/knowledge/nominations/${nominationId}/submit`);
  return data;
}

export async function listNotifications(unreadOnly = false): Promise<{ notifications: NotificationItem[] }> {
  const { data } = await client.get('/analysis/notifications', { params: { unread_only: unreadOnly } });
  return data;
}

export async function markNotificationRead(notificationId: string): Promise<{ read_at: string }> {
  const { data } = await client.post(`/analysis/notifications/${notificationId}/read`);
  return data;
}

export function analysisStreamPath(sessionId: string, lastEventId?: number): string {
  const base = `/api/v2/analysis/sessions/${sessionId}/conversation/stream`;
  return lastEventId ? `${base}?last_event_id=${lastEventId}` : base;
}
