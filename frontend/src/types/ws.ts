import type { EventType, EventLevel } from './event';

export interface WsEvent {
  /** Redis Stream entry_id，由 BFF 注入，用于断线重连时从该 id 之后续读 */
  id?: string;
  /** 后端事件 UUID，与 REST 返回的 event_id 一致，可用于跨通道去重 */
  event_id?: string;
  sequence?: number;
  event_type: EventType;
  level?: EventLevel;
  event_level?: EventLevel;
  session_id: string;
  producer: string;
  payload?: Record<string, unknown>;
  timestamp?: string;
  created_at?: string;
}

export interface WsConnectionState {
  connected: boolean;
  reconnecting: boolean;
  error: string | null;
}
