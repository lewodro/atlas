import { Terminal } from "@xterm/xterm";
import { FitAddon } from "@xterm/addon-fit";
import "@xterm/xterm/css/xterm.css";

const panel = document.querySelector("#terminal-panel");
const screen = document.querySelector("#terminal-screen");
const tabs = document.querySelector("#terminal-tabs");
const status = document.querySelector("#terminal-status");
const sessions = new Map();
let active = null;
let opened = false;
let polling = false;

async function request(path, body) {
  const response = await fetch(path, body ? {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  } : undefined);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || response.statusText);
  return data;
}

function renderTabs() {
  tabs.innerHTML = "";
  for (const [id, session] of sessions) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = id === active ? "active" : "";
    button.title = session.cwd;
    button.textContent = session.cwd.split("/").filter(Boolean).pop() || "/";
    button.onclick = () => select(id);
    const close = document.createElement("span");
    close.textContent = "×";
    close.title = "Close terminal";
    close.onclick = (event) => { event.stopPropagation(); closeTerminal(id); };
    button.append(close);
    tabs.append(button);
  }
}

function select(id) {
  active = id;
  for (const [key, session] of sessions) session.element.hidden = key !== id;
  renderTabs();
  const session = sessions.get(id);
  if (session) {
    session.fit.fit();
    session.term.focus();
    status.textContent = session.cwd;
  }
}

function attach(info) {
  if (sessions.has(info.id)) return select(info.id);
  const element = document.createElement("div");
  element.className = "terminal-instance";
  screen.append(element);
  const term = new Terminal({ cursorBlink: true, fontSize: 12,
    fontFamily: "ui-monospace, SFMono-Regular, Menlo, monospace",
    theme: { background: "#080a0c", foreground: "#e5e9ed", cursor: "#22d3a6" },
    scrollback: 6000, allowProposedApi: false });
  const fit = new FitAddon();
  term.loadAddon(fit);
  term.open(element);
  const session = { id: info.id, cwd: info.cwd, term, fit, element, cursor: 0,
    pending: "", flush: null };
  term.onData((chunk) => {
    session.pending += chunk;
    if (!session.flush) session.flush = setTimeout(async () => {
      const data = session.pending;
      session.pending = "";
      session.flush = null;
      try { await request("/api/terminals", { action: "write", id: info.id, data }); }
      catch (error) { status.textContent = error.message; }
    }, 12);
  });
  term.onResize(({ cols, rows }) => {
    request("/api/terminals", { action: "resize", id: info.id, cols, rows }).catch(() => {});
  });
  sessions.set(info.id, session);
  select(info.id);
}

async function newTerminal(cwd) {
  const info = await request("/api/terminals", { action: "create", cwd,
    cols: 100, rows: 30 });
  attach(info);
}

async function closeTerminal(id) {
  const session = sessions.get(id);
  if (!session) return;
  try { await request("/api/terminals", { action: "close", id }); }
  catch (error) { status.textContent = error.message; }
  session.term.dispose();
  session.element.remove();
  sessions.delete(id);
  if (active === id) select(sessions.keys().next().value || null);
  if (!sessions.size) status.textContent = "No terminal session";
}

async function poll() {
  if (!opened || polling) return;
  polling = true;
  try {
    for (const session of sessions.values()) {
      const info = await request(`/api/terminals/read?id=${encodeURIComponent(session.id)}&cursor=${session.cursor}`);
      if (info.output) session.term.write(info.output);
      session.cursor = info.cursor;
      if (!info.running && !session.exited) {
        session.exited = true;
        session.term.write(`\r\n[process exited: ${info.exit_code}]\r\n`);
      }
    }
  } catch (error) { status.textContent = error.message; }
  finally { polling = false; }
}

async function show() {
  opened = true;
  panel.hidden = false;
  document.body.classList.add("terminal-open");
  if (!sessions.size) {
    const existing = (await request("/api/terminals")).terminals;
    for (const item of existing) attach(item);
    if (!existing.length) await newTerminal();
  }
  requestAnimationFrame(() => {
    const session = sessions.get(active);
    session?.fit.fit();
    session?.term.focus();
  });
  poll();
}

function hide() {
  opened = false;
  panel.hidden = true;
  document.body.classList.remove("terminal-open");
}

document.querySelector("#terminal-toggle").onclick = () => {
  if (opened) hide(); else show().catch((error) => { status.textContent = error.message; });
};
document.querySelector("#terminal-close").onclick = hide;
document.querySelector("#terminal-interrupt").onclick = async () => {
  if (!active) return;
  try {
    await request("/api/terminals", { action: "write", id: active, data: "\x03" });
    sessions.get(active)?.term.focus();
  } catch (error) { status.textContent = error.message; }
};
document.querySelector("#terminal-new").onclick = (event) => {
  const cwd = event.shiftKey ? prompt("Working directory for new terminal") : null;
  if (event.shiftKey && !cwd) return;
  newTerminal(cwd).catch((error) => { status.textContent = error.message; });
};
window.addEventListener("keydown", (event) => {
  if ((event.metaKey || event.ctrlKey) && event.key === "`") {
    event.preventDefault();
    if (opened) hide(); else show().catch((error) => { status.textContent = error.message; });
  }
});
new ResizeObserver(() => { if (opened) sessions.get(active)?.fit.fit(); }).observe(screen);
setInterval(poll, 120);

const grip = document.querySelector("#terminal-grip");
grip.onpointerdown = (event) => {
  grip.setPointerCapture(event.pointerId);
  const move = (next) => {
    const height = Math.max(170, Math.min(window.innerHeight - 100, window.innerHeight - next.clientY));
    document.body.style.setProperty("--terminal-height", `${height}px`);
    sessions.get(active)?.fit.fit();
  };
  grip.onpointermove = move;
  grip.onpointerup = () => { grip.onpointermove = null; grip.onpointerup = null; };
};
