import { useEffect, useRef, useState } from 'react';
import { listNotifications, type NotificationItem } from '@/api/analysis';

/** 全局通知：WS 仅接收通知，切换/重连时查询服务端通知快照。 */
export function useNotifications(enabled = true) {
  const [notifications, setNotifications] = useState<NotificationItem[]>([]);
  const [connected, setConnected] = useState(false);
  const wsRef = useRef<WebSocket | null>(null);

  const refresh = async () => {
    try {
      const data = await listNotifications();
      setNotifications(data.notifications ?? []);
    } catch { /* ignore */ }
  };

  useEffect(() => {
    if (!enabled) return undefined;
    void refresh();
    const token = localStorage.getItem('access_token') ?? '';
    const proto = window.location.protocol === 'https:' ? 'wss' : 'ws';
    const url = `${proto}://${window.location.host}/api/v2/ws/notifications${token ? `?token=${encodeURIComponent(token)}` : ''}`;
    try {
      const ws = new WebSocket(url);
      wsRef.current = ws;
      ws.onopen = () => setConnected(true);
      ws.onclose = () => { setConnected(false); void refresh(); };
      ws.onmessage = (evt) => {
        try {
          const msg = JSON.parse(String(evt.data));
          if (msg?.type === 'notification' && msg.data) {
            setNotifications((prev) => [msg.data as NotificationItem, ...prev]);
          }
        } catch { /* ignore */ }
      };
    } catch { /* ignore */ }
    return () => { wsRef.current?.close(); wsRef.current = null; };
  }, [enabled]);

  return { notifications, connected, refresh };
}
