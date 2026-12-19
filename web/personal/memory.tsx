import { useDeferredValue, useMemo, useState } from "react";
import {
  ArrowDownToLine,
  ArrowRight,
  BookOpen,
  Check,
  Compass,
  Edit3,
  Folder,
  Link2,
  Pause,
  Plus,
  Search,
  Trash2,
  X,
} from "lucide-react";
import { api, download } from "./api";
import { Empty, Modal } from "./primitives";
import { kindNames, type Memory, type MemoryKind } from "./types";

type Props = {
  memories: Memory[];
  map: boolean;
  refresh: () => Promise<void>;
  openConversation: (id: string) => void;
  notify: (message: string) => void;
  onMap: (value: boolean) => void;
};
export default function MemoryEnvironment({
  memories,
  map,
  refresh,
  openConversation,
  notify,
  onMap,
}: Props) {
  const [query, setQuery] = useState(""),
    [kind, setKind] = useState("all"),
    [editing, setEditing] = useState<Memory | "new" | null>(null),
    [deleting, setDeleting] = useState<Memory | null>(null),
    [busy, setBusy] = useState(false);
  const deferred = useDeferredValue(query.toLowerCase());
  const filtered = useMemo(
    () =>
      memories.filter(
        (m) =>
          (kind === "all" || m.kind === kind) &&
          `${m.content} ${m.project} ${m.source}`
            .toLowerCase()
            .includes(deferred),
      ),
    [memories, kind, deferred],
  );
  const groups = useMemo(() => {
    const result = new Map<string, Memory[]>();
    for (const m of filtered) {
      const key = m.project || kindNames[m.kind];
      result.set(key, [...(result.get(key) || []), m]);
    }
    return [...result];
  }, [filtered]);
  async function mutate(path: string, method: string, data?: unknown) {
    setBusy(true);
    try {
      await api(path, method, data);
      await refresh();
      return true;
    } catch (e) {
      notify((e as Error).message);
      return false;
    } finally {
      setBusy(false);
    }
  }
  return (
    <section
      className="memory-environment environment-enter"
      aria-labelledby="memory-title"
    >
      <header className="environment-heading">
        <div>
          <div className="eyebrow">YOUR ACCUMULATED CONTEXT</div>
          <h1 id="memory-title">
            {map ? "The Atlas Map" : "Memory, in your hands."}
          </h1>
          <p>
            {map
              ? "Explore the places your knowledge is taking shape. Every entry leads to something you saved."
              : "What you choose to carry forward. See it, shape it, or let it go."}
          </p>
        </div>
        <button className="primary" onClick={() => setEditing("new")}>
          <Plus size={16} /> Save a memory
        </button>
      </header>
      <div className="memory-toolbar">
        <div className="segmented" aria-label="Memory view">
          <button aria-pressed={!map} onClick={() => onMap(false)}>
            <BookOpen size={15} /> Library
          </button>
          <button aria-pressed={map} onClick={() => onMap(true)}>
            <Compass size={15} /> Atlas Map
          </button>
        </div>
        <label className="search">
          <Search size={16} />
          <input
            aria-label="Search memories"
            placeholder="Find a memory…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          {query && (
            <button
              onClick={() => setQuery("")}
              aria-label="Clear memory search"
            >
              <X size={14} />
            </button>
          )}
        </label>
        <button
          className="icon-button"
          aria-label="Export memories"
          title="Export memories"
          onClick={() =>
            download(
              { format: "atlas-personal-memories", version: 1, memories },
              "atlas-memories.json",
            )
          }
        >
          <ArrowDownToLine size={18} />
        </button>
      </div>
      <div className="memory-filters" aria-label="Memory types">
        {[["all", "Everything"], ...Object.entries(kindNames)].map(
          ([value, label]) => (
            <button
              key={value}
              aria-pressed={kind === value}
              onClick={() => setKind(value)}
            >
              {label}
            </button>
          ),
        )}
      </div>
      {!filtered.length ? (
        <Empty
          title={query ? "No matching memories." : "A map starts with a place."}
        >
          {query
            ? "Try a different word or choose Everything."
            : "Save something useful: a preference, a project, a goal, or a decision. Atlas will retrieve relevant memories in future conversations."}
        </Empty>
      ) : map ? (
        <div className="atlas-map">
          <div className="map-origin">
            <Compass size={21} />
            <span>Your Atlas</span>
            <small>Connections from saved context</small>
          </div>
          <div className="map-branches">
            {groups.map(([name, rows], index) => (
              <section className="map-area" key={name}>
                <div className="map-coordinate">
                  {String(index + 1).padStart(2, "0")} /{" "}
                  {rows.some((m) => m.project) ? "PROJECT" : "AREA"}
                </div>
                <h2>
                  <Folder size={18} />
                  {name}
                </h2>
                <div className="map-items">
                  {rows.map((m) => (
                    <button key={m.id} onClick={() => setEditing(m)}>
                      <span
                        className={`map-point ${m.active ? "" : "inactive"}`}
                      />
                      <span>{m.content}</span>
                      <ArrowRight size={15} />
                    </button>
                  ))}
                </div>
                <span className="map-caption">
                  {rows.length} saved {rows.length === 1 ? "entry" : "entries"}{" "}
                  · linked by{" "}
                  {rows.some((m) => m.project)
                    ? "your project label"
                    : "memory type"}
                </span>
              </section>
            ))}
          </div>
        </div>
      ) : (
        <div className="memory-list">
          {filtered.map((m) => (
            <article
              className={`memory-record ${m.active ? "" : "inactive-record"}`}
              key={m.id}
            >
              <div className="memory-record-kind">
                <span>{kindNames[m.kind]}</span>
                {m.project && (
                  <span className="project-tag">
                    <Folder size={12} />
                    {m.project}
                  </span>
                )}
              </div>
              <p>{m.content}</p>
              <div className="memory-metadata">
                <span className={`memory-state ${m.conflict ? "review" : ""}`}>
                  {m.conflict
                    ? "Needs review"
                    : !m.confirmed
                      ? "Unconfirmed"
                      : m.active
                        ? "Active"
                        : "Paused"}
                </span>
                <span>
                  {new Date(m.updated * 1000).toLocaleDateString(undefined, {
                    month: "short",
                    day: "numeric",
                  })}
                </span>
                {m.source.startsWith("conversation:") ? (
                  <button
                    className="source-link"
                    onClick={() => openConversation(m.source.split(":")[1])}
                  >
                    <Link2 size={12} /> Source conversation
                  </button>
                ) : (
                  <span>{m.source}</span>
                )}
              </div>
              <div className="record-actions">
                <button
                  className="icon-button"
                  aria-label={`Edit memory: ${m.content.slice(0, 35)}`}
                  onClick={() => setEditing(m)}
                >
                  <Edit3 size={16} />
                </button>
                <button
                  className="icon-button"
                  aria-label={m.active ? "Pause memory" : "Activate memory"}
                  disabled={busy}
                  onClick={async () => {
                    if (
                      await mutate("memories/" + m.id, "PATCH", {
                        active: !m.active,
                        confirmed: true,
                      })
                    )
                      notify(
                        m.active
                          ? "Memory paused. It will not be retrieved."
                          : "Memory is active.",
                      );
                  }}
                >
                  {m.active ? <Pause size={16} /> : <Check size={16} />}
                </button>
                <button
                  className="icon-button danger"
                  aria-label="Delete memory"
                  onClick={() => setDeleting(m)}
                >
                  <Trash2 size={16} />
                </button>
              </div>
            </article>
          ))}
        </div>
      )}
      {editing && (
        <MemoryEditor
          memory={editing === "new" ? undefined : editing}
          onSource={openConversation}
          onClose={() => setEditing(null)}
          onSave={async (data) => {
            const ok = await mutate(
              editing === "new" ? "memories" : "memories/" + editing.id,
              editing === "new" ? "POST" : "PATCH",
              data,
            );
            if (ok) {
              setEditing(null);
              notify("Memory saved. Similar statements are held for review.");
            }
          }}
          busy={busy}
        />
      )}{" "}
      {deleting && (
        <Modal title="Let this memory go?" onClose={() => setDeleting(null)}>
          <p>
            This removes the memory and its saved Context Lens references. It
            will no longer be retrieved. Original conversation messages remain
            until you delete that conversation.
          </p>
          <blockquote>{deleting.content}</blockquote>
          <div className="modal-actions">
            <button onClick={() => setDeleting(null)}>Keep memory</button>
            <button
              className="destructive"
              disabled={busy}
              onClick={async () => {
                if (await mutate("memories/" + deleting.id, "DELETE", {})) {
                  setDeleting(null);
                  notify("Memory deleted.");
                }
              }}
            >
              Delete memory
            </button>
          </div>
        </Modal>
      )}
    </section>
  );
}
function MemoryEditor({
  memory,
  onClose,
  onSave,
  busy,
  onSource,
}: {
  memory?: Memory;
  onSource: (id: string) => void;
  onClose: () => void;
  onSave: (value: unknown) => Promise<void>;
  busy: boolean;
}) {
  const [content, setContent] = useState(memory?.content || ""),
    [kind, setKind] = useState<MemoryKind>(memory?.kind || "semantic"),
    [project, setProject] = useState(memory?.project || "");
  return (
    <Modal
      title={memory ? "Edit memory" : "Save something worth keeping"}
      onClose={onClose}
    >
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void onSave({ content, kind, project });
        }}
      >
        <p className="muted">
          Save facts you want Atlas to use in future conversations. Keep
          credentials and sensitive details out.
        </p>
        <label>
          Memory
          <textarea
            aria-label="Memory"
            rows={5}
            value={content}
            onChange={(e) => setContent(e.target.value)}
            maxLength={4000}
            required
            autoFocus
          />
        </label>
        <div className="form-row">
          <label>
            Type
            <select
              value={kind}
              onChange={(e) => setKind(e.target.value as MemoryKind)}
            >
              {Object.entries(kindNames).map(([k, n]) => (
                <option value={k} key={k}>
                  {n}
                </option>
              ))}
            </select>
          </label>
          <label>
            Project or area <span className="muted">(optional)</span>
            <input
              value={project}
              onChange={(e) => setProject(e.target.value)}
              maxLength={120}
              placeholder="e.g. Learning mathematics"
            />
          </label>
        </div>
        {memory && (
          <p className="fine-print">
            Source:{" "}
            {memory.source.startsWith("conversation:")
              ? "Saved from a conversation"
              : memory.source}{" "}
            · {memory.confirmed ? "Confirmed by you" : "Unconfirmed"} · Created{" "}
            {new Date(memory.created * 1000).toLocaleDateString()}
          </p>
        )}
        {memory?.source.startsWith("conversation:") && (
          <button
            type="button"
            className="text-button"
            onClick={() => onSource(memory.source.split(":")[1])}
          >
            Open source conversation <ArrowRight size={14} />
          </button>
        )}
        <div className="modal-actions">
          <button type="button" onClick={onClose}>
            Cancel
          </button>
          <button className="primary" disabled={busy || !content.trim()}>
            {busy ? "Saving…" : "Save memory"}
          </button>
        </div>
      </form>
    </Modal>
  );
}
