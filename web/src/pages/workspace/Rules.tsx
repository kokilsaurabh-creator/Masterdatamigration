import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, ApiError, type Preview } from "../../lib/api";
import { Alert, DataTable, Empty, FileDrop, Skeleton, useToast } from "../../components/ui";

export function Rules({ project, master, base }: { project: string; master: string; base: string }) {
  const qc = useQueryClient();
  const toast = useToast();
  const nav = useNavigate();
  const summary = useQuery({ queryKey: ["summary", project, master], queryFn: () => api.summary(project, master) });
  const rules = useQuery({ queryKey: ["rules", project, master], queryFn: () => api.rules(project, master) });
  const [preview, setPreview] = useState<Preview | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const fileName = file?.name ?? "";
  const history = useQuery({ queryKey: ["rules-history", project, master], queryFn: () => api.rulesHistory(project, master) });
  const [search, setSearch] = useState("");

  const upload = useMutation({
    mutationFn: (f: File) => api.previewRules(project, master, f),
    onSuccess: setPreview,
    onError: (e: ApiError) => toast(e.message, "err"),
  });
  const save = useMutation({
    mutationFn: () => api.saveRules(project, master, file!),
    onSuccess: (r) => {
      toast(`Saved ${r.saved} rule rows. The previous set is kept in Version history.`, "ok");
      setPreview(null); setFile(null);
      refresh();
    },
    onError: (e: ApiError) => toast(e.message, "err"),
  });
  const restore = useMutation({
    mutationFn: (id: string | number) => api.restoreRules(project, master, id),
    onSuccess: (r) => { toast(`Restored ${r.restored} rule rows.`, "ok"); refresh(); },
    onError: (e: ApiError) => toast(e.message, "err"),
  });
  function refresh() {
    ["rules", "summary", "rules-history"].forEach((k) => qc.invalidateQueries({ queryKey: [k, project, master] }));
  }
  const template = useMutation({ mutationFn: () => api.rulesTemplate(project, master), onError: (e: ApiError) => toast(e.message, "err") });

  const filtered = useMemo(() => {
    const rows = rules.data?.rows ?? [];
    if (!search) return rows;
    const s = search.toLowerCase();
    return rows.filter((r) => Object.values(r).some((v) => String(v).toLowerCase().includes(s)));
  }, [rules.data, search]);

  if (summary.isLoading) return <div className="card card-body"><Skeleton h={200} /></div>;
  if (summary.error) return <Alert kind="err">{(summary.error as Error).message}</Alert>;
  const ruleFields = summary.data!.rule_fields;

  if (!ruleFields.length) {
    return <div className="card"><Empty title="No rule-driven fields yet"
      action={<button className="btn primary" onClick={() => nav(`${base}/mapping`)}>Go to Field Mapping</button>}>
      Set fields to "Based on Fixed Rules" in Field Mapping. Their columns then appear in the rules template.</Empty></div>;
  }

  const currentColumns = rules.data?.columns ?? [];
  const tableColumns = Array.from(new Set([...currentColumns, ...Object.keys(rules.data?.rows[0] ?? {})]));

  const stale = summary.data!.rules_numeric_keys ?? [];
  return (
    <div className="stack">
      {stale.length > 0 && <Alert kind="warn" title="Please upload your rules file again">These rules were saved before leading zeros were kept, so {stale.join(", ")} values are stored as numbers ("00" became 0). They may no longer match your source data until you upload the rules file again.</Alert>}
      <div className="card">
        <div className="card-head">
          <div><h2>Upload a rules dataset</h2><p>Each row says: for records matching these key values, use these field values. Blank keys match anything; the first matching row wins.</p></div>
          <button className="btn" onClick={() => template.mutate()} disabled={template.isPending}>⬇ Download template</button>
        </div>
        <div className="card-body stack">
          <div className="small muted">Template columns: <strong>keys</strong> {currentColumns.slice(0, currentColumns.length - ruleFields.length).join(", ")} · <strong>{ruleFields.length} rule fields</strong> {ruleFields.slice(0, 6).join(", ")}{ruleFields.length > 6 ? "…" : ""}</div>
          {!preview && <FileDrop accept=".xlsx,.xls" label="Upload completed rules (Excel)" busy={upload.isPending} onFile={(f) => { setFile(f); upload.mutate(f); }} />}
          {preview && (
            <>
              <div className="row between">
                <div><strong>{fileName}</strong> <span className="muted">· {preview.rows.length} rows</span></div>
                <div className="row">
                  <button className="btn" onClick={() => { setPreview(null); setFile(null); }}>Choose another file</button>
                  <button className="btn primary" disabled={save.isPending || preview.check.missing.length > 0} onClick={() => save.mutate()}>
                    {save.isPending ? "Saving…" : `Replace ${preview.current_count ?? 0} rows with ${preview.rows.length}`}
                  </button>
                </div>
              </div>
              {preview.check.missing.length > 0 && <Alert kind="err" title="Columns missing from the file">{preview.check.missing.join(", ")}. Download the latest template; it changes when you change Field Mapping.</Alert>}
              {preview.check.extra.length > 0 && <Alert kind="warn" title="Extra columns">{preview.check.extra.join(", ")} will be stored but not used by any mapping.</Alert>}
              {preview.rows.length === 0 && <Alert kind="warn">The file has no data rows. Saving would delete all existing rules.</Alert>}
              <DataTable columns={preview.columns} rows={preview.rows} highlight={new Set(preview.check.extra)} />
            </>
          )}
        </div>
      </div>

      <div className="card">
        <div className="card-head">
          <div><h2>Current rules</h2><p>{rules.data?.rows.length ?? 0} rows saved for {master}</p></div>
          {(rules.data?.rows.length ?? 0) > 0 && <input className="input" style={{ width: 240 }} placeholder="Search rules…" value={search} onChange={(e) => setSearch(e.target.value)} />}
        </div>
        <div className="card-body">
          {rules.isLoading ? <Skeleton h={120} /> : filtered.length
            ? <><DataTable columns={tableColumns} rows={filtered} max={500} />{filtered.length > 500 && <p className="small muted" style={{ marginTop: 8 }}>Showing the first 500 of {filtered.length}.</p>}</>
            : <p className="muted">{search ? "No rules match your search." : "No rules saved yet."}</p>}
        </div>
      </div>

      <div className="card">
        <div className="card-head"><div><h2>Version history</h2><p>The last 10 rule sets that were replaced. Restoring one keeps the current set in history too.</p></div></div>
        <div className="card-body">
          {history.isLoading ? <Skeleton h={60} /> : history.data?.length ? (
            <div className="table-wrap">
              <table className="table">
                <thead><tr><th>Replaced on</th><th>By</th><th className="num">Rows</th><th /></tr></thead>
                <tbody>{history.data.map((h) => (
                  <tr key={h.id}>
                    <td>{new Date(h.at).toLocaleString()}</td><td>{h.username ?? "—"}</td><td className="num">{h.row_count}</td>
                    <td className="num"><button className="btn sm" disabled={restore.isPending}
                      onClick={() => window.confirm(`Replace the current rules with this version (${h.row_count} rows)?`) && restore.mutate(h.id)}>Restore</button></td>
                  </tr>))}
                </tbody>
              </table>
            </div>
          ) : <p className="muted">No earlier versions yet.</p>}
        </div>
      </div>
    </div>
  );
}
