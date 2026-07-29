import type { EventType, EventLevel } from './event';

export interface WsEvent {
  /** Redis Stream entry_id，由 BFF 注入，用于断线重连时从该 id 之后续读 */
  id?: string;
  event_type: EventType;
  level: EventLevel;
  session_id: string;
  producer: string;
  payload: Record<string, unknown>;
  timestamp: string;
}

export interface WsConnectionState {
  connected: boolean;
  reconnecting: boolean;
  error: string | null;
}
