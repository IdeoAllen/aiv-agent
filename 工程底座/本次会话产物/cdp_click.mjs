const PORT = process.argv[2] || '9226';
const ACT = process.argv[3];
const expr = `(() => {
  const b = document.querySelector('[data-act="${ACT}"]');
  if (!b) return 'NO_BUTTON';
  const api = typeof window.electronAPI;
  b.click();
  return 'CLICKED api=' + api + ' drag=' + getComputedStyle(document.querySelector('.titlebar')).webkitAppRegion;
})()`;

const targets = await (await fetch(`http://127.0.0.1:${PORT}/json`)).json();
const page = targets.find(t => t.type === 'page');
if (!page) { console.log('NO_PAGE'); process.exit(1); }
const ws = new WebSocket(page.webSocketDebuggerUrl);
await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
let seq = 0;
const call = (method, params) => new Promise(resolve => {
  const id = ++seq;
  const h = ev => { const m = JSON.parse(ev.data); if (m.id === id) { ws.removeEventListener('message', h); resolve(m); } };
  ws.addEventListener('message', h);
  ws.send(JSON.stringify({ id, method, params }));
});
const r = await call('Runtime.evaluate', { expression: expr, returnByValue: true });
console.log(r.result?.result?.value || JSON.stringify(r));
ws.close();
