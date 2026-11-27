const { app, BrowserWindow, ipcMain, Menu } = require('electron');
const path = require('path');

let win = null;
let mini = false;
let savedBounds = null;

// 无边框窗口：让 HTML 自带的标题栏可拖动，按钮不参与拖动
const INJECT_CSS = `
.titlebar{-webkit-app-region:drag}
.titlebar button,.titlebar .winctrls{-webkit-app-region:no-drag}
`;

// HTML 原文件零改动：在渲染层拦截窗口按钮，改走 IPC；全屏统一为窗口最大化
const INJECT_JS = `(function(){
  if(!window.electronAPI) return;
  if(typeof window.toggleFull === 'function'){
    window.toggleFull = function(){ window.electronAPI.win('full'); };
  }
  document.addEventListener('click', function(e){
    var b = e.target && e.target.closest && e.target.closest('[data-act]');
    if(!b) return;
    var a = b.dataset.act;
    if(a === 'close' || a === 'mini' || a === 'full'){
      e.stopPropagation();
      e.preventDefault();
      window.electronAPI.win(a);
    }
  }, true);
  document.body.classList.add('is-electron');
})();`;

function createWindow() {
  win = new BrowserWindow({
    width: 1280,
    height: 760,
    minWidth: 940,
    minHeight: 560,
    frame: false,
    backgroundColor: '#0e0f12',
    show: false,
    icon: path.join(__dirname, 'app.ico'),
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      webSecurity: false
    }
  });

  Menu.setApplicationMenu(null);
  win.loadFile('index.html');
  win.once('ready-to-show', () => win.show());

  let guarded = false;
  win.webContents.on('did-finish-load', () => {
    win.webContents.insertCSS(INJECT_CSS);
    win.webContents.executeJavaScript(INJECT_JS);
    if (!guarded) {
      guarded = true;
      // 初始导航已完成，只拦截后续拖放文件引起的页面跳转
      win.webContents.on('will-navigate', e => e.preventDefault());
    }
  });

  win.on('closed', () => { win = null; });
}

ipcMain.on('win', (e, action) => {
  if (!win) return;
  switch (action) {
    case 'close':
      win.close();
      break;
    case 'minimize':
      win.minimize();
      break;
    case 'full':
      win.isMaximized() ? win.unmaximize() : win.maximize();
      break;
    case 'mini':
      if (!mini) {
        savedBounds = win.getBounds();
        mini = true;
        win.setMinimumSize(320, 220);
        win.setAlwaysOnTop(true);
        win.setBounds({
          x: savedBounds.x + savedBounds.width - 460,
          y: savedBounds.y + savedBounds.height - 300,
          width: 460,
          height: 300
        });
      } else {
        mini = false;
        win.setAlwaysOnTop(false);
        win.setMinimumSize(940, 560);
        win.setBounds(savedBounds);
      }
      break;
  }
});

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on('second-instance', () => {
    if (win) { if (win.isMinimized()) win.restore(); win.focus(); }
  });
  app.whenReady().then(createWindow);
  app.on('window-all-closed', () => app.quit());
}
