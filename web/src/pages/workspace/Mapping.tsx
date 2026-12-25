import { useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, ApiError, MAPPING_TYPES, type View } from "../../lib/api";
import { Alert, Modal, Skeleton, useToast } from "../../components/ui";

type Row = { mapping_type: string; fixed_value: string };
type Scope = "all" | "mandatory" | "optional" | "attention";

const HINT: Record<string, string> = {
  "Blank (Default)": "Not decided yet",
  "Keep Blank": "Left empty on purpose",
  "Fixed Values": "Same value for every record",
  "Based on Fixed Rules": "Looked up from the Rules dataset",
  "Based on User Input": "Taken from the source file",
};

function rowError(f: View["fields"][number], r: Row): string | null {
  if (f.is_mandatory && r.mapping_type === "Blank (Default)") return "Mandatory field needs a mapping.";
  if (r.mapping_type === "Fixed Values" && !r.fixed_value.trim()) return "Enter the fixed value.";
  return null;
}

export function Mapping({ project, master }: { project: string; master: string }) {
  const qc = useQueryClient();
  const toast = useToast();
  const [params, setParams] = useSearchParams();
  const schema = useQuery({ queryKey: ["schema", project, master], queryFn: () => api.schema(project, master), staleTime: Infinity });
  const saved = useQuery({ queryKey: ["mappings", project, master], queryFn: () => api.mappings(project, master) });

  const views = schema.data?.views ?? [];
  const viewName = params.get("view") && views.some((v) => v.name === params.get("view")) ? params.get("view")! : views[0]?.name;
  const view = views.find((v) => v.name === viewName);

  const savedByKey = useMemo(() => {
    const m = new Map<string, Row>();
    for (const s of saved.data ?? []) m.set(`${s.view_name}|${s.field_name}`, { mapping_type: s.mapping_type, fixed_value: s.fixed_value ?? "" });
    return m;
  }, [saved.data]);

  const original = useMemo(() => {
    const o: Record<string, Row> = {};
    if (view) for (const f of view.fields) o[f.description] = savedByKey.get(`${view.db_view}|${f.description}`) ?? { mapping_type: "Blank (Default)", fixed_value: "" };
    return o;
  }, [view, savedByKey]);

  const [edits, setEdits] = useState<Record<string, Row>>({});
  const [serverErrors, setServerErrors] = useState<Record<string, string>>({});
  const [search, setSearch] = useState("");
  const [scope, setScope] = useState<Scope>("all");
  const [copyOpen, setCopyOpen] = useState(false);
  const exportM = useMutation({ mutationFn: () => api.exportMappings(project, master), onError: (e: ApiError) => toast(e.message, "err") });
  useEffect(() => { setEdits({}); setServerErrors({}); }, [viewName]);

  const rows = useMemo(() => ({ ...original, ...edits }), [original, edits]);
  const dirty = Object.keys(edits).filter((k) => edits[k].mapping_type !== original[k]?.mapping_type || edits[k].fixed_value !== original[k]?.fixed_value);

  useEffect(() => {
    if (!dirty.length) return;
    const warn = (e: BeforeUnloadEvent) => { e.preventDefault(); };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty.length]);

  const save = useMutation({
    mutationFn: () => api.saveMappings(project, master, view!.name, view!.fields.map((f) => ({
      field_name: f.description, mapping_type: rows[f.description].mapping_type,
      fixed_value: rows[f.description].mapping_type === "Fixed Values" ? rows[f.description].fixed_value : null,
    }))),
    onSuccess: () => {
      toast(`Saved mapping for ${view!.name}.`, "ok");
      setEdits({}); setServerErrors({});
      qc.invalidateQueries({ queryKey: ["mappings", project, master] });
      qc.invalidateQueries({ queryKey: ["summary", project, master] });
    },
    onError: (e: ApiError) => {
      const errs: Record<string, string> = {};
      e.errors?.forEach((x) => { if (x.field) errs[x.field] = x.message; });
      setServerErrors(errs);
      toast(e.message, "err");
    },
  });

  function selectView(name: string) {
    if (dirty.length && !window.confirm(`You have ${dirty.length} unsaved change(s) in ${view?.name}. Discard them?`)) return;
    setParams({ view: name }, { replace: true });
  }
  function set(desc: string, patch: Partial<Row>) {
    setEdits((e) => ({ ...e, [desc]: { ...rows[desc], ...patch } }));
  }
  function bulkKeepBlank() {
    if (!view) return;
    const next: Record<string, Row> = { ...edits };
    view.fields.forEach((f) => { if (!f.is_mandatory && rows[f.description].mapping_type === "Blank (Default)") next[f.description] = { mapping_type: "Keep Blank", fixed_value: "" }; });
    setEdits(next);
  }

  if (schema.isLoading || saved.isLoading) return <div className="split"><div className="card"><Skeleton h={300} /></div><div className="card"><Skeleton h={300} /></div></div>;
  if (schema.error || saved.error) return <Alert kind="err" title="Couldn't load mappings">{((schema.error || saved.error) as Error).message}</Alert>;
  if (!view) return <Alert kind="warn">This master has no SAP views in its schema.</Alert>;

  const viewStats = (v: View) => {
    const mand = v.fields.filter((f) => f.is_mandatory);
    const ok = mand.filter((f) => (savedByKey.get(`${v.db_view}|${f.description}`)?.mapping_type ?? "Blank (Default)") !== "Blank (Default)").length;
    return { mand: mand.length, ok };
  };

  const errors = Object.fromEntries(view.fields.map((f) => [f.description, serverErrors[f.description] ?? rowError(f, rows[f.description])]));
  const errorCount = Object.values(errors).filter(Boolean).length;
  const visible = view.fields.filter((f) => {
    const label = `${f.code} ${f.description}`.toLowerCase();
    if (search && !label.includes(search.toLowerCase())) return false;
    if (scope === "mandatory" && !f.is_mandatory) return false;
    if (scope === "optional" && f.is_mandatory) return false;
    if (scope === "attention" && !errors[f.description]) return false;
    return true;
  });

  return (
    <div className="stack">
    <div className="row between">
      <p className="muted small">Choose how each SAP field gets its value. Saved per view; the list on the left shows mandatory fields mapped.</p>
      <div className="row">
        <button className="btn sm" onClick={() => setCopyOpen(true)}>⧉ Copy from another project</button>
        <button className="btn sm" disabled={exportM.isPending} onClick={() => exportM.mutate()}>⬇ Export mapping spec</button>
      </div>
    </div>
    {copyOpen && <CopyDialog project={project} master={master} onClose={() => setCopyOpen(false)}
      onDone={() => { setEdits({}); qc.invalidateQueries({ queryKey: ["mappings", project, master] }); qc.invalidateQueries({ queryKey: ["summary", project, master] }); }} />}
    <div className="split">
      <aside className="card viewlist" aria-label="SAP views">
        {views.map((v) => {
          const s = viewStats(v);
          return (
            <button key={v.name} className={v.name === view.name ? "active" : ""} onClick={() => selectView(v.name)}>
              <span className={`dot ${s.ok === s.mand ? "ok" : s.ok ? "warn" : "err"}`} />
              <span>{v.name}</span>
              <span className="count">{s.ok}/{s.mand}</span>
            </button>
          );
        })}
      </aside>

      <section className="card">
        <div className="card-head">
          <div>
            <h2>{view.name}</h2>
            <p><code>{view.sap_structure}</code> · {view.fields.length} fields · {view.fields.filter((f) => f.is_mandatory).length} mandatory</p>
          </div>
          <div className="row">
            {dirty.length > 0 && <span className="badge brand">{dirty.length} unsaved</span>}
            {dirty.length > 0 && <button className="btn" onClick={() => { setEdits({}); setServerErrors({}); }}>Discard</button>}
            <button className="btn primary" disabled={!dirty.length || save.isPending} onClick={() => save.mutate()}
              title={errorCount ? "Fix the highlighted fields first" : undefined}>
              {save.isPending ? "Saving…" : "Save view"}
            </button>
          </div>
        </div>
        <div className="card-body stack">
          {errorCount > 0 && dirty.length > 0 && <Alert kind="warn">{errorCount} field(s) need attention before this view can be saved: every mandatory field needs a mapping, and "Fixed Values" needs a value.</Alert>}
          <div className="row between">
            <input className="input" style={{ maxWidth: 320 }} placeholder="Search by SAP code or description…" value={search} onChange={(e) => setSearch(e.target.value)} />
            <div className="row">
              <div className="segmented" role="group" aria-label="Filter fields">
                {(["all", "mandatory", "optional", "attention"] as Scope[]).map((s) => (
                  <button key={s} aria-pressed={scope === s} onClick={() => setScope(s)}>
                    {s === "all" ? "All" : s === "mandatory" ? "Mandatory" : s === "optional" ? "Optional" : `Needs attention (${errorCount})`}
                  </button>
                ))}
              </div>
              <button className="btn sm" onClick={bulkKeepBlank} title="Set every optional field that is still 'Blank (Default)' to 'Keep Blank'">Unmapped optional → Keep Blank</button>
            </div>
          </div>

          <div className="table-wrap" style={{ maxHeight: "62vh" }}>
            <table className="table">
              <thead><tr><th style={{ width: "40%" }}>SAP field</th><th>Req.</th><th style={{ width: 220 }}>Mapping logic</th><th>Value</th></tr></thead>
              <tbody>
                {visible.map((f) => {
                  const r = rows[f.description];
                  const err = errors[f.description];
                  const isDirty = dirty.includes(f.description);
                  return (
                    <tr key={f.description} className={`${err && (isDirty || serverErrors[f.description]) ? "invalid" : ""} ${isDirty ? "dirty" : ""}`}>
                      <td>
                        <div style={{ fontWeight: 500 }}>{f.description}</div>
                        {f.code !== f.description && <div className="small muted mono">{f.code}</div>}
                      </td>
                      <td>{f.is_mandatory ? <span className="badge err">Mandatory</span> : <span className="badge">Optional</span>}</td>
                      <td>
                        <select className="select sm" value={r.mapping_type} onChange={(e) => set(f.description, { mapping_type: e.target.value })} title={HINT[r.mapping_type]} aria-label={`Mapping for ${f.description}`}>
                          {MAPPING_TYPES.map((t) => <option key={t} value={t}>{t}</option>)}
                        </select>
                      </td>
                      <td>
                        {r.mapping_type === "Fixed Values"
                          ? <input className={`input sm ${err ? "invalid" : ""}`} value={r.fixed_value} placeholder="Value for every record" onChange={(e) => set(f.description, { fixed_value: e.target.value })} aria-label={`Fixed value for ${f.description}`} />
                          : <span className="small muted">{err && isDirty ? <span style={{ color: "var(--err)" }}>{err}</span> : HINT[r.mapping_type]}</span>}
                      </td>
                    </tr>
                  );
                })}
                {!visible.length && <tr><td colSpan={4} className="muted" style={{ textAlign: "center", padding: 24 }}>No fields match this filter.</td></tr>}
              </tbody>
            </table>
          </div>
        </div>
      </section>
    </div>
    </div>
  );
}

function CopyDialog({ project, master, onClose, onDone }: { project: string; master: string; onClose: () => void; onDone: () => void }) {
  const toast = useToast();
  const projects = useQuery({ queryKey: ["projects"], queryFn: api.projects });
  const sources = (projects.data ?? []).filter((p) => p.project_name !== project && p.masters.includes(master));
  const [from, setFrom] = useState("");
  const m = useMutation({
    mutationFn: () => api.copyMappings(project, master, from || sources[0].project_name),
    onSuccess: (r) => { toast(`Copied ${r.copied} field mappings.`, "ok"); onDone(); onClose(); },
  });
  return (
    <Modal title="Copy mappings from another project" onClose={onClose}>
      {m.error && <Alert kind="err">{(m.error as ApiError).message}</Alert>}
      {!sources.length ? <p className="muted">No other project you can open has {master}.</p> : (
        <>
          <p className="small muted">Every saved {master} mapping from the chosen project is copied here. Fields mapped in both are overwritten; others are kept.</p>
          <label className="field"><span className="label-text">Copy from</span>
            <select className="select" value={from || sources[0].project_name} onChange={(e) => setFrom(e.target.value)}>
              {sources.map((p) => <option key={p.project_name}>{p.project_name}</option>)}
            </select>
          </label>
          <div className="row" style={{ justifyContent: "flex-end" }}>
            <button className="btn" onClick={onClose}>Cancel</button>
            <button className="btn primary" disabled={m.isPending} onClick={() => m.mutate()}>Copy mappings</button>
          </div>
        </>
      )}
    </Modal>
  );
}
