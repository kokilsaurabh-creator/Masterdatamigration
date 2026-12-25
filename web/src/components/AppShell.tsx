import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { Link, Outlet, useParams } from "react-router-dom";
import { api, ApiError } from "../lib/api";
import { useAuth } from "../lib/auth";
import { applyTheme, getTheme, type Theme } from "../lib/theme";
import { Alert, Modal, useToast } from "./ui";

export function AppShell() {
  const { project, master } = useParams();
  return (
    <div className="shell">
      <header className="topbar">
        <Link to="/" className="brand"><span className="logo">E</span><span className="name">Master Data Hub</span></Link>
        <nav className="crumbs" aria-label="Breadcrumb">
          {project && <><span className="sep">/</span><Link to="/">Projects</Link><span className="sep">/</span><span>{project}</span></>}
          {master && <><span className="sep">/</span><span style={{ color: "var(--text)" }}>{master}</span></>}
        </nav>
        <div className="spacer" />
        <UserMenu />
      </header>
      <Outlet />
    </div>
  );
}

function UserMenu() {
  const { user, logout } = useAuth();
  const [open, setOpen] = useState(false);
  const [pwOpen, setPwOpen] = useState(false);
  const [theme, setTheme] = useState<Theme>(getTheme());
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const close = (e: MouseEvent) => ref.current && !ref.current.contains(e.target as Node) && setOpen(false);
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, []);

  if (!user) return null;
  const cycle = () => {
    const next: Theme = theme === "system" ? "light" : theme === "light" ? "dark" : "system";
    applyTheme(next); setTheme(next);
  };
  return (
    <div className="menu" ref={ref}>
      <button className="btn ghost" onClick={() => setOpen((o) => !o)} aria-haspopup="menu" aria-expanded={open}>
        <span className="avatar">{user.username.slice(0, 2).toUpperCase()}</span>
        <span className="small" style={{ textAlign: "left", lineHeight: 1.2 }}>
          <div style={{ fontWeight: 600 }}>{user.username}</div>
          <div className="muted">{user.role}</div>
        </span>
      </button>
      {open && (
        <div className="menu-pop" role="menu">
          {user.role === "Admin" && <Link to="/admin/users" onClick={() => setOpen(false)}>⚙️ Admin console</Link>}
          <button onClick={() => { setOpen(false); setPwOpen(true); }}>🔑 Change password</button>
          <button onClick={cycle}>🌓 Theme: {theme}</button>
          <hr />
          <button onClick={() => logout()}>↩ Sign out</button>
        </div>
      )}
      {pwOpen && <ChangePassword onClose={() => setPwOpen(false)} />}
    </div>
  );
}

function ChangePassword({ onClose }: { onClose: () => void }) {
  const toast = useToast();
  const [cur, setCur] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (next !== confirm) { setErr("The new passwords don't match."); return; }
    setBusy(true); setErr(null);
    try {
      await api.changePassword(cur, next);
      toast("Password changed.", "ok");
      onClose();
    } catch (e) { setErr(e instanceof ApiError ? e.message : "Couldn't change the password."); }
    finally { setBusy(false); }
  }
  return (
    <Modal title="Change password" onClose={onClose}>
      <form className="stack" onSubmit={submit}>
        {err && <Alert kind="err">{err}</Alert>}
        <Field label="Current password"><input className="input" type="password" value={cur} onChange={(e) => setCur(e.target.value)} autoComplete="current-password" required /></Field>
        <Field label="New password" help="At least 8 characters, with letters and numbers."><input className="input" type="password" value={next} onChange={(e) => setNext(e.target.value)} autoComplete="new-password" required /></Field>
        <Field label="Confirm new password"><input className="input" type="password" value={confirm} onChange={(e) => setConfirm(e.target.value)} autoComplete="new-password" required /></Field>
        <div className="row" style={{ justifyContent: "flex-end" }}>
          <button type="button" className="btn" onClick={onClose}>Cancel</button>
          <button className="btn primary" disabled={busy}>Change password</button>
        </div>
      </form>
    </Modal>
  );
}

export function Field({ label, help, error, children }: { label: string; help?: string; error?: string; children: ReactNode }) {
  return (
    <div className="field">
      <label className="field-label"><span className="label-text">{label}</span>{children}</label>
      {error ? <span className="error" role="alert">{error}</span> : help && <span className="help">{help}</span>}
    </div>
  );
}
