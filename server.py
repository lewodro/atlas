"""Atlas web UI — a localhost server, stdlib only.

    uv run python server.py            # http://localhost:7777
    uv run python server.py --port 8080

Why stdlib: the whole point of this project is that you can read it. One
ThreadingHTTPServer, a handful of routes, one static folder, SSE for streaming.
The server uses no web framework; the optional desktop shell and terminal UI use npm.

Routes
    GET    /                       the app
    GET    /api/stats              notes, sessions, model
    GET    /api/sessions           list
    POST   /api/sessions           create
    GET    /protocol              protocol workspace (Studio)
    GET    /api/protocol/overview  keys, manifests, publications, invoices, receipts
    GET    /api/protocol/doctor    environment checks (optional ?chain=&network=&rpc_url=)
    GET    /api/sessions/<id>      one session + its messages
    PATCH  /api/sessions/<id>      rename / change mode
    DELETE /api/sessions/<id>
    POST   /api/chat               {session_id, message} -> text/event-stream
"""

from __future__ import annotations

import errno
import json
import os
import re
import subprocess
import sys
import threading
import time
import webbrowser
import traceback
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import activity
import agent
import artifacts
import bridge
import codebridge
import fleet
import frontierpolicy
import freshness
import fstools
import egress
import feedback
import goals
import humanfiles
import hfdownloads
import librarian
import memory
import personal_api
import personal_store
import mcpbridge
import models
import modelinventory
import modes
import orchestrator
import profiles
import ptyterminal
import providers
import registry
import research
import researchloop
import sharetools
import skills
import toolcalls
import trainingstatus
import workspace
import workspaces
from config import FRONTIER_READY, MODEL, WHERE
from llm import stream_chat
from main import build_system, tool_definitions

WEB = Path(__file__).parent / "web"
PORT = 7777
BROWSER_CLOSE_GRACE = 3.0
BROWSER_IDLE_TIMEOUT = 180.0
BROWSER_OPEN_TIMEOUT = 30.0


class BrowserLease:
    """Tracks whether the browser that owns an auto-opened server is alive."""

    def __init__(self, now: float | None = None) -> None:
        self._lock = threading.Lock()
        self.started = time.monotonic() if now is None else now
        self.last_seen: float | None = None
        self.close_requested: float | None = None

    def heartbeat(self, now: float | None = None) -> None:
        with self._lock:
            self.last_seen = time.monotonic() if now is None else now
            self.close_requested = None

    def close(self, now: float | None = None) -> None:
        with self._lock:
            if self.last_seen is not None:
                self.close_requested = time.monotonic() if now is None else now

    def should_stop(self, now: float | None = None) -> bool:
        current = time.monotonic() if now is None else now
        with self._lock:
            if self.last_seen is None:
                return current - self.started >= BROWSER_OPEN_TIMEOUT
            if self.close_requested is not None:
                return current - self.close_requested >= BROWSER_CLOSE_GRACE
            return current - self.last_seen >= BROWSER_IDLE_TIMEOUT


class AtlasHTTPServer(ThreadingHTTPServer):
    browser_lease: BrowserLease | None = None


# ---------------------------------------------------------------- agent


PENDING_PERMISSIONS: dict[str, tuple[threading.Event, bool | None]] = {}


def _request_permission(tool: str, args: dict, call_id: str) -> str:
    token = uuid.uuid4().hex
    PENDING_PERMISSIONS[token] = (threading.Event(), None)
    return token


def decide_permission(token: str, allow: bool) -> bool:
    item = PENDING_PERMISSIONS.get(token)
    if not item:
        return False
    event, _ = item
    PENDING_PERMISSIONS[token] = (event, bool(allow))
    event.set()
    return True


def _tool_round(messages: list[dict], session_id: str, user_text: str, model: str | None = None):
    """One streaming assistant turn. Yields deltas, returns (text, calls).

    Tool markup leaked into prose is held back from the chat stream, repaired
    by toolcalls.extract(), and returned as a call so its result reaches model
    context (and the loop can continue).
    """
    content = ""
    streamed = ""
    calls: dict[int, dict] = {}
    for chunk in stream_chat(messages, tool_definitions(), model=model):
        if not chunk.choices:
            continue
        delta = chunk.choices[0].delta
        if delta.content:
            piece = delta.content
            content += piece
            if "<tool_call>" not in piece and '"name"' not in piece and "```json" not in piece:
                streamed += piece
                yield ("delta", {"text": piece})
        for tc in delta.tool_calls or []:
            slot = calls.setdefault(tc.index, {"id": "", "name": "", "arguments": ""})
            if tc.id:
                slot["id"] = tc.id
            if tc.function:
                if tc.function.name:
                    slot["name"] += tc.function.name
                if tc.function.arguments:
                    slot["arguments"] += tc.function.arguments

    repaired, clean = toolcalls.extract(content)
    if repaired and clean != streamed:
        yield ("replace", {"text": clean})
    return clean, list(calls.values()) + repaired


def stream_turn(session_id: str, user_text: str, mode: str, model: str | None = None):
    """SSE generator: delta / tool / skill / goal / artifact / done / error."""
    history = memory.load_recent(24, session_id)

    # Slash commands select a skill or set a goal without a separate mode.
    clean = user_text.strip()
    forced_skill: str | None = None
    if clean.startswith("/skill:"):
        parts = clean.split(maxsplit=1)
        forced_skill = parts[0].split(":", 1)[1].strip()
        clean = parts[1] if len(parts) > 1 else "Use the selected skill"
        skill_id = forced_skill
    elif clean.startswith("/goal"):
        text = clean[len("/goal"):].strip()
        if text:
            goal = goals.create(text)
            yield ("goal", {"id": goal["id"], "text": text, "status": "active"})
            clean = f"Work toward this goal: {text}"
        skill_id = skills.select_skill(clean)
    else:
        skill_id = skills.select_skill(clean)

    fresh = freshness.required(clean) and freshness.web_available()
    label = freshness.period(clean) if fresh else ""
    if fresh:
        skill_id = "web-research"
    tracker = freshness.Tracker(fresh, label)
    steps = 0
    planned = False
    tool_outputs: list[tuple[str, str]] = []

    role = orchestrator.select_role(clean)
    system = build_system(mode, clean, skill_id)
    goal_block = goals.block()
    if goal_block:
        system += "\n\n" + goal_block
    messages: list[dict] = [{"role": "system", "content": system}]
    messages += history
    messages.append({"role": "user", "content": clean})
    memory.log_turn("user", user_text, mode, session_id)
    try:
        feedback.followup(user_text)
    except Exception:
        pass

    if skill_id:
        skill = skills.load_skill(skill_id)
        if skill:
            yield ("skill", {"id": skill_id, "name": skill["name"], "role": role})

    personal = re.search(
        r"who am i|my name|what do i study|what do i know about me|my sport|my project",
        user_text.lower(),
    )
    user = profiles.active()
    if personal and not profiles.list_all(user) and not memory.note_paths():
        answer = ("I don't have any saved memories for this profile yet. "
                  "Tell me about yourself and I'll remember it.")
        yield ("delta", {"text": answer})
        memory.log_turn("assistant", answer, mode, session_id)
        yield ("done", {"session": session_id, "text": answer})
        return

    if researchloop.needs_research(clean):
        result: dict = {}
        for kind, payload in researchloop.run_stream(clean, model=model):
            if kind == "event":
                yield ("research", payload)
            else:
                result = payload
        if result:
            answer = result.get("answer") or "(no answer)"
            yield ("delta", {"text": answer})
            memory.log_turn("assistant", answer, mode, session_id)
            memory.update_session(session_id)
            yield ("done", {"session": session_id, "text": answer,
                            "research": result})
            threading.Thread(target=_journal, args=(user_text,), daemon=True).start()
            return

    used = profiles.search(profiles.active(), user_text, k=4)
    if used:
        yield ("memory", {
            "count": len(used),
            "categories": sorted({row["category"] for row in used}),
        })
    memory.update_session(session_id, mode=mode)
    if not history:
        memory.update_session(session_id, title=user_text[:70])

    answer_parts: list[str] = []
    fetched_for_skill = False
    git_prompts: set[str] = set()
    company_researched = False
    company_nudged = False
    try:
        # Action requests use the goal-driven executor for every model: it
        # plans, validates and replans multi-tool work before any native call.
        if agent.needs_actions(clean) and os.getenv("ATLAS_USE_GOALRUNNER", "1") != "0":
            import goalrunner
            goal_events: list[dict] = []
            outcome = goalrunner.run(clean, model=model,
                                     on_event=lambda item: goal_events.append(item))
            for item in goal_events:
                yield ("goal", item)
            if outcome["steps"]:
                for step in outcome["steps"]:
                    yield ("tool", {
                        "name": step["tool"], "result": step["text"],
                        "ok": step["ok"],
                        "status": "ok" if step["ok"] else "error",
                        "args": json.dumps(step["args"])[:220],
                    })
                text = outcome["answer"]
                yield ("delta", {"text": text})
                yield ("research", {**tracker.summary(),
                                    "actions": outcome["step_count"], "period": label})
                memory.log_turn("assistant", text, mode, session_id)
                memory.update_session(session_id)
                yield ("done", {"session": session_id, "text": text})
                threading.Thread(target=_journal, args=(user_text,), daemon=True).start()
                return

        for _ in range(4):  # bounded multi-tool loop
            content, calls = yield from _tool_round(messages, session_id, user_text, model)
            if not calls:
                if tracker.blocked() and tracker.can_auto_search():
                    queries = freshness.suggest_queries(clean)
                    index = tracker.auto_searches
                    query = (queries[index] if index < len(queries)
                             else (queries[0] if queries else f"{label} news"))
                    tracker.auto_searches += 1
                    cid = f"auto_search_{tracker.auto_searches}"
                    auto, info = freshness.auto_tool_messages(
                        "web_search", {"query": query}, cid
                    )
                    messages.extend(auto)
                    tracker.note_call("web_search")
                    tracker.note_result("web_search", info["ok"], info["text"])
                    messages.append({"role": "user", "content": freshness.grounding_note()})
                    yield ("tool", {"name": "web_search", "result": info["text"],
                                    "ok": info["ok"], "status": "ok" if info["ok"] else "error",
                                    "args": json.dumps({"query": query})})
                    continue
                if tracker.blocked():
                    correction = tracker.correct()
                    if correction:
                        messages.append({"role": "user", "content": correction})
                        continue
                    answer = freshness.failure(label)
                    answer_parts = [answer]
                    yield ("replace", {"text": answer})
                    break
                if tracker.can_auto_fetch() and tracker.last_search:
                    url = freshness.first_url(tracker.last_search)
                    if url:
                        tracker.auto_fetches += 1
                        cid = f"auto_fetch_{tracker.auto_fetches}"
                        auto, info = freshness.auto_tool_messages(
                            "web_fetch", {"url": url}, cid
                        )
                        messages.extend(auto)
                        tracker.note_call("web_fetch")
                        messages.append({"role": "user", "content": freshness.grounding_note()})
                        yield ("tool", {"name": "web_fetch", "result": info["text"],
                                        "ok": info["ok"], "status": "ok" if info["ok"] else "error",
                                        "args": json.dumps({"url": url})})
                        continue
                nudge = tracker.fetch_nudge()
                if nudge:
                    messages.append({"role": "user", "content": nudge})
                if company_researched and not company_nudged:
                    company_nudged = True
                    messages.append({"role": "user", "content":
                        "Use the company_research digest above to write the report now. "
                        "Include sections and name at least two real source URLs. "
                        "Do not call more tools."})
                    continue
                if not planned and steps == 0 and not tracker.blocked():
                    planned = True
                    # Last-resort one-shot planner if the goal executor found
                    # no safe step.
                    action_plan = agent.plan(clean)
                    if action_plan["actions"]:
                        steps += len(action_plan["actions"])
                        done = agent.execute(action_plan["actions"])
                        for item in done:
                            messages.append({"role": "assistant", "content": "", "tool_calls": [{
                                "id": item["id"], "type": "function",
                                "function": {"name": item["name"],
                                             "arguments": json.dumps(item["args"])},
                            }]})
                            messages.append({"role": "tool", "tool_call_id": item["id"],
                                             "content": item["text"]})
                            yield ("tool", {"name": item["name"], "result": item["text"],
                                            "ok": item["ok"],
                                            "status": "ok" if item["ok"] else "error",
                                            "args": json.dumps(item["args"])[:220]})
                        report = [
                            {"role": "system", "content": agent.REPORT_SYSTEM},
                            {"role": "user", "content":
                             "User request: " + clean + "\n\nCompleted tool results:\n"
                             + "\n".join(f"- {i['name']}: {i['text'][:400]}" for i in done)
                             + "\n\nReport concisely in past tense."},
                        ]
                        from llm import chat as plain
                        reply = plain(report, None, model=model)
                        text = (reply.content or action_plan["answer"] or "Done.").strip()
                        answer_parts = [text]
                        yield ("delta", {"text": text})
                        yield ("research", {**tracker.summary(), "actions": len(done),
                                            "period": label})
                        break
                answer_parts.append(content)
                break

            messages.append({
                "role": "assistant",
                "content": content,
                "tool_calls": [
                    {"id": c["id"] or f"call_{i}", "type": "function",
                     "function": {"name": c["name"], "arguments": c["arguments"] or "{}"}}
                    for i, c in enumerate(calls)
                ],
            })

            for i, call in enumerate(calls):
                try:
                    args = json.loads(call["arguments"] or "{}")
                except json.JSONDecodeError:
                    args = {}
                if call["name"] == "company_research":
                    wanted = research.extract_company(user_text)
                    if wanted:
                        args["company"] = wanted
                git_action = args.get("action") if call["name"] == "git" else {
                    "git_status": "status", "git_diff": "diff"}.get(call["name"])
                call_id = call["id"] or f"call_{i}"
                level = registry.permission(call["name"], args)
                approved = level != "ASK"
                if not approved:
                    token = _request_permission(call["name"], args, call_id)
                    yield ("permission", {
                        "token": token, "tool": call["name"], "call_id": call_id,
                        "preview": json.dumps(args, ensure_ascii=False)[:220],
                    })
                    event, _ = PENDING_PERMISSIONS[token]
                    event.wait(120)
                    _, decision = PENDING_PERMISSIONS.pop(token, (event, None))
                    approved = decision is True

                if not approved:
                    tool_text = "Permission denied by user."
                    yield ("tool", {"name": call["name"], "result": tool_text,
                                    "ok": False, "status": "denied"})
                else:
                    result = registry.run(call["name"], args, approved=True)
                    steps += 1
                    tracker.note_call(call["name"])
                    tracker.note_result(call["name"], result["ok"], registry.content(result))
                    if call["name"] == "web_fetch":
                        fetched_for_skill = True
                    if call["name"] == "company_research" and result["ok"]:
                        company_researched = True
                    if git_action == "status" and "diff" not in git_prompts:
                        git_prompts.add("diff")
                    tool_text = registry.content(result)
                    tool_outputs.append((call["name"], tool_text))
                    yield ("tool", {
                        "name": call["name"], "result": tool_text,
                        "ok": result["ok"], "status": "ok" if result["ok"] else "error",
                        "duration_ms": result["duration_ms"],
                        "args": json.dumps(args, ensure_ascii=False)[:220],
                    })
                    hint = result.get("artifact_hint")
                    if result["ok"] and hint:
                        item = artifacts.register(
                            hint.get("title", call["name"]), hint.get("kind", "file"),
                            path=hint.get("path"), chat_id=session_id,
                        )
                        yield ("artifact", item)

                messages.append({
                    "role": "tool", "tool_call_id": call_id, "content": tool_text,
                })
                active_goal = goals.current()
                if active_goal:
                    goals.update(active_goal["id"], "running",
                                 f"{call['name']}: {tool_text[:120]}")
                    yield ("goal", {
                        "id": active_goal["id"], "text": active_goal["text"],
                        "status": "running", "step": call["name"],
                    })
                nudge = tracker.fetch_nudge()
                if nudge:
                    messages.append({"role": "user", "content": nudge})
                if company_researched and not company_nudged:
                    company_nudged = True
                    messages.append({"role": "user", "content":
                        "Use the company_research digest above to write the report now. "
                        "Include sections and name at least two real source URLs. "
                        "Do not call more tools."})
                if skill_id == "github-engineer" and not tool_text.startswith("TOOL ERROR"):
                    if git_action == "status" and "diff" not in git_prompts:
                        git_prompts.add("diff")
                        messages.append({"role": "user", "content":
                            "Follow the active skill: call git with action diff now before answering."})
                    elif git_action not in ("status", "diff") and "status" not in git_prompts:
                        git_prompts.add("status")
                        messages.append({"role": "user", "content":
                            "Follow the active skill: call git with actions status and diff before answering."})
        else:
            if tracker.blocked():
                answer = freshness.failure(label)
                answer_parts = [answer]
                yield ("replace", {"text": answer})
            else:
                from llm import chat as plain
                msg = plain(messages, None, model=model)
                if msg.content:
                    answer_parts.append(msg.content)
                    yield ("delta", {"text": msg.content})

        if not "".join(answer_parts).strip() and company_researched:
            from llm import chat as plain
            msg = plain(messages, None, model=model)
            if (msg.content or "").strip():
                answer_parts.append(msg.content.strip())
                yield ("delta", {"text": msg.content.strip()})

        answer = "".join(answer_parts).strip()
        if not answer and tool_outputs:
            # Tool calls succeeded but the small model never produced a final
            # message. Report the observed results instead of "(no answer)".
            try:
                from llm import chat as plain
                report = plain(
                    [{"role": "system", "content": agent.REPORT_SYSTEM},
                     {"role": "user", "content":
                      "User request: " + clean + "\nObserved tool results:\n"
                      + "\n".join(f"- {name}: {text[:400]}" for name, text in tool_outputs[-8:])}],
                    None, model=model,
                )
                answer = (report.content or "").strip()
            except Exception:
                answer = ""
            if not answer:
                answer = "Completed: " + ", ".join(
                    f"{name} ({'ok' if not text.startswith('TOOL ERROR') else 'failed'})"
                    for name, text in tool_outputs[-8:]
                )
        answer = answer or "(no answer)"
        if company_researched and answer != "(no answer)" and "http" not in answer:
            from llm import chat as plain
            retry = plain(
                [{"role": "system", "content":
                  "Rewrite using only the company_research digest above. Include at least "
                  "two real source URLs from it. Under 600 words."},
                 {"role": "user", "content": answer}],
                None, model=model,
            )
            if "http" in (retry.content or ""):
                answer = retry.content.strip()
                yield ("replace", {"text": answer})
        if fresh or tracker.searches or tracker.fetches:
            yield ("research", {**tracker.summary(), "period": label})
        active_goal = goals.current()
        if active_goal:
            if "GOAL COMPLETE" in answer.upper():
                goals.finish(active_goal["id"])
                yield ("goal", {"id": active_goal["id"], "text": active_goal["text"],
                                "status": "done"})
            else:
                goals.update(active_goal["id"], "running", f"answer: {answer[:120]}")
        memory.log_turn("assistant", answer.replace("GOAL COMPLETE", "").strip()
                        or "(goal complete)", mode, session_id)
        memory.update_session(session_id)
        yield ("done", {"session": session_id, "text": answer})
        threading.Thread(target=_journal, args=(user_text,), daemon=True).start()
    except Exception as exc:
        traceback.print_exc()
        yield ("error", {"message": f"{type(exc).__name__}: {exc}"})


def _journal(user_text: str) -> None:
    try:
        for fact in librarian.extract(user_text):
            user = profiles.active()
            if not memory.find_note(fact):
                memory.remember(fact, ["auto"])
            profiles.add(
                user, profiles.infer_category(fact), fact,
                source="user statement", confidence=0.75,
            )
    except Exception:
        pass


# ---------------------------------------------------------------- http


class Handler(BaseHTTPRequestHandler):
    server_version = "atlas"

    def _legacy_access(self):
        path = urlparse(self.path).path
        if path.startswith('/api/') or path in {'/workspace','/protocol'}:
            try:
                personal_api.guard(self)
            except PermissionError:
                self._json({'error': 'Local Workspace access required.'}, 403)
                return False
            if not personal_api.workspace_allowed(self):
                self._json({'error': 'Unlock Workspace from Atlas using the local terminal key.'}, 403)
                return False
        return True

    def setup(self):
        super().setup()
        self.connection.settimeout(30)

    def end_headers(self):
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'same-origin')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Permissions-Policy', 'camera=(), geolocation=()')
        super().end_headers()

    def log_message(self, *args):  # keep the terminal quiet
        pass

    # -- helpers -------------------------------------------------

    def _json(self, data, status=200):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        try:
            return json.loads(self.rfile.read(length))
        except json.JSONDecodeError:
            return {}

    def _sse(self, event: str, data: dict):
        payload = f"event: {event}\ndata: {json.dumps(data)}\n\n"
        self.wfile.write(payload.encode())
        self.wfile.flush()

    # -- routing -------------------------------------------------

    def do_GET(self):
        if personal_api.serve(self):
            return
        if not self._legacy_access():
            return
        path = urlparse(self.path).path
        try:
            if path == "/":
                return self._file(WEB / "personal.html")
            if path == "/workspace":
                return self._file(WEB / "index.html")
            if path.startswith('/assets/'):
                asset = (WEB / path.lstrip('/')).resolve()
                if not asset.is_relative_to((WEB / 'assets').resolve()):
                    return self._json({'error':'not found'},404)
                return self._file(asset)
            if path in {"/personal.js", "/personal.css", "/manifest.webmanifest", "/sw.js", "/atlas-icon.svg"}:
                return self._file(WEB / path.lstrip("/"))
            if path in {"/app.js", "/style.css", "/slash.js", "/browser.js"}:
                return self._file(WEB / path.lstrip("/"))
            if path in {"/vendor/terminal.bundle.js", "/vendor/terminal.bundle.css"}:
                return self._file(WEB / path.lstrip("/"))
            if path == "/protocol":
                return self._file(WEB / "protocol.html")
            if path == "/api/protocol/overview":
                from protocol import studio
                return self._json(studio.overview())
            if path == "/api/protocol/doctor":
                from protocol import studio
                query = parse_qs(urlparse(self.path).query)
                return self._json(studio.doctor(
                    chain=(query.get("chain") or [None])[0],
                    network=(query.get("network") or [None])[0],
                    rpc_url=(query.get("rpc_url") or [None])[0],
                ))
            if path == "/api/stats":
                current = models.load()
                return self._json({
                    **memory.stats(),
                    "model": current["model"],
                    "where": current["base_url"],
                    "frontier": FRONTIER_READY,
                    "modes": list(modes.MODES),
                })
            if path == "/api/profiles":
                return self._json({
                    "profiles": profiles.list_profiles(),
                    "active": profiles.active(),
                })
            if path == "/api/memories":
                category = (parse_qs(urlparse(self.path).query).get("category") or [None])[0]
                return self._json({
                    "profile": profiles.active(),
                    "memories": profiles.list_all(profiles.active(), category),
                    "categories": sorted(profiles.CATEGORIES),
                })
            if path == "/api/memories/export":
                return self._json(profiles.export(profiles.active()))
            if path == "/api/providers":
                return self._json({"providers": providers.list_presets(),
                                   "egress": egress.ledger(20)})
            if path == "/api/mcp":
                return self._json({"servers": mcpbridge.servers(),
                                   "tools": mcpbridge.catalog()})
            if path == "/api/fleet":
                return self._json({"instances": fleet.list_instances(),
                                   "shared": str(fleet.shared_drive()),
                                   "providers": providers.list_presets()})
            if path == "/api/changes":
                try:
                    root = fstools.workspace()
                    git = subprocess.run(
                        ["git", "-C", str(root), "status", "--short"],
                        capture_output=True, text=True, timeout=5,
                    ).stdout.strip().splitlines()[:40]
                    recent = []
                    cutoff = time.time() - 1800
                    for item in root.iterdir():
                        try:
                            if item.is_file() and item.stat().st_mtime >= cutoff:
                                recent.append(item.name)
                        except OSError:
                            continue
                    drive_rows = sharetools.run({"action": "list", "path": "."})
                    return self._json({
                        "workspace": str(root), "git": git,
                        "recent": recent[:15],
                        "drive": drive_rows,
                    })
                except Exception as exc:
                    return self._json({"error": str(exc)}, 500)
            if path == "/api/drive":
                try:
                    listing = sharetools.run({"action": "list", "path": "."})
                except Exception as exc:
                    listing = str(exc)
                return self._json({"path": str(fleet.shared_drive()),
                                   "listing": listing})
            if path == "/api/models":
                query = parse_qs(urlparse(self.path).query)
                other = (query.get("base_url") or [None])[0]
                if other:
                    return self._json({
                        "base_url": other,
                        "model": models.load()["model"],
                        "models": models.list_models(other, ""),
                        "reachable": bool(models.list_models(other, "")),
                    })
                return self._json(models.describe())
            if path == "/api/models/inventory":
                return self._json(modelinventory.discover())
            if path == "/api/training":
                return self._json(trainingstatus.status())
            if path == "/api/hf/repo":
                query = parse_qs(urlparse(self.path).query)
                try:
                    return self._json(hfdownloads.listing(
                        (query.get("repo") or [""])[0], (query.get("type") or ["model"])[0]))
                except Exception as exc:
                    return self._json({"error": str(exc)}, 400)
            if path == "/api/hf/jobs":
                return self._json({"jobs": hfdownloads.jobs()})
            if path == "/api/goal":
                return self._json({"goal": goals.current()})
            if path == "/api/tools":
                return self._json({"tools": [
                    dict(tool, permission=registry.permission(tool["id"]))
                    for tool in registry.metadata()
                ]})
            if path == "/api/tools/activity":
                return self._json({"activity": registry.activity(300)})
            if path == "/api/permissions":
                return self._json({
                    "mode": registry.mode(),
                    "tools": {t["id"]: t["permission"] for t in registry.metadata()}
                })
            if path == "/api/skills":
                return self._json({"skills": skills.list_skills()})
            if path.startswith("/api/skills/"):
                item = skills.load_skill(unquote(path.split("/")[3]))
                return self._json({"skill": item} if item else {"error": "no such skill"},
                                  200 if item else 404)
            if path == "/api/workspace":
                return self._json(workspace.context())
            if path == "/api/workspaces":
                return self._json({"active": workspaces.active(),
                                   "workspaces": workspaces.list_workspaces()})
            if path == "/api/explorer/roots":
                return self._json({"roots": humanfiles.roots()})
            if path == "/api/terminals":
                return self._json({"terminals": ptyterminal.list_sessions()})
            if path == "/api/terminals/read":
                query = parse_qs(urlparse(self.path).query)
                try:
                    return self._json(ptyterminal.read(
                        (query.get("id") or [""])[0],
                        int((query.get("cursor") or [0])[0])))
                except (ValueError, OSError) as exc:
                    return self._json({"error": str(exc)}, 400)
            if path == "/api/explorer/list":
                query = parse_qs(urlparse(self.path).query)
                try:
                    return self._json(humanfiles.list_dir(
                        (query.get("path") or [workspaces.active()["path"]])[0],
                        hidden=(query.get("hidden") or [""])[0] == "1"))
                except (ValueError, OSError) as exc:
                    return self._json({"error": str(exc)}, 400)
            if path == "/api/explorer/read":
                try:
                    return self._json(humanfiles.read(
                        (parse_qs(urlparse(self.path).query).get("path") or [""])[0]))
                except (ValueError, OSError) as exc:
                    return self._json({"error": str(exc)}, 400)
            if path == "/api/artifacts":
                return self._json({"artifacts": artifacts.list_all()})
            if path.startswith("/api/artifacts/"):
                parts = path.split("/")
                artifact_id = unquote(parts[3])
                if len(parts) > 4 and parts[4] == "content":
                    file = artifacts.content_path(artifact_id)
                    if not file:
                        return self._json({"error": "no file content"}, 404)
                    data = file.read_bytes()
                    ctype = {
                        ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                        ".gif": "image/gif", ".svg": "image/svg+xml",
                        ".json": "application/json", ".md": "text/markdown",
                    }.get(file.suffix.lower(), "text/plain")
                    self.send_response(200)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return None
                item = artifacts.get(artifact_id)
                return self._json({"artifact": item} if item else {"error": "no such artifact"},
                                  200 if item else 404)
            if path == "/api/runtimes":
                return self._json({
                    "runtimes": models.scan_runtimes(),
                    "current": models.load()["base_url"],
                })
            if path == "/api/sessions":
                return self._json({"sessions": memory.list_sessions()})
            if path.startswith("/api/sessions/"):
                sid = unquote(path.split("/")[3])
                if not memory.session_exists(sid):
                    return self._json({"error": "no such session"}, 404)
                session = memory.get_session(sid)
                return self._json({
                    "session": session,
                    "messages": memory.session_messages(sid),
                })
            return self._json({"error": "not found"}, 404)
        except Exception as exc:
            traceback.print_exc()
            return self._json({"error": str(exc)}, 500)

    def do_POST(self):
        if personal_api.serve(self):
            return
        if not self._legacy_access():
            return
        path = urlparse(self.path).path
        body = self._body()
        try:
            if path == "/api/lifecycle":
                if self.server.browser_lease:
                    self.server.browser_lease.heartbeat()
                return self._json({"ok": True})

            if path == "/api/lifecycle/close":
                if self.server.browser_lease:
                    self.server.browser_lease.close()
                return self._json({"ok": True}, 202)

            if path == "/api/drive/read":
                try:
                    text = sharetools.run({"action": "read", "path": body.get("path", ".")})
                    return self._json({"path": body.get("path"), "text": text})
                except Exception as exc:
                    return self._json({"error": str(exc)}, 400)
            if path == "/api/drive/write":
                try:
                    text = sharetools.run({
                        "action": "write", "path": body.get("path", ""),
                        "content": body.get("content", ""),
                    })
                    return self._json({"ok": True, "result": text})
                except Exception as exc:
                    return self._json({"error": str(exc)}, 400)

            if path == "/api/fleet":
                action = body.get("action") or "list"
                if action == "create":
                    try:
                        row = fleet.create(
                            body.get("label", ""), body.get("workspace", ""),
                            body.get("provider", "ollama"), body.get("model", ""),
                            body.get("role", "general"),
                        )
                        return self._json({"ok": True, "instance": row}, 201)
                    except Exception as exc:
                        return self._json({"error": str(exc)}, 400)
                if action == "start":
                    try:
                        return self._json({"ok": True,
                                           "instance": fleet.start(body.get("id", ""))})
                    except Exception as exc:
                        return self._json({"error": str(exc)}, 400)
                if action == "stop":
                    return self._json({"ok": fleet.stop(body.get("id", ""))})
                if action == "remove":
                    return self._json({"ok": fleet.remove(body.get("id", ""))})
                return self._json({"instances": fleet.list_instances()})

            if path == "/api/fleet/goal":
                try:
                    return self._json(fleet.orchestrate(
                        body.get("goal", ""), body.get("ids"),
                    ))
                except Exception as exc:
                    return self._json({"error": str(exc)}, 400)

            if path == "/api/privacy/check":
                text = body.get("text", "")
                verdict = frontierpolicy.check(text)
                safe, prepared = frontierpolicy.prepare(text)
                return self._json({
                    **verdict,
                    "would_send": (safe if verdict["decision"] == "allow" else
                                   frontierpolicy.redact(text) if safe else None),
                })

            if path == "/api/codebridge":
                return self._json(codebridge.run(
                    body.get("request", ""), model=body.get("model"),
                    execute=bool(body.get("execute", True)),
                ))

            if path == "/api/fleet/tournament":
                try:
                    return self._json(fleet.tournament(
                        body.get("goal", ""), body.get("ids"),
                    ))
                except Exception as exc:
                    return self._json({"error": str(exc)}, 400)

            if path == "/api/bridge":
                return self._json(bridge.run(
                    body.get("question", ""), model=body.get("model"),
                    refine=bool(body.get("refine", True)),
                ))

            if path == "/api/providers/select":
                preset = providers.get(body.get("provider", ""))
                if not preset:
                    return self._json({"error": "unknown provider"}, 404)
                key = providers.api_key(preset)
                if not preset["local"] and not key:
                    return self._json({
                        "error": f"set {preset['key_env']} in .env first",
                        "install": preset["install"],
                    }, 400)
                available = models.list_models(preset["base_url"], key, timeout=4)
                models.save(base_url=preset["base_url"], model=available[0] if available else "")
                if not preset["local"]:
                    egress.approve_remote()
                return self._json({
                    "ok": True, "provider": preset["name"],
                    "egress": preset["egress"], **models.describe(),
                })

            if path == "/api/providers/key":
                try:
                    variable = providers.save_key(body.get("provider", ""), body.get("api_key", ""))
                    return self._json({"ok": True, "key_env": variable})
                except ValueError as exc:
                    return self._json({"error": str(exc)}, 400)

            if path == "/api/mcp":
                action = body.get("action", "connect")
                try:
                    if action == "remove":
                        return self._json({"ok": mcpbridge.remove(str(body.get("name", "")))})
                    if action == "refresh":
                        return self._json({"ok": True, "tools": mcpbridge.refresh(str(body.get("name", "")))})
                    tools = mcpbridge.connect(
                        body.get("name", ""), body.get("transport", ""),
                        body.get("target", ""), body.get("args", []),
                        body.get("token", ""),
                    )
                    return self._json({"ok": True, "tools": tools})
                except Exception as exc:
                    return self._json({"error": str(exc)}, 400)

            if path == "/api/profiles":
                action = body.get("action") or "switch"
                if action == "create":
                    profile_id = profiles.create(body.get("name", ""))
                    profiles.switch(profile_id)
                    return self._json({"id": profile_id}, 201)
                profiles.switch(body.get("id", ""))
                return self._json({"ok": True, "active": profiles.active()})

            if path == "/api/memories":
                memory_id, status = profiles.add(
                    profiles.active(),
                    body.get("category", "temporary"),
                    body.get("content", ""),
                    confidence=float(body.get("confidence", 0.7)),
                )
                return self._json({"id": memory_id, "status": status}, 201)
            if path == "/api/memories/import":
                saved = 0
                for item in body.get("items", []):
                    try:
                        profiles.add(
                            profiles.active(), item.get("category", "temporary"),
                            item.get("content", ""), source=item.get("source", "import"),
                            confidence=float(item.get("confidence", 0.6)),
                            created=item.get("created"),
                        )
                        saved += 1
                    except ValueError:
                        continue
                return self._json({"ok": True, "saved": saved})
            if path == "/api/memories/clear":
                return self._json({"deleted": profiles.clear(profiles.active())})

            if path == "/api/goal":
                action = body.get("action") or "status"
                if action == "set":
                    item = goals.create(body.get("text", ""))
                    return self._json({"goal": item}, 201)
                if action == "clear":
                    item = goals.current()
                    if item:
                        goals.finish(item["id"])
                    return self._json({"ok": True})
                return self._json({"goal": goals.current()})

            if path == "/api/tools/permission":
                ok = decide_permission(body.get("token", ""), body.get("allow") is True)
                return self._json({"ok": ok})
            if path == "/api/permissions":
                try:
                    level = registry.set_permission(body.get("id", ""), body.get("permission", ""))
                except ValueError as exc:
                    return self._json({"error": str(exc)}, 400)
                return self._json({"ok": True, "permission": level})
            if path == "/api/tools/config":
                try:
                    workspace = fstools.configure_workspace(body.get("workspace", ""))
                except fstools.ToolError as exc:
                    return self._json({"error": str(exc)}, 400)
                return self._json({"ok": True, "workspace": workspace})

            if path == "/api/workspaces":
                try:
                    action = body.get("action", "open")
                    if action == "open":
                        item = workspaces.open_folder(body.get("path", ""))
                    elif action == "create":
                        item = workspaces.create(body.get("path", ""))
                    elif action == "switch":
                        item = workspaces.switch(body.get("id", ""))
                    elif action == "close":
                        workspaces.close(body.get("id", ""))
                        item = workspaces.active()
                    else:
                        raise ValueError("unknown workspace action")
                    return self._json({"ok": True, "active": item,
                                       "workspaces": workspaces.list_workspaces()})
                except ValueError as exc:
                    return self._json({"error": str(exc)}, 400)

            if path == "/api/explorer":
                try:
                    action = body.get("action", "")
                    if action == "save":
                        result = humanfiles.save(body.get("path", ""), body.get("content", ""),
                                                 modified=body.get("modified"))
                    elif action == "create":
                        result = humanfiles.create(body.get("path", ""),
                                                   directory=body.get("directory") is True)
                    elif action == "move":
                        result = humanfiles.move(body.get("path", ""), body.get("destination", ""))
                    elif action == "delete":
                        result = humanfiles.delete(body.get("path", ""), body.get("confirmation", ""))
                    elif action == "search":
                        result = humanfiles.search(body.get("path", ""), body.get("query", ""),
                                                   hidden=body.get("hidden") is True)
                    else:
                        raise ValueError("unknown explorer action")
                    return self._json({"ok": True, **result})
                except (ValueError, OSError) as exc:
                    return self._json({"error": str(exc)}, 400)

            if path == "/api/terminals":
                try:
                    action = body.get("action", "create")
                    if action == "create":
                        return self._json(ptyterminal.create(
                            body.get("cwd"), body.get("cols", 100), body.get("rows", 30)), 201)
                    session_id = body.get("id", "")
                    if action == "write":
                        ptyterminal.write(session_id, body.get("data", ""))
                    elif action == "resize":
                        ptyterminal.resize(session_id, body.get("cols", 100), body.get("rows", 30))
                    elif action == "close":
                        ptyterminal.close(session_id)
                    else:
                        raise ValueError("unknown terminal action")
                    return self._json({"ok": True})
                except (ValueError, OSError) as exc:
                    return self._json({"error": str(exc)}, 400)

            if path == "/api/tools/run":
                tool_id = str(body.get("id", ""))
                args = body.get("args", {})
                if not isinstance(args, dict):
                    return self._json({"error": "args must be an object"}, 400)
                # Pressing Run is approval for this one invocation only.
                return self._json(registry.run(tool_id, args, approved=True))

            if path == "/api/settings":
                saved = models.save(
                    base_url=body.get("base_url", ""),
                    api_key=body.get("api_key", ""),
                    model=body.get("model", ""),
                )
                return self._json({"ok": True, **models.describe(),
                                   "saved": {"base_url": saved["base_url"],
                                             "model": saved["model"]}})
            if path == "/api/models/paths":
                try:
                    return self._json({"paths": modelinventory.add_path(str(body.get("path", "")))})
                except ValueError as exc:
                    return self._json({"error": str(exc)}, 400)
            if path == "/api/hf/token":
                try:
                    hfdownloads.save_token(str(body.get("token", "")))
                    return self._json({"ok": True})
                except ValueError as exc:
                    return self._json({"error": str(exc)}, 400)
            if path == "/api/hf/download":
                try:
                    return self._json(hfdownloads.start(str(body.get("repo", "")),
                        str(body.get("file", "")), str(body.get("destination", "")),
                        str(body.get("type", "model"))))
                except Exception as exc:
                    return self._json({"error": str(exc)}, 400)
            if path == "/api/hf/cancel":
                try:
                    return self._json(hfdownloads.cancel(str(body.get("id", ""))))
                except ValueError as exc:
                    return self._json({"error": str(exc)}, 400)
            if path == "/api/permissions/mode":
                try:
                    return self._json({"mode": registry.set_mode(str(body.get("mode", "")))})
                except ValueError as exc:
                    return self._json({"error": str(exc)}, 400)

            if path == "/api/sessions/delete":
                ids = body.get("ids")
                if not isinstance(ids, list):
                    return self._json({"error": "ids must be a list"}, 400)
                deleted, failed = [], []
                for raw in ids[:500]:
                    sid = str(raw)
                    try:
                        memory.delete_session(sid)
                        deleted.append(sid)
                    except (ValueError, OSError):
                        failed.append(sid)
                return self._json({"deleted": deleted, "failed": failed})

            if path == "/api/sessions":
                mode = modes.canonical(body.get("mode") or "")
                sid = memory.create_session(mode=mode, model=body.get("model"))
                return self._json({"id": sid}, 201)

            if path == "/api/models/pull":
                name = (body.get("model") or "").strip()
                if not name:
                    return self._json({"error": "which model?"}, 400)

                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "close")
                self.end_headers()
                try:
                    for event in models.pull(name):
                        if event.get("error"):
                            self._sse("error", {"message": event["error"]})
                            return
                        self._sse("pull", {
                            "status": event.get("status", ""),
                            "completed": event.get("completed") or 0,
                            "total": event.get("total") or 0,
                        })
                    self._sse("done", {"model": name, "models": models.describe()["models"]})
                except (BrokenPipeError, ConnectionResetError):
                    pass
                except Exception as exc:
                    self._sse("error", {"message": str(exc)})
                return

            if path == "/api/chat":
                sid = body.get("session_id") or ""
                text = (body.get("message") or "").strip()
                if not memory.session_exists(sid):
                    return self._json({"error": "no such session"}, 404)
                if not text:
                    return self._json({"error": "empty message"}, 400)

                session = memory.get_session(sid) or {}
                mode = modes.canonical(body.get("mode") or session.get("mode") or "")
                model = body.get("model") or session.get("model") or None
                if body.get("model"):
                    memory.update_session(sid, model=body["model"])

                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "close")
                self.end_headers()

                try:
                    for event, data in stream_turn(sid, text, mode, model):
                        self._sse(event, data)
                except (BrokenPipeError, ConnectionResetError):
                    pass  # user hit stop
                return

            return self._json({"error": "not found"}, 404)
        except Exception as exc:
            traceback.print_exc()
            return self._json({"error": str(exc)}, 500)

    def do_PATCH(self):
        if personal_api.serve(self):
            return
        if not self._legacy_access():
            return
        path = urlparse(self.path).path
        body = self._body()
        if path.startswith("/api/memories/"):
            try:
                memory_id = int(unquote(path.split("/")[3]))
                updated = profiles.update(
                    memory_id, profiles.active(), body.get("content"),
                    category=body.get("category"),
                )
                return self._json({"memory": updated})
            except (ValueError, TypeError) as exc:
                return self._json({"error": str(exc)}, 400)
        if not path.startswith("/api/sessions/"):
            return self._json({"error": "not found"}, 404)
        sid = unquote(path.split("/")[3])
        if not memory.session_exists(sid):
            return self._json({"error": "no such session"}, 404)
        try:
            memory.update_session(sid, title=body.get("title"), mode=body.get("mode"), model=body.get("model"))
            return self._json({"ok": True})
        except Exception as exc:
            return self._json({"error": str(exc)}, 400)

    def do_DELETE(self):
        if personal_api.serve(self):
            return
        if not self._legacy_access():
            return
        path = urlparse(self.path).path
        if path.startswith("/api/artifacts/"):
            return self._json({"ok": artifacts.delete(unquote(path.split("/")[3]))})
        if path.startswith("/api/memories/"):
            try:
                memory_id = int(unquote(path.split("/")[3]))
            except ValueError:
                return self._json({"error": "bad memory id"}, 400)
            return self._json({"ok": profiles.forget(memory_id, profiles.active())})
        if not path.startswith("/api/sessions/"):
            return self._json({"error": "not found"}, 404)
        sid = unquote(path.split("/")[3])
        try:
            memory.delete_session(sid)
            return self._json({"ok": True})
        except ValueError as exc:
            return self._json({"error": str(exc)}, 400)

    # -- static --------------------------------------------------

    def _file(self, path: Path):
        if not path.exists():
            return self._json({"error": "not found"}, 404)
        data = path.read_bytes()
        ctype = {
            ".html": "text/html; charset=utf-8",
            ".js": "text/javascript; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".svg": "image/svg+xml",
            ".png": "image/png",
            ".woff2": "font/woff2",
            ".woff": "font/woff",
            ".ttf": "font/ttf",
            ".webmanifest": "application/manifest+json",
        }.get(path.suffix, "application/octet-stream")
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)


def _watch_browser(server: AtlasHTTPServer, lease: BrowserLease) -> None:
    while not lease.should_stop():
        time.sleep(1)
    print("\n  browser closed · stopping localhost server")
    server.shutdown()


def main() -> int:
    global PORT
    personal_store.migrate()
    args = sys.argv[1:]
    if "--port" in args:
        PORT = int(args[args.index("--port") + 1])
    # Local-only by default. Containers and deliberately exposed servers set
    # Remote/container binding requires an explicitly trusted HTTPS proxy.
    host = os.getenv("ATLAS_HOST", "127.0.0.1").strip() or "127.0.0.1"

    if host not in ("127.0.0.1", "::1", "localhost") and not (os.getenv("ATLAS_TRUST_PROXY")=="1" and os.getenv("ATLAS_PUBLIC_ORIGIN", "").startswith("https://") and os.getenv("ATLAS_PROXY_IPS")):
        raise SystemExit("Remote binding requires ATLAS_TRUST_PROXY=1, an HTTPS ATLAS_PUBLIC_ORIGIN and explicit ATLAS_PROXY_IPS. Prefer loopback behind a local proxy.")

    open_browser = "--open" in args
    exit_with_browser = open_browser and "--stay-open" not in args

    if open_browser:
        threading.Timer(1.0, lambda: webbrowser.open(f"http://localhost:{PORT}")).start()

    try:
        server = AtlasHTTPServer((host, PORT), Handler)
    except OSError as exc:
        if exc.errno != errno.EADDRINUSE:
            raise
        print(f"atlas web is already using http://localhost:{PORT}")
        print(f"  inspect: lsof -nP -iTCP:{PORT} -sTCP:LISTEN")
        print("  stop the listed PID with: kill <PID>")
        return 1
    if exit_with_browser:
        server.browser_lease = BrowserLease()
        threading.Thread(
            target=_watch_browser,
            args=(server, server.browser_lease),
            daemon=True,
        ).start()

    shown = "localhost" if host in ("127.0.0.1", "0.0.0.0", "::") else host
    print(f"  Local Workspace key: {personal_api.WORKSPACE_KEY}")
    print("  Enter this key in Atlas to authorize access to this computer.")
    print(f"atlas web · http://{shown}:{PORT} · {MODEL}")
    if host not in ("127.0.0.1", "::1"):
        print("  listening on all interfaces · put a VPN or auth proxy in front")
    if exit_with_browser:
        print("  closes automatically with the browser · ctrl-c also stops it")
    else:
        print("  ctrl-c to stop")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nbye")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
