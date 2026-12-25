import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, ApiError, MASTERS } from "../lib/api";
import { useAuth } from "../lib/auth";
import { Field } from "../components/AppShell";
import { Alert, Empty, Modal, Progress, Skeleton, useToast } from "../components/ui";

const ICON: Record<string, string> = { "Material Master": "📦", "Vendor Master": "🚚", "Customer Master": "👥" };

export function Projects() {
  const { user } = useAuth();
  const isAdmin = user?.role === "Admin";
  const q = useQuery({ queryKey: ["projects"], queryFn: api.projects });
  const [creating, setCreating] = useState(false);
  const [filter, setFilter] = useState("");
  const list = (q.data ?? []).filter((p) => p.project_name.toLowerCase().includes(filter.toLowerCase()));

  return (
    <main className="page">
      <div className="page-head">
        <div>
          <h1>Projects</h1>
          <p>{isAdmin ? "All migration projects." : "Projects you have access to."} Choose a master data object to open its workspace.</p>
        </div>
        <div className="row">
          {(q.data?.length ?? 0) > 6 && <input className="input" style={{ width: 220 }} placeholder="Filter projects…" value={filter} onChange={(e) => setFilter(e.target.value)} />}
          {isAdmin && <button className="btn primary" onClick={() => setCreating(true)}>+ New project</button>}
        </div>
      </div>

      {q.isLoading && <div className="grid cards">{[0, 1, 2].map((i) => <div key={i} className="card card-body stack"><Skeleton h={20} w="60%" /><Skeleton h={36} /><Skeleton h={36} /></div>)}</div>}
      {q.error && <Alert kind="err" title="Couldn't load projects">{(q.error as Error).message}</Alert>}
      {q.data && q.data.length === 0 && (
        <div className="card"><Empty title="No projects yet"
          action={isAdmin ? <button className="btn primary" onClick={() => setCreating(true)}>Create the first project</button> : undefined}>
          {isAdmin ? "Create a project to start mapping master data." : "You haven't been given access to any project. Ask an Administrator."}
        </Empty></div>
      )}

      <div className="grid cards">
        {list.map((p) => (
          <div key={p.project_name} className="card">
            <div className="card-head"><div><h3>📁 {p.project_name}</h3><p>Primary: {p.primary_master}</p></div></div>
            <ProjectMasters project={p.project_name} masters={p.masters} />
          </div>
        ))}
      </div>
      {creating && <NewProject onClose={() => setCreating(false)} />}
    </main>
  );
}

function NewProject({ onClose }: { onClose: () => void }) {
  const qc = useQueryClient();
  const nav = useNavigate();
  const toast = useToast();
  const [name, setName] = useState("");
  const [master, setMaster] = useState<string>(MASTERS[0]);
  const m = useMutation({
    mutationFn: () => api.createProject(name.trim(), master),
    onSuccess: (p) => {
      qc.invalidateQueries({ queryKey: ["projects"] });
      toast(`Project "${p.project_name}" created.`, "ok");
      nav(`/p/${encodeURIComponent(p.project_name)}/${encodeURIComponent(master)}/mapping`);
    },
  });
  const submit = (e: FormEvent) => { e.preventDefault(); m.mutate(); };
  return (
    <Modal title="New migration project" onClose={onClose}>
      <form className="stack" onSubmit={submit}>
        {m.error && <Alert kind="err">{(m.error as ApiError).message}</Alert>}
        <Field label="Project name" help="For example Global_Rollout_2026. Must be unique.">
          <input className="input" value={name} onChange={(e) => setName(e.target.value)} autoFocus required maxLength={120} />
        </Field>
        <Field label="Primary master data type">
          <select className="select" value={master} onChange={(e) => setMaster(e.target.value)}>{MASTERS.map((x) => <option key={x}>{x}</option>)}</select>
        </Field>
        <div className="row" style={{ justifyContent: "flex-end" }}>
          <button type="button" className="btn" onClick={onClose}>Cancel</button>
          <button className="btn primary" disabled={!name.trim() || m.isPending}>Create project</button>
        </div>
      </form>
    </Modal>
  );
}

function ProjectMasters({ project, masters }: { project: string; masters: string[] }) {
  const q = useQuery({ queryKey: ["progress", project], queryFn: () => api.progress(project), staleTime: 0 });
  const byMaster = new Map((q.data ?? []).map((x) => [x.master, x]));
  return (
    <div className="card-body stack" style={{ gap: 8 }}>
      {masters.map((m) => {
        const pr = byMaster.get(m);
        const pct = pr && pr.mandatory ? Math.round((pr.mandatory_mapped / pr.mandatory) * 100) : 0;
        return (
          <Link key={m} className="master-link" to={`/p/${encodeURIComponent(project)}/${encodeURIComponent(m)}`}>
            <div className="row between" style={{ flexWrap: "nowrap" }}>
              <span style={{ fontWeight: 500 }}>{ICON[m]} {m}</span>
              <span className="small muted">{pr ? `${pct}% mapped` : q.isLoading ? "…" : ""}</span>
            </div>
            {pr && <Progress value={pr.mandatory_mapped} max={pr.mandatory || 1} />}
            {pr && <div className="small muted">{pr.rules_count} rules · {pr.last_run_at ? `last XML ${new Date(pr.last_run_at).toLocaleDateString()}` : "no XML yet"}</div>}
          </Link>
        );
      })}
    </div>
  );
}
