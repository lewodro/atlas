import {
  lazy,
  Suspense,
  useCallback,
  useDeferredValue,
  useEffect,
  useRef,
  useState,
  useTransition,
  type FormEvent,
} from "react";
import { createRoot } from "react-dom/client";
import {
  ArrowDown,
  ArrowRight,
  ArrowUp,
  ArrowUpRight,
  BookOpen,
  Check,
  ChevronDown,
  Compass,
  Copy,
  CornerUpLeft,
  FileText,
  Focus,
  HardDrive,
  History,
  Menu,
  MessageSquare,
  Mic,
  PanelLeftClose,
  Paperclip,
  Plus,
  RefreshCw,
  Search,
  Settings2,
  Shield,
  Square,
  Trash2,
  X,
} from "lucide-react";
import { api, ApiError, stream } from "./api";
import { Auth } from "./auth";
import {
  AtlasMark,
  ErrorBoundary,
  Modal,
  type PresenceState,
} from "./primitives";
const RichText = lazy(() =>
  import("./markdown").then((module) => ({ default: module.RichText })),
);
import { Settings, WorkspaceGate } from "./settings";
import type {
  Account,
  Attachment,
  Context,
  Conversation,
  Environment,
  Memory,
  Message,
  Provider,
} from "./types";
import "./style.css";
import "katex/dist/katex.min.css";
const MemoryEnvironment = lazy(() => import("./memory"));
type Me = { account: Account; provider: Provider; workspace: boolean };
type SpeechResult = { results: ArrayLike<ArrayLike<{ transcript: string }>> };
type Recognition = {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  onresult: ((e: SpeechResult) => void) | null;
  onerror: ((e: { error: string }) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
};
type SpeechWindow = Window & {
  SpeechRecognition?: new () => Recognition;
  webkitSpeechRecognition?: new () => Recognition;
};
const Speech =
  (window as SpeechWindow).SpeechRecognition ||
  (window as SpeechWindow).webkitSpeechRecognition;
function stored(key: string, fallback: string) {
  try {
    return localStorage.getItem(key) || fallback;
  } catch {
    return fallback;
  }
}
function App() {
  const [me, setMe] = useState<Me | null>(null),
    [loading, setLoading] = useState(true),
    [environment, setEnvironment] = useState<Environment>("personal"),
    [conversations, setConversations] = useState<Conversation[]>([]),
    [memories, setMemories] = useState<Memory[]>([]),
    [cid, setCid] = useState<string | null>(null),
    [messages, setMessages] = useState<Message[]>([]),
    [draft, setDraft] = useState(""),
    [temporary, setTemporary] = useState(false),
    [useMemory, setUseMemory] = useState(true),
    [webSearch, setWebSearch] = useState(false),
    [menu, setMenu] = useState(false),
    [compact, setCompact] = useState(
      () => matchMedia("(max-width:800px)").matches,
    ),
    [commands, setCommands] = useState(false),
    [commandQuery, setCommandQuery] = useState(""),
    [historyOpen, setHistoryOpen] = useState(true),
    [search, setSearch] = useState(""),
    [searchResults, setSearchResults] = useState<Conversation[] | null>(null),
    [busy, setBusy] = useState(false),
    [presence, setPresence] = useState<PresenceState>("ready"),
    [toast, setToast] = useState(""),
    [error, setError] = useState(""),
    [settings, setSettings] = useState(false),
    [workspace, setWorkspace] = useState(false),
    [lens, setLens] = useState<Context[] | null>(null),
    [selectedMemory, setSelectedMemory] = useState<Message | null>(null),
    [memoryText, setMemoryText] = useState(""),
    [memoryConfirmed, setMemoryConfirmed] = useState(false),
    [filePreview, setFilePreview] = useState<
      (Attachment & { content: string }) | null
    >(null),
    [onboarding, setOnboarding] = useState(false),
    [theme, setTheme] = useState(() => stored("atlas.appearance", "system")),
    [models, setModels] = useState<string[]>([]),
    [model, setModel] = useState(""),
    [attachments, setAttachments] = useState<Attachment[]>([]),
    [options, setOptions] = useState(false),
    [listening, setListening] = useState(false),
    [online, setOnline] = useState(navigator.onLine),
    [nearBottom, setNearBottom] = useState(true),
    [deleteChat, setDeleteChat] = useState<Conversation | null>(null);
  const [, startTransition] = useTransition(),
    filter = useDeferredValue(search.toLowerCase()),
    controller = useRef<AbortController | null>(null),
    requestId = useRef(""),
    frame = useRef(0),
    scroller = useRef<HTMLDivElement>(null),
    textarea = useRef<HTMLTextAreaElement>(null),
    fileInput = useRef<HTMLInputElement>(null),
    recognition = useRef<Recognition | null>(null),
    toastTimer = useRef<ReturnType<typeof setTimeout> | null>(null),
    cancellation = useRef<Promise<unknown>>(Promise.resolve());
  const notify = useCallback((text: string) => {
    setToast(text);
    if (toastTimer.current) clearTimeout(toastTimer.current);
    toastTimer.current = setTimeout(() => setToast(""), 5000);
  }, []);
  const refreshMe = useCallback(async () => {
    const r = await api<Me>("me");
    setMe(r);
    setModel((m) => m || r.provider.model);
  }, []);
  const refreshMemories = useCallback(async () => {
    const r = await api<{ memories: Memory[] }>("memories");
    setMemories(r.memories);
  }, []);
  const refreshConversations = useCallback(async () => {
    const r = await api<{ conversations: Conversation[] }>("conversations");
    setConversations(r.conversations);
  }, []);
  function draftKey(id: string | null, temp = temporary) {
    return `atlas.draft.${me?.account.id}.${temp ? "temporary" : id || "new"}`;
  }
  function persistDraft(value: string, id = cid, temp = temporary) {
    setDraft(value);
    try {
      sessionStorage.setItem(draftKey(id, temp), value);
    } catch {
      /* Storage can be unavailable in private browsing. */
    }
  }
  function loadDraft(id: string | null, temp = false) {
    try {
      return sessionStorage.getItem(draftKey(id, temp)) || "";
    } catch {
      return "";
    }
  }
  function resetLocal() {
    controller.current?.abort();
    requestId.current = "";
    recognition.current?.stop();
    try {
      for (const k of Object.keys(sessionStorage))
        if (k.startsWith(`atlas.draft.${me?.account.id}.`))
          sessionStorage.removeItem(k);
    } catch {}
    setMe(null);
    setMessages([]);
    setMemories([]);
    setConversations([]);
    setCid(null);
    setDraft("");
    setAttachments([]);
    setLens(null);
    setFilePreview(null);
    setSelectedMemory(null);
    setOnboarding(false);
    setTemporary(false);
    setSettings(false);
    setBusy(false);
  }
  useEffect(() => {
    void refreshMe()
      .catch((e) => {
        if (!(e instanceof ApiError && e.status === 401))
          setError("Could not reach Atlas. Check your connection and reload.");
      })
      .finally(() => setLoading(false));
    return () => {
      controller.current?.abort();
      recognition.current?.stop();
    };
  }, [refreshMe]);
  useEffect(() => {
    if (!me) return;
    void Promise.all([refreshMemories(), refreshConversations()]).catch((e) =>
      notify((e as Error).message),
    );
    void api<{ models: string[] }>("models")
      .then((r) => setModels(r.models))
      .catch(() => {});
    try {
      if (!localStorage.getItem(`atlas.welcome.${me.account.id}`))
        setOnboarding(true);
    } catch {
      setOnboarding(true);
    }
  }, [me?.account.id, refreshMemories, refreshConversations, notify]);
  useEffect(() => {
    if (!me) return;
    let previous: string | null = null;
    try {
      previous = sessionStorage.getItem("atlas.active." + me.account.id);
    } catch {}
    if (previous && previous !== "new") void openConversation(previous);
    else setDraft(loadDraft(null, false));
  }, [me?.account.id]);
  useEffect(() => {
    if (me && !temporary)
      try {
        sessionStorage.setItem("atlas.active." + me.account.id, cid || "new");
      } catch {}
  }, [cid, temporary, me?.account.id]);
  useEffect(() => {
    const media = matchMedia("(prefers-color-scheme: dark)");
    const apply = () => {
      document.documentElement.dataset.mode =
        theme === "system" ? (media.matches ? "dark" : "light") : theme;
      document
        .querySelector("meta[name=theme-color]")
        ?.setAttribute(
          "content",
          document.documentElement.dataset.mode === "dark"
            ? "#172322"
            : "#f5f3ee",
        );
    };
    apply();
    media.addEventListener("change", apply);
    try {
      localStorage.setItem("atlas.appearance", theme);
    } catch {}
    return () => media.removeEventListener("change", apply);
  }, [theme]);
  useEffect(() => {
    const media = matchMedia("(max-width:800px)");
    const update = () => setCompact(media.matches);
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, []);
  useEffect(() => {
    const keyboard = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setCommands((v) => !v);
      }
      if (event.key === "Escape" && menu) {
        setMenu(false);
      }
    };
    document.addEventListener("keydown", keyboard);
    return () => document.removeEventListener("keydown", keyboard);
  }, [menu]);
  useEffect(() => {
    const update = () => setOnline(navigator.onLine);
    window.addEventListener("online", update);
    window.addEventListener("offline", update);
    return () => {
      window.removeEventListener("online", update);
      window.removeEventListener("offline", update);
    };
  }, []);
  useEffect(() => {
    const a = textarea.current;
    if (a) {
      a.style.height = "auto";
      a.style.height = Math.min(a.scrollHeight, 180) + "px";
    }
  }, [draft]);
  useEffect(() => {
    if (nearBottom && scroller.current)
      scroller.current.scrollTop = scroller.current.scrollHeight;
  }, [messages, nearBottom]);
  useEffect(() => {
    if (!filter) {
      setSearchResults(null);
      return;
    }
    const abort = new AbortController();
    const timer = setTimeout(() => {
      void api<{ conversations: Conversation[] }>(
        `search?q=${encodeURIComponent(filter)}`,
        "GET",
        undefined,
        abort.signal,
      )
        .then((r) => setSearchResults(r.conversations))
        .catch(() => {});
    }, 250);
    return () => {
      clearTimeout(timer);
      abort.abort();
    };
  }, [filter]);
  useEffect(() => {
    if (!me || busy) return;
    const refresh = () => {
      void refreshConversations().catch(() => {});
      void refreshMemories().catch(() => {});
      if (cid && !temporary)
        void api<Conversation & { messages: Message[] }>("conversations/" + cid)
          .then((c) => setMessages(c.messages))
          .catch(() => {});
    };
    const onVisible = () => {
      if (document.visibilityState === "visible") refresh();
    };
    window.addEventListener("focus", refresh);
    document.addEventListener("visibilitychange", onVisible);
    const timer = setInterval(() => {
      if (document.visibilityState === "visible") refresh();
    }, 30000);
    return () => {
      window.removeEventListener("focus", refresh);
      document.removeEventListener("visibilitychange", onVisible);
      clearInterval(timer);
    };
  }, [
    me?.account.id,
    cid,
    busy,
    temporary,
    refreshConversations,
    refreshMemories,
  ]);
  async function stop() {
    const rid = requestId.current;
    controller.current?.abort();
    setBusy(false);
    setPresence("ready");
    cancelAnimationFrame(frame.current);
    if (rid) {
      requestId.current = "";
      cancellation.current = api("cancel", "POST", { request_id: rid }).catch(
        () => {},
      );
      await cancellation.current;
    }
  }
  function navigate(env: Environment) {
    if (env !== "personal")
      void refreshMemories().catch((e) => notify((e as Error).message));
    startTransition(() => {
      setEnvironment(env);
      setMenu(false);
    });
  }
  async function openConversation(id: string) {
    await stop();
    try {
      const c = await api<Conversation & { messages: Message[] }>(
        "conversations/" + id,
      );
      setCid(id);
      setTemporary(false);
      setMessages(c.messages);
      setDraft(loadDraft(id));
      setAttachments([]);
      setNearBottom(true);
      setError("");
      navigate("personal");
    } catch (e) {
      notify((e as Error).message);
    }
  }
  async function newConversation(temp = false) {
    await stop();
    setCid(null);
    setTemporary(temp);
    setMessages([]);
    setDraft(loadDraft(null, temp));
    setAttachments([]);
    setError("");
    setNearBottom(true);
    navigate("personal");
    textarea.current?.focus();
  }
  async function send(
    event?: FormEvent,
    override?: { text: string; id: string; history: Message[] },
  ) {
    event?.preventDefault();
    await cancellation.current;
    const text = (override?.text || draft).trim();
    if (!text || busy || !me) return;
    let id = override?.id || cid;
    const prior = override?.history || messages;
    const temp = override ? false : temporary;
    const sentAttachments = [...attachments];
    setError("");
    setBusy(true);
    setPresence("retrieving");
    setNearBottom(true);
    const abort = new AbortController();
    controller.current = abort;
    const rid = crypto.randomUUID();
    requestId.current = rid;
    try {
      if (!temp && !id) {
        const r = await api<{ id: string }>("conversations", "POST", {});
        id = r.id;
        setCid(id);
      }
      const user: Message = {
        id: "pending-user-" + rid,
        role: "user",
        content: text,
        context: [],
        attachments: sentAttachments,
      };
      const assistant: Message = {
        id: "pending-assistant-" + rid,
        role: "assistant",
        content: "",
        context: [],
      };
      setMessages([...prior, user, assistant]);
      persistDraft("", id, temp);
      try {
        sessionStorage.removeItem(draftKey(null, temp));
      } catch {}
      setAttachments([]);
      let answer = "",
        context: Context[] = [],
        streamError = "";
      const paint = () => {
        frame.current = 0;
        if (requestId.current === rid)
          setMessages([
            ...prior,
            user,
            { ...assistant, content: answer, context, model },
          ]);
      };
      await stream(
        {
          conversation_id: id,
          message: text,
          temporary: temp,
          history: temp
            ? prior
                .slice(-24)
                .map((m) => ({ role: m.role, content: m.content }))
            : undefined,
          request_id: rid,
          model,
          use_memory: useMemory,
          web_search: webSearch,
          attachments: sentAttachments.map((a) => a.id),
        },
        abort.signal,
        (name, data) => {
          if (requestId.current !== rid) return;
          if (name === "context") {
            context = data.items as Context[];
            setPresence("generating");
          }
          if (name === "delta") {
            answer += String(data.text || "");
            if (!frame.current) frame.current = requestAnimationFrame(paint);
          }
          if (name === "error")
            streamError = String(
              data.message || "The response was interrupted.",
            );
        },
      );
      cancelAnimationFrame(frame.current);
      paint();
      if (streamError) {
        setError(streamError);
        if (!answer) persistDraft(text, id, temp);
      }
      if (!temp && id && requestId.current === rid) {
        await refreshConversations();
        const c = await api<Conversation & { messages: Message[] }>(
          "conversations/" + id,
        );
        setMessages(c.messages);
      }
    } catch (e) {
      if ((e as Error).name !== "AbortError" && requestId.current === rid) {
        if (e instanceof ApiError && e.status === 401) {
          resetLocal();
          return;
        }
        setError((e as Error).message);
        persistDraft(text, id, temp);
        setPresence("disconnected");
      }
    } finally {
      if (requestId.current === rid) {
        requestId.current = "";
        setBusy(false);
        setPresence("ready");
      }
      cancelAnimationFrame(frame.current);
    }
  }
  async function branch(message: Message, regenerate = false) {
    if (!cid || temporary || busy) return;
    try {
      const result = await api<{ id: string }>(
        "conversations/" + cid + "/branch",
        "POST",
        { message_id: message.id },
      );
      const c = await api<Conversation & { messages: Message[] }>(
        "conversations/" + result.id,
      );
      setCid(c.id);
      setMessages(c.messages);
      setDraft(message.content);
      await refreshConversations();
      if (regenerate)
        void send(undefined, {
          text: message.content,
          id: c.id,
          history: c.messages,
        });
      else {
        persistDraft(message.content, c.id, false);
        textarea.current?.focus();
        notify("A branch is ready. Edit your message and send.");
      }
    } catch (e) {
      notify((e as Error).message);
    }
  }
  async function attachFiles(files: FileList | null) {
    if (!files?.length) return;
    if (temporary) {
      notify("Use a saved conversation to attach files.");
      return;
    }
    if (attachments.length + files.length > 4) {
      notify("Attach up to four files per message.");
      return;
    }
    for (const file of Array.from(files)) {
      if (file.size > 1_800_000) {
        notify("Choose an image under 1.8 MB or text under 64 KB.");
        continue;
      }
      try {
        const image = file.type.startsWith("image/");
        let content = await file.text();
        if (image)
          content = await new Promise<string>((resolve, reject) => {
            const reader = new FileReader();
            reader.onload = () => resolve(String(reader.result).split(",")[1]);
            reader.onerror = reject;
            reader.readAsDataURL(file);
          });
        const a = await api<Attachment>("attachment", "POST", {
          name: file.name,
          mime: image ? file.type : "text/plain",
          content,
        });
        setAttachments((prev) => [...prev, a]);
      } catch (e) {
        notify((e as Error).message);
      }
    }
    if (fileInput.current) fileInput.current.value = "";
  }
  function voice() {
    if (!Speech) return;
    if (listening) {
      recognition.current?.stop();
      return;
    }
    const r = new Speech();
    recognition.current = r;
    r.lang = navigator.language;
    r.continuous = false;
    r.interimResults = false;
    r.onresult = (e) => {
      const text = Array.from(e.results)
        .map((result) => result[0].transcript)
        .join(" ");
      persistDraft((draft + " " + text).trim());
    };
    r.onerror = (e) =>
      notify(
        e.error === "not-allowed"
          ? "Microphone access was declined. You can keep typing."
          : "Voice input is unavailable. You can keep typing.",
      );
    r.onend = () => {
      setListening(false);
      setPresence("ready");
    };
    try {
      r.start();
      setListening(true);
      setPresence("listening");
    } catch {
      notify("Voice input could not start.");
    }
  }
  async function openWorkspace(includeContext = false) {
    try {
      await stop();
      let target = "/workspace";
      if (includeContext && cid && !temporary) {
        const result = await api<{ session_id: string }>("handoff", "POST", {
          conversation_id: cid,
        });
        target += "?handoff=" + encodeURIComponent(result.session_id);
      }
      location.assign(target);
    } catch (e) {
      notify((e as Error).message);
    }
  }
  async function previewFile(id: string) {
    try {
      setFilePreview(
        await api<Attachment & { content: string }>("attachment/" + id),
      );
    } catch (e) {
      notify((e as Error).message);
    }
  }
  function closeOnboarding() {
    setOnboarding(false);
    try {
      localStorage.setItem(`atlas.welcome.${me?.account.id}`, "1");
    } catch {}
  }
  const activeConversation = conversations.find((c) => c.id === cid);
  const visibleConversations =
    searchResults ||
    conversations.filter((c) => c.title.toLowerCase().includes(filter));
  if (loading)
    return (
      <main className="boot">
        <AtlasMark size={48} />
        <span>Opening your Atlas</span>
      </main>
    );
  if (!me && !online)
    return (
      <main className="boot">
        <AtlasMark state="disconnected" size={48} />
        <h1>You’re offline.</h1>
        <p>
          Reconnect to open your Atlas. Drafts kept in this tab will be here
          when you return.
        </p>
        <button onClick={() => location.reload()}>Try again</button>
      </main>
    );
  if (!me)
    return (
      <>
        <Auth
          onSuccess={() => {
            void refreshMe().catch((e) => notify((e as Error).message));
          }}
        />
        {error && (
          <div className="connection-banner" role="alert">
            {error}
            <button onClick={() => location.reload()}>Reload</button>
          </div>
        )}
      </>
    );
  return (
    <div
      className={`atlas-shell ${historyOpen ? "" : "history-collapsed"} ${menu ? "navigation-open" : ""}`}
    >
      <a className="skip-link" href="#main-content">
        Skip to conversation
      </a>
      <nav
        className="environment-rail"
        aria-label="Atlas environments"
        inert={compact && !menu}
      >
        <button
          className="brand-mark"
          onClick={() => navigate("personal")}
          aria-label="Atlas Personal"
        >
          <AtlasMark size={36} />
        </button>
        <div className="rail-environments">
          <button
            className={environment === "personal" ? "active" : ""}
            aria-current={environment === "personal" ? "page" : undefined}
            onClick={() => navigate("personal")}
            title="Personal"
          >
            <MessageSquare size={20} />
            <span>Personal</span>
          </button>
          <button
            className={
              environment === "memory" || environment === "map" ? "active" : ""
            }
            aria-current={environment !== "personal" ? "page" : undefined}
            onClick={() => navigate("memory")}
            title="Memory"
          >
            <BookOpen size={20} />
            <span>Memory</span>
          </button>
          <button
            onClick={() => {
              setWorkspace(true);
            }}
            title="Workspace"
          >
            <HardDrive size={20} />
            <span>Workspace</span>
          </button>
        </div>
        <button
          className="rail-settings"
          onClick={() => setSettings(true)}
          title="Settings"
          aria-label="Settings"
        >
          <Settings2 size={20} />
          <span>{me.account.name.slice(0, 1).toUpperCase()}</span>
        </button>
      </nav>
      <button
        className="navigation-scrim"
        aria-label="Close navigation"
        onClick={() => setMenu(false)}
      />
      <aside
        className="history-panel"
        aria-label="Conversations"
        inert={compact && !menu}
      >
        <div className="history-brand">
          <strong>
            ATLAS<span>PERSONAL INTELLIGENCE</span>
          </strong>
          <button
            className="icon-button"
            onClick={() => {
              setHistoryOpen(false);
              setMenu(false);
            }}
            aria-label="Close conversation history"
          >
            <PanelLeftClose size={17} />
          </button>
        </div>
        <button
          className="new-conversation"
          aria-label="New conversation"
          onClick={() => void newConversation()}
        >
          <Plus size={18} /> New conversation<span>↗</span>
        </button>
        <label className="search history-search">
          <Search size={15} />
          <input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search conversations"
            aria-label="Search conversations"
          />
          {search && (
            <button
              onClick={() => setSearch("")}
              aria-label="Clear conversation search"
            >
              <X size={14} />
            </button>
          )}
        </label>
        <div className="history-label">
          {filter ? "SEARCH RESULTS" : "YOUR CONVERSATIONS"}
        </div>
        <div className="history-list">
          {visibleConversations.map((c) => (
            <div
              className={`history-item ${cid === c.id ? "selected" : ""}`}
              key={c.id}
            >
              <button onClick={() => void openConversation(c.id)}>
                <MessageSquare size={14} />
                <span>{c.title}</span>
              </button>
              <button
                className="delete-conversation"
                aria-label={`Delete conversation ${c.title}`}
                onClick={() => setDeleteChat(c)}
              >
                <Trash2 size={13} />
              </button>
            </div>
          ))}
          {!visibleConversations.length && (
            <p className="history-empty">
              {filter
                ? "No conversations found."
                : "Your conversations will find a home here."}
            </p>
          )}
        </div>
        <div className="history-bottom">
          <button className="map-shortcut" onClick={() => navigate("map")}>
            <Compass size={21} />
            <span>
              Your Atlas Map<small>A growing view of what matters.</small>
            </span>
            <ArrowUpRight size={15} />
          </button>
          <div className="history-private">
            <Shield size={12} />
            <span>Memory is always yours to shape.</span>
          </div>
        </div>
      </aside>
      <main
        id="main-content"
        className="main-content"
        tabIndex={-1}
        inert={compact && menu}
      >
        <header className="personal-topbar">
          <div className="topbar-location">
            <button
              className="icon-button show-history"
              aria-label="Open navigation"
              onClick={() => {
                setMenu(!menu);
                setHistoryOpen(true);
              }}
            >
              <Menu size={19} />
            </button>
            <span>
              {environment === "personal"
                ? "Personal"
                : environment === "map"
                  ? "Memory / Atlas Map"
                  : "Memory"}
            </span>
            <span className="location-slash">/</span>
            <span className="conversation-title">
              {environment === "personal"
                ? temporary
                  ? "Temporary conversation"
                  : activeConversation?.title || "New conversation"
                : "Your context"}
            </span>
          </div>
          <div className="topbar-actions">
            <button
              className="icon-button"
              aria-label="Open command menu"
              title="Go somewhere (⌘K / Ctrl+K)"
              onClick={() => setCommands(true)}
            >
              <Search size={17} />
            </button>
            <button
              className={`temporary-toggle ${temporary ? "selected" : ""}`}
              aria-pressed={temporary}
              onClick={() => void newConversation(!temporary)}
              title="A temporary conversation stays in this tab"
            >
              <History size={15} />
              <span>{temporary ? "Temporary" : "Saved conversation"}</span>
            </button>
            <button
              className="icon-button"
              onClick={() => setSettings(true)}
              title="Settings"
              aria-label="Personal settings"
            >
              <Settings2 size={18} />
            </button>
          </div>
        </header>
        {!online && (
          <div className="offline-banner" role="status">
            You’re offline. Your draft stays in this tab. Reconnect to send or
            open saved context.
          </div>
        )}
        {environment === "personal" ? (
          <section className="personal-conversation">
            <div
              className="messages-scroller"
              ref={scroller}
              onScroll={() => {
                const el = scroller.current;
                if (el)
                  setNearBottom(
                    el.scrollHeight - el.scrollTop - el.clientHeight < 100,
                  );
              }}
            >
              <div className="conversation-column">
                {!messages.length ? (
                  <div className="welcome">
                    <div className="welcome-orientation">
                      <AtlasMark size={56} />
                      <span>ROOM TO THINK</span>
                    </div>
                    <h1>Find a little perspective.</h1>
                    <p>
                      Bring a question, an idea, or a half-finished thought.
                      <br />
                      We can work from here.
                    </p>
                    <div className="suggestion-list">
                      {[
                        [
                          Compass,
                          "Think something through",
                          "Help me think through an important decision. Ask me one useful question to begin.",
                        ],
                        [
                          BookOpen,
                          "Learn something deeply",
                          "Help me understand a topic. Start by asking what I want to learn and what I already know.",
                        ],
                        [
                          FileText,
                          "Give an idea some shape",
                          "Help me turn a rough idea into a clear plan. Ask me what I am working on.",
                        ],
                      ].map(([Icon, title, prompt]) => {
                        const I = Icon as typeof Compass;
                        return (
                          <button
                            key={String(title)}
                            onClick={() => {
                              persistDraft(String(prompt));
                              textarea.current?.focus();
                            }}
                          >
                            <I size={18} />
                            <span>{String(title)}</span>
                            <ArrowRight size={16} />
                          </button>
                        );
                      })}
                    </div>
                    <div className="welcome-footnote">
                      <span className="coordinate-mark">＋</span> CONTEXT BUILDS
                      WITH YOU. YOU DECIDE WHAT STAYS.
                    </div>
                  </div>
                ) : (
                  <div className="messages">
                    {messages.map((m, index) => (
                      <article className={`message ${m.role}`} key={m.id}>
                        <div className="message-byline">
                          {m.role === "assistant" ? (
                            <AtlasMark
                              state={
                                busy && index === messages.length - 1
                                  ? presence
                                  : "ready"
                              }
                              size={22}
                            />
                          ) : (
                            <span className="user-initial">
                              {me.account.name[0]}
                            </span>
                          )}
                          <span>
                            {m.role === "assistant" ? "ATLAS" : me.account.name}
                          </span>
                          {m.role === "assistant" && m.model && (
                            <small>{m.model}</small>
                          )}
                        </div>
                        {m.content ? (
                          <Suspense
                            fallback={<p className="prose">{m.content}</p>}
                          >
                            <RichText text={m.content} />
                          </Suspense>
                        ) : (
                          <div className="response-status" role="status">
                            {presence === "retrieving"
                              ? "Selecting relevant context…"
                              : busy
                                ? "Waiting for the inference connection…"
                                : "Response interrupted."}
                          </div>
                        )}
                        {m.attachments?.map((a) => (
                          <button
                            className="file-chip"
                            key={a.id}
                            onClick={() => void previewFile(a.id)}
                          >
                            <FileText size={13} />
                            {a.name}
                          </button>
                        ))}
                        {m.content && (
                          <div className="message-actions">
                            <button
                              aria-label="Copy message"
                              onClick={() =>
                                void navigator.clipboard
                                  .writeText(m.content)
                                  .then(() => notify("Copied."))
                                  .catch(() =>
                                    notify(
                                      "Copy is unavailable in this browser.",
                                    ),
                                  )
                              }
                            >
                              <Copy size={14} />
                            </button>
                            {!temporary && !busy && (
                              <>
                                <button
                                  onClick={() => {
                                    setSelectedMemory(m);
                                    setMemoryText(m.content.slice(0, 4000));
                                    setMemoryConfirmed(m.role === "user");
                                  }}
                                >
                                  <Plus size={13} /> Save to memory
                                </button>
                                {m.role === "user" &&
                                  !m.id.startsWith("pending") && (
                                    <button
                                      onClick={() => void branch(m)}
                                      title="Keep this conversation and edit in a new branch"
                                    >
                                      <CornerUpLeft size={13} /> Edit
                                    </button>
                                  )}
                                {m.role === "assistant" &&
                                  index === messages.length - 1 &&
                                  index > 0 && (
                                    <button
                                      onClick={() =>
                                        void branch(messages[index - 1], true)
                                      }
                                      title="Generate again in a new branch"
                                    >
                                      <RefreshCw size={13} /> Regenerate
                                    </button>
                                  )}
                              </>
                            )}
                            {m.role === "assistant" && (
                              <button onClick={() => setLens(m.context)}>
                                <Focus size={14} /> Context Lens
                                {m.context.length > 0 && (
                                  <span>{m.context.length}</span>
                                )}
                              </button>
                            )}
                          </div>
                        )}
                      </article>
                    ))}
                  </div>
                )}
              </div>
            </div>
            {!nearBottom && messages.length > 0 && (
              <button
                className="jump-bottom"
                aria-label="Jump to latest message"
                onClick={() => setNearBottom(true)}
              >
                <ArrowDown size={16} />
              </button>
            )}
            <div className="composer-region">
              <div className="composer-column">
                {error && (
                  <div className="chat-error" role="alert">
                    <p>{error}</p>
                    <button onClick={() => setSettings(true)}>
                      Connection settings
                    </button>
                    <button
                      aria-label="Dismiss error"
                      onClick={() => setError("")}
                    >
                      <X size={15} />
                    </button>
                  </div>
                )}
                {attachments.length > 0 && (
                  <div className="attachment-strip">
                    {attachments.map((a) => (
                      <span className="file-chip" key={a.id}>
                        <FileText size={14} />
                        {a.name}
                        <button
                          aria-label={`Remove ${a.name}`}
                          onClick={() => {
                            void api("attachment/" + a.id, "DELETE", {});
                            setAttachments((v) =>
                              v.filter((x) => x.id !== a.id),
                            );
                          }}
                        >
                          <X size={13} />
                        </button>
                      </span>
                    ))}
                  </div>
                )}
                <form
                  className={`personal-composer ${listening ? "is-listening" : ""}`}
                  onSubmit={(e) => void send(e)}
                >
                  <label className="sr-only" htmlFor="personal-input">
                    Message Atlas
                  </label>
                  <textarea
                    id="personal-input"
                    ref={textarea}
                    value={draft}
                    onChange={(e) => persistDraft(e.target.value)}
                    onKeyDown={(e) => {
                      if (
                        e.key === "Enter" &&
                        !e.shiftKey &&
                        !e.nativeEvent.isComposing &&
                        matchMedia("(pointer:fine)").matches
                      ) {
                        e.preventDefault();
                        void send();
                      }
                    }}
                    placeholder={
                      listening
                        ? "Listening…"
                        : temporary
                          ? "A thought, just for now…"
                          : "What’s on your mind?"
                    }
                    rows={1}
                    maxLength={32000}
                  />
                  <div className="composer-controls">
                    <div className="composer-left">
                      <input
                        type="file"
                        hidden
                        multiple
                        ref={fileInput}
                        accept=".txt,.md,.csv,.json,.py,.ts,.tsx,.js,.rs,.html,.css,image/png,image/jpeg,image/webp"
                        onChange={(e) => void attachFiles(e.target.files)}
                      />
                      <button
                        type="button"
                        className="icon-button"
                        aria-label="Attach files"
                        title="Attach text, code or images"
                        disabled={busy || temporary}
                        onClick={() => fileInput.current?.click()}
                      >
                        <Paperclip size={18} />
                      </button>
                      <button
                        type="button"
                        className="composer-context"
                        aria-expanded={options}
                        onClick={() => setOptions(!options)}
                      >
                        <span
                          className={`context-dot ${useMemory && me.account.memory_enabled && !temporary ? "enabled" : ""}`}
                        />
                        {temporary ? "Just this conversation" : "Context"}
                        <ChevronDown size={12} />
                      </button>
                    </div>
                    <div className="composer-right">
                      {Speech && (
                        <button
                          type="button"
                          className={`icon-button ${listening ? "listening" : ""}`}
                          aria-label={
                            listening ? "Stop voice input" : "Start voice input"
                          }
                          title="Voice input uses your browser’s speech service"
                          disabled={busy}
                          onClick={voice}
                        >
                          <Mic size={17} />
                        </button>
                      )}
                      {busy ? (
                        <button
                          type="button"
                          className="send-message stop-generation"
                          aria-label="Stop generation"
                          onClick={() => void stop()}
                        >
                          <Square size={15} />
                        </button>
                      ) : (
                        <button
                          className="send-message"
                          type="submit"
                          aria-label="Send message"
                          disabled={!draft.trim() || !online}
                        >
                          <ArrowUp size={20} />
                        </button>
                      )}
                    </div>
                  </div>
                </form>
                {options && (
                  <div className="composer-options">
                    <label>
                      <input
                        type="checkbox"
                        checked={useMemory}
                        disabled={temporary || !me.account.memory_enabled}
                        onChange={(e) => setUseMemory(e.target.checked)}
                      />{" "}
                      Use relevant saved memories
                    </label>
                    <label>
                      <input
                        type="checkbox"
                        checked={webSearch}
                        onChange={(e) => setWebSearch(e.target.checked)}
                      />
                      Search the public web
                    </label>
                    {webSearch && (
                      <p>
                        Your current question is sent to the search provider.
                        Only returned snippets are used; Atlas does not read
                        entire pages in Personal.
                      </p>
                    )}
                    <label>
                      Intelligence
                      <select
                        aria-label="Intelligence"
                        value={model}
                        onChange={(e) => setModel(e.target.value)}
                      >
                        {[...new Set([model, ...models])]
                          .filter(Boolean)
                          .map((m) => (
                            <option key={m}>{m}</option>
                          ))}
                      </select>
                    </label>
                    <p>
                      {me.provider.disclosure} Images require a model with image
                      support.
                    </p>
                  </div>
                )}
                <div className="composer-foot">
                  <button onClick={() => setSettings(true)}>
                    <span className="provider-dot" />
                    {model}
                    <ChevronDown size={11} />
                  </button>
                  <span>
                    {temporary
                      ? "Not saved · no memory retrieval"
                      : "Atlas can be mistaken. Keep your own bearings."}
                  </span>
                </div>
              </div>
            </div>
          </section>
        ) : (
          <Suspense
            fallback={
              <div className="boot">
                <AtlasMark size={36} />
                <span>Opening your context…</span>
              </div>
            }
          >
            <MemoryEnvironment
              memories={memories}
              map={environment === "map"}
              refresh={refreshMemories}
              openConversation={(id) => void openConversation(id)}
              notify={notify}
              onMap={(map) => navigate(map ? "map" : "memory")}
            />
          </Suspense>
        )}
      </main>
      {toast && (
        <div className="toast" role="status">
          <Check size={15} />
          {toast}
          <button
            aria-label="Dismiss notification"
            onClick={() => setToast("")}
          >
            <X size={14} />
          </button>
        </div>
      )}
      {commands && (
        <Modal title="Go somewhere" onClose={() => setCommands(false)}>
          <label className="search command-search">
            <Search size={17} />
            <input
              aria-label="Find a place or conversation"
              value={commandQuery}
              onChange={(e) => setCommandQuery(e.target.value)}
              placeholder="Find a place or conversation…"
              autoFocus
            />
          </label>
          <div className="command-items">
            {[
              {
                name: "New conversation",
                action: () => void newConversation(),
              },
              { name: "Memory library", action: () => navigate("memory") },
              { name: "Atlas Map", action: () => navigate("map") },
              { name: "Workspace", action: () => setWorkspace(true) },
              { name: "Settings", action: () => setSettings(true) },
              ...conversations.map((c) => ({
                name: c.title,
                action: () => void openConversation(c.id),
              })),
            ]
              .filter((item) =>
                item.name.toLowerCase().includes(commandQuery.toLowerCase()),
              )
              .slice(0, 15)
              .map((item, index) => (
                <button
                  key={index}
                  onClick={() => {
                    setCommands(false);
                    setCommandQuery("");
                    item.action();
                  }}
                >
                  {item.name}
                  <ArrowRight size={14} />
                </button>
              ))}
          </div>
        </Modal>
      )}
      {settings && (
        <Settings
          account={me.account}
          provider={me.provider}
          onClose={() => setSettings(false)}
          onLogout={resetLocal}
          onUpdate={refreshMe}
          onWorkspace={() => {
            setSettings(false);
            setWorkspace(true);
          }}
          theme={theme}
          onTheme={setTheme}
          notify={notify}
        />
      )}{" "}
      {workspace && (
        <WorkspaceGate
          authorized={me.workspace}
          onClose={() => {
            setWorkspace(false);
            void refreshMe();
          }}
          hasConversation={!!cid && !temporary}
          onOpen={(include) => void openWorkspace(include)}
          notify={notify}
        />
      )}{" "}
      {lens !== null && (
        <Modal title="Context Lens" onClose={() => setLens(null)}>
          <p className="muted">
            Reference context sent with this response. This is retrieval
            provenance, not the model’s private reasoning or proof that it
            relied on every item.
          </p>
          {lens.length ? (
            lens.map((item) => (
              <article className="lens-item" key={item.id}>
                <span className="eyebrow">
                  {item.kind === "document"
                    ? "ATTACHED DOCUMENT"
                    : item.kind === "web"
                      ? "PUBLIC WEB RESULT"
                      : "SAVED MEMORY"}
                </span>
                <p>{item.content}</p>
                <small>
                  {item.kind === "web" && item.source.startsWith("https://") ? (
                    <a
                      href={item.source}
                      target="_blank"
                      rel="noopener noreferrer"
                    >
                      {item.source}
                    </a>
                  ) : null}
                  {item.source.startsWith("conversation:")
                    ? "Saved from a conversation"
                    : item.kind === "web" && item.source.startsWith("https://")
                      ? ""
                      : item.source}
                  {item.project ? " · " + item.project : ""}
                </small>
              </article>
            ))
          ) : (
            <p className="empty-lens">
              No saved memories or documents were sent with this response.
              Recent messages in this conversation are also available to the
              model.
            </p>
          )}
        </Modal>
      )}
      {selectedMemory && (
        <Modal
          title="Carry this forward"
          onClose={() => setSelectedMemory(null)}
        >
          <form
            onSubmit={async (e) => {
              e.preventDefault();
              try {
                const r = await api<{ status: string }>("memories", "POST", {
                  content: memoryText,
                  kind: "semantic",
                  conversation_id: cid,
                  message_id: selectedMemory.id,
                  confirmed: memoryConfirmed,
                });
                await refreshMemories();
                setSelectedMemory(null);
                notify(
                  r.status === "review"
                    ? "A similar memory exists. Review this in Memory before activating it."
                    : r.status === "known"
                      ? "This memory is already saved."
                      : "Memory saved. You can edit or pause it in Memory.",
                );
              } catch (e) {
                notify((e as Error).message);
              }
            }}
          >
            <p className="muted">
              Edit this into a useful fact before saving. Saving a response does
              not confirm its accuracy.
            </p>
            <label>
              Memory
              <textarea
                value={memoryText}
                onChange={(e) => setMemoryText(e.target.value)}
                maxLength={4000}
                rows={6}
                required
                autoFocus
              />
            </label>
            <label className="toggle-row">
              <span>
                I’ve checked this fact
                <small>
                  Unconfirmed memories stay out of retrieval until you activate
                  them.
                </small>
              </span>
              <input
                type="checkbox"
                checked={memoryConfirmed}
                onChange={(e) => setMemoryConfirmed(e.target.checked)}
              />
            </label>
            <div className="modal-actions">
              <button type="button" onClick={() => setSelectedMemory(null)}>
                Cancel
              </button>
              <button className="primary" disabled={!memoryText.trim()}>
                Save to memory
              </button>
            </div>
          </form>
        </Modal>
      )}
      {deleteChat && (
        <Modal
          title="Delete this conversation?"
          onClose={() => setDeleteChat(null)}
        >
          <p>
            “{deleteChat.title}” will be permanently removed. Memories you
            explicitly saved remain in Memory.
          </p>
          <div className="modal-actions">
            <button onClick={() => setDeleteChat(null)}>
              Keep conversation
            </button>
            <button
              className="destructive"
              onClick={async () => {
                try {
                  await api("conversations/" + deleteChat.id, "DELETE", {});
                  if (cid === deleteChat.id) await newConversation();
                  await refreshConversations();
                  setDeleteChat(null);
                } catch (e) {
                  notify((e as Error).message);
                }
              }}
            >
              Delete conversation
            </button>
          </div>
        </Modal>
      )}
      {filePreview && (
        <Modal
          title={filePreview.name}
          onClose={() => setFilePreview(null)}
          wide
        >
          {filePreview.mime.startsWith("image/") ? (
            <img
              className="attachment-preview"
              alt={filePreview.name}
              src={`data:${filePreview.mime};base64,${filePreview.content}`}
            />
          ) : (
            <pre className="attachment-text">{filePreview.content}</pre>
          )}
        </Modal>
      )}
      {onboarding && (
        <Modal
          title={`A place for you, ${me.account.name}.`}
          onClose={closeOnboarding}
        >
          <div className="onboarding-mark">
            <AtlasMark size={58} />
          </div>
          <p>
            Ask a question, work on an idea, or bring something you’re learning.
            Your conversations stay available on this Atlas server across
            devices.
          </p>
          <label className="toggle-row">
            <span>
              Use saved memory
              <small>
                You decide what gets saved. Edit or remove it any time.
              </small>
            </span>
            <input
              type="checkbox"
              checked={!!me.account.memory_enabled}
              onChange={(e) => {
                void api("settings", "PATCH", {
                  memory_enabled: e.target.checked,
                })
                  .then(refreshMe)
                  .catch((err) => notify((err as Error).message));
              }}
            />
          </label>
          <div className="disclosure">
            <Shield size={16} />
            <p>{me.provider.disclosure}</p>
          </div>
          <p className="fine-print">
            For a thought you don’t want to keep, choose Temporary in the top
            bar. Voice input, when available, may use your browser’s external
            speech service.
          </p>
          <button className="primary full" onClick={closeOnboarding}>
            Start a conversation <ArrowRight size={16} />
          </button>
        </Modal>
      )}
    </div>
  );
}
createRoot(document.getElementById("root")!).render(
  <ErrorBoundary>
    <App />
  </ErrorBoundary>,
);
if ("serviceWorker" in navigator)
  void navigator.serviceWorker.register("/sw.js").catch(() => {});
