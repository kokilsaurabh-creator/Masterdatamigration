import { useMemo, useState, type FormEvent } from "react";
import { NavLink, Navigate, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, ApiError, MASTERS, type Permission, type Role, type User } from "../lib/api";
import { useAuth } from "../lib/auth";
import { Field } from "../components/AppShell";
import { Alert, DataTable, FileDrop, Modal, Skeleton, useToast } from "../components/ui";

const TABS = [
  { id: "users", label: "Users" },
  { id: "permissions", label: "Access" },
  { id: "storage", label: "Storage locations" },
  { id: "audit", label: "Activity log" },
];

export function Admin() {
  const { tab } = useParams();
  const { user } = useAuth();
  if (user?.role !== "Admin") return <Navigate to="/" replace />;
  if (!TABS.some((t) => t.id === tab)) return <Navigate to="/admin/users" replace />;
  return (
    <main className="page">
      <div className="page-head"><div><h1>Admin console</h1><p>Manage users, project access and reference data.</p></div></div>
      <nav className="tabs">{TABS.map((t) => <NavLink key={t.id} to={`/admin/${t.id}`} className={({ isActive }) => (isActive ? "active" : "")}>{t.label}</NavLink>)}</nav>
      {tab === "users" && <Users />}
      {tab === "permissions" && <Permissions />}
      {tab === "storage" && <Storage />}
      {tab === "audit" && <Audit />}
    </main>
  );
}

function Users() {
  const qc = useQueryClient();
  const toast = useToast();
  const { user: me } = useAuth();
  const q = useQuery({ queryKey: ["users"], queryFn: api.users });
  const [adding, setAdding] = useState(false);
  const [resetFor, setResetFor] = useState<User | null>(null);
  const [renameFor, setRenameFor] = useState<User | null>(null);
  const update = useMutation({
    mutationFn: ({ id, patch }: { id: User["id"]; patch: Parameters<typeof api.updateUser>[1] }) => api.updateUser(id, patch),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["users"] }); toast("User updated.", "ok"); },
    onError: (e: ApiError) => toast(e.message, "err"),
  });

  return (
    <div className="card">
      <div className="card-head"><div><h2>Users</h2><p>{q.data?.length ?? 0} accounts. Accounts lock automatically after 5 wrong passwords.</p></div><button className="btn primary" onClick={() => setAdding(true)}>+ Add user</button></div>
      {q.isLoading ? <div className="card-body"><Skeleton h={120} /></div> : q.error ? <div className="card-body"><Alert kind="err">{(q.error as Error).message}</Alert></div> : (
        <div className="table-wrap" style={{ border: 0, borderRadius: 0 }}>
          <table className="table">
            <thead><tr><th>Username</th><th>Role</th><th>Status</th><th>Created</th><th className="num">Actions</th></tr></thead>
            <tbody>
              {q.data!.map((u) => {
                const self = String(u.id) === String(me?.id);
                return (
                  <tr key={u.id}>
                    <td><strong>{u.username}</strong>{self && <span className="muted small"> (you)</span>}</td>
                    <td>
                      <select className="select sm" style={{ width: 110 }} value={u.role} disabled={self}
                        onChange={(e) => update.mutate({ id: u.id, patch: { role: e.target.value as Role } })}>
                        <option>User</option><option>Admin</option>
                      </select>
                    </td>
                    <td>{u.is_locked ? <span className="badge err">Locked</span> : <span className="badge ok">Active</span>}
                      {!u.is_locked && u.failed_attempts > 0 && <span className="small muted"> · {u.failed_attempts} failed</span>}</td>
                    <td className="small muted">{u.created_at ? new Date(u.created_at).toLocaleDateString() : "—"}</td>
                    <td className="num">
                      <div className="row" style={{ justifyContent: "flex-end", gap: 6 }}>
                        <button className="btn sm" onClick={() => setRenameFor(u)}>Rename</button>
                        <button className="btn sm" onClick={() => setResetFor(u)}>Reset password</button>
                        {!self && <button className={`btn sm ${u.is_locked ? "" : "danger"}`} onClick={() => update.mutate({ id: u.id, patch: { is_locked: !u.is_locked } })}>{u.is_locked ? "Unlock" : "Lock"}</button>}
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {adding && <AddUser onClose={() => setAdding(false)} />}
      {resetFor && <ResetPassword user={resetFor} onClose={() => setResetFor(null)} />}
      {renameFor && <Rename user={renameFor} onClose={() => setRenameFor(null)} />}
    </div>
  );
}

function AddUser({ onClose }: { onClose: () => void }) {
  const qc = useQueryClient();
  const toast = useToast();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [role, setRole] = useState<Role>("User");
  const m = useMutation({
    mutationFn: () => api.createUser(username.trim(), password, role),
    onSuccess: (u) => { qc.invalidateQueries({ queryKey: ["users"] }); toast(`User ${u.username} created. Give them access in the Access tab.`, "ok"); onClose(); },
  });
  return (
    <Modal title="Add user" onClose={onClose}>
      <form className="stack" onSubmit={(e: FormEvent) => { e.preventDefault(); m.mutate(); }}>
        {m.error && <Alert kind="err">{(m.error as ApiError).message}</Alert>}
        <Field label="Username"><input className="input" value={username} onChange={(e) => setUsername(e.target.value)} autoFocus required /></Field>
        <Field label="Temporary password" help="At least 8 characters with letters and numbers. Share it privately; they can change it after signing in."><input className="input" type="text" value={password} onChange={(e) => setPassword(e.target.value)} required autoComplete="off" /></Field>
        <Field label="Role"><select className="select" value={role} onChange={(e) => setRole(e.target.value as Role)}><option>User</option><option>Admin</option></select></Field>
        <div className="row" style={{ justifyContent: "flex-end" }}><button type="button" className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={m.isPending}>Create user</button></div>
      </form>
    </Modal>
  );
}

function ResetPassword({ user, onClose }: { user: User; onClose: () => void }) {
  const qc = useQueryClient();
  const toast = useToast();
  const [pw, setPw] = useState("");
  const m = useMutation({
    mutationFn: () => api.resetPassword(user.id, pw),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["users"] }); toast(`Password reset for ${user.username}. The account is unlocked.`, "ok"); onClose(); },
  });
  return (
    <Modal title={`Reset password: ${user.username}`} onClose={onClose}>
      <form className="stack" onSubmit={(e: FormEvent) => { e.preventDefault(); m.mutate(); }}>
        {m.error && <Alert kind="err">{(m.error as ApiError).message}</Alert>}
        <Field label="New password" help="This also unlocks the account. Share it privately."><input className="input" type="text" value={pw} onChange={(e) => setPw(e.target.value)} autoFocus required autoComplete="off" /></Field>
        <div className="row" style={{ justifyContent: "flex-end" }}><button type="button" className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={m.isPending}>Reset password</button></div>
      </form>
    </Modal>
  );
}

function Rename({ user, onClose }: { user: User; onClose: () => void }) {
  const qc = useQueryClient();
  const toast = useToast();
  const [name, setName] = useState(user.username);
  const m = useMutation({
    mutationFn: () => api.updateUser(user.id, { username: name.trim() }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["users"] }); qc.invalidateQueries({ queryKey: ["permissions"] }); toast("Username changed. Project access is unchanged.", "ok"); onClose(); },
  });
  return (
    <Modal title={`Rename ${user.username}`} onClose={onClose}>
      <form className="stack" onSubmit={(e: FormEvent) => { e.preventDefault(); m.mutate(); }}>
        {m.error && <Alert kind="err">{(m.error as ApiError).message}</Alert>}
        <Field label="New username"><input className="input" value={name} onChange={(e) => setName(e.target.value)} autoFocus required /></Field>
        <div className="row" style={{ justifyContent: "flex-end" }}><button type="button" className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={m.isPending || !name.trim() || name.trim() === user.username}>Save</button></div>
      </form>
    </Modal>
  );
}

function Permissions() {
  const qc = useQueryClient();
  const toast = useToast();
  const users = useQuery({ queryKey: ["users"], queryFn: api.users });
  const projects = useQuery({ queryKey: ["projects"], queryFn: api.projects });
  const perms = useQuery({ queryKey: ["permissions"], queryFn: api.permissions });
  const standard = (users.data ?? []).filter((u) => u.role === "User");
  const [userId, setUserId] = useState<string>("");
  const selected = standard.find((u) => String(u.id) === userId) ?? standard[0];

  const has = useMemo(() => {
    const m = new Map<string, string | number>();
    (perms.data ?? []).filter((p) => selected && String(p.user_id) === String(selected.id)).forEach((p) => m.set(`${p.project_name}|${p.master_type}`, p.id));
    return m;
  }, [perms.data, selected]);

  const toggle = useMutation({
    mutationFn: async ({ project, master, id }: { project: string; master: string; id?: string | number }) => {
      if (id !== undefined) await api.revoke(id); else await api.grant(selected!.id, [project], [master]);
    },
    // Update the grid immediately; roll back if the server refuses.
    onMutate: async ({ project, master, id }) => {
      await qc.cancelQueries({ queryKey: ["permissions"] });
      const prev = qc.getQueryData<Permission[]>(["permissions"]);
      qc.setQueryData<Permission[]>(["permissions"], (old = []) => id !== undefined
        ? old.filter((p) => p.id !== id)
        : [...old, { id: `pending-${project}-${master}`, user_id: selected!.id, username: selected!.username, project_name: project, master_type: master }]);
      return { prev };
    },
    onError: (e: ApiError, _v, ctx) => { qc.setQueryData(["permissions"], ctx?.prev); toast(e.message, "err"); },
    onSettled: () => qc.invalidateQueries({ queryKey: ["permissions"] }),
  });

  if (users.isLoading || projects.isLoading || perms.isLoading) return <div className="card card-body"><Skeleton h={160} /></div>;
  if (!standard.length) return <div className="card card-body"><Alert kind="info">No standard users yet. Admins already see every project. Add a user with the User role first.</Alert></div>;

  return (
    <div className="card">
      <div className="card-head">
        <div><h2>Project access</h2><p>Tick the projects and masters this user can open. Changes save immediately.</p></div>
        <select className="select" style={{ width: 220 }} value={String(selected?.id ?? "")} onChange={(e) => setUserId(e.target.value)} aria-label="User">
          {standard.map((u) => <option key={u.id} value={String(u.id)}>{u.username}</option>)}
        </select>
      </div>
      <div className="table-wrap" style={{ border: 0, borderRadius: 0 }}>
        <table className="table">
          <thead><tr><th>Project</th>{MASTERS.map((m) => <th key={m} style={{ textAlign: "center" }}>{m}</th>)}</tr></thead>
          <tbody>
            {(projects.data ?? []).map((p) => (
              <tr key={p.project_name}>
                <td><strong>{p.project_name}</strong></td>
                {MASTERS.map((m) => (
                  <td key={m} style={{ textAlign: "center" }}>
                    <input type="checkbox" checked={has.has(`${p.project_name}|${m}`)}
                      disabled={String(has.get(`${p.project_name}|${m}`) ?? "").startsWith("pending-")}
                      onChange={() => toggle.mutate({ project: p.project_name, master: m, id: has.get(`${p.project_name}|${m}`) })}
                      aria-label={`${p.project_name} ${m}`} />
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function Storage() {
  const qc = useQueryClient();
  const toast = useToast();
  const projects = useQuery({ queryKey: ["projects"], queryFn: api.projects });
  const [project, setProject] = useState("");
  const proj = project || projects.data?.[0]?.project_name || "";
  const list = useQuery({ queryKey: ["slocs", proj], queryFn: () => api.storageLocations(proj), enabled: !!proj });
  const up = useMutation({
    mutationFn: (f: File) => api.uploadStorage(proj, f),
    onSuccess: (r) => { toast(`Processed ${r.processed} rows, added ${r.added} new mappings.`, "ok"); qc.invalidateQueries({ queryKey: ["slocs", proj] }); qc.invalidateQueries({ queryKey: ["summary"] }); },
    onError: (e: ApiError) => toast(e.message, "err"),
  });
  const tpl = useMutation({ mutationFn: api.storageTemplate });

  if (projects.isLoading) return <div className="card card-body"><Skeleton h={160} /></div>;
  if (!projects.data?.length) return <div className="card card-body"><Alert kind="info">Create a project first.</Alert></div>;
  return (
    <div className="card">
      <div className="card-head">
        <div><h2>Plant → Storage Location</h2><p>Used by Material Master when a source row has Storage Location <code>*</code>. Uploads add new pairs; existing ones are kept.</p></div>
        <div className="row">
          <select className="select" style={{ width: 220 }} value={proj} onChange={(e) => setProject(e.target.value)} aria-label="Project">{projects.data.map((p) => <option key={p.project_name}>{p.project_name}</option>)}</select>
          <button className="btn" onClick={() => tpl.mutate()}>⬇ Sample CSV</button>
        </div>
      </div>
      <div className="card-body stack">
        <FileDrop accept=".csv" label="Upload Plant / Storage Location CSV" busy={up.isPending} onFile={(f) => up.mutate(f)} />
        {list.isLoading ? <Skeleton h={100} /> : (list.data?.length
          ? <DataTable columns={["plant_code", "storage_location_code", "created_at"]} rows={list.data} max={1000} />
          : <p className="muted">No mappings for {proj} yet.</p>)}
      </div>
    </div>
  );
}

function Audit() {
  const q = useQuery({ queryKey: ["audit"], queryFn: () => api.audit(300) });
  const [filter, setFilter] = useState("");
  const rows = (q.data ?? []).filter((a) => !filter || JSON.stringify(a).toLowerCase().includes(filter.toLowerCase()));
  return (
    <div className="card">
      <div className="card-head"><div><h2>Activity log</h2><p>Sign-ins, changes and generated payloads (latest 300).</p></div><input className="input" style={{ width: 240 }} placeholder="Filter…" value={filter} onChange={(e) => setFilter(e.target.value)} /></div>
      {q.isLoading ? <div className="card-body"><Skeleton h={160} /></div> : q.error ? <div className="card-body"><Alert kind="err">{(q.error as Error).message}</Alert></div> : (
        <div className="table-wrap" style={{ border: 0, borderRadius: 0, maxHeight: "65vh" }}>
          <table className="table">
            <thead><tr><th>When</th><th>User</th><th>Action</th><th>Where</th><th>Details</th></tr></thead>
            <tbody>
              {rows.map((a) => (
                <tr key={a.id}>
                  <td className="small" style={{ whiteSpace: "nowrap" }}>{new Date(a.at).toLocaleString()}</td>
                  <td>{a.username ?? "—"}</td>
                  <td><span className={`badge ${a.action.includes("failed") ? "err" : a.action === "login" ? "" : "brand"}`}>{a.action.replace(/_/g, " ")}</span></td>
                  <td className="small">{[a.project_name, a.master_type].filter(Boolean).join(" / ") || "—"}</td>
                  <td className="small muted mono" style={{ maxWidth: 360, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{Object.keys(a.details ?? {}).length ? JSON.stringify(a.details) : ""}</td>
                </tr>
              ))}
              {!rows.length && <tr><td colSpan={5} className="muted" style={{ textAlign: "center", padding: 24 }}>No activity yet.</td></tr>}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
