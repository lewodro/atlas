/* Browser tabs are real Electron webviews. The ordinary web UI explains why
   remote pages cannot be embedded when Atlas is opened in a regular browser. */
(() => {
  const root = document.querySelector('#browser-root');
  const tabs = [];
  let active = null;
  let nextId = 1;
  const desktop = /Electron/.test(navigator.userAgent);
  const home = 'https://huggingface.co/';

  function urlFromInput(value) {
    const raw = value.trim();
    const url = new URL(/^https?:\/\//i.test(raw) ? raw : `https://${raw}`);
    if (url.protocol !== 'https:') throw new Error('Only HTTPS websites can open here');
    return url.href;
  }
  function selected() { return tabs.find((tab) => tab.id === active); }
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
    root.querySelector('#browser-back').disabled = !tab?.view?.canGoBack();
    root.querySelector('#browser-forward').disabled = !tab?.view?.canGoForward();
    for (const item of tabs) item.view.hidden = item.id !== active;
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
  function addTab(raw = home) {
    let url;
    try { url = urlFromInput(raw); }
    catch (error) { root.querySelector('#browser-status').textContent = error.message; return; }
    const view = document.createElement('webview');
    view.setAttribute('partition', 'persist:atlas-browser');
    view.setAttribute('src', url);
    view.className = 'browser-webview';
    const tab = { id: nextId++, url, title: new URL(url).hostname, view };
    const sync = () => { tab.url = view.getURL() || tab.url; update(); };
    view.addEventListener('did-navigate', sync);
    view.addEventListener('did-navigate-in-page', sync);
    view.addEventListener('page-title-updated', (event) => {
      tab.title = event.title.slice(0, 34); update();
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
      <button type="button" id="browser-hf">Hugging Face</button></div>
      <div id="browser-status" class="browser-status"></div><div id="browser-pages" class="browser-pages"></div>`;
    root.querySelector('#browser-new').onclick = () => addTab(home);
    root.querySelector('#browser-back').onclick = () => selected()?.view.goBack();
    root.querySelector('#browser-forward').onclick = () => selected()?.view.goForward();
    root.querySelector('#browser-refresh').onclick = () => selected()?.view.reload();
    root.querySelector('#browser-go').onclick = () => navigate(root.querySelector('#browser-address').value);
    root.querySelector('#browser-hf').onclick = () => addTab(home);
    root.querySelector('#browser-address').onkeydown = (event) => {
      if (event.key === 'Enter') navigate(event.target.value);
    };
    addTab(home);
  }
  window.atlasBrowser = { show };
})();
