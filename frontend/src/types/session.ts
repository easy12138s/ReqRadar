export type SessionStatus =
  | 'CREATED'
  | 'ACTIVE'
  | 'REVIEWABLE'
  | 'NEEDS_ATTENTION'
  | 'FINALIZING'
  | 'COMPLETED'
  | 'FINALIZATION_FAILED'
  | 'CANCELLED'
  | 'READY'
  | 'RUNNING'
  | 'CHECKPOINTING'
  | 'FAILED'
  | 'CANCELLING'
  | 'TIMEOUT'
  | 'ABORTED'
  | 'WAITING_INPUT';

export interface SessionResponse {
  session_id: string;
  project_id: string;
  project_name?: string | null;
  user_id: string;
  title?: string | null;
  requirement_text: string | null;
  status: SessionStatus;
  config: Record<string, unknown>;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  error_message: string | null;
  total_reasoning_steps: number;
  total_tool_calls?: number;
  last_checkpoint_version: number;
  report_data?: Record<string, unknown> | null;
}

export interface CreateSessionRequest {
  project_id: string;
  requirement_text?: string;
  config?: Record<string, unknown>;
}

export interface StartSessionRequest {
  resume_from?: number;
  requirement_text?: string;
}
