import { useState, type FormEvent } from "react";
import { ApiError } from "../lib/api";
import { useAuth } from "../lib/auth";
import { Field } from "../components/AppShell";
import { Alert } from "../components/ui";

export function Login() {
  const { login, notice } = useAuth();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true); setErr(null);
    try { await login(username, password); }
    catch (e) { setErr(e instanceof ApiError ? e.message : "Sign-in failed."); }
    finally { setBusy(false); }
  }

  return (
    <main className="auth">
      <div className="stack" style={{ width: "100%", maxWidth: 400, alignItems: "center" }}>
        <div className="auth-head">
          <span className="logo lg">E</span>
          <h1>Expound Master Data Hub</h1>
          <p>S/4HANA Migration Engine</p>
        </div>
        <form className="card" onSubmit={submit}>
          <div className="card-body stack">
            {notice && !err && <Alert kind="info">{notice}</Alert>}
            {err && <Alert kind="err">{err}</Alert>}
            <Field label="Username"><input className="input" value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="username" autoFocus required /></Field>
            <Field label="Password"><input className="input" type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" required /></Field>
            <button className="btn primary block" disabled={busy}>{busy ? "Signing in…" : "Sign in"}</button>
            <p className="small muted" style={{ textAlign: "center" }}>Forgot your password? Ask an Administrator to reset it.</p>
          </div>
        </form>
      </div>
    </main>
  );
}
