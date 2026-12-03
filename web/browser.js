/* Browser tabs are real Electron webviews. The ordinary web UI explains why
   remote pages cannot be embedded when Atlas is opened in a regular browser. */
(() => {
  const root = document.querySelector('#browser-root');
  const tabs = [];
  let active = null;
  let nextId = 1;
  const desktop = /Electron/.test(navigator.userAgent);
  const home = 'https://huggingface.co/';
  const stateKey = 'atlas.browser.tabs.v1';
  const historyKey = 'atlas.browser.history.v1';
  let history = [];
  try { history = JSON.parse(localStorage.getItem(historyKey) || '[]'); }
  catch { history = []; }
  if (!Array.isArray(history)) history = [];

  function urlFromInput(value) {
    const raw = value.trim();
    const url = new URL(/^https?:\/\//i.test(raw) ? raw : `https://${raw}`);
    if (url.protocol !== 'https:') throw new Error('Only HTTPS websites can open here');
    return url.href;
  }
  function selected() { return tabs.find((tab) => tab.id === active); }
  function save() {
    try {
      localStorage.setItem(stateKey, JSON.stringify({
        tabs: tabs.map(({ url, title }) => ({ url, title })),
        active: tabs.findIndex((tab) => tab.id === active),
      }));
    } catch { /* private mode */ }
  }
  function remember(url, title) {
    let clean;
    try { clean = urlFromInput(url).split(/[?#]/, 1)[0]; }
    catch { return; }
    history = [{ url: clean, title: title || new URL(clean).hostname },
      ...history.filter((item) => item.url !== clean)].slice(0, 80);
    try { localStorage.setItem(historyKey, JSON.stringify(history)); } catch {}
    renderHistory();
  }
  function renderHistory() {
    const panel = root.querySelector('#browser-history-panel');
    if (!panel || panel.hidden) return;
    panel.replaceChildren();
    for (const item of history) {
      const button = document.createElement('button');
      button.type = 'button';
      button.textContent = item.title || item.url;
      button.title = item.url;
      button.onclick = () => { navigate(item.url); panel.hidden = true; };
      panel.append(button);
    }
  }
  function update() {
    const tab = selected();
    const strip = root.querySelector('#browser-tabs');
    strip.replaceChildren();
    for (const item of tabs) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = item.id === active ? 'active' : '';
      button.textContent = item.title || new URL(item.url).hostname;
      button.onclick = () => choose(item.id);
      const close = document.createElement('span');
      close.textContent = '×';
      close.title = 'Close tab';
      close.onclick = (event) => { event.stopPropagation(); closeTab(item.id); };
      button.append(close);
      strip.append(button);
    }
    root.querySelector('#browser-address').value = tab?.url || '';
    const canNavigate = (direction) => {
      try { return !!tab?.view?.[direction](); } catch { return false; }
    };
    root.querySelector('#browser-back').disabled = !canNavigate('canGoBack');
    root.querySelector('#browser-forward').disabled = !canNavigate('canGoForward');
    for (const item of tabs) item.view.hidden = item.id !== active;
    save();
  }
  function choose(id) { active = id; update(); }
  function closeTab(id) {
    const index = tabs.findIndex((tab) => tab.id === id);
    if (index < 0) return;
    tabs[index].view.remove();
    tabs.splice(index, 1);
    if (active === id) active = tabs[Math.min(index, tabs.length - 1)]?.id || null;
    if (!tabs.length) addTab(home); else update();
  }
  function addTab(raw = home, savedTitle = '') {
    let url;
    try { url = urlFromInput(raw); }
    catch (error) { root.querySelector('#browser-status').textContent = error.message; return; }
    const view = document.createElement('webview');
    view.setAttribute('partition', 'persist:atlas-browser');
    view.setAttribute('src', url);
    view.className = 'browser-webview';
    if (tabs.length >= 12) {
      root.querySelector('#browser-status').textContent = 'Close a tab before opening another.';
      return;
    }
    const tab = { id: nextId++, url, title: savedTitle || new URL(url).hostname, view };
    const sync = () => {
      tab.url = view.getURL() || tab.url;
      remember(tab.url, tab.title);
      update();
    };
    view.addEventListener('did-navigate', sync);
    view.addEventListener('did-navigate-in-page', sync);
    view.addEventListener('page-title-updated', (event) => {
      tab.title = event.title.slice(0, 34); remember(tab.url, tab.title); update();
    });
    view.addEventListener('did-fail-load', (event) => {
      if (event.errorCode !== -3) root.querySelector('#browser-status').textContent = event.errorDescription;
    });
    tabs.push(tab);
    root.querySelector('#browser-pages').append(view);
    choose(tab.id);
  }
  function navigate(raw) {
    try {
      const url = urlFromInput(raw);
      const tab = selected();
      if (!tab) return addTab(url);
      tab.url = url;
      tab.view.loadURL(url);
      update();
      root.querySelector('#browser-status').textContent = '';
    } catch (error) { root.querySelector('#browser-status').textContent = error.message; }
  }
  function show() {
    if (root.dataset.ready) return;
    root.dataset.ready = 'true';
    if (!desktop) {
      root.innerHTML = '<div class="browser-unavailable"><h3>Desktop browser required</h3><p>Run Atlas Desktop to browse sites inside Atlas. The web interface cannot embed sites that block iframes.</p></div>';
      return;
    }
    root.innerHTML = `<div class="browser-toolbar"><div id="browser-tabs" class="browser-tabs"></div>
      <button type="button" id="browser-new" title="New tab">+</button></div>
      <div class="browser-controls"><button type="button" id="browser-back" title="Back">←</button>
      <button type="button" id="browser-forward" title="Forward">→</button>
      <button type="button" id="browser-refresh" title="Refresh">↻</button>
      <input id="browser-address" aria-label="Website address" spellcheck="false" />
      <button type="button" id="browser-go">Go</button>
      <button type="button" id="browser-hf">Hugging Face</button>
      <button type="button" id="browser-history">History</button>
      <button type="button" id="browser-downloads">Downloads</button></div>
      <div id="browser-history-panel" class="browser-history-panel" hidden></div>
      <div id="browser-download-panel" class="browser-download-panel" hidden>
        <div class="pull-row"><input id="hf-repo" placeholder="owner/model or owner/dataset" spellcheck="false" />
          <select id="hf-type"><option value="model">Model</option><option value="dataset">Dataset</option></select>
          <button type="button" id="hf-browse">List files</button></div>
        <div class="pull-row"><input id="hf-destination" placeholder="Download directory" spellcheck="false" />
          <input id="hf-token" type="password" placeholder="HF token (optional)" autocomplete="off" />
          <button type="button" id="hf-token-save">Save token</button></div>
        <div id="hf-files" class="hf-files"></div><div id="hf-jobs" class="hf-jobs"></div></div>
      <div id="browser-status" class="browser-status"></div><div id="browser-pages" class="browser-pages"></div>`;
    root.querySelector('#browser-new').onclick = () => addTab(home);
    root.querySelector('#browser-back').onclick = () => selected()?.view.goBack();
    root.querySelector('#browser-forward').onclick = () => selected()?.view.goForward();
    root.querySelector('#browser-refresh').onclick = () => selected()?.view.reload();
    root.querySelector('#browser-go').onclick = () => navigate(root.querySelector('#browser-address').value);
    root.querySelector('#browser-hf').onclick = () => addTab(home);
    root.querySelector('#browser-history').onclick = () => {
      const panel = root.querySelector('#browser-history-panel');
      panel.hidden = !panel.hidden;
      renderHistory();
    };
    root.querySelector('#browser-downloads').onclick = () => {
      const panel = root.querySelector('#browser-download-panel');
      panel.hidden = !panel.hidden;
      if (!panel.hidden) refreshJobs();
    };
    root.querySelector('#hf-browse').onclick = listFiles;
    root.querySelector('#hf-token-save').onclick = saveToken;
    root.querySelector('#browser-address').onkeydown = (event) => {
      if (event.key === 'Enter') navigate(event.target.value);
    };
    let saved = null;
    try { saved = JSON.parse(localStorage.getItem(stateKey) || 'null'); } catch {}
    for (const item of (Array.isArray(saved?.tabs) ? saved.tabs : []).slice(0, 12)) {
      if (item && typeof item.url === 'string') addTab(item.url, String(item.title || ''));
    }
    if (!tabs.length) addTab(home);
    else choose(tabs[Math.max(0, Math.min(Number(saved.active) || 0, tabs.length - 1))].id);
  }

  async function api(path, body) {
    const response = await fetch(path, body ? { method: 'POST',
      headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : undefined);
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || response.statusText);
    return data;
  }
  function size(bytes) { return `${(bytes / (1024 * 1024)).toFixed(1)} MB`; }
  async function saveToken() {
    try {
      await api('/api/hf/token', { token: root.querySelector('#hf-token').value });
      root.querySelector('#hf-token').value = '';
      root.querySelector('#browser-status').textContent = 'Hugging Face token saved to .env';
    } catch (error) { root.querySelector('#browser-status').textContent = error.message; }
  }
  async function listFiles() {
    const repo = root.querySelector('#hf-repo').value.trim();
    const type = root.querySelector('#hf-type').value;
    const container = root.querySelector('#hf-files');
    container.textContent = 'Loading repository files…';
    try {
      const data = await api(`/api/hf/repo?repo=${encodeURIComponent(repo)}&type=${type}`);
      container.replaceChildren();
      for (const file of data.files) {
        const row = document.createElement('div');
        row.className = 'hf-file';
        const label = document.createElement('span');
        label.textContent = file.path;
        label.title = file.path;
        const bytes = document.createElement('small');
        bytes.textContent = size(file.size);
        const button = document.createElement('button');
        button.type = 'button';
        button.textContent = 'Download';
        button.onclick = async () => {
          try {
            const destination = root.querySelector('#hf-destination').value.trim();
            await api('/api/hf/download', { repo, type, file: file.path, destination });
            refreshJobs();
          } catch (error) { root.querySelector('#browser-status').textContent = error.message; }
        };
        row.append(label, bytes, button);
        container.append(row);
      }
      root.querySelector('#browser-status').textContent = `${data.files.length} files · ${size(data.total_bytes)} total`;
    } catch (error) { container.textContent = error.message; }
  }
  async function refreshJobs() {
    if (root.querySelector('#browser-download-panel')?.hidden) return;
    try {
      const data = await api('/api/hf/jobs');
      const container = root.querySelector('#hf-jobs');
      container.replaceChildren();
      for (const job of data.jobs) {
        const row = document.createElement('div');
        row.className = 'hf-file';
        const label = document.createElement('span');
        label.textContent = `${job.file} · ${job.status}${job.error ? ': ' + job.error : ''}`;
        const bytes = document.createElement('small');
        const percent = job.total ? Math.min(100, Math.round(100 * job.completed / job.total)) : 0;
        bytes.textContent = `${size(job.completed)} / ${size(job.total)} · ${percent}%`;
        const location = document.createElement('small');
        location.textContent = job.destination || job.path || '';
        location.title = location.textContent;
        row.append(label, bytes, location);
        if (job.status === 'downloading' || job.status === 'cancelling') {
          const cancel = document.createElement('button');
          cancel.textContent = 'Cancel';
          cancel.disabled = job.status === 'cancelling';
          cancel.onclick = () => api('/api/hf/cancel', { id: job.id }).then(refreshJobs);
          row.append(cancel);
        }
        container.append(row);
      }
    } catch (error) { root.querySelector('#browser-status').textContent = error.message; }
  }
  setInterval(refreshJobs, 700);
  window.atlasBrowser = { show };
})();
