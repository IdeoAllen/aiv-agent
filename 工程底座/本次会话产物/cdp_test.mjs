// 通过 CDP 在 Electron 渲染进程里实测 mp3 解码能力
const PORT = process.argv[2] || '9223';
const MP3 = process.argv[3];
const url = JSON.stringify('file:///' + MP3.replace(/\\/g, '/'));

const expr = `(async () => {
  const v = document.createElement('video');
  const res = {
    canMp3: v.canPlayType('audio/mpeg'),
    canAac: v.canPlayType('audio/mp4; codecs="mp4a.40.2"'),
    canH264: v.canPlayType('video/mp4; codecs="avc1.42E01E"'),
    loaded:false, duration:null, advanced:null, errCode:null
  };
  v.preload = 'auto';
  v.src = ${url};
  document.body.appendChild(v);
  await new Promise(done => {
    v.onloadedmetadata = done;
    v.onerror = done;
    setTimeout(done, 5000);
  });
  res.loaded = isFinite(v.duration) && v.duration > 0;
  res.duration = v.duration;
  res.errCode = v.error ? v.error.code : null;
  if (res.loaded) {
    try { await v.play(); } catch (e) { res.playErr = String(e); }
    const t0 = v.currentTime;
    await new Promise(done => setTimeout(done, 1200));
    res.advanced = +(v.currentTime - t0).toFixed(2);
    res.paused = v.paused;
    res.readyState = v.readyState;
  }
  return JSON.stringify(res);
})()`;

const targets = await (await fetch(`http://127.0.0.1:${PORT}/json`)).json();
const page = targets.find(t => t.type === 'page');
if (!page) { console.log('NO_PAGE', JSON.stringify(targets.map(t => t.type))); process.exit(1); }

const ws = new WebSocket(page.webSocketDebuggerUrl);
await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
let seq = 0;
function call(method, params) {
  return new Promise(resolve => {
    const id = ++seq;
    const handler = ev => {
      const m = JSON.parse(ev.data);
      if (m.id === id) { ws.removeEventListener('message', handler); resolve(m); }
    };
    ws.addEventListener('message', handler);
    ws.send(JSON.stringify({ id, method, params }));
  });
}
const r = await call('Runtime.evaluate', { expression: expr, awaitPromise: true, returnByValue: true });
console.log(r.result?.result?.value || JSON.stringify(r));
ws.close();
