import { Component, useEffect, useRef, type ReactNode } from "react";
import { X } from "lucide-react";
export type PresenceState =
  "ready" | "generating" | "retrieving" | "listening" | "disconnected";
export function AtlasMark({
  state = "ready",
  size = 34,
}: {
  state?: PresenceState;
  size?: number;
}) {
  return (
    <svg
      className={`atlas-mark ${state}`}
      width={size}
      height={size}
      viewBox="0 0 64 64"
      role="img"
      aria-label={`Atlas: ${state}`}
    >
      <circle cx="32" cy="32" r="26" />
      <circle className="inner" cx="32" cy="32" r="20" />
      <path className="ticks" d="M32 1v9m0 44v9M1 32h9m44 0h9" />
      <g className="needle">
        <path d="m42 14-5 23-23 13 13-23Z" />
        <path className="north" d="m42 14-10 18-18 18 13-23Z" />
      </g>
    </svg>
  );
}
export function Modal({
  title,
  children,
  onClose,
  wide = false,
}: {
  title: string;
  children: ReactNode;
  onClose: () => void;
  wide?: boolean;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const d = ref.current;
    d?.showModal();
    const field = d?.querySelector<HTMLInputElement | HTMLTextAreaElement>(
      "input:not([type=checkbox]),textarea",
    );
    field?.focus();
    return () => d?.close();
  }, []);
  return (
    <dialog
      ref={ref}
      aria-label={title}
      className={`modal ${wide ? "wide" : ""}`}
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="modal-heading">
        <h2>{title}</h2>
        <button
          className="icon-button"
          onClick={onClose}
          aria-label="Close dialog"
        >
          <X size={19} />
        </button>
      </div>
      {children}
    </dialog>
  );
}
export class ErrorBoundary extends Component<
  { children: ReactNode },
  { error: boolean }
> {
  state = { error: false };
  static getDerivedStateFromError() {
    return { error: true };
  }
  render() {
    return this.state.error ? (
      <main className="fatal">
        <AtlasMark size={50} />
        <h1>Atlas needs a fresh start.</h1>
        <p>Your saved conversations and memories are still on the server.</p>
        <button onClick={() => location.reload()}>Reload Atlas</button>
      </main>
    ) : (
      this.props.children
    );
  }
}
export function Empty({
  title,
  children,
}: {
  title: string;
  children: ReactNode;
}) {
  return (
    <div className="empty">
      <AtlasMark size={44} />
      <h3>{title}</h3>
      <p>{children}</p>
    </div>
  );
}
