'use strict';
/**
 * 一念口播智能体 · 本地视频工作台 —— Electron 原生桌面窗口主进程（ADR-0025）。
 *
 * 架构对标 4.0：Vue3 前端 → Electron BrowserWindow → 主进程守护包内 uvicorn 后端。
 * 与「启动壳 + 系统浏览器」的区别：不启系统浏览器、不启托盘、单窗口单实例、
 * 后端仅在本包端口空闲时拉起、关窗即停服务；渲染层 sandbox + contextIsolation。
 *
 * 所有路径均由 __dirname / process.execPath 推导，产品包内无任何开发机绝对路径。
 */
const { app, BrowserWindow, Menu, shell, dialog, nativeImage } = require('electron');
const { execSync, spawn } = require('child_process');
const path = require('path');
const http = require('http');
const fs = require('fs');

// ---- 常量：全部包内相对 ----
const PKG = app.isPackaged
  ? path.dirname(process.execPath)
  : path.resolve(__dirname, '..', '..');
const PORT = Number(process.env.AIV_PORT || 8765);
const BASE = `http://127.0.0.1:${PORT}`;
const APP_DIR = path.join(PKG, 'server');
const PY = path.join(PKG, 'runtime', 'python.exe');
const DATA = path.join(PKG, 'data');
const LOGF = path.join(DATA, 'desktop-service.log');
const SPLASH = path.join(__dirname, 'splash.html');
// 品牌图标：与前端 SVG 同源，由构建器随 resources/app/brand/ 携带
const ICON = fs.existsSync(path.join(__dirname, 'brand', 'app.ico'))
  ? path.join(__dirname, 'brand', 'app.ico')
  : path.join(__dirname, 'app.ico'); // 兼容早期组装包
const TITLE = '一念口播智能体 · 本地视频工作台';
const BG = '#F6F3EC'; // 与默认纸白主题 --desk 一致，避免首帧白闪

let win = null;
let backend = null;      // 本进程 spawn 的后端；复用已有服务时为 null
let pollTimer = null;
let stopping = false;

// ---- 单实例：第二个实例聚焦已有窗口 ----
const gotLock = app.requestSingleInstanceLock();
if (!gotLock) {
  app.quit();
} else {
  app.on('second-instance', async () => {
    if (win && !win.isDestroyed()) {
      if (win.isMinimized()) win.restore();
      win.focus();
      // Only recover when the backend is actually down; otherwise just focus
      // (avoid reloading the page and losing unsaved work). A dead backend
      // leaves a window that looks alive but answers no API request.
      if (!stopping && !(await health())) void runBoot();
    }
  });
}
if (process.platform === 'win32') {
  app.setAppUserModelId('tech.yczh.xuying.desktop');
}

/** 健康检查：必须同时命中 service 标识，避免端口被别的程序占用时误复用。 */
function health() {
  return new Promise((resolve) => {
    let done = false;
    const finish = (v) => { if (!done) { done = true; resolve(v); } };
    const req = http.get(`${BASE}/api/health`, { timeout: 1200 }, (res) => {
      let body = '';
      res.on('data', (c) => {
        body += c;
        if (body.length > 4096) { req.destroy(); finish(null); }
      });
      res.on('end', () => {
        try {
          const j = JSON.parse(body);
          finish(res.statusCode === 200 && j.service === 'ai-video-agent' ? j : null);
        } catch { finish(null); }
      });
    });
    req.on('error', () => finish(null));
    req.on('timeout', () => { req.destroy(); finish(null); });
  });
}

/** 上一次没关干净时，端口还被旧后端占着：先结束它，否则「界面是新的、接口是旧的」。 */
function killStaleBackend() {
  try {
    const out = execSync(`netstat -ano | findstr :${PORT} | findstr LISTENING`,
      { encoding: 'utf8', windowsHide: true });
    const pids = new Set((out || '').trim().split(/\r?\n/)
      .map((line) => line.trim().split(/\s+/).pop())
      .filter((pid) => /^\d+$/.test(pid || '')));
    for (const pid of pids) {
      try { execSync(`taskkill /F /PID ${pid}`, { stdio: 'ignore', windowsHide: true }); }
      catch { /* 已被别的进程收掉 */ }
    }
  } catch { /* 端口空着，正常情况 */ }
}

/** 拉起包内 uvicorn：无黑框、日志落包内 data/、环境变量全部包内相对。 */
function startBackend() {
  if (!fs.existsSync(PY)) {
    throw new Error('缺少自带运行时 runtime/python.exe，请重新解压完整安装包。');
  }
  if (!fs.existsSync(DATA)) fs.mkdirSync(DATA, { recursive: true });
  killStaleBackend();
  const logFd = fs.openSync(LOGF, 'a');
  const env = Object.assign({}, process.env, {
    AIV_PORT: String(PORT),
    // 单机版授权门禁：未激活只停在授权页，激活后才能调业务接口。
    AIV_LICENSE_ENFORCED: '1',
    AIV_DATA_DIR: DATA,
    PYTHONPATH: [
      path.join(PKG, 'server'),
      path.join(PKG, 'runtime', 'Lib', 'site-packages'),
    ].join(path.delimiter),
    PYTHONUTF8: '1',
    PYTHONUNBUFFERED: '1',
  });
  backend = spawn(
    PY,
    ['-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', String(PORT)],
    { cwd: APP_DIR, env, windowsHide: true, stdio: ['ignore', logFd, logFd] },
  );
  backend.on('error', () => { /* 由 health 轮询兜底报错 */ });
  backend.on('exit', () => { backend = null; });
}

function stopBackend() {
  if (backend && !backend.killed) {
    try { backend.kill(); } catch { /* 已退出 */ }
  }
  backend = null;
}

const isLocal = (u) => {
  try { return new URL(u).origin === BASE; } catch { return false; }
};

function createWindow(onReady) {
  let icon;
  if (fs.existsSync(ICON)) {
    const im = nativeImage.createFromPath(ICON);
    if (!im.isEmpty()) icon = im;
  }
  win = new BrowserWindow({
    width: 1440, height: 900, minWidth: 1024, minHeight: 640,
    title: TITLE, backgroundColor: BG, autoHideMenuBar: true,
    icon, show: false,
    webPreferences: {
      nodeIntegration: false, contextIsolation: true, sandbox: true,
      spellcheck: false,
    },
  });
  Menu.setApplicationMenu(null); // 无菜单栏，纯应用窗口
  win.once('ready-to-show', () => { if (!win.isDestroyed()) win.show(); });

  // 外链：本地允许，外部交系统浏览器；禁止被导航离开本地服务
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (isLocal(url)) return { action: 'allow' };
    if (/^https?:/i.test(url)) shell.openExternal(url);
    return { action: 'deny' };
  });
  win.webContents.on('will-navigate', (e, url) => {
    if (url.startsWith('file://') || isLocal(url)) return;
    e.preventDefault();
    if (/^https?:/i.test(url)) shell.openExternal(url);
  });
  win.webContents.once('did-finish-load', () => { if (onReady) onReady(); });
  win.on('closed', () => { win = null; });

  win.loadFile(SPLASH); // 启动过渡页：服务就绪前不白屏
}

function setSplash(stage, label, pct, err) {
  if (!win || win.isDestroyed()) return;
  const js = 'window.__setStage && window.__setStage('
    + JSON.stringify(stage) + ',' + JSON.stringify(label) + ','
    + (Number(pct) || 0) + ',' + JSON.stringify(err || '') + ')';
  win.webContents.executeJavaScript(js).catch(() => {});
}

/** 主流程：检查/启动服务 → 进度条等待 → 载入工程版前端。 */
async function runBoot() {
  if (!win || win.isDestroyed()) return;
  setSplash('检查本地服务', '正在检查本地服务…', 8);

  let h = await health();
  if (h) {
    setSplash('复用已有服务', '已连接本地服务，正在校验…', 30);
  } else {
    setSplash('启动本地服务', '正在启动本地服务…', 18);
    try { startBackend(); } catch (e) {
      setSplash('启动失败', e.message, 0, e.message);
      await retryOrQuit(e.message);
      return;
    }
  }

  const started = Date.now();
  await new Promise((resolve) => {
    pollTimer = setInterval(async () => {
      const ok = await health();
      const elapsed = Date.now() - started;
      setSplash('载入工作台', '正在连接本地服务…', Math.min(88, 30 + Math.round(elapsed / 220)));
      if (ok || elapsed > 25000) {
        clearInterval(pollTimer); pollTimer = null; resolve();
      }
    }, 300);
  });

  h = await health();
  if (!h) {
    const msg = '本地服务未能启动（端口可能被占用）。';
    setSplash('连接失败', msg, 0, msg);
    await retryOrQuit(msg);
    return;
  }

  setSplash('准备就绪', '正在进入工作台…', 100);
  await new Promise((r) => setTimeout(r, 280));
  if (!win || win.isDestroyed()) return;
  // 前端自带授权校验过渡页（ADR-0024），与这里的启动过渡无缝衔接。
  await win.loadURL(BASE + '/').catch(() => {});
}

async function retryOrQuit(msg) {
  if (!win || win.isDestroyed()) { app.quit(); return; }
  const r = await dialog.showMessageBox(win, {
    type: 'error', title: '启动失败', message: msg,
    detail: `日志：${LOGF}\n也可改用包内「启动.bat」查看服务输出。`,
    buttons: ['重试', '退出'], defaultId: 0, cancelId: 1,
  });
  if (r.response === 0) {
    win.loadFile(SPLASH);
    win.webContents.once('did-finish-load', () => { void runBoot(); });
  } else {
    app.quit();
  }
}

app.whenReady().then(() => {
  createWindow(() => { void runBoot(); });
});

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') app.quit();
});

// 关窗即停服务：先 kill 后端再退出，避免留下孤立 python 进程。
app.on('before-quit', (e) => {
  if (stopping) return;
  stopping = true;
  e.preventDefault();
  if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
  stopBackend();
  setTimeout(() => app.quit(), 400);
});

app.on('activate', () => {
  if (BrowserWindow.getAllWindows().length === 0) {
    createWindow(() => { void runBoot(); });
  }
});
