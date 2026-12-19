import { useState, type FormEvent } from "react";
import { describeError, postJson } from "./research-data";

export type Usage = {
  username: string | null;
  version: number;
  pdfs: number;
  pages: number;
  embeddings: number;
  questions: number;
  syntheses: number;
};

function count(value: number, noun: string) {
  return value + " " + noun + (value === 1 ? "" : "s");
}

export function WorkspaceAccount({ usage }: { usage: Usage }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [register, setRegister] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const data = new FormData(event.currentTarget);
    if (!register && !usage.username && (usage.pdfs || usage.questions) &&
        !window.confirm("Signing in leaves this guest workspace behind. Create an account first to keep it. Continue?")) return;
    setBusy(true);
    setError("");
    try {
      if (usage.username) await postJson("/api/research/logout", {});
      else await postJson("/api/research/account", {
        username: data.get("username"), password: data.get("password"), create_account: register,
      });
      try {
        localStorage.setItem("scholar-account-change", crypto.randomUUID());
      } catch {
        // Some browser configurations block local storage even with cookies enabled.
      }
      window.location.reload();
    } catch (error) {
      setError(describeError(error));
      setBusy(false);
    }
  }

  return <details className="workspace-account">
    <summary>{usage.username ?? "Guest"} · Usage &amp; account</summary>
    <div className="research-panel research-stack">
      <h2>Workspace usage</h2>
      <p className="research-meta">{count(usage.pdfs, "PDF")} · {count(usage.pages, "page")} · {count(usage.embeddings, "embedding")}</p>
      <p className="research-meta">{count(usage.questions, "question")} · {count(usage.syntheses, "comparison")}</p>
      <p className="research-meta">Totals include completed temporary questions. Clearing chat keeps these counts.</p>
      <form className="research-stack" onSubmit={submit}>
        {usage.username ? <button className="research-button secondary small" disabled={busy}>Sign out</button> : <>
          <p className="research-meta">Guest data stays linked to this browser for 30 days. Create an account to keep your workspace across devices.</p>
          <label className="research-field">Username
            <input name="username" autoComplete="username" required minLength={3} maxLength={40}
              pattern="[a-zA-Z0-9_\-]{3,40}" title="Use 3–40 letters, digits, underscores or hyphens." />
          </label>
          <label className="research-field">Password
            <input name="password" type="password" required minLength={12} maxLength={256}
              placeholder="At least 12 characters" autoComplete={register ? "new-password" : "current-password"} />
          </label>
          <div className="research-actions">
            <button className="research-button small" disabled={busy}>{register ? "Create account" : "Sign in"}</button>
            <button type="button" className="research-button secondary small" disabled={busy}
              onClick={() => { setRegister(!register); setError(""); }}>{register ? "Use existing account" : "New account"}</button>
          </div>
        </>}
        {error && <p className="research-error" role="alert">{error}</p>}
      </form>
    </div>
  </details>;
}
