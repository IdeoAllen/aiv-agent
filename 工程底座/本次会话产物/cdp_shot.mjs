import fs from 'node:fs';

const PORT = process.argv[2] || '9227';
const OUT = process.argv[3];
const domExpr = `(() => {
  const q = s => document.querySelector(s);
  const cs = s => getComputedStyle(q(s));
  const v = document.getElementById('v');
  return JSON.stringify({
    title: document.title,
    items: document.querySelectorAll('.playlist .item').length,
    titlebarH: Math.round(q('.titlebar').getBoundingClientRect().height),
    titlebarBg: cs('.titlebar').backgroundColor,
    stageW: Math.round(q('#stage').getBoundingClientRect().width),
    stageH: Math.round(q('#stage').getBoundingClientRect().height),
    poster: v.poster ? v.poster.split('/').pop() : null,
    ready: v.readyState,
    dur: q('#dur').textContent,
    vw: v.videoWidth,
    vh: v.videoHeight,
    audioMode: q('#stage').classList.contains('audio-mode'),
    vipText: q('#vip').textContent,
    winBtns: document.querySelectorAll('.winctrls button').length,
    bodyBg: cs('body').backgroundColor
  });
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

const dom = await call('Runtime.evaluate', { expression: domExpr, returnByValue: true });
console.log('DOM', dom.result?.result?.value || JSON.stringify(dom));
const shot = await call('Page.captureScreenshot', { format: 'png', captureBeyondViewport: false });
if (shot.result?.data) {
  fs.writeFileSync(OUT, Buffer.from(shot.result.data, 'base64'));
  console.log('SHOT_BYTES', fs.statSync(OUT).size, 'PATH', OUT);
} else {
  console.log('SHOT_FAIL', JSON.stringify(shot));
}
ws.close();
