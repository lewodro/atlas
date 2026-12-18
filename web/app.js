/* Atlas UI — vanilla JS. No build step, no framework, no fake data. */

const $ = (s) => document.querySelector(s);
const icon = (id) => `<svg><use href="#i-${id}"/></svg>`;

const saved = (key, fallback) => {
  try { return localStorage.getItem(`atlas.${key}`) ?? fallback; } catch { return fallback; }
};
const rememberLocal = (key, value) => {
  try { localStorage.setItem(`atlas.${key}`, String(value)); } catch { /* private mode */ }
};

const state = {
  sessions: [],
  current: null,
  mode: "agent",
  modes: [],
  models: [],
  runtimes: [],
  defaultModel: "",
  baseUrl: "",
  modelChoice: "",
  profileId: "default",
  profileName: "Personal",
  sending: false,
  controller: null,
  filter: "",
  selecting: false,
  selected: new Set(),
  memories: [],
  categories: [],
  view: "chat",
  stats: null,
  theme: "atlas",
  accent: "",
  usageOpen: false,
  usagePos: "right",
  tools: [],
  skills: [],
  artifacts: [],
  workspace: null,
  toolActivity: [],
  workspaces: [],
  activeWorkspace: null,
  explorerRoot: "",
  editorFile: null,
};

/* lifecycle lease (the server stops itself when the last tab closes) */
let lease = null;
function heartbeat() {
  fetch("/api/lifecycle", { method: "POST", keepalive: true }).catch(() => {});
}
function startLease() {
  if (lease) clearInterval(lease);
  heartbeat();
  lease = setInterval(heartbeat, 3000);
}
window.addEventListener("pagehide", () => {
  if (lease) { clearInterval(lease); lease = null; }
  navigator.sendBeacon("/api/lifecycle/close", new Blob(["{}"], { type: "application/json" }));
});
window.addEventListener("pageshow", (e) => { if (e.persisted) startLease(); });

/* ---------------------------------------------------------------- utils */

const esc = (s) => String(s ?? "").replace(/[&<>"]/g,
  (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

function md(text) {
  return esc(text).split(/```/).map((part, i) => {
    if (i % 2) return `<pre><code>${part.replace(/^[a-z]*\n/, "")}</code></pre>`;
    return part
      .replace(/`([^`\n]+)`/g, "<code>$1</code>")
      .replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>");
  }).join("");
}

function ago(iso) {
  const then = new Date(String(iso).replace(" ", "T") + "Z").getTime();
  const mins = Math.max(0, Math.round((Date.now() - then) / 60000));
  if (mins < 1) return "now";
  if (mins < 60) return `${mins}m`;
  if (mins < 1440) return `${Math.round(mins / 60)}h`;
  return `${Math.round(mins / 1440)}d`;
}

function friendlyModel(id) {
  if (!id) return "Default model";
  let name = id.split("/").pop().replace(/[-_:]/g, " ");
  name = name.replace(/(\d+(?:\.\d+)?)b\b/gi, "$1B");
  return name.replace(/\s+/g, " ").trim().replace(/\b\w/g, (c) => c.toUpperCase());
}

async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || res.statusText);
  return data;
}

/* ----------------------------------------------------- custom dropdown */

function makeSelect(root, config = {}) {
  const trigger = root.querySelector(".select-trigger");
  const valueEl = root.querySelector(".select-value");
  const menu = root.querySelector(".select-menu");
  let options = [];
  let value = config.value ?? "";

  function labelFor(v) {
    return options.find((o) => o.value === v)?.label || config.placeholder || "Select";
  }

  function paint() {
    menu.innerHTML = options.map((o, i) => `
      <button type="button" role="option" aria-selected="${o.value === value}"
              class="select-option ${o.value === value ? "selected" : ""}" data-i="${i}">
        <span class="tick">${icon("check")}</span>
        <span class="o-label">${esc(o.label)}</span>
        ${o.meta ? `<span class="o-meta">${esc(o.meta)}</span>` : ""}
      </button>`).join("");
    menu.querySelectorAll(".select-option").forEach((item) => {
      item.onclick = () => choose(options[Number(item.dataset.i)].value);
    });
  }

  function open() {
    paint();
    menu.hidden = false;
    trigger.setAttribute("aria-expanded", "true");
    (menu.querySelector(".selected") || menu.querySelector(".select-option"))?.focus();
  }
  function close() {
    menu.hidden = true;
    trigger.setAttribute("aria-expanded", "false");
  }
  function choose(next) {
    value = next;
    valueEl.textContent = labelFor(next);
    close();
    trigger.focus();
    paint();
    config.onChange?.(next);
  }

  trigger.onclick = () => (menu.hidden ? open() : close());
  trigger.onkeydown = (e) => {
    if (e.key === "ArrowDown" || e.key === "Enter" || e.key === " ") {
      e.preventDefault(); open();
    }
  };
  menu.onkeydown = (e) => {
    const items = [...menu.querySelectorAll(".select-option")];
    const at = items.indexOf(document.activeElement);
    if (e.key === "ArrowDown") { e.preventDefault(); items[(at + 1) % items.length]?.focus(); }
    else if (e.key === "ArrowUp") { e.preventDefault(); items[(at - 1 + items.length) % items.length]?.focus(); }
    else if (e.key === "Escape") { e.preventDefault(); close(); trigger.focus(); }
  };
  document.addEventListener("click", (e) => {
    if (!root.contains(e.target)) close();
  });

  return {
    setOptions(list, keep = true) {
      options = list;
      if (!keep || !options.some((o) => o.value === value)) value = list[0]?.value ?? "";
      valueEl.textContent = labelFor(value);
      paint();
    },
    setValue(next) { value = next; valueEl.textContent = labelFor(next); paint(); },
    get value() { return value; },
    open,
    close,
  };
}

/* ---------------------------------------------------------- navigation */

const selects = {};

function setView(name) {
  state.view = name;
  $("#chat-view").hidden = name !== "chat";
  $("#workspace-view").hidden = name === "chat";
  document.body.dataset.view = name;

  document.querySelectorAll(".primary-nav .nav-item").forEach((item) => {
    item.classList.toggle("active", item.dataset.view === name);
  });

  const titles = {
    files: ["Files", "Browse and edit files in the selected workspace."],
    browser: ["Browser", "Browse HTTPS sites in the desktop app."],
    training: ["Training", "Local model evaluation and adapter runs."],
    tools: ["Tools", "Capabilities available to Atlas on this machine."],
    skills: ["Skills", "Instruction workflows Atlas loads only when needed."],
    artifacts: ["Artifacts", "Files and outputs Atlas creates or works on."],
    memory: ["Memory", "What Atlas remembers about you, in plain language."],
    usage: ["Usage", "What Atlas has actually done on this machine."],
  };
  if (titles[name]) {
    $("#workspace-title").textContent = titles[name][0];
    $("#workspace-subtitle").textContent = titles[name][1];
  }
  $("#workspace-body").hidden = name === "browser";
  $("#browser-root").hidden = name !== "browser";
  if (name === "browser") window.atlasBrowser?.show();
  $("#view-path-name").textContent = name;
  $("#view-status").textContent = viewStatus(name);
  $("#memory-controls").hidden = name !== "memory";
  $("#workspace-actions").innerHTML = name === "memory"
    ? `<button class="text-btn" id="mem-export">${icon("download")} Export</button>` : "";
  if (name === "memory") $("#mem-export").onclick = exportMemories;

  if (name === "tools") renderTools();
  if (name === "files") renderFiles();
  if (name === "skills") renderSkills();
  if (name === "artifacts") renderArtifacts();
  if (name === "memory") refreshMemories();
  if (name === "usage") renderUsage();
  if (name === "training") renderTraining();
  $("#sidebar").classList.remove("open");
}

function viewStatus(name) {
  if (name === "tools") {
    const n = state.tools.filter((t) => t.available).length;
    return `${n}/${state.tools.length} available`;
  }
  if (name === "skills") {
    const n = state.skills.filter((s) => s.enabled).length;
    return `${n} installed`;
  }
  if (name === "artifacts") return `${state.artifacts.length} files`;
  if (name === "usage") return "local only";
  if (name === "memory") return `${state.memories.length} facts`;
  return "";
}

$("#view-back").onclick = () => setView("chat");

document.querySelectorAll(".primary-nav .nav-item").forEach((item) => {
  item.onclick = () => setView(item.dataset.view);
});
$("#composer-tools").onclick = () => setView("tools");
$("#settings").onclick = () => openSettings();
$("#header-settings").onclick = () => openSettings();
$("#menu").onclick = () => $("#sidebar").classList.toggle("open");
$("#collapse").onclick = () => {
  if (innerWidth <= 760) $("#sidebar").classList.toggle("open");
  else $("#app").classList.toggle("collapsed");
};

/* ---------------------------------------------------------------- chat */

function visibleSessions() {
  const q = state.filter.toLowerCase();
  return state.sessions.filter((s) =>
    !q || s.title.toLowerCase().includes(q) || s.mode.includes(q));
}

function renderSessions() {
  const box = $("#sessions");
  const list = visibleSessions();

  $("#bulk-bar").hidden = !state.selecting;
  $("#bulk-toggle").classList.toggle("active", state.selecting);
  $("#bulk-toggle").title = state.selecting ? "Exit selection" : "Select chats";
  $("#bulk-toggle").setAttribute("aria-pressed", state.selecting ? "true" : "false");
  $("#bulk-all").checked = list.length > 0 && list.every((s) => state.selected.has(s.id));
  $("#bulk-count").textContent = state.selected.size
    ? `${state.selected.size} selected` : "none selected";
  $("#bulk-delete").disabled = !state.selected.size;

  box.innerHTML = "";
  if (!list.length) {
    box.innerHTML = `<div class="empty-note">No chats${state.filter ? " match your search" : " yet"}.</div>`;
    return;
  }
  for (const s of list) {
    const row = document.createElement("div");
    const picked = state.selected.has(s.id);
    row.className = "chat-row" + (s.id === state.current ? " active" : "")
      + (state.selecting ? " selecting" : "") + (picked ? " picked" : "");
    row.innerHTML = `
      ${state.selecting ? `<input type="checkbox" class="pick" ${picked ? "checked" : ""} tabindex="-1" aria-label="Select ${esc(s.title)}" />` : ""}
      <span class="name">${esc(s.title)}</span>
      <span class="meta">${ago(s.updated)}</span>
      ${state.selecting ? "" : `<button class="kill" title="Delete chat">${icon("close")}</button>`}`;
    row.onclick = (e) => {
      if (e.target.closest(".kill")) return;
      if (state.selecting) {
        if (state.selected.has(s.id)) state.selected.delete(s.id);
        else state.selected.add(s.id);
        renderSessions();
        return;
      }
      openSession(s.id); $("#sidebar").classList.remove("open");
    };
    row.querySelector(".name").ondblclick = () => {
      if (!state.selecting) renameSession(s);
    };
    row.querySelector(".kill")?.addEventListener("click", (e) => {
      e.stopPropagation(); removeSession(s);
    });
    box.appendChild(row);
  }
}

function setSelecting(on) {
  state.selecting = on;
  if (!on) state.selected.clear();
  renderSessions();
}

function welcome() {
  const name = state.profileName.split(" ")[0] || "there";
  return `<div class="welcome">
    <h2>Hello, ${esc(name)}</h2>
    <p>What are we working on?</p>
    <div class="suggestions">
      <button class="suggestion" data-prompt="Help me plan the next step on a project">${icon("folder")}Work on a project</button>
      <button class="suggestion" data-prompt="Quiz me on a topic I am studying">${icon("spark")}Study something</button>
      <button class="suggestion" data-prompt="Inspect the repository I have been working in">${icon("git")}Inspect a repository</button>
      <button class="suggestion" data-prompt="What do you remember about me?">${icon("memory")}Recall my memory</button>
    </div>
  </div>`;
}

function paintWelcome() {
  const box = $("#messages");
  if (box.querySelector(".msg")) return;
  box.innerHTML = welcome();
  box.querySelectorAll(".suggestion").forEach((card) => {
    card.onclick = () => {
      $("#input").value = card.dataset.prompt;
      $("#input").focus();
      $("#input").dispatchEvent(new Event("input"));
    };
  });
}

function bubble(role, text = "") {
  boxlessRemoveWelcome();
  const holder = document.createElement("article");
  holder.className = `msg ${role}`;
  holder.innerHTML = `<div class="who">${role === "user" ? "You" : "Atlas"}</div><div class="body"></div>`;
  holder.querySelector(".body").innerHTML = md(text);
  $("#messages").appendChild(holder);
  scrollDown();
  return { holder, body: holder.querySelector(".body"), text };
}
function boxlessRemoveWelcome() { $("#messages .welcome")?.remove(); }

const TOOL_LABELS = {
  remember: "Saved a memory",
  search_notes: "Searched memories",
  recent_activity: "Checked recent activity",
  forget_memory: "Forgot a memory",
  list_memories: "Listed memories",
  update_memory: "Updated a memory",
};

function toolLine(name, result) {
  const el = document.createElement("details");
  el.className = "tool-call";
  el.innerHTML = `
    <summary><span class="pulse"></span><span>${esc(TOOL_LABELS_EXTRA[name] || TOOL_LABELS[name] || `Used ${name}`)}</span>${icon("chevron")}</summary>
    <pre>${esc(result)}</pre>`;
  $("#messages").appendChild(el);
  scrollDown();
}

const CATEGORY_LABELS = {
  identity: "Identity", education: "Education", preferences: "Preferences",
  learning: "Learning", communication: "Communication", projects: "Projects",
  "last-seat": "Last Seat", atlas: "Atlas", tennis: "Tennis", goals: "Goals",
};

const TOOL_LABELS_EXTRA = {
  web_search: "Searched the web",
  web_fetch: "Fetched a page",
  filesystem: "Used the workspace",
  git_status: "Checked Git status",
  git_diff: "Read the diff",
  git_log: "Read commit history",
  terminal: "Ran a terminal command",
  files: "Managed workspace files",
};
function memoryLine(payload) {
  const el = document.createElement("details");
  el.className = "memory-hint";
  const items = (payload.categories || []).map((c) =>
    `<li>${esc(CATEGORY_LABELS[c] || c)}</li>`).join("");
  el.innerHTML = `<summary>${icon("memory")} Used ${payload.count} ${payload.count === 1 ? "memory" : "memories"}</summary><ul>${items}</ul>`;
  $("#messages").appendChild(el);
  scrollDown();
}

function scrollDown() {
  const box = $("#messages");
  if (box.scrollHeight - box.scrollTop - box.clientHeight < 220 || state.sending) {
    box.scrollTop = box.scrollHeight;
  }
}

async function refreshSessions() {
  state.sessions = (await api("/api/sessions")).sessions;
  const live = new Set(state.sessions.map((s) => s.id));
  for (const id of state.selected) if (!live.has(id)) state.selected.delete(id);
  renderSessions();
  if (state.view === "usage") renderUsage();
  if (state.usageOpen) renderUsagePanel();
}

async function refreshWorkspaces() {
  const data = await api("/api/workspaces");
  state.workspaces = data.workspaces || [];
  state.activeWorkspace = data.active;
  const select = $("#workspace-select");
  select.innerHTML = state.workspaces.map((item) =>
    `<option value="${esc(item.id)}">${esc(item.name)}</option>`).join("");
  select.value = data.active.id;
  return data;
}

$("#workspace-select").onchange = async (event) => {
  try {
    await api("/api/workspaces", { method: "POST", body: JSON.stringify({
      action: "switch", id: event.target.value,
    }) });
    location.reload();
  } catch (err) { alert(err.message); await refreshWorkspaces(); }
};

$("#workspace-open").onclick = () => setView("files");

async function changeWorkspace(action) {
  const path = $("#workspace-path").value.trim();
  if (!path) return;
  const status = $("#files-status");
  status.textContent = `${action === "create" ? "Creating" : "Opening"}…`;
  try {
    await api("/api/workspaces", { method: "POST", body: JSON.stringify({ action, path }) });
    location.reload();
  } catch (err) { status.textContent = err.message; }
}

function renderFiles() {
  const active = state.activeWorkspace;
  $("#workspace-body").innerHTML = `
    <div class="workspace-landing">
      <div class="group-label">Active workspace</div>
      <h3>${esc(active?.name || "No workspace")}</h3>
      <p>${esc(active?.path || "")}</p>
      <div class="pull-row"><input id="workspace-path" placeholder="/path/to/project" spellcheck="false" />
        <button type="button" id="open-folder">Open folder</button>
        <button type="button" id="create-workspace">Create workspace</button></div>
      <p class="status-line" id="files-status"></p>
      <details><summary>Recent workspaces</summary>
      <div class="workspace-recent">${[...state.workspaces].sort((a, b) => b.opened - a.opened).map((item) => `
        <button type="button" data-workspace="${esc(item.id)}" ${item.exists ? "" : "disabled"}>
          ${icon("folder")}<span><b>${esc(item.name)}</b><small>${esc(item.path)}</small></span>
          ${item.active ? "<em>Active</em>" : ""}</button>`).join("")}</div></details>
      <div class="explorer">
        <aside class="explorer-side">
          <div class="explorer-toolbar"><select id="explorer-roots" aria-label="Start folder"></select>
            <button type="button" id="explorer-hidden" title="Show hidden files">···</button></div>
          <div class="explorer-toolbar"><input id="explorer-search" placeholder="Find files…" spellcheck="false" />
            <button type="button" id="explorer-search-go">Find</button></div>
          <div class="explorer-toolbar"><button type="button" id="explorer-new-file">+ File</button>
            <button type="button" id="explorer-new-folder">+ Folder</button></div>
          <p class="explorer-location" id="explorer-location"></p>
          <div id="explorer-tree" class="explorer-tree"></div>
        </aside>
        <section class="explorer-editor">
          <div class="explorer-editor-head"><span id="editor-title">Select a file</span>
            <span class="editor-actions"><button type="button" id="editor-rename" disabled>Rename</button>
            <button type="button" id="editor-delete" disabled>Delete</button>
            <button type="button" id="editor-save" disabled>Save</button></span></div>
          <textarea id="editor-content" spellcheck="false" placeholder="Choose a UTF-8 text file" disabled></textarea>
          <p class="status-line" id="editor-status"></p>
        </section>
      </div>
    </div>`;
  $("#open-folder").onclick = () => changeWorkspace("open");
  $("#create-workspace").onclick = () => changeWorkspace("create");
  $("#workspace-body").querySelectorAll("[data-workspace]").forEach((button) => {
    button.onclick = async () => {
      await api("/api/workspaces", { method: "POST", body: JSON.stringify({
        action: "switch", id: button.dataset.workspace,
      }) });
      location.reload();
    };
  });
  setupExplorer().catch((err) => { $("#files-status").textContent = err.message; });
}

async function setupExplorer() {
  const roots = (await api("/api/explorer/roots")).roots || [];
  const select = $("#explorer-roots");
  const start = state.explorerRoot || state.activeWorkspace?.path || roots[0]?.path || "";
  select.innerHTML = [{ name: "Workspace", path: state.activeWorkspace?.path }, ...roots]
    .filter((row) => row.path).map((row) => `<option value="${esc(row.path)}">${esc(row.name)}</option>`).join("");
  select.value = start;
  if (!select.value) select.insertAdjacentHTML("afterbegin", `<option value="${esc(start)}">${esc(start)}</option>`);
  select.value = start;
  select.onchange = () => openExplorerRoot(select.value);
  $("#explorer-hidden").onclick = () => {
    state.showHidden = !state.showHidden;
    $("#explorer-hidden").classList.toggle("active", state.showHidden);
    openExplorerRoot(state.explorerRoot);
  };
  $("#explorer-search-go").onclick = async () => {
    const result = await api("/api/explorer", { method: "POST", body: JSON.stringify({
      action: "search", path: state.explorerRoot,
      query: $("#explorer-search").value, hidden: !!state.showHidden,
    }) });
    $("#explorer-tree").innerHTML = (result.matches || []).map((path) =>
      `<button type="button" class="explorer-entry" data-found="${esc(path)}">${esc(path)}</button>`).join("")
      || "<p class='status-line'>No matches.</p>";
    $("#explorer-tree").querySelectorAll("[data-found]").forEach((button) => {
      button.onclick = () => openEditor(button.dataset.found);
    });
  };
  $("#explorer-new-file").onclick = () => createExplorerEntry(false);
  $("#explorer-new-folder").onclick = () => createExplorerEntry(true);
  $("#editor-save").onclick = saveEditor;
  $("#editor-rename").onclick = renameEditor;
  $("#editor-delete").onclick = deleteEditor;
  $("#editor-content").oninput = () => { $("#editor-save").disabled = false; };
  $("#editor-content").onkeydown = (event) => {
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "s") {
      event.preventDefault(); saveEditor();
    }
  };
  await openExplorerRoot(start);
}

async function openExplorerRoot(path) {
  state.explorerRoot = path;
  $("#explorer-location").textContent = path;
  const tree = $("#explorer-tree");
  tree.innerHTML = "";
  await loadExplorerFolder(path, tree);
}

async function loadExplorerFolder(path, container) {
  const info = await api(`/api/explorer/list?path=${encodeURIComponent(path)}&hidden=${state.showHidden ? 1 : 0}`);
  container.innerHTML = info.items.map((item) => `
    <div class="explorer-node"><button type="button" class="explorer-entry" data-path="${esc(item.path)}" data-dir="${item.directory}">
      ${icon(item.directory ? "folder" : "file")}<span>${esc(item.name)}</span></button>
      <div class="explorer-children" hidden></div></div>`).join("")
    + (info.truncated ? "<p class='status-line'>Showing first 500 entries.</p>" : "");
  container.querySelectorAll(":scope > .explorer-node").forEach((node) => {
    const button = node.querySelector("button");
    button.onclick = async () => {
      if (button.dataset.dir === "true") {
        const children = node.querySelector(".explorer-children");
        if (!children.hidden) { children.hidden = true; return; }
        children.hidden = false;
        try { await loadExplorerFolder(button.dataset.path, children); }
        catch (err) { children.textContent = err.message; }
      } else await openEditor(button.dataset.path);
    };
  });
}

async function openEditor(path) {
  const info = await api(`/api/explorer/read?path=${encodeURIComponent(path)}`);
  state.editorFile = info;
  $("#editor-title").textContent = info.path;
  $("#editor-content").value = info.content || "";
  $("#editor-content").disabled = !info.editable;
  $("#editor-save").disabled = true;
  $("#editor-rename").disabled = false;
  $("#editor-delete").disabled = false;
  $("#editor-status").textContent = info.editable ? `${info.size} bytes` : info.reason;
}

async function saveEditor() {
  if (!state.editorFile?.editable) return;
  try {
    const saved = await api("/api/explorer", { method: "POST", body: JSON.stringify({
      action: "save", path: state.editorFile.path,
      modified: state.editorFile.modified, content: $("#editor-content").value,
    }) });
    state.editorFile = saved;
    $("#editor-save").disabled = true;
    $("#editor-status").textContent = "Saved";
  } catch (err) { $("#editor-status").textContent = err.message; }
}

async function createExplorerEntry(directory) {
  const name = prompt(directory ? "Folder name" : "File name");
  if (!name || name.includes("/") || name === "." || name === "..") return;
  try {
    await api("/api/explorer", { method: "POST", body: JSON.stringify({
      action: "create", path: `${state.explorerRoot}/${name}`, directory,
    }) });
    await openExplorerRoot(state.explorerRoot);
  } catch (err) { $("#files-status").textContent = err.message; }
}

async function renameEditor() {
  const old = state.editorFile?.path;
  if (!old) return;
  const name = prompt("New name", old.split("/").pop());
  if (!name || name.includes("/")) return;
  try {
    const destination = old.slice(0, old.lastIndexOf("/") + 1) + name;
    await api("/api/explorer", { method: "POST", body: JSON.stringify({
      action: "move", path: old, destination,
    }) });
    await openExplorerRoot(state.explorerRoot);
    await openEditor(destination);
  } catch (err) { $("#editor-status").textContent = err.message; }
}

async function deleteEditor() {
  const path = state.editorFile?.path;
  if (!path || !confirm(`Delete ${path}?`)) return;
  try {
    await api("/api/explorer", { method: "POST", body: JSON.stringify({
      action: "delete", path, confirmation: path.split("/").pop(),
    }) });
    state.editorFile = null;
    $("#editor-title").textContent = "Select a file";
    $("#editor-content").value = "";
    $("#editor-content").disabled = true;
    await openExplorerRoot(state.explorerRoot);
  } catch (err) { $("#editor-status").textContent = err.message; }
}

async function refreshStats() {
  const data = await api("/api/stats");
  state.stats = data;
  state.modes = data.modes || [];
  $("#activity-label").textContent = data.frontier ? "Frontier" : "Local";
  $("#runtime-label").textContent = data.where ? data.where.split(" @ ")[0] : "Local runtime";
  renderUsagePanel();
  if (state.view === "usage") renderUsage();
  return data;
}

async function refreshRuntimes() {
  try {
    state.runtimes = (await api("/api/runtimes")).runtimes || [];
  } catch { state.runtimes = []; }
  if (state.view === "tools") renderTools();
  renderModelOptions();
}

function renderModelOptions() {
  const options = [
    { value: "", label: `Default · ${friendlyModel(state.defaultModel)}`, meta: "profile default" },
    ...state.models.map((m) => {
      const runtime = state.runtimes.find((r) => r.models?.includes(m));
      return { value: m, label: friendlyModel(m), meta: runtime ? `${runtime.name} · local` : "openai compatible" };
    }),
  ];
  selects.model?.setOptions(options);
  selects.model?.setValue(state.modelChoice);
}

async function refreshModels() {
  const info = await api("/api/models");
  state.models = info.models || [];
  state.defaultModel = info.model || "";
  state.baseUrl = info.base_url || "";
  renderModelOptions();
  return info;
}

async function refreshProfiles() {
  const data = await api("/api/profiles");
  state.profiles = data.profiles;
  state.profileId = data.active;
  const active = data.profiles.find((p) => p.id === data.active);
  state.profileName = active?.name || "Personal";
  selects.profile?.setOptions(data.profiles.map((p) => ({
    value: p.id,
    label: p.name,
    meta: p.active ? "active" : `${p.memories} memories`,
  })));
  selects.profile?.setValue(data.active);
  $("#profile-avatar").textContent = (state.profileName[0] || "P").toUpperCase();
}

async function newChat() {
  const { id } = await api("/api/sessions", {
    method: "POST",
    body: JSON.stringify({ mode: state.mode, model: state.modelChoice || undefined }),
  });
  await refreshSessions();
  await openSession(id);
}

async function openSession(id) {
  const { session, messages } = await api(`/api/sessions/${id}`);
  state.current = id;
  state.mode = session.mode;
  state.modelChoice = session.model || "";
  $("#title").textContent = session.title || "New chat";
  selects.model?.setValue(state.modelChoice);

  const box = $("#messages");
  box.innerHTML = "";
  if (messages.length) messages.forEach((m) => bubble(m.role, m.content));
  else paintWelcome();
  renderSessions();
  $("#input").focus();
}

async function renameSession(s) {
  const title = prompt("Rename chat", s.title);
  if (!title || title === s.title) return;
  await api(`/api/sessions/${s.id}`, { method: "PATCH", body: JSON.stringify({ title }) });
  await refreshSessions();
  if (s.id === state.current) $("#title").textContent = title;
}

async function removeSession(s) {
  if (!confirm(`Delete "${s.title}"? This cannot be undone.`)) return;
  try { await api(`/api/sessions/${s.id}`, { method: "DELETE" }); }
  catch (e) { alert(e.message); return; }
  await refreshSessions();
  await refreshStats();
  if (s.id === state.current) {
    state.current = null;
    const handoff = new URLSearchParams(location.search).get("handoff");
  if (handoff && state.sessions.some(s => s.id === handoff)) await openSession(handoff);
  else if (state.sessions.length) await openSession(state.sessions[0].id);
    else await newChat();
  }
}

/* ------------------------------------------------------------- sending */

async function send(text) {
  if (state.sending) return;
  if (!state.current) await newChat();

  state.sending = true;
  $("#stop").hidden = false;
  $("#send").hidden = true;
  bubble("user", text);
  const reply = bubble("assistant", "");
  reply.body.classList.add("caret");

  state.controller = new AbortController();
  try {
    const res = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: state.current, message: text, mode: state.mode }),
      signal: state.controller.signal,
    });
    if (!res.ok || !res.body) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.error || `http ${res.status}`);
    }
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let cut;
      while ((cut = buffer.indexOf("\n\n")) >= 0) {
        const block = buffer.slice(0, cut);
        buffer = buffer.slice(cut + 2);
        handleEvent(block, reply);
      }
    }
  } catch (err) {
    if (err.name !== "AbortError") {
      reply.body.innerHTML = `<span style="color:var(--danger)">${esc(err.message)}</span>`;
    }
  } finally {
    reply.body.classList.remove("caret");
    state.sending = false;
    state.controller = null;
    $("#stop").hidden = true;
    $("#send").hidden = false;
    await refreshSessions();
    await refreshStats();
  }
}

function parseEvent(block) {
  let name = "message", data = "";
  for (const line of block.split("\n")) {
    if (line.startsWith("event:")) name = line.slice(6).trim();
    else if (line.startsWith("data:")) data += line.slice(5).trim();
  }
  if (!data) return null;
  try { return { name, data: JSON.parse(data) }; } catch { return null; }
}

function skillLine(name) {
  const el = document.createElement("div");
  el.className = "tool tool-note";
  // Loading instructions is not the same as performing research.
  el.innerHTML = `${icon("spark")} Loaded <b>${esc(name)}</b> instructions`;
  $("#messages").appendChild(el);
  scrollDown();
}

function researchLine(payload) {
  const el = document.createElement("div");
  el.className = "tool tool-note";
  let text = "";
  if (payload.stage === "search") {
    text = `Searching: ${payload.query || ""}${payload.count != null ? ` · ${payload.count} results` : ""}`;
  } else if (payload.stage === "inspect") {
    text = `Inspecting: ${payload.url || ""}${payload.passages != null ? ` · ${payload.passages} passages` : ""}`;
  } else if (payload.stage === "evaluate") {
    text = `Evidence: ${payload.evidence || 0} source${payload.evidence === 1 ? "" : "s"} · ${payload.complete ? "sufficient" : `missing ${payload.missing || "detail"}`}`;
  } else if (payload.stage === "reformulate") {
    text = `Reformulating search${payload.missing ? `: ${payload.missing}` : ""}`;
  } else if (payload.stage === "stop") {
    text = `Research stopped: ${payload.reason || "budget reached"}`;
  } else if (payload.searches) {
    text = `Searched web ${payload.searches}×`;
    if (payload.fetches) text += ` · fetched ${payload.fetches} source${payload.fetches === 1 ? "" : "s"}`;
  }
  el.innerHTML = `${icon("spark")} ${esc(text || "Researching…")}`;
  $("#messages").appendChild(el);
  scrollDown();
}

function goalLine(payload) {
  let el = document.querySelector(".goal-line");
  if (!el) {
    el = document.createElement("div");
    el.className = "goal-line";
    $("#messages").appendChild(el);
  }
  const label = payload.status === "done" ? "GOAL COMPLETE"
    : payload.step ? `step: ${payload.step}` : "goal set";
  el.innerHTML = `${icon("spark")} <b>${esc(payload.text)}</b> · ${esc(label)}`;
  scrollDown();
}

function permissionLine(payload) {
  const el = document.createElement("div");
  el.className = "permission-card";
  el.innerHTML = `
    <div><b>${esc(payload.tool)}</b> wants permission</div>
    <code>${esc(payload.preview || "")}</code>
    <div class="permission-actions">
      <button type="button" data-allow="true">Allow</button>
      <button type="button" data-allow="false">Deny</button>
    </div>`;
  el.querySelectorAll("button").forEach((button) => {
    button.onclick = async () => {
      await api("/api/tools/permission", {
        method: "POST",
        body: JSON.stringify({ token: payload.token, allow: button.dataset.allow === "true" }),
      });
      el.remove();
    };
  });
  $("#messages").appendChild(el);
  scrollDown();
}

function handleEvent(block, reply) {
  const event = parseEvent(block);
  if (!event) return;
  const { name, data } = event;
  if (name === "delta") {
    reply.text += data.text;
    reply.body.innerHTML = md(reply.text);
    scrollDown();
  } else if (name === "replace") {
    // A blocked memory-only answer or a repaired tool call supersedes the
    // partial text already streamed into the bubble.
    reply.text = data.text;
    reply.body.innerHTML = md(reply.text);
    scrollDown();
  } else if (name === "research") {
    researchLine(data);
  } else if (name === "tool") {
    toolLine(data.name, data.result);
  } else if (name === "memory") {
    memoryLine(data);
  } else if (name === "error") {
    reply.body.innerHTML = `<span style="color:var(--danger)">${esc(data.message)}</span>`;
  } else if (name === "skill") {
    skillLine(data.name);
  } else if (name === "goal") {
    goalLine(data);
  } else if (name === "artifact") {
    const card = document.createElement("div");
    card.innerHTML = artifactCard(data);
    const holder = card.firstElementChild;
    holder.onclick = () => { setView("artifacts"); renderArtifactPreview(data); };
    $("#messages").appendChild(holder);
    scrollDown();
  } else if (name === "permission") {
    permissionLine(data);
  } else if (name === "done") {
    reply.text = data.text;
    reply.body.innerHTML = md(data.text);
    if ($("#title").textContent === "New chat") $("#title").textContent = data.text.slice(0, 54);
  }
}

/* ------------------------------------------------------------- memory */

const GROUPS = {
  "About you": ["identity", "education"],
  "Preferences": ["preferences", "communication", "learning"],
  "Projects": ["projects", "last-seat", "atlas", "games-renderer", "audio"],
  "Goals": ["goals", "ambitions", "decisions"],
  "Environment": ["temporary", "health", "programming", "dev-interests", "tennis", "tennis-goals", "memory-rules"],
};

async function refreshMemories() {
  const filter = selects.memCategory?.value || "";
  const data = await api("/api/memories" + (filter ? `?category=${encodeURIComponent(filter)}` : ""));
  state.memories = data.memories;
  state.categories = data.categories;
  selects.memCategory?.setOptions([
    { value: "", label: "All categories" },
    ...data.categories.map((c) => ({ value: c, label: c })),
  ]);
  selects.memCategory?.setValue(filter);
  selects.memAddCategory?.setOptions(data.categories.map((c) => ({ value: c, label: c })));
  selects.memAddCategory?.setValue("temporary");
  renderMemoryGroups();
  $("#view-status").textContent = viewStatus(state.view);
}

function renderMemoryGroups() {
  const q = ($("#mem-filter")?.value || "").toLowerCase();
  const items = state.memories.filter((m) => !q || m.content.toLowerCase().includes(q));
  const grouped = new Map();
  items.forEach((m) => {
    const section = Object.keys(GROUPS).find((key) => GROUPS[key].includes(m.category)) || "Other";
    if (!grouped.has(section)) grouped.set(section, []);
    grouped.get(section).push(m);
  });
  const host = $("#workspace-body");
  if (!items.length) {
    host.innerHTML = `<div class="empty-state">${icon("memory")}<strong>No memories here yet</strong><span>Tell Atlas something durable and it will appear here in plain language.</span></div>`;
    return;
  }
  host.innerHTML = `<div class="memory-groups">${[...grouped].map(([section, rows]) => `
    <section class="memory-group">
      <h3>${esc(section)}</h3>
      ${rows.map((m) => `<div class="memory-item">
        <span class="text">${esc(m.content)}</span>
        <time>${esc((m.updated || "").slice(0, 10))}</time>
        <button data-id="${m.id}" title="Forget">${icon("close")}</button>
      </div>`).join("")}
    </section>`).join("")}</div>`;

  host.querySelectorAll(".memory-item button").forEach((button) => {
    button.onclick = async () => {
      if (!confirm("Forget this memory?")) return;
      await api(`/api/memories/${button.dataset.id}`, { method: "DELETE" });
      await refreshMemories();
      await refreshStats();
    };
  });
}

async function exportMemories() {
  const data = await api("/api/memories/export");
  const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = `atlas-memories-${state.profileId}.json`;
  link.click();
}

/* --------------------------------------------------------------- tools */

const CATEGORY_ICON = {
  web: "globe", filesystem: "folder", git: "git", terminal: "terminal",
  skills: "spark", memory: "memory", general: "plug", image: "image", github: "git", mcp: "plug",
};

async function refreshTools() {
  try {
    state.tools = (await api("/api/tools")).tools || [];
  } catch { state.tools = []; }
  try {
    state.workspace = await api("/api/workspace");
  } catch { state.workspace = null; }
  try {
    state.toolActivity = (await api("/api/tools/activity")).activity || [];
  } catch { state.toolActivity = []; }
  if (state.view === "tools") renderTools();
  if (state.view === "usage") renderUsage();
  $("#view-status").textContent = viewStatus(state.view);
}

async function configureTool(name) {
  if (name === "files") {
    const current = state.workspace?.root || "";
    const path = prompt("Workspace folder Atlas may read and edit", current);
    if (!path) return;
    try {
      await api("/api/tools/config", {
        method: "POST", body: JSON.stringify({ workspace: path }),
      });
      await refreshTools();
    } catch (err) { alert(err.message); }
    return;
  }
  openSettings().then(() => selectSettingsTab("tools"));
}

function toolCard(t) {
  const configurable = ["files", "web_search", "web_fetch"].includes(t.id);
  return `<article class="card">
    <div class="card-head">${icon(CATEGORY_ICON[t.category] || "plug")}<h3>${esc(t.id)}</h3></div>
    <p>${esc(t.description)}</p>
    <span class="pill ${t.available ? "" : "quiet"}">${t.available ? "Available" : "Not configured"}</span>
    <span class="pill quiet">${esc(t.permission)}</span>
    <div class="card-foot"><button class="text-btn" data-run-tool="${esc(t.id)}" ${t.available ? "" : "disabled"}>Run</button>
      <button class="text-btn" data-configure="${esc(t.id)}">
      ${configurable ? "Configure" : "Permissions"}</button></div>
  </article>`;
}

const TOOL_GROUPS = {
  git: "Git", github: "GitHub", web: "Web and research", terminal: "Terminal",
  files: "Files", filesystem: "Files", skills: "Skills", media: "Images", study: "Study",
  mcp: "MCP servers", memory: "Memory", custom: "Custom", shared: "Shared drive",
  general: "Other tools",
};

function groupedTools() {
  const groups = new Map();
  for (const tool of state.tools) {
    const category = tool.provider === "mcp" ? "mcp" : tool.category || "general";
    if (!groups.has(category)) groups.set(category, []);
    groups.get(category).push(tool);
  }
  return [...groups].sort(([a], [b]) => (TOOL_GROUPS[a] || a).localeCompare(TOOL_GROUPS[b] || b));
}

function renderTools() {
  $("#tools-badge").textContent = String(state.tools.filter((t) => t.available).length);
  const ws = state.workspace || {};
  $("#workspace-body").innerHTML = `
    <div class="group-label">Available on this machine</div>
    ${groupedTools().map(([category, tools]) => `<details class="tool-group" ${category === "git" || category === "files" ? "open" : ""}>
      <summary><span>${esc(TOOL_GROUPS[category] || category)}</span><small>${tools.filter((tool) => tool.available).length}/${tools.length} available</small></summary>
      <div class="card-grid">${tools.map(toolCard).join("")}</div></details>`).join("")}
    <div class="group-label">Workspace</div>
    <div class="card">
      <div class="card-head">${icon("folder")}<h3>${esc(ws.repo || (ws.configured ? "Folder workspace" : "No workspace"))}</h3></div>
      <p>${esc(ws.root || ws.error || "Configure a workspace to enable filesystem and Git tools.")}</p>
      <span class="pill ${ws.is_git ? "" : "quiet"}">${ws.is_git
        ? `${esc(ws.branch || "detached")} · ${ws.dirty ? "dirty" : "clean"} · ${ws.changed} changed`
        : "not a Git repository"}</span>
    </div>
    `;

  $("#workspace-body").querySelectorAll("[data-configure]").forEach((button) => {
    if (button.dataset.configure) button.onclick = () => configureTool(button.dataset.configure);
  });
  $("#workspace-body").querySelectorAll("[data-run-tool]").forEach((button) => {
    button.onclick = () => {
      const tool = state.tools.find((row) => row.id === button.dataset.runTool);
      if (!tool) return;
      $("#tool-run-name").textContent = tool.id;
      $("#tool-run-args").value = JSON.stringify(
        Object.fromEntries(Object.keys(tool.schema?.properties || {}).map((key) => [key, ""])), null, 2);
      $("#tool-run-result").textContent = "";
      $("#tool-run-dialog").showModal();
    };
  });
}

$("#tool-run-close").onclick = () => $("#tool-run-dialog").close();
$("#tool-run-submit").onclick = async () => {
  const result = $("#tool-run-result");
  result.textContent = "Running…";
  try {
    const args = JSON.parse($("#tool-run-args").value);
    const response = await api("/api/tools/run", { method: "POST", body: JSON.stringify({
      id: $("#tool-run-name").textContent, args,
    }) });
    result.textContent = response.ok ? String(response.data || "Done") : String(response.error || "Tool failed");
    refreshTools();
  } catch (err) { result.textContent = err.message; }
};

/* -------------------------------------------------------------- skills */

async function refreshSkills() {
  try {
    state.skills = (await api("/api/skills")).skills || [];
  } catch { state.skills = []; }
  if (state.view === "skills") renderSkills();
  $("#view-status").textContent = viewStatus(state.view);
}

function renderSkills() {
  $("#workspace-body").innerHTML = state.skills.length ? `
    <div class="card-grid">${state.skills.map((s) => `
      <article class="card">
        <div class="card-head">${icon("spark")}<h3>${esc(s.name)}</h3></div>
        <p>${esc(s.description)}</p>
        <div class="settings-list">${s.tags.map((tag) => `<span>${esc(tag)}</span>`).join("")}</div>
        <div class="card-foot"><button class="text-btn" data-skill="${esc(s.id)}">View instructions</button></div>
      </article>`).join("")}</div>` : `
    <div class="empty-state">${icon("spark")}<strong>No skills installed</strong><span>Add skills in skills/&lt;id&gt;/SKILL.md.</span></div>`;

  $("#workspace-body").querySelectorAll("[data-skill]").forEach((button) => {
    button.onclick = async () => {
      const data = await api(`/api/skills/${encodeURIComponent(button.dataset.skill)}`);
      const skill = data.skill;
      $("#workspace-body").innerHTML = `<article class="card">
        <div class="card-head">${icon("spark")}<h3>${esc(skill.name)}</h3></div>
        <p>${esc(skill.description)}</p>
        <div class="settings-list">${(skill.tools || []).map((t) => `<span class="on">${esc(t)}</span>`).join("")}</div>
        <pre class="skill-body">${esc(skill.body)}</pre>
        <div class="card-foot"><button class="text-btn" id="skill-back">Back</button></div>
      </article>`;
      $("#skill-back").onclick = renderSkills;
    };
  });
}

/* ----------------------------------------------------------- artifacts */

function artifactIcon(kind) {
  if (kind === "image") return "image";
  if (["code", "markdown", "text", "json", "patch"].includes(kind)) return "code";
  return "file";
}

function artifactCard(a) {
  return `<div class="artifact-card">${icon(artifactIcon(a.kind))}
    <span class="a-name">${esc(a.title || a.name)}</span>
    <span class="pill">${esc(a.kind || a.type)}</span>
    <button class="text-btn" data-artifact="${esc(a.id)}">Open</button></div>`;
}

async function refreshArtifacts() {
  try {
    state.artifacts = (await api("/api/artifacts")).artifacts || [];
  } catch { state.artifacts = []; }
  if (state.view === "artifacts") renderArtifacts();
  $("#view-status").textContent = viewStatus(state.view);
}

function renderArtifactList(items) {
  $("#workspace-body").innerHTML = `<div class="artifact-list">${items.map((a) => `
    <div class="artifact-row" data-artifact="${esc(a.id)}">
      ${icon(artifactIcon(a.kind))}
      <span class="a-name">${esc(a.title)}</span>
      <span class="a-meta">${esc(a.kind)}</span>
      <span class="a-meta">${new Date(a.created * 1000).toLocaleDateString()}</span>
    </div>`).join("")}</div>`;
  $("#workspace-body").querySelectorAll("[data-artifact]").forEach((row) => {
    row.onclick = () => {
      const item = items.find((a) => a.id === row.dataset.artifact);
      if (item) renderArtifactPreview(item);
    };
  });
}

function renderArtifactPreview(a) {
  const media = a.kind === "image" && a.path
    ? `<img class="artifact-image" src="/api/artifacts/${encodeURIComponent(a.id)}/content" alt="${esc(a.title)}" />`
    : `<pre>${esc(a.preview || "(no text preview)")}</pre>`;
  $("#workspace-body").innerHTML = `<div class="artifact-preview">
    <div class="card-head">${icon(artifactIcon(a.kind))}<h3>${esc(a.title)}</h3></div>
    <p class="unavailable">${esc(a.kind)} · ${esc(a.path || "stored locally")}</p>
    ${media}
    <div class="card-foot"><button class="text-btn" id="artifact-back">Back</button></div>
  </div>`;
  $("#artifact-back").onclick = renderArtifacts;
}

function renderArtifacts() {
  if (!state.artifacts.length) {
    $("#workspace-body").innerHTML = `<div class="empty-state">${icon("artifacts")}
      <strong>No artifacts yet</strong>
      <span>Files Atlas creates or works on will appear here with a preview.</span>
    </div>`;
    return;
  }
  renderArtifactList(state.artifacts);
}

/* ------------------------------------------------------- theme + usage */

const THEMES = [
  { id: "atlas", label: "Atlas", note: "near-black · cyan" },
  { id: "midnight", label: "Midnight", note: "pitch black · deep blue" },
  { id: "mono", label: "Mono", note: "black · white/gray" },
  { id: "forest", label: "Forest", note: "black · muted green" },
  { id: "graphite", label: "Graphite", note: "pure black · white" },
  { id: "funky", label: "Funky", note: "near-black · soft violet" },
  { id: "amber", label: "Amber", note: "warm black · terminal amber" },
  { id: "ice", label: "Ice", note: "cold slate · pale cyan" },
  { id: "rose", label: "Rose", note: "dark plum · soft pink" },
];

const ACCENTS = [
  { label: "Cyan", value: "#22d3a6" },
  { label: "Blue", value: "#5b8cff" },
  { label: "Green", value: "#5fbf87" },
  { label: "White", value: "#e8e8e8" },
  { label: "Violet", value: "#b18cff" },
];

function paintThemeChoices() {
  $("#theme-choices").innerHTML = THEMES.map((t) => `
    <button type="button" class="theme-card ${t.id === state.theme ? "active" : ""}" data-theme="${t.id}">
      <span class="preview"></span><span><b>${esc(t.label)}</b><br><small>${esc(t.note)}</small></span>
    </button>`).join("");
  $("#theme-choices").querySelectorAll("button").forEach((button) => {
    button.onclick = () => applyTheme(button.dataset.theme, "");
  });

  $("#accent-choices").innerHTML = ACCENTS.map((a) => `
    <button type="button" class="accent-dot ${a.value === state.accent ? "active" : ""}"
            data-accent="${a.value}" style="--dot:${a.value}"><i></i>${esc(a.label)}</button>`).join("");
  $("#accent-choices").querySelectorAll("button").forEach((button) => {
    button.onclick = () => applyTheme(state.theme, button.dataset.accent);
  });
}

function applyTheme(id, accent = "") {
  state.theme = id;
  state.accent = accent;
  document.documentElement.dataset.theme = id;
  if (accent) document.documentElement.style.setProperty("--accent", accent);
  else document.documentElement.style.removeProperty("--accent");
  rememberLocal("theme", id);
  rememberLocal("accent", accent);
  selects.theme?.setValue(id);
  paintThemeChoices();
}

/* usage is derived only from real API data */
const BLOCKS = "▁▂▃▄▅▆▇█";
function sparkline(values) {
  const peak = Math.max(1, ...values);
  return values.map((v) => BLOCKS[Math.round((v / peak) * (BLOCKS.length - 1))]).join("");
}
function miniRow(label, count, peak) {
  const width = 11;
  const filled = Math.round((count / Math.max(1, peak)) * width);
  return `<div class="mini-row"><span class="label">${esc(label)}</span>
    <span class="track"><b>${"█".repeat(filled)}</b>${"░".repeat(width - filled)}</span>
    <span class="count">${count}</span></div>`;
}

async function usageFacts() {
  const stats = state.stats || await api("/api/stats");
  const sessions = state.sessions.length ? state.sessions : (await api("/api/sessions")).sessions;
  const memories = state.memories.length ? state.memories : (await api("/api/memories")).memories;
  return { stats, sessions, memories };
}

function usageSummary(facts) {
  const { stats, sessions, memories } = facts;
  return [
    ["Model", friendlyModel(stats.model || state.defaultModel)],
    ["Runtime", stats.where || "not detected"],
    ["Chats", String(sessions.length)],
    ["Turns", String(stats.turns ?? "—")],
    ["Memories", String(memories.length)],
  ];
}

function toolActivityRows() {
  const rows = state.toolActivity || [];
  if (!rows.length) return '<p class="unavailable">no tool calls recorded yet</p>';
  const counts = {};
  let failed = 0;
  rows.forEach((r) => {
    counts[r.tool] = (counts[r.tool] || 0) + 1;
    if (!r.ok) failed += 1;
  });
  const peak = Math.max(1, ...Object.values(counts));
  return Object.entries(counts).sort((a, b) => b[1] - a[1])
    .map(([name, n]) => miniRow(name, n, peak)).join("")
    + `<p class="unavailable">${rows.length} calls · ${failed} failed · durations recorded</p>`;
}

async function renderUsage() {
  const facts = await usageFacts();
  const { sessions, memories } = facts;

  const days = Array(7).fill(0);
  sessions.forEach((row) => {
    const then = new Date(String(row.updated).replace(" ", "T") + "Z").getTime();
    const index = 6 - Math.floor((Date.now() - then) / 86400000);
    if (index >= 0 && index < 7) days[index] += 1;
  });

  const byModel = {};
  sessions.forEach((row) => {
    const key = row.model || state.defaultModel || "default";
    byModel[key] = (byModel[key] || 0) + 1;
  });
  const byCategory = {};
  memories.forEach((row) => {
    byCategory[row.category] = (byCategory[row.category] || 0) + 1;
  });

  const modelPeak = Math.max(1, ...Object.values(byModel));
  const catPeak = Math.max(1, ...Object.values(byCategory));

  $("#workspace-body").innerHTML = `
    <div class="usage-grid">
      <section class="usage-card">
        <h3>At a glance</h3>
        ${usageSummary(facts).map(([k, v]) => `<div class="up-row"><span>${esc(k)}</span><span>${esc(v)}</span></div>`).join("")}
      </section>
      <section class="usage-card">
        <h3>Chats by day</h3>
        <div class="spark">${sparkline(days)}</div>
        <p class="unavailable">last 7 days · by chat, not tokens</p>
        <h3 style="margin-top:18px">Model usage</h3>
        ${Object.entries(byModel).sort((a, b) => b[1] - a[1]).slice(0, 6)
          .map(([m, n]) => miniRow(friendlyModel(m), n, modelPeak)).join("") || '<p class="unavailable">no chats yet</p>'}
      </section>
      <section class="usage-card">
        <h3>Memory categories</h3>
        ${Object.entries(byCategory).sort((a, b) => b[1] - a[1]).slice(0, 7)
          .map(([c, n]) => miniRow(c, n, catPeak)).join("") || '<p class="unavailable">no memories yet</p>'}
      </section>
      <section class="usage-card">
        <h3>Tool activity</h3>
        ${toolActivityRows(facts)}
        <h3 style="margin-top:18px">Not instrumented</h3>
        <p class="unavailable">Tokens, tokens/s, prompt tokens, session duration, tool calls and generated artifacts are not exposed by the current runtime. No numbers are guessed.</p>
      </section>
    </div>`;
}

function renderUsagePanel() {
  const panel = $("#usage-panel");
  if (!state.stats || !panel) return;
  panel.className = `usage-panel ${state.usagePos}`;
  panel.hidden = !state.usageOpen;
  const rows = usageSummary({
    stats: state.stats,
    sessions: state.sessions,
    memories: state.memories,
  });
  $("#usage-panel-body").innerHTML = rows.map(([k, v], i) => `
    <div class="up-row"><span>${esc(k)}</span><span class="${i === 0 ? "accent" : ""}">${esc(v)}</span></div>`).join("");
}

function toggleUsagePanel(force) {
  state.usageOpen = force ?? !state.usageOpen;
  rememberLocal("usageOpen", state.usageOpen);
  renderUsagePanel();
  if (state.usageOpen) refreshMemories().then(renderUsagePanel).catch(() => {});
  if (new URLSearchParams(location.search).has("slash")) {
    const input = $("#input");
    input.value = "/";
    input.dispatchEvent(new Event("input"));
  }
}

function cycleUsageDock() {
  const order = ["right", "bottom-right", "docked"];
  state.usagePos = order[(order.indexOf(state.usagePos) + 1) % order.length];
  rememberLocal("usagePos", state.usagePos);
  renderUsagePanel();
}

/* ------------------------------------------------------------- settings */

const dlg = $("#configure");
let runtimeCache = { at: 0, list: [] };

function fsAvailable() {
  return state.tools.find((t) => t.id === "files")?.available || false;
}
function fsNote() {
  const fs = state.tools.find((t) => t.id === "files");
  return fs?.workspace || fs?.error || "no workspace configured";
}

async function refreshChanges() {
  try {
    const d = await api("/api/changes");
    const changes = (d.git || []).length;
    const recent = (d.recent || []).length;
    $("#change-bar-text").textContent =
      `Workspace: ${changes} git change${changes === 1 ? "" : "s"} · ` +
      `${recent} recent file${recent === 1 ? "" : "s"} · united drive ready`;
  } catch (err) {
    $("#change-bar-text").textContent = "Workspace status unavailable";
  }
}

async function refreshDrive() {
  const d = await api("/api/drive");
  const names = (d.listing || "").split("\n").slice(1).filter(Boolean);
  $("#harness-drive").innerHTML = names.length
    ? names.map((name) => `<button type="button" class="text-btn" data-drive="${esc(name.trim().replace(/^(dir|file)\s+/, ""))}">${esc(name)}</button>`).join(" ")
    : "<p class='status-line'>United drive is empty.</p>";
  $("#harness-drive").querySelectorAll("button[data-drive]").forEach((button) => {
    button.onclick = async () => {
      const r = await api("/api/drive/read", {
        method: "POST", body: JSON.stringify({ path: button.dataset.drive }),
      });
      $("#drive-view").textContent = r.error || r.text || "";
    };
  });
}

$("#change-bar-open").onclick = () => {
  openSettings();
  selectSettingsTab("harness");
  refreshDrive();
};

$("#drive-write").onclick = async () => {
  const r = await api("/api/drive/write", {
    method: "POST",
    body: JSON.stringify({ path: $("#drive-path").value,
                           content: $("#drive-content").value }),
  });
  $("#drive-view").textContent = r.error || r.result || "";
  if (r.ok) { refreshDrive(); refreshChanges(); }
};

$("#harness-tournament").onclick = async () => {
  const status = $("#harness-status");
  status.textContent = "Running tournament…";
  try {
    const r = await api("/api/fleet/tournament", {
      method: "POST", body: JSON.stringify({ goal: $("#harness-goal").value }),
    });
    if (r.error) { status.textContent = r.error; return; }
    $("#harness-result").textContent =
      `Winner: ${r.winner || "none"}\n\n` +
      (r.results || []).map((x) => `${x.label}: ${x.score} (${(x.notes || []).join(", ")})`).join("\n")
      + `\n\nReceipt: ${r.receipt}`;
    status.textContent = `completed in ${r.duration_s}s`;
  } catch (err) { status.textContent = err.message; }
};

async function refreshFleet() {
  const data = await api("/api/fleet");
  $("#harness-shared").textContent = data.shared || "";
  const select = $("#harness-provider");
  if (!select.options.length) {
    select.innerHTML = (data.providers || []).map((p) =>
      `<option value="${esc(p.id)}">${esc(p.name)} (${p.local ? "local" : "api"})</option>`
    ).join("");
  }
  const updateProviderHint = () => {
    const provider = (data.providers || []).find((p) => p.id === select.value);
    $("#harness-provider-hint").textContent = provider?.local
      ? "Local runtime must be running before this agent starts."
      : provider?.has_key ? `${provider.name} key ready` : `Add a ${provider?.name || "provider"} key in Models first.`;
  };
  select.onchange = updateProviderHint;
  updateProviderHint();
  $("#harness-instances").innerHTML = (data.instances || []).map((row) => `
    <div class="runtime-row">
      <b>${esc(row.label)}</b>
      <small>${esc(row.provider)} · ${esc(row.model || "default")} · port ${row.port} · ${esc(row.status)}</small>
      <button type="button" data-fleet="${esc(row.id)}" data-act="${row.status === "running" ? "stop" : "start"}">${row.status === "running" ? "Stop" : "Start"}</button>
      <button type="button" data-fleet="${esc(row.id)}" data-act="remove">Remove</button>
    </div>`).join("") || "<p class='status-line'>No agent instances yet.</p>";
  $("#harness-instances").querySelectorAll("button[data-fleet]").forEach((button) => {
    button.onclick = async () => {
      $("#harness-status").textContent = `${button.dataset.act}ing…`;
      try {
        await api("/api/fleet", {
          method: "POST",
          body: JSON.stringify({ action: button.dataset.act, id: button.dataset.fleet }),
        });
        await refreshFleet();
        $("#harness-status").textContent = "done";
      } catch (err) { $("#harness-status").textContent = err.message; }
    };
  });
}

$("#harness-create").onclick = async () => {
  const status = $("#harness-status");
  status.textContent = "Creating…";
  try {
    const result = await api("/api/fleet", {
      method: "POST",
      body: JSON.stringify({
        action: "create",
        label: $("#harness-label").value,
        workspace: $("#harness-workspace").value,
        provider: $("#harness-provider").value,
        model: $("#harness-model").value,
      }),
    });
    if (result.error) { status.textContent = result.error; return; }
    await api("/api/fleet", { method: "POST",
      body: JSON.stringify({ action: "start", id: result.instance.id }) });
    await refreshFleet();
    status.textContent = `created and started ${result.instance.label}`;
  } catch (err) { status.textContent = err.message; }
};

$("#harness-run").onclick = async () => {
  const status = $("#harness-status");
  status.textContent = "Running goal on agents…";
  try {
    const result = await api("/api/fleet/goal", {
      method: "POST", body: JSON.stringify({ goal: $("#harness-goal").value }),
    });
    if (result.error) { status.textContent = result.error; return; }
    $("#harness-result").textContent = (result.agents || []).map((row) =>
      `${row.label}: ${row.answer || row.error || "(no answer)"}`
    ).join("\n\n") + "\n\nSynth: " + (result.synthesis || "");
    status.textContent = `completed in ${result.duration_s}s`;
  } catch (err) { status.textContent = err.message; }
};

function selectSettingsTab(name) {
  document.querySelectorAll(".settings-tabs button").forEach((b) =>
    b.classList.toggle("active", b.dataset.tab === name));
  document.querySelectorAll(".settings-panel").forEach((p) =>
    p.hidden = p.dataset.panel !== name);
  $("#cfg-save").hidden = name !== "models";
}

async function refreshMcp() {
  const data = await api("/api/mcp");
  $("#mcp-list").innerHTML = Object.entries(data.servers || {}).map(([name, server]) => `
    <div class="runtime-row"><b>${esc(name)}</b>
      <small>${esc(server.transport)} · ${(data.tools?.[name] || []).length} tools</small>
      <button type="button" data-mcp-refresh="${esc(name)}">Refresh</button>
      <button type="button" data-mcp-remove="${esc(name)}">Remove</button></div>`).join("")
      || "<p class='status-line'>No MCP servers connected.</p>";
  $("#mcp-list").querySelectorAll("[data-mcp-refresh]").forEach((button) => {
    button.onclick = async () => {
      button.disabled = true;
      try {
        await api("/api/mcp", { method: "POST", body: JSON.stringify({
          action: "refresh", name: button.dataset.mcpRefresh,
        }) });
        await refreshMcp();
        await refreshTools();
      } catch (error) { $("#mcp-status").textContent = error.message; button.disabled = false; }
    };
  });
  $("#mcp-list").querySelectorAll("[data-mcp-remove]").forEach((button) => {
    button.onclick = async () => {
      await api("/api/mcp", { method: "POST", body: JSON.stringify({
        action: "remove", name: button.dataset.mcpRemove,
      }) });
      await refreshMcp();
      await refreshTools();
    };
  });
}

function renderToolPermissions() {
  $("#settings-tools").innerHTML = groupedTools().map(([category, tools]) => `
    <details class="permission-group" ${category === "git" ? "open" : ""}>
      <summary><span>${esc(TOOL_GROUPS[category] || category)}</span><small>${tools.length} ${tools.length === 1 ? "tool" : "tools"}</small></summary>
      <div class="permission-actions-list">${tools.map((row) => `
        <label class="tool-permission ${row.available ? "" : "unavailable"}">
          <span title="${esc(row.description)}">${esc(row.id.replace(/^git_/, "").replace(/^github_/, ""))}</span>
          <select aria-label="Permission for ${esc(row.id)}" data-tool-permission="${esc(row.id)}">
            <option value="ALLOW">Allow</option><option value="ASK">Ask</option><option value="DENY">Deny</option>
          </select></label>`).join("")}</div></details>`).join("");
  $("#settings-tools").querySelectorAll("select").forEach((select) => {
    select.value = state.tools.find((row) => row.id === select.dataset.toolPermission)?.permission || "ASK";
    select.onchange = async () => {
      try {
        await api("/api/permissions", { method: "POST", body: JSON.stringify({
          id: select.dataset.toolPermission, permission: select.value,
        }) });
        await refreshTools();
      } catch (err) { $("#cfg-status").textContent = err.message; }
    };
  });
}

async function refreshPermissionMode() {
  const data = await api("/api/permissions");
  $("#tools-mode").value = data.mode || "balanced";
}
$("#tools-mode").onchange = async (event) => {
  try {
    await api("/api/permissions/mode", { method: "POST",
      body: JSON.stringify({ mode: event.target.value }) });
    await refreshTools();
    renderToolPermissions();
  } catch (error) { $("#cfg-status").textContent = error.message; }
};

async function renderModelInventory() {
  const target = $("#cfg-inventory");
  target.textContent = "Scanning local models…";
  try {
    const data = await api("/api/models/inventory");
    target.innerHTML = (data.models || []).map((model) => `<details class="model-inventory-row">
      <summary><span><b>${esc(model.name)}</b><small>${esc(model.source)} · ${esc(model.backend)}</small></span>
        <em>${esc(model.parameters || model.format || "unknown")} · ${esc(model.quantization || (model.trainable ? "trainable weights" : "inference"))}</em></summary>
      <div class="model-inventory-detail">
        <span>${esc(model.architecture || "Architecture unknown")}${model.context_length ? ` · ${Number(model.context_length).toLocaleString()} context` : ""}</span>
        <span>${model.size ? `${(model.size / 1073741824).toFixed(2)} GB` : "Size unknown"}${model.files ? ` · ${model.files} weight files` : ""}</span>
        <code title="Storage location">${esc(model.location || "Location unknown")}</code>
        <span>${esc(model.training_note || "Training compatibility unknown")}</span>
      </div>
    </details>`).join("") || '<p class="status-line">No local model files found.</p>';
  } catch (error) { target.textContent = error.message; }
}

async function renderTraining() {
  const target = $("#workspace-body");
  target.innerHTML = '<p class="status-line">Reading training workspace…</p>';
  try {
    const info = await api("/api/training");
    if (!info.available) {
      const training = state.workspaces.find((item) => item.name === "atlas-training");
      target.innerHTML = `<div class="card"><div class="card-head">${icon("pulse")}<h3>Training workspace</h3></div>
        <p>${esc(info.message)}</p>${training ? '<button type="button" id="training-switch">Switch workspace</button>' : ''}</div>`;
      if (training) $("#training-switch").onclick = async () => {
        await api("/api/workspaces", { method: "POST", body: JSON.stringify({ action: "switch", id: training.id }) });
        location.reload();
      };
      return;
    }
    const baseline = info.results?.baseline;
    const adapter = info.results?.adapter;
    target.innerHTML = `<div class="training-summary">
      <div class="card"><div class="group-label">Model</div><h3>${esc(info.model || "unknown")}</h3>
        <p>${esc(info.data || "")} · ${esc(info.iters)} smoke step · batch ${esc(info.batch_size)}</p></div>
      <div class="card"><div class="group-label">Baseline</div><h3>${baseline ? baseline.loss.toFixed(3) : "—"}</h3>
        <p>Held-out loss · perplexity ${baseline ? baseline.perplexity.toFixed(3) : "—"}</p></div>
      <div class="card"><div class="group-label">Adapter</div><h3>${adapter ? adapter.loss.toFixed(3) : "—"}</h3>
        <p>Held-out loss · ${info.adapter?.exists ? "adapter saved" : "no adapter yet"}</p></div></div>
      <div class="group-label spaced">Training log</div><pre class="training-log">${esc(info.log || "No training run recorded yet.")}</pre>`;
  } catch (error) { target.textContent = error.message; }
}

$("#cfg-model-path-add").onclick = async () => {
  try {
    await api("/api/models/paths", { method: "POST", body: JSON.stringify({ path: $("#cfg-model-path").value }) });
    $("#cfg-model-path").value = "";
    await renderModelInventory();
  } catch (error) { $("#cfg-status").textContent = error.message; }
};

$("#mcp-transport").onchange = () => {
  const http = $("#mcp-transport").value === "http";
  $("#mcp-target").placeholder = http ? "https://server.example/mcp" : "Command, e.g. uv";
  $("#mcp-args").hidden = http;
  $("#mcp-token").hidden = !http;
};
$("#mcp-connect").onclick = async () => {
  const status = $("#mcp-status"), button = $("#mcp-connect");
  status.textContent = "Connecting…";
  button.disabled = true;
  try {
    const args = $("#mcp-transport").value === "http" ? [] : JSON.parse($("#mcp-args").value || "[]");
    const response = await api("/api/mcp", { method: "POST", body: JSON.stringify({
      name: $("#mcp-name").value.trim(), transport: $("#mcp-transport").value,
      target: $("#mcp-target").value.trim(), args, token: $("#mcp-token").value,
    }) });
    $("#mcp-token").value = "";
    status.textContent = `Connected · ${response.tools.length} tools discovered`;
    await refreshMcp();
    await refreshTools();
  } catch (err) { status.textContent = err.message; }
  finally { button.disabled = false; }
};

document.querySelectorAll(".settings-tabs button").forEach((button) => {
  button.onclick = () => {
    selectSettingsTab(button.dataset.tab);
    if (button.dataset.tab === "harness") { refreshFleet(); refreshDrive(); }
    if (button.dataset.tab === "models") renderModelInventory();
    if (button.dataset.tab === "tools") {
      refreshPermissionMode().catch((err) => { $("#cfg-status").textContent = err.message; });
      refreshMcp().catch((err) => { $("#mcp-status").textContent = err.message; });
      refreshTools().then(renderToolPermissions).catch((err) => {
        $("#settings-tools").textContent = err.message;
      });
    }
  };
});

$("#settings-open-memory").onclick = () => { dlg.close(); setView("memory"); };
$("#usage-toggle").onclick = () => toggleUsagePanel();
$("#usage-close").onclick = () => toggleUsagePanel(false);
$("#usage-dock").onclick = cycleUsageDock;

async function renderRuntimes() {
  if (Date.now() - runtimeCache.at > 30000 || !runtimeCache.list.length) {
    runtimeCache = { at: Date.now(), list: (await api("/api/runtimes")).runtimes };
    state.runtimes = runtimeCache.list;
  }
  $("#cfg-runtimes").innerHTML = runtimeCache.list.map((r, i) => `
    <button type="button" class="runtime ${r.ok ? "" : "off"} ${r.active ? "active" : ""}" data-runtime="${i}">
      <b>${esc(r.name)}</b><small>${r.ok ? `${r.models.length} models` : "offline"}</small>
    </button>`).join("");
  $("#cfg-runtimes").querySelectorAll("button").forEach((button) => {
    button.onclick = async () => {
      const r = runtimeCache.list[Number(button.dataset.runtime)];
      const status = $("#cfg-status");
      status.textContent = `Connecting to ${r.name}…`;
      try {
        const info = await api(`/api/models?base_url=${encodeURIComponent(r.base_url)}`);
        $("#cfg-url").value = r.base_url;
        $("#cfg-key").value = "";
        $("#cfg-model").value = info.models[0] || "";
        status.textContent = r.ok
          ? `${r.name}: ${info.models.length} models available — save to connect`
          : `${r.name} is not running on ${r.base_url}`;
      } catch (err) { status.textContent = err.message; }
    };
  });
}

async function renderProviders() {
  const data = await api("/api/providers");
  const hosted = (data.providers || []).filter((p) => !p.local);
  $("#cfg-providers").innerHTML = hosted.map((p) => `
    <button type="button" class="runtime ${p.has_key ? "" : "off"}" data-provider="${esc(p.id)}">
      <b>${esc(p.name)}</b><small>${p.has_key ? "key ready" : "key needed"}</small>
    </button>`).join("");
  const connect = async (provider) => {
    const status = $("#cfg-provider-status");
    status.textContent = "Connecting…";
    const r = await api("/api/providers/select", {
      method: "POST", body: JSON.stringify({ provider }),
    });
    if (r.error) throw new Error(r.error);
    $("#cfg-url").value = r.base_url || "";
    $("#cfg-key").value = "";
    $("#cfg-model").value = r.model || "";
    status.textContent = `${r.provider} connected · ${r.egress || ""}`;
    await refreshModels();
    await renderProviders();
  };
  $("#cfg-providers").querySelectorAll("button").forEach((button) => {
    button.onclick = async () => {
      const status = $("#cfg-provider-status");
      const provider = hosted.find((p) => p.id === button.dataset.provider);
      if (!provider?.has_key) {
        $("#cfg-provider-key-row").hidden = false;
        $("#cfg-provider-key-label").textContent = `${provider.name} API key`;
        $("#cfg-provider-key-save").dataset.provider = provider.id;
        $("#cfg-provider-key").value = "";
        $("#cfg-provider-key").focus();
        status.textContent = `Saved to .env as ${provider.key_env}. ${provider.install}`;
        return;
      }
      try {
        await connect(provider.id);
      } catch (err) {
        status.textContent = err.message;
      }
    };
  });
  $("#cfg-provider-key-save").onclick = async () => {
    const status = $("#cfg-provider-status");
    try {
      await api("/api/providers/key", { method: "POST", body: JSON.stringify({
        provider: $("#cfg-provider-key-save").dataset.provider,
        api_key: $("#cfg-provider-key").value,
      }) });
      $("#cfg-provider-key").value = "";
      $("#cfg-provider-key-row").hidden = true;
      await connect($("#cfg-provider-key-save").dataset.provider);
    } catch (err) { status.textContent = err.message; }
  };
}

async function openSettings() {
  selectSettingsTab("appearance");
  const info = await api("/api/models");
  $("#cfg-url").value = info.base_url || "";
  $("#cfg-model").value = info.model || "";
  $("#cfg-key").value = "";
  $("#cfg-status").textContent = info.reachable
    ? `${info.models.length} models found` : "No local model server detected";
  await renderRuntimes();
  await renderProviders();
  dlg.showModal();
}

$("#cfg-cancel").onclick = () => dlg.close();
$("#cfg-dismiss").onclick = () => dlg.close();

$("#cfg-pull-btn").onclick = async () => {
  const name = $("#cfg-pull").value.trim();
  if (!name) return;
  const status = $("#cfg-status"), button = $("#cfg-pull-btn");
  button.disabled = true;
  status.textContent = `Pulling ${name}…`;
  try {
    const res = await fetch("/api/models/pull", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ model: name }),
    });
    if (!res.ok || !res.body) throw new Error(`http ${res.status}`);
    const reader = res.body.getReader(), decoder = new TextDecoder();
    let buffer = "";
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let cut;
      while ((cut = buffer.indexOf("\n\n")) >= 0) {
        const event = parseEvent(buffer.slice(0, cut));
        buffer = buffer.slice(cut + 2);
        if (!event) continue;
        if (event.name === "pull") {
          const d = event.data;
          status.textContent = `${d.status}${d.total ? ` ${Math.round(100 * d.completed / d.total)}%` : ""}`;
        } else if (event.name === "error") status.textContent = event.data.message;
        else if (event.name === "done") {
          status.textContent = `${event.data.model} installed`;
          $("#cfg-model").value = event.data.model;
          await refreshModels();
          runtimeCache.at = 0;
        }
      }
    }
  } catch (err) { status.textContent = err.message; }
  finally { button.disabled = false; }
};

$("#config-form").onsubmit = async (e) => {
  e.preventDefault();
  $("#cfg-status").textContent = "Saving…";
  try {
    const url = $("#cfg-url").value.trim();
    const provider = (await api("/api/providers")).providers.find((p) => p.base_url === url && !p.local);
    const key = $("#cfg-key").value.trim();
    if (provider && key) {
      await api("/api/providers/key", { method: "POST", body: JSON.stringify({ provider: provider.id, api_key: key }) });
    }
    await api("/api/settings", {
      method: "POST",
      body: JSON.stringify({
        base_url: url,
        api_key: provider ? "" : key,
        model: $("#cfg-model").value.trim(),
      }),
    });
    await refreshModels();
    await refreshStats();
    runtimeCache.at = 0;
    await refreshRuntimes();
    dlg.close();
  } catch (err) { $("#cfg-status").textContent = err.message; }
};

/* --------------------------------------------------------- slash palette */

const SLASH_ACTIONS = [
  { id: "goal", label: "Goal", desc: "Set an objective for the agent to work toward", icon: "spark" },
  { id: "skills", label: "Skills", desc: "Open the skills workspace", icon: "spark" },
  { id: "tools", label: "Tools", desc: "Open the tools workspace", icon: "tools" },
  { id: "memory", label: "Memory", desc: "Open saved memories", icon: "memory" },
  { id: "usage", label: "Usage", desc: "Open local usage", icon: "pulse" },
  { id: "company", label: "Company", desc: "Research a company with real sources", icon: "globe",
    insert: "Give me a detailed company research report on " },
];

let slashItems = [];
let slashIndex = 0;
let slashToken = null;

function slashEntries() {
  // Installed skills come straight from /api/skills (skills.list_skills), so
  // this reflects what the active profile actually has on disk.
  const skills = state.skills.map((s) => ({
    id: s.id,
    label: s.name || s.id,
    desc: s.description || "",
    icon: "spark",
    prefix: "/skill:",
    group: "skill",
    enabled: s.enabled !== false,
  }));
  const actions = SLASH_ACTIONS.map((a) => ({ ...a, prefix: "/", group: "action", enabled: true }));
  return [...skills, ...actions];
}

function renderSlash(query) {
  const all = slashEntries();
  const raw = query.toLowerCase().replace(/^\//, "");
  // "/skill" should reveal the installed skills themselves, not just the
  // "Skills" workspace action that happens to share the word. "/skill:foo"
  // narrows those skills by id, name, or description.
  const skillMode = raw === "skill" || raw.startsWith("skill:");
  const term = skillMode ? raw.replace(/^skill:/, "") : raw;
  slashItems = all
    .filter((item) => {
      if (skillMode && item.group !== "skill") return false;
      return !term
        || item.id.toLowerCase().includes(term)
        || item.label.toLowerCase().includes(term)
        || (item.group === "skill" && item.desc.toLowerCase().includes(term));
    })
    .sort((a, b) => {
      if (a.group !== b.group) return a.group === "skill" ? -1 : 1;
      if (a.enabled !== b.enabled) return a.enabled ? -1 : 1;
      return 0;
    })
    .slice(0, 8);
  slashIndex = 0;
  const menu = $("#slash-menu");
  if (!slashItems.length) { menu.hidden = true; menu.innerHTML = ""; return; }
  menu.hidden = false;
  paintSlash(true);
}

function paintSlash(animate = false) {
  const menu = $("#slash-menu");
  menu.classList.toggle("slash-animate", animate);
  menu.innerHTML = slashItems.map((item, i) => {
    const suffix = item.group === "skill" && !item.enabled ? " · disabled" : "";
    return `
    <button type="button" class="slash-item ${i === slashIndex ? "active" : ""}" data-i="${i}">
      ${icon(item.icon)}
      <span class="s-label">${esc(item.prefix + item.id)}</span>
      <span class="s-desc">${esc(item.desc + suffix)}</span>
    </button>`;
  }).join("");
  menu.querySelectorAll("button").forEach((button) => {
    button.onclick = () => chooseSlash(Number(button.dataset.i));
  });
}

function chooseSlash(index) {
  const item = slashItems[index];
  if (!item) return;
  const input = $("#input");
  const token = slashToken || { start: input.value.length, end: input.value.length, query: "" };
  let insert = "";
  let navigate = null;
  if (item.prefix === "/skill:") {
    insert = `/skill:${item.id} `;
  } else if (item.insert) {
    insert = item.insert;
  } else if (item.id === "goal") {
    insert = "/goal ";
  } else {
    navigate = item.id;
  }

  input.value = atlasSlash.replaceSlashToken(input.value, token, insert);
  const caret = token.start + insert.length;
  $("#slash-menu").hidden = true;
  slashToken = null;
  input.focus();
  try { input.setSelectionRange(caret, caret); } catch (e) { /* no selection API */ }
  if (navigate) setView(navigate);
  input.dispatchEvent(new Event("input"));
}

function closeSlash() {
  $("#slash-menu").hidden = true;
  slashToken = null;
}

/* --------------------------------------------------------------- events */

$("#composer").addEventListener("submit", async (e) => {
  e.preventDefault();
  const input = $("#input");
  const text = input.value.trim();
  if (!text || state.sending) return;
  input.value = "";
  input.style.height = "auto";
  await send(text);
});

$("#input").addEventListener("keydown", (e) => {
  const menu = $("#slash-menu");
  if (!menu.hidden && slashItems.length) {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      slashIndex = (slashIndex + 1) % slashItems.length;
      paintSlash();
      return;
    }
    if (e.key === "ArrowUp") {
      e.preventDefault();
      slashIndex = (slashIndex - 1 + slashItems.length) % slashItems.length;
      paintSlash();
      return;
    }
    if (e.key === "Tab" || (e.key === "Enter" && !e.shiftKey)) {
      e.preventDefault();
      chooseSlash(slashIndex);
      return;
    }
    if (e.key === "Escape") {
      e.preventDefault();
      closeSlash();
      return;
    }
  }
  if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("#composer").requestSubmit(); }
  if (e.key === "Escape" && state.sending) state.controller?.abort();
});
$("#input").addEventListener("input", (e) => {
  e.target.style.height = "auto";
  e.target.style.height = Math.min(e.target.scrollHeight, innerHeight * 0.4) + "px";
  const found = atlasSlash.findSlashToken(e.target.value, e.target.selectionStart);
  if (found) {
    slashToken = found;
    renderSlash("/" + found.query);
  } else {
    closeSlash();
  }
});
$("#stop").onclick = () => state.controller?.abort();
$("#new-chat").onclick = () => { setView("chat"); newChat(); };
$("#filter").oninput = (e) => { state.filter = e.target.value; renderSessions(); };

$("#bulk-toggle").onclick = () => setSelecting(!state.selecting);
$("#bulk-cancel").onclick = () => setSelecting(false);
$("#bulk-all").onchange = (e) => {
  visibleSessions().forEach((s) => {
    if (e.target.checked) state.selected.add(s.id);
    else state.selected.delete(s.id);
  });
  renderSessions();
};
$("#bulk-delete").onclick = deleteSelected;

function deleteSelected() {
  const ids = [...state.selected];
  if (!ids.length) return;
  const noun = `chat${ids.length === 1 ? "" : "s"}`;
  if (!confirm(`Delete ${ids.length} selected ${noun}? Saved memories are kept.`)) return;
  api("/api/sessions/delete", {
    method: "POST",
    body: JSON.stringify({ ids, current: state.current }),
  }).then(async (result) => {
    const deleted = new Set(result.deleted || []);
    const failed = result.failed || [];
    state.selected.clear();
    if (deleted.size) {
      state.sessions = state.sessions.filter((s) => !deleted.has(s.id));
      if (deleted.has(state.current)) state.current = null;
    }
    await refreshSessions();
    await refreshStats();
    setSelecting(false);
    if (failed.length) alert(`${failed.length} ${noun} could not be deleted.`);
    if (!state.current) {
      const handoff = new URLSearchParams(location.search).get("handoff");
  if (handoff && state.sessions.some(s => s.id === handoff)) await openSession(handoff);
  else if (state.sessions.length) await openSession(state.sessions[0].id);
      else await newChat();
    }
  }).catch((err) => alert(err.message));
}

document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && state.selecting) { setSelecting(false); return; }
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
    e.preventDefault(); setView("chat"); newChat();
  }
});

/* ----------------------------------------------------------------- boot */

(async function boot() {
  refreshChanges();
  setInterval(refreshChanges, 30000);
  startLease();

  selects.theme = makeSelect($("#theme-select"), {
    placeholder: "Atlas",
    onChange: (id) => applyTheme(id, ""),
  });
  selects.theme.setOptions(THEMES.map((t) => ({ value: t.id, label: t.label })));
  state.usagePos = saved("usagePos", "right");
  state.usageOpen = saved("usageOpen", "false") === "true";
  const savedTheme = saved("theme", "atlas");
  const urlTheme = new URLSearchParams(location.search).get("theme");
  const startTheme = urlTheme && THEMES.some((t) => t.id === urlTheme) ? urlTheme : savedTheme;
  applyTheme(THEMES.some((t) => t.id === startTheme) ? startTheme : "atlas", saved("accent", ""));

  selects.model = makeSelect($("#model-select"), {
    placeholder: "Model",
    onChange: async (model) => {
      state.modelChoice = model;
      if (!state.current) return;
      await api(`/api/sessions/${state.current}`, {
        method: "PATCH", body: JSON.stringify({ model }),
      });
      await refreshSessions();
    },
  });

  selects.profile = makeSelect($("#profile-select"), {
    placeholder: "Personal",
    onChange: async (id) => {
      await api("/api/profiles", {
        method: "POST", body: JSON.stringify({ action: "switch", id }),
      });
      location.reload();
    },
  });

  selects.memCategory = makeSelect($("#mem-filter-select"), {
    onChange: () => refreshMemories(),
  });
  selects.memAddCategory = makeSelect($("#mem-add-select"), {});

  $("#mem-filter").oninput = () => renderMemoryGroups();
  $("#mem-add-btn").onclick = async () => {
    const text = $("#mem-add-text").value.trim();
    if (!text) return;
    try {
      await api("/api/memories", {
        method: "POST",
        body: JSON.stringify({
          category: selects.memAddCategory.value || "temporary",
          content: text,
          confidence: 0.8,
        }),
      });
      $("#mem-add-text").value = "";
      await refreshMemories();
      await refreshStats();
    } catch (err) { alert(err.message); }
  };

  await refreshStats();
  await refreshProfiles();
  await refreshWorkspaces();
  await refreshModels();
  refreshRuntimes().catch(() => {});
  refreshTools().catch(() => {});
  await refreshSkills().catch(() => {});
  refreshArtifacts().catch(() => {});
  await refreshSessions();
  const handoff = new URLSearchParams(location.search).get("handoff");
  if (handoff && state.sessions.some(s => s.id === handoff)) await openSession(handoff);
  else if (state.sessions.length) await openSession(state.sessions[0].id);
  else await newChat();

  if (state.usageOpen) refreshMemories().then(renderUsagePanel).catch(() => {});
  if (new URLSearchParams(location.search).has("slash")) {
    const input = $("#input");
    input.value = "/";
    input.dispatchEvent(new Event("input"));
  }
  if (location.hash === "#new") newChat();
  const testMenu = new URLSearchParams(location.search).get("menu");
  if (testMenu === "model" || location.hash === "#model-menu") selects.model.open();
  if (testMenu === "mode" || location.hash === "#mode-menu") selects.mode.open();
  if (testMenu === "profile" || location.hash === "#profile-menu") selects.profile.open();
  if (location.hash === "#settings") openSettings();
  if (location.hash === "#tools") setView("tools");
  if (location.hash === "#artifacts") setView("artifacts");
  if (location.hash === "#usage") setView("usage");
  if (location.hash === "#memory") setView("memory");

  const intro = $("#intro");
  if (intro && !new URLSearchParams(location.search).has("nointro")) {
    requestAnimationFrame(() => intro.classList.add("play"));
    setTimeout(() => intro.remove(), 2600);
  } else if (intro) {
    intro.remove();
  }
})();
