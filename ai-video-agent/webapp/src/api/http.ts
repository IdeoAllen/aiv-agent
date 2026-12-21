/** HTTP + WS 客户端（一期 8765；AIV_PORT 联调可覆盖经 location.port 判断） */

function base(): string {
  // dev 时经 Vite 代理走相对路径；静态托管时同源
  return '';
}

/** ADR-0117：单机零配置态后端不校验，带上也无害；服务器多用户态据此识别归属。
 *  Cookie 由登录接口下发（HttpOnly），静态直链 / WebSocket 自动携带，前端零改动。 */
function authHeaders(): Record<string, string> {
  let t = '';
  try { t = localStorage.getItem('aiv-token') || ''; } catch { /* ignore */ }
  return t ? { Authorization: `Bearer ${t}` } : {};
}

/** 可选请求超时（只对显式传入的写操作生效），避免请求挂起时按钮永久禁用。 */
function timeoutSignal(ms?: number): AbortSignal | undefined {
  if (!ms) return undefined;
  const A = AbortSignal as any;
  if (typeof A?.timeout === 'function') return A.timeout(ms);
  const ac = new AbortController();
  window.setTimeout(() => ac.abort(), ms);
  return ac.signal;
}

export async function api<T = any>(method: string, path: string, body?: unknown, timeoutMs?: number): Promise<T> {
  let res: Response;
  try {
    res = await fetch(base() + path, {
      method,
      headers: { 'Content-Type': 'application/json', ...authHeaders() },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: timeoutSignal(timeoutMs),
    });
  } catch (e: any) {
    if (e?.name === 'AbortError') throw new Error('请求超时，请检查本地服务是否已启动');
    throw new Error('本地服务未连接，请从「启动系统.bat」启动');
  }
  if (!res.ok) {
    let detail = '';
    try { detail = (await res.json())?.detail ?? ''; } catch { /* ignore */ }
    const msg = String(detail || res.statusText);
    // 余额不足统一走「提示 + 去充值」：不再由各入口各写一套，也绝不先做后付
    if (res.status === 402 || msg.includes('积分不足')) {
      window.dispatchEvent(new CustomEvent('aiv-need-recharge', { detail: msg }));
      throw new Error(msg);
    }
    throw new Error(`${res.status} ${msg}`);
  }
  return res.json();
}

export const get = <T = any>(p: string, timeoutMs?: number) => api<T>('GET', p, undefined, timeoutMs);
export const post = <T = any>(p: string, b?: unknown, timeoutMs?: number) => api<T>('POST', p, b, timeoutMs);
export const patch = <T = any>(p: string, b?: unknown) => api<T>('PATCH', p, b);
export const put = <T = any>(p: string, b?: unknown) => api<T>('PUT', p, b);
export const del = <T = any>(p: string) => api<T>('DELETE', p);

export function openWs(onEvent: (e: any) => void): WebSocket {
  const proto = location.protocol === 'https:' ? 'wss' : 'ws';
  // ADR-0117：同域 Cookie 在 WS 握手自动携带，后端按 uid 分桶推送；
  // 另附 ?token= 兼容深链直登（无 Cookie 场景）。
  let t = '';
  try { t = localStorage.getItem('aiv-token') || ''; } catch { /* ignore */ }
  const q = t ? `?token=${encodeURIComponent(t)}` : '';
  const ws = new WebSocket(`${proto}://${location.host}/ws/progress${q}`);
  ws.onmessage = (m) => {
    try { onEvent(JSON.parse(m.data)); } catch { /* ignore */ }
  };
  return ws;
}
