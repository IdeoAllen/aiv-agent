const PORT = process.argv[2] || '9223';
const expr = `(async () => {
  const v = document.getElementById('v');
  const before = { readyState:v.readyState, vw:v.videoWidth, vh:v.videoHeight, dur:v.duration, src:v.currentSrc };
  let playErr = null;
  try { await v.play(); } catch(e) { playErr = String(e); }
  await new Promise(r => setTimeout(r, 1500));
  const after = { t:+v.currentTime.toFixed(2), readyState:v.readyState, vw:v.videoWidth, vh:v.videoHeight, paused:v.paused, err:v.error?v.error.code:null };
  let seek = null;
  try {
    v.currentTime = 30;
    await new Promise((done) => { v.onseeked = done; setTimeout(done, 3000); });
    seek = { t:+v.currentTime.toFixed(2), readyState:v.readyState };
  } catch(e) { seek = String(e); }
  return JSON.stringify({before, playErr, after, seek});
})()`;

const targets = await (await fetch(`http://127.0.0.1:${PORT}/json`)).json();
const page = targets.find(t => t.type === 'page');
const ws = new WebSocket(page.webSocketDebuggerUrl);
await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
let seq = 0;
function call(method, params) {
  return new Promise(resolve => {
    const id = ++seq;
    const h = ev => { const m = JSON.parse(ev.data); if (m.id === id) { ws.removeEventListener('message', h); resolve(m); } };
    ws.addEventListener('message', h);
    ws.send(JSON.stringify({ id, method, params }));
  });
}
const r = await call('Runtime.evaluate', { expression: expr, awaitPromise: true, returnByValue: true });
console.log(r.result?.result?.value || JSON.stringify(r));
ws.close();
