import { useEffect, useRef, useState, useCallback } from 'react';
import type { WsEvent, WsConnectionState } from '@/types';

interface UseSessionWebSocketOptions {
  sessionId: string;
  token: string;
  enabled?: boolean;
  onEvent?: (event: WsEvent) => void;
}

export function useSessionWebSocket({ sessionId, token, enabled = true, onEvent }: UseSessionWebSocketOptions) {
  const wsRef = useRef<WebSocket | null>(null);
  const reconnectTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  // 重连退避计数：每次重连递增，成功后归零
  const reconnectAttempts = useRef(0);
  // 最后一条事件的 Redis Stream entry_id，重连时作为 last_event_id 传给后端续读
  const lastEventIdRef = useRef<string | null>(null);
  const [state, setState] = useState<WsConnectionState>({ connected: false, reconnecting: false, error: null });
  const [events, setEvents] = useState<WsEvent[]>([]);
  const onEventRef = useRef(onEvent);
  onEventRef.current = onEvent;

  const connect = useCallback(() => {
    if (!enabled || !sessionId || !token) return;

    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const host = window.location.host;
    // 拼接 token 和 last_event_id（重连续读，避免历史回放）
    const params = new URLSearchParams({ token });
    if (lastEventIdRef.current) {
      params.set('last_event_id', lastEventIdRef.current);
    }
    const url = `${protocol}//${host}/api/v2/sessions/${sessionId}/ws?${params.toString()}`;

    try {
      const ws = new WebSocket(url);
      wsRef.current = ws;

      ws.onopen = () => {
        reconnectAttempts.current = 0;
        setState({ connected: true, reconnecting: false, error: null });
      };

      ws.onmessage = (msg) => {
        try {
          const parsed = JSON.parse(msg.data);
          if (!parsed || typeof parsed !== 'object') return;
          // 后端错误/控制帧（如 Redis 未配置、认证失败）不是事件，不能进入事件列表
          if (parsed.type === 'error') {
            const message = parsed.data?.message ?? parsed.message ?? 'WebSocket 错误';
            setState((prev) => ({ ...prev, error: String(message) }));
            return;
          }
          if (!parsed.event_type) return;
          const event = parsed as WsEvent;
          // 保存最后一条事件的 Redis entry_id，用于断线重连时从该 id 之后续读
          if (event.id) {
            lastEventIdRef.current = event.id;
          }
          setEvents((prev) => {
            const dedupeKey = event.event_id ?? event.id;
            if (dedupeKey && prev.some((e) => (e.event_id ?? e.id) === dedupeKey)) {
              return prev;
            }
            return [...prev.slice(-499), event];
          });
          onEventRef.current?.(event);
        } catch {
          // ignore non-JSON messages
        }
      };

      ws.onclose = (evt) => {
        setState((prev) => ({ ...prev, connected: false }));
        if (evt.code !== 1000 && enabled) {
          setState((prev) => ({ ...prev, reconnecting: true }));
          // 指数退避：1s, 2s, 4s, 8s, ... 最大 30s，避免服务端压力雪崩
          const delay = Math.min(1000 * Math.pow(2, reconnectAttempts.current), 30000);
          reconnectAttempts.current += 1;
          reconnectTimer.current = setTimeout(() => connect(), delay);
        }
      };

      ws.onerror = () => {
        setState((prev) => ({ ...prev, error: 'WebSocket 连接失败' }));
      };
    } catch (err) {
      setState((prev) => ({ ...prev, error: String(err) }));
    }
  }, [sessionId, token, enabled]);

  useEffect(() => {
    connect();
    return () => {
      if (reconnectTimer.current) clearTimeout(reconnectTimer.current);
      if (wsRef.current) {
        wsRef.current.close(1000);
        wsRef.current = null;
      }
    };
  }, [connect]);

  // 切换会话时重置续读状态：避免用上个会话的 entry_id 续读新会话的 stream
  useEffect(() => {
    lastEventIdRef.current = null;
    reconnectAttempts.current = 0;
  }, [sessionId]);

  const clearEvents = useCallback(() => setEvents([]), []);

  return { state, events, clearEvents };
}

export type { UseSessionWebSocketOptions };
