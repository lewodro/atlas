import { useState, type FormEvent } from "react";
import { ArrowRight, LockKeyhole, CornerDownLeft } from "lucide-react";
import { api } from "./api";
import { AtlasMark } from "./primitives";
export function Auth({ onSuccess }: { onSuccess: () => void }) {
  const [signup, setSignup] = useState(false),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(false);
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setBusy(true);
    setError("");
    const f = new FormData(e.currentTarget);
    try {
      await api(signup ? "register" : "login", "POST", Object.fromEntries(f));
      onSuccess();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <main className="auth-layout">
      <section className="auth-introduction">
        <a className="wordmark" href="/">
          <AtlasMark size={40} /> ATLAS<span>PERSONAL INTELLIGENCE</span>
        </a>
        <div className="auth-copy">
          <span className="eyebrow">A place to find your bearings</span>
          <h1>
            Your conversations.
            <br />
            Your knowledge.
            <br />
            <em>A clearer view.</em>
          </h1>
          <p>
            An assistant that carries context forward, with memory you can see
            and control.
          </p>
          <div className="auth-contours" aria-hidden="true">
            <svg viewBox="0 0 440 150">
              <path d="M-20 145C80 145 20 10 130 25S220 165 310 75 390 30 460 65M-20 120C60 120 40-5 140 5S240 140 310 55 400 10 460 40M-20 170C100 170 0 35 120 45S210 190 310 95 400 50 460 90" />
            </svg>
            <span>CONTEXT · CONTINUITY · CONTROL</span>
          </div>
        </div>
        <p className="auth-foot">
          <LockKeyhole size={14} /> Your account belongs to this Atlas server.
        </p>
      </section>
      <section className="auth-form">
        <div>
          <span className="eyebrow">YOUR ATLAS</span>
          <h2>{signup ? "Make yourself at home." : "Welcome back."}</h2>
          <p>
            {signup
              ? "A clean start. Atlas knows nothing about you yet."
              : "Continue where you left off."}
          </p>
          <form onSubmit={submit}>
            {signup && (
              <label>
                Your name
                <input
                  name="name"
                  autoComplete="given-name"
                  maxLength={60}
                  required
                  autoFocus
                />
              </label>
            )}
            <label>
              Account ID
              <input
                name="login"
                autoComplete="username"
                autoCapitalize="none"
                spellCheck={false}
                pattern="[a-zA-Z0-9@._+\-]{3,120}"
                title="At least 3 letters, numbers or email characters"
                required
                autoFocus={!signup}
              />
            </label>
            <label>
              Password
              <input
                name="password"
                type="password"
                autoComplete={signup ? "new-password" : "current-password"}
                minLength={signup ? 12 : 1}
                maxLength={256}
                placeholder={signup ? "At least 12 characters" : ""}
                required
              />
            </label>
            {error && (
              <p role="alert" className="error">
                {error}
              </p>
            )}
            <button className="primary" disabled={busy}>
              {busy
                ? "Opening Atlas…"
                : signup
                  ? "Create my Atlas"
                  : "Open Atlas"}
              <ArrowRight size={17} />
            </button>
          </form>
          <button
            className="text-button"
            onClick={() => {
              setSignup(!signup);
              setError("");
            }}
          >
            {signup
              ? "Already have an account? Sign in"
              : "New here? Create an account"}{" "}
            <CornerDownLeft size={13} />
          </button>
          <p className="fine-print">
            No cloud account required. Sign in to the same Atlas server on
            another device to continue your conversations.
          </p>
        </div>
      </section>
    </main>
  );
}
