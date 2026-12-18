import { useState } from "react";
import {
  ArrowDownToLine,
  ArrowUpRight,
  Check,
  HardDrive,
  LogOut,
  Moon,
  Sun,
  Trash2,
} from "lucide-react";
import { api, download } from "./api";
import { Modal } from "./primitives";
import type { Account, Provider } from "./types";
export function Settings({
  account,
  provider,
  onClose,
  onLogout,
  onUpdate,
  onWorkspace,
  theme,
  onTheme,
  notify,
}: {
  account: Account;
  provider: Provider;
  onClose: () => void;
  onLogout: () => void;
  onUpdate: () => Promise<void>;
  onWorkspace: () => void;
  theme: string;
  onTheme: (theme: string) => void;
  notify: (message: string) => void;
}) {
  const [deleting, setDeleting] = useState(false),
    [password, setPassword] = useState(""),
    [busy, setBusy] = useState(false);
  async function action(fn: () => Promise<void>) {
    setBusy(true);
    try {
      await fn();
    } catch (e) {
      notify((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Modal title="Make Atlas yours" onClose={onClose}>
      <div className="settings-account">
        <span className="account-monogram">
          {account.name[0].toUpperCase()}
        </span>
        <div>
          <strong>{account.name}</strong>
          <small>{account.login} · This Atlas server</small>
        </div>
      </div>
      <section className="settings-section">
        <h3>Appearance</h3>
        <div className="segmented">
          {[
            ["light", "Paper"],
            ["dark", "Ink"],
            ["system", "System"],
          ].map(([id, label]) => (
            <button
              key={id}
              aria-pressed={theme === id}
              onClick={() => onTheme(id)}
            >
              {id === "dark" ? <Moon size={14} /> : <Sun size={14} />} {label}
            </button>
          ))}
        </div>
      </section>
      <section className="settings-section">
        <h3>Memory you control</h3>
        <label className="toggle-row">
          <span>
            Use saved memories
            <small>Retrieve relevant memories for future responses.</small>
          </span>
          <input
            type="checkbox"
            checked={!!account.memory_enabled}
            disabled={busy}
            onChange={(e) =>
              void action(async () => {
                await api("settings", "PATCH", {
                  memory_enabled: e.target.checked,
                });
                await onUpdate();
              })
            }
          />
        </label>
        <p className="fine-print">
          Atlas saves durable memories only when you choose “Save to memory”.
          Conversations are stored on this server; temporary conversations are
          kept in this tab only. Turning memory off does not delete saved
          memories.
        </p>
      </section>
      <section className="settings-section">
        <h3>Intelligence connection</h3>
        <p className="provider-summary">
          <HardDrive size={16} />
          {provider.model}
          <span>{provider.location}</span>
        </p>
        <p className="fine-print">
          {provider.disclosure} Localhost always means the computer running the
          Atlas server, including when you use a phone.
        </p>
        <button className="text-button" onClick={onWorkspace}>
          Manage connections in Workspace <ArrowUpRight size={14} />
        </button>
      </section>
      <section className="settings-section">
        <h3>Your data</h3>
        <div className="settings-buttons">
          <button
            disabled={busy}
            onClick={() =>
              void action(async () =>
                download(await api("export"), "atlas-personal-export.json"),
              )
            }
          >
            <ArrowDownToLine size={15} /> Export my Atlas
          </button>
          <button
            disabled={busy}
            onClick={() =>
              void action(async () => {
                await api("logout", "POST", {});
                onLogout();
              })
            }
          >
            <LogOut size={15} /> Sign out
          </button>
        </div>
        <button
          className="text-button danger"
          onClick={() => setDeleting(!deleting)}
        >
          <Trash2 size={14} /> Delete account and personal data
        </button>
        {deleting && (
          <form
            className="delete-account"
            onSubmit={(e) => {
              e.preventDefault();
              void action(async () => {
                await api("account", "DELETE", { password });
                onLogout();
              });
            }}
          >
            <p>
              This permanently deletes your account, conversations, attachments,
              memories and sessions on this server. Export first if you need a
              copy.
            </p>
            <label>
              Confirm your password
              <input
                type="password"
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
              />
            </label>
            <button className="destructive" disabled={busy}>
              Permanently delete my account
            </button>
          </form>
        )}
      </section>
    </Modal>
  );
}
export function WorkspaceGate({
  onClose,
  onOpen,
  notify,
  hasConversation,
  authorized = false,
}: {
  onClose: () => void;
  onOpen: (includeContext?: boolean) => void;
  hasConversation?: boolean;
  authorized?: boolean;
  notify: (message: string) => void;
}) {
  const [key, setKey] = useState(""),
    [busy, setBusy] = useState(false),
    [granted, setGranted] = useState(authorized),
    [includeContext, setIncludeContext] = useState(false);
  return (
    <Modal title="Open this computer’s Workspace" onClose={onClose}>
      <div className="workspace-intro">
        <HardDrive size={26} />
        <p>
          Files, terminals, Git, local models, browser tabs and authorized
          agents. Workspace can access this computer and the operator’s existing
          Atlas data.
        </p>
      </div>
      <p className="fine-print">
        Available on the local computer only. Enter the Workspace key printed by{" "}
        <code>atlas web</code> to authorize access for eight hours. Remote
        phones cannot unlock these capabilities.
      </p>
      {hasConversation && (
        <label className="toggle-row">
          <span>
            Bring this conversation
            <small>
              Copy recent messages into the local operator’s Workspace. Personal
              memories and attachments stay in Personal.
            </small>
          </span>
          <input
            type="checkbox"
            checked={includeContext}
            onChange={(e) => setIncludeContext(e.target.checked)}
          />
        </label>
      )}
      {granted ? (
        <div className="success-note">
          <Check size={17} /> Workspace is authorized.
          <button className="primary" onClick={() => onOpen(includeContext)}>
            Open Workspace <ArrowUpRight size={15} />
          </button>
        </div>
      ) : (
        <form
          onSubmit={async (e) => {
            e.preventDefault();
            setBusy(true);
            try {
              await api("workspace", "POST", { key });
              setGranted(true);
            } catch (err) {
              notify((err as Error).message);
            } finally {
              setBusy(false);
            }
          }}
        >
          <label>
            Local Workspace key
            <input
              value={key}
              type="password"
              autoComplete="off"
              onChange={(e) => setKey(e.target.value)}
              required
              autoFocus
              placeholder="From the Atlas terminal"
            />
          </label>
          <div className="modal-actions">
            <button type="button" onClick={onClose}>
              Stay in Personal
            </button>
            <button className="primary" disabled={busy || !key}>
              {busy ? "Authorizing…" : "Authorize Workspace"}
            </button>
          </div>
        </form>
      )}
    </Modal>
  );
}
