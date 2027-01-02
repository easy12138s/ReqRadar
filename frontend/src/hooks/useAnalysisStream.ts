import { useCallback, useEffect, useRef, useState } from 'react';
import { analysisStreamPath, type Message } from '@/api/analysis';

export interface SseEvent {
  id?: string;
  event?: string;
  data: string;
}

/** 解析 SSE 文本块（导出用于单测；不依赖 EventSource，支持 Authorization 与 Last-Event-ID）。 */
export function parseSseBlocks(buffer: string): { events: SseEvent[]; rest: string } {
  const events: SseEvent[] = [];
  const parts = buffer.split('\n\n');
  const rest = parts.pop() ?? '';
  for (const block of parts) {
    if (!block.trim() || block.startsWith(':')) continue;
    const evt: SseEvent = { data: '' };
    for (const line of block.split('\n')) {
      if (line.startsWith('id:')) evt.id = line.slice(3).trim();
      else if (line.startsWith('event:')) evt.event = line.slice(6).trim();
      else if (line.startsWith('data:')) evt.data += line.slice(5).trim();
    }
    if (evt.data) events.push(evt);
  }
  return { events, rest };
}

export function useAnalysisStream(sessionId: string | undefined, options?: { enabled?: boolean; initialMessages?: Message[] }) {
  const [messages, setMessages] = useState<Message[]>(options?.initialMessages ?? []);
  const [connected, setConnected] = useState(false);
  const [reconnecting, setReconnecting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [runState, setRunState] = useState<Record<string, unknown> | null>(null);
  const lastIdRef = useRef<number>(0);
  const abortRef = useRef<AbortController | null>(null);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const connectRef = useRef<() => Promise<void>>(async () => {});
  const enabled = options?.enabled !== false && !!sessionId;

  useEffect(() => {
    if (options?.initialMessages?.length) {
      setMessages((prev) => {
        const map = new Map<number, Message>();
        for (const m of [...options.initialMessages!, ...prev]) map.set(m.sequence, m);
        return Array.from(map.values()).sort((a, b) => a.sequence - b.sequence);
      });
      lastIdRef.current = Math.max(lastIdRef.current, ...options.initialMessages.map((m) => m.sequence));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [options?.initialMessages]);

  const connect = useCallback(async () => {
    if (!enabled || !sessionId) return;
    if (timerRef.current) { clearTimeout(timerRef.current); timerRef.current = null; }
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    const headers: Record<string, string> = { Accept: 'text/event-stream' };
    const token = localStorage.getItem('access_token');
    if (token) headers.Authorization = `Bearer ${token}`;
    if (lastIdRef.current > 0) headers['Last-Event-ID'] = String(lastIdRef.current);
    try {
      setReconnecting(true);
      const resp = await fetch(analysisStreamPath(sessionId), { headers, signal: controller.signal });
      if (!resp.ok || !resp.body) throw new Error(`SSE ${resp.status}`);
      setConnected(true);
      setReconnecting(false);
      setError(null);
      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const { events, rest } = parseSseBlocks(buffer);
        buffer = rest;
        for (const evt of events) {
          if (evt.event === 'RUN_STATE') {
            try { setRunState(JSON.parse(evt.data)); } catch { /* ignore */ }
            continue;
          }
          try {
            const msg = JSON.parse(evt.data) as Message;
            if (typeof msg.sequence === 'number') {
              if (msg.sequence <= lastIdRef.current) continue;
              lastIdRef.current = msg.sequence;
              setMessages((prev) => (prev.some((m) => m.sequence === msg.sequence) ? prev : [...prev, msg].sort((a, b) => a.sequence - b.sequence)));
            }
          } catch { /* ignore malformed frame */ }
        }
      }
      setConnected(false);
      if (!controller.signal.aborted) {
        setReconnecting(true);
        timerRef.current = setTimeout(() => { void connectRef.current(); }, 2000);
      }
    } catch (err) {
      if ((err as Error).name === 'AbortError') return;
      setConnected(false);
      setReconnecting(true);
      setError((err as Error).message || '连接中断');
      if (!controller.signal.aborted) {
        timerRef.current = setTimeout(() => { void connectRef.current(); }, 2000);
      }
    }
  }, [enabled, sessionId]);

  useEffect(() => { connectRef.current = connect; }, [connect]);

  useEffect(() => {
    if (!enabled) return undefined;
    void connect();
    return () => {
      if (timerRef.current) { clearTimeout(timerRef.current); timerRef.current = null; }
      abortRef.current?.abort();
    };
  }, [connect, enabled]);

  return { messages, setMessages, connected, reconnecting, error, runState, reconnect: connect };
}
