const { app, BrowserWindow, session } = require('electron');
const { spawn } = require('node:child_process');
const path = require('node:path');

const ATLAS_URL = 'http://127.0.0.1:7777';
let server;
function safeRemote(raw) {
  try {
    const url = new URL(raw);
    return url.protocol === 'https:' && !['localhost', '127.0.0.1', '[::1]'].includes(url.hostname);
  } catch { return false; }
}
async function waitForAtlas() {
  for (let i = 0; i < 60; i++) {
    try { if ((await fetch(ATLAS_URL)).ok) return; } catch {}
    await new Promise((resolve) => setTimeout(resolve, 250));
  }
  throw new Error('Atlas server did not start');
}

app.whenReady().then(async () => {
  app.on('web-contents-created', (_event, contents) => {
    if (contents.getType() === 'webview') {
      contents.setWindowOpenHandler(({ url }) => {
        if (safeRemote(url)) contents.loadURL(url);
        return { action: 'deny' };
      });
      contents.on('will-navigate', (event, url) => {
        if (!safeRemote(url)) event.preventDefault();
      });
    }
  });
  const browserSession = session.fromPartition('persist:atlas-browser');
  browserSession.setPermissionRequestHandler((_webContents, _permission, callback) => callback(false));
  browserSession.webRequest.onBeforeRequest((details, callback) => {
    callback({ cancel: !safeRemote(details.url) && !/^(blob:|data:)/.test(details.url) });
  });
  const window = new BrowserWindow({ width: 1440, height: 920, minWidth: 900, minHeight: 600,
    backgroundColor: '#050607', webPreferences: {
      nodeIntegration: false, contextIsolation: true, sandbox: true, webviewTag: true,
    },
  });
  window.webContents.on('will-attach-webview', (event, preferences, params) => {
    if (!safeRemote(params.src) || params.partition !== 'persist:atlas-browser') {
      event.preventDefault(); return;
    }
    preferences.nodeIntegration = false;
    preferences.contextIsolation = true;
    preferences.sandbox = true;
    delete preferences.preload;
  });
  window.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
  const command = process.env.ATLAS_PYTHON || 'uv';
  const args = command === 'uv' ? ['run', 'python', 'server.py', '--port', '7777']
    : ['server.py', '--port', '7777'];
  server = spawn(command, args, { cwd: path.resolve(__dirname, '..'), stdio: ['ignore', 'pipe', 'pipe'] });
  server.stdout.on('data', data => process.stdout.write(data));
  server.stderr.on('data', data => process.stderr.write(data));
  try { await waitForAtlas(); await window.loadURL(ATLAS_URL + (process.env.ATLAS_SETTINGS_SCREENSHOT ? '?nointro' : '')); }
  catch (error) { console.error(error); app.quit(); }
  if (process.env.ATLAS_BROWSER_SMOKE === '1') {
    const originalTabs = await window.webContents.executeJavaScript(
      "localStorage.getItem('atlas.browser.tabs.v1')");
    await window.webContents.executeJavaScript("document.querySelector('[data-view=browser]').click()");
    await new Promise((resolve) => setTimeout(resolve, 6000));
    const guests = require('electron').webContents.getAllWebContents()
      .filter((contents) => contents.getType() === 'webview');
    let navigated = false;
    let back = false;
    let returned = false;
    if (guests[0]) {
      try {
        await guests[0].loadURL('https://huggingface.co/docs');
        navigated = guests[0].getURL().includes('/docs');
        back = guests[0].canGoBack();
        if (back) {
          guests[0].goBack();
          await new Promise((resolve) => setTimeout(resolve, 2000));
          returned = guests[0].getURL() === 'https://huggingface.co/';
        }
      } catch (error) { console.error('browser navigation smoke:', error); }
    }
    const pages = guests.map((contents) => ({ url: contents.getURL(), title: contents.getTitle(),
      loading: contents.isLoading() }));
    await window.webContents.executeJavaScript("document.querySelector('#browser-new').click()");
    const savedTabs = await window.webContents.executeJavaScript(
      "JSON.parse(localStorage.getItem('atlas.browser.tabs.v1') || '{}').tabs?.length || 0");
    await window.loadURL(ATLAS_URL + '?nointro');
    await window.webContents.executeJavaScript("document.querySelector('[data-view=browser]').click()");
    const restoredTabs = await window.webContents.executeJavaScript(
      "document.querySelectorAll('#browser-tabs button').length");
    await window.webContents.executeJavaScript(originalTabs === null
      ? "localStorage.removeItem('atlas.browser.tabs.v1')"
      : `localStorage.setItem('atlas.browser.tabs.v1', ${JSON.stringify(originalTabs)})`);
    console.log(JSON.stringify({ browserTabs: guests.length,
      navigated, back, returned, savedTabs, restoredTabs,
      pages }));
    app.quit();
  }
  if (process.env.ATLAS_SETTINGS_SCREENSHOT) {
    await window.webContents.executeJavaScript("document.querySelector('#header-settings').click()");
    await new Promise((resolve) => setTimeout(resolve, 800));
    await window.webContents.executeJavaScript("document.querySelector('.settings-tabs [data-tab=tools]').click()");
    await new Promise((resolve) => setTimeout(resolve, 2500));
    const image = await window.webContents.capturePage();
    require('node:fs').writeFileSync(process.env.ATLAS_SETTINGS_SCREENSHOT, image.toPNG());
    app.quit();
  }
  window.webContents.on('will-navigate', (event, url) => {
    if (!url.startsWith(ATLAS_URL + '/')) event.preventDefault();
  });
});
app.on('before-quit', () => { if (server && server.exitCode === null) server.kill('SIGTERM'); });
app.on('window-all-closed', () => app.quit());
