/** /ws/progress 单通道订阅；断线自动重连，事件回调给 store。 */
import type { ProgressEvent } from '../types';

export function subscribeProgress(onEvent: (e: ProgressEvent) => void,
                                  onStatus?: (connected: boolean) => void): () => void {
  let closed = false;
  let ws: WebSocket | null = null;
  let timer: number | undefined;

  const connect = () => {
    if (closed) return;
    const proto = location.protocol === 'https:' ? 'wss' : 'ws';
    ws = new WebSocket(`${proto}://${location.host}/ws/progress`);
    ws.onopen = () => onStatus?.(true);
    ws.onmessage = (ev) => {
      try { onEvent(JSON.parse(ev.data) as ProgressEvent); } catch { /* ignore */ }
    };
    ws.onclose = () => {
      onStatus?.(false);
      if (!closed) timer = window.setTimeout(connect, 1500);
    };
    ws.onerror = () => ws?.close();
  };
  connect();

  return () => {
    closed = true;
    if (timer) window.clearTimeout(timer);
    ws?.close();
  };
}
