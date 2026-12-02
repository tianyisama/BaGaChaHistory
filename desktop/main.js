const {app, BrowserWindow, dialog, nativeImage, screen, shell} = require('electron');
const {spawn} = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');
const {initialSize} = require('./window-size');

const home = process.env.BA_GACHA_HOME || (app.isPackaged
  ? (process.env.PORTABLE_EXECUTABLE_DIR || path.dirname(process.execPath))
  : path.resolve(__dirname, '..'));
fs.mkdirSync(path.join(home, 'work', 'browser'), {recursive: true});
app.setPath('userData', path.join(home, 'work', 'browser'));
app.setAppUserModelId('local.bluearchive.gacha.history');
let window = null;
let backend = null;
let restarting = false;

if (!app.requestSingleInstanceLock()) app.quit();
else {
  app.on('second-instance', () => {if (window) {if (window.isMinimized()) window.restore(); window.focus();}});
  app.whenReady().then(start).catch(fail);
  app.on('window-all-closed', () => app.quit());
}

function fail(error) {
  fs.writeFileSync(path.join(home, 'work', 'desktop-error.log'), String(error.stack || error));
  dialog.showErrorBox('启动失败', '本地提取服务未能启动，请重新打开工具。');
  app.quit();
}

async function start() {
  const backendPath = app.isPackaged
    ? path.join(process.resourcesPath, 'backend', 'BlueArchiveBackend.exe')
    : path.resolve(__dirname, '../work/backend-dist/BlueArchiveBackend.exe');
  const iconPath = app.isPackaged ? path.join(process.resourcesPath, 'app.ico') : path.resolve(__dirname, '../ui/app.ico');
  const portFile = path.join(home, 'work', `port-${process.pid}.txt`);
  const restartFile = path.join(home, 'work', 'updates', `restart-${process.pid}`);
  try {fs.unlinkSync(restartFile);} catch (_) {}
  let stopped = false;
  backend = spawn(backendPath, ['--no-open', '--port-file', portFile], {
    cwd: home, windowsHide: true,
    env: {...process.env, BA_GACHA_HOME: home, BA_DESKTOP_PID: String(process.pid),
      BA_PORTABLE_LAUNCHER_PID: String(process.ppid), BA_PORTABLE_PATH: process.env.PORTABLE_EXECUTABLE_FILE || '',
      PYINSTALLER_RESET_ENVIRONMENT: '1'}, stdio: 'ignore'
  });
  backend.on('error', fail);
  backend.on('exit', code => {stopped = true; if (!restarting && window && !window.isDestroyed() && code) fail(new Error(`Backend exited: ${code}`));});
  const deadline = Date.now() + 30000;
  while (!fs.existsSync(portFile)) {
    if (stopped || Date.now() > deadline) throw new Error('Backend startup timed out');
    await new Promise(resolve => setTimeout(resolve, 80));
  }
  const url = fs.readFileSync(portFile, 'utf8').trim();
  if (!/^http:\/\/127\.0\.0\.1:\d+\/$/.test(url)) throw new Error('Invalid local endpoint');
  const display = screen.getDisplayNearestPoint(screen.getCursorScreenPoint());
  const size = initialSize(display.workAreaSize);
  window = new BrowserWindow({
    ...size, minWidth: Math.min(420, size.width), minHeight: Math.min(460, size.height),
    title: '蔚蓝档案募集记录', icon: nativeImage.createFromPath(iconPath),
    backgroundColor: '#ffffff', show: false, autoHideMenuBar: true,
    webPreferences: {nodeIntegration: false, contextIsolation: true, sandbox: true, spellcheck: false}
  });
  window.setMenu(null);
  window.webContents.setWindowOpenHandler(({url}) => {
    const target = new URL(url);
    const github = target.hostname === 'github.com' && ['/tianyisama/BaGaChaHistory','/arisu-archive/bluearchive-data']
      .some(prefix => target.pathname === prefix || target.pathname.startsWith(prefix + '/'));
    const dataSource = target.hostname === 'schaledb.com' ||
      (target.hostname === 'bgm.tv' && /^\/character\/\d+$/.test(target.pathname));
    if (target.protocol === 'https:' && (github || dataSource)) {
      shell.openExternal(url);
    }
    return {action: 'deny'};
  });
  window.webContents.on('will-navigate', (event, target) => {if (!target.startsWith(url)) event.preventDefault();});
  window.once('ready-to-show', () => window.show());
  window.on('closed', () => {window = null; try {fs.unlinkSync(portFile);} catch (_) {}});
  await window.loadURL(url);
  const timer = setInterval(() => {
    if (fs.existsSync(restartFile)) {
      restarting = true; clearInterval(timer);
      try {fs.unlinkSync(restartFile);} catch (_) {}
      app.quit();
    }
  }, 500);
  timer.unref();
}
