import { useMemo, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { api, ApiError, saveBlob, type Preview, type Report } from "../../lib/api";
import { Alert, DataTable, FileDrop, Stat, useToast } from "../../components/ui";

const WARNING_TITLES: Record<string, string> = {
  no_plant_dc: "Records skipped: no Plant / Distribution Channel rule for the Sales Organization",
  no_dc_division: "Records skipped: no Distribution Channel / Division rule for the Sales Organization",
  no_storage_location: "Records skipped: no Storage Location mapped to the Plant",
  rules_need_reupload: "Rules dataset needs to be uploaded again",
};

export function Generate({ project, master, base }: { project: string; master: string; base: string }) {
  const toast = useToast();
  const nav = useNavigate();
  const summary = useQuery({ queryKey: ["summary", project, master], queryFn: () => api.summary(project, master) });
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [result, setResult] = useState<{ filename: string; report: Report; xml: string } | null>(null);

  const previewM = useMutation({
    mutationFn: (f: File) => api.previewSource(project, master, f),
    onSuccess: (p) => { setPreview(p); setResult(null); },
    onError: (e: ApiError) => { toast(e.message, "err"); setFile(null); },
  });
  const gen = useMutation({
    mutationFn: () => api.generate(project, master, file!),
    onSuccess: (r) => { setResult(r); toast(`Payload built: ${r.report.total_rows} rows.`, "ok"); },
    onError: (e: ApiError) => toast(e.message, "err"),
  });
  const template = useMutation({ mutationFn: () => api.sourceTemplate(project, master), onError: (e: ApiError) => toast(e.message, "err") });

  const step = result ? 3 : preview ? 2 : 1;
  const totals = summary.data?.totals;
  const mappingIncomplete = totals && totals.mandatory_mapped < totals.mandatory;
  const rulesMissing = summary.data && summary.data.rule_fields.length > 0 && summary.data.rules_count === 0;

  return (
    <div className="stack">
      <div className="steps" aria-label="Progress">
        {["Upload source data", "Check", "Generate & download"].map((label, i) => (
          <div key={label} className={`step ${step > i + 1 ? "done" : step === i + 1 ? "active" : ""}`}><span className="n">{step > i + 1 ? "✓" : i + 1}</span>{label}</div>
        ))}
      </div>

      {mappingIncomplete && <Alert kind="warn" title="Field mapping isn't complete">{totals!.mandatory - totals!.mandatory_mapped} mandatory fields are still unmapped, so they'll be blank in the payload. <a href="#" onClick={(e) => { e.preventDefault(); nav(`${base}/mapping`); }}>Finish mapping</a></Alert>}
      {(summary.data?.rules_numeric_keys.length ?? 0) > 0 && <Alert kind="warn" title="Rules need to be uploaded again">They were saved before leading zeros were kept, so {summary.data!.rules_numeric_keys.join(", ")} may not match. <a href="#" onClick={(e) => { e.preventDefault(); nav(`${base}/rules`); }}>Upload rules</a></Alert>}
      {rulesMissing && <Alert kind="warn" title="No rules loaded">Fields set to "Based on Fixed Rules" will be blank. <a href="#" onClick={(e) => { e.preventDefault(); nav(`${base}/rules`); }}>Upload rules</a></Alert>}

      <div className="card">
        <div className="card-head">
          <div><h2>1. Source data</h2><p>Fill in the template (one row per {master.replace(" Master", "").toLowerCase()}) and upload it. Use <code>*</code> in Plant, Distribution Channel, Division or Storage Location to expand from your rules.</p></div>
          <button className="btn" onClick={() => template.mutate()} disabled={template.isPending}>⬇ Download upload template</button>
        </div>
        <div className="card-body stack">
          {!file && <FileDrop accept=".xlsx,.xls" label="Upload source data (Excel)" busy={previewM.isPending} onFile={(f) => { setFile(f); previewM.mutate(f); }} />}
          {file && preview && (
            <>
              <div className="row between">
                <div><strong>{file.name}</strong> <span className="muted">· {preview.total} records</span></div>
                <div className="row">
                  <button className="btn" onClick={() => { setFile(null); setPreview(null); setResult(null); }}>Choose another file</button>
                  <button className="btn primary" disabled={gen.isPending || preview.total === 0} onClick={() => gen.mutate()}>{gen.isPending ? "Generating…" : "▶ Generate XML"}</button>
                </div>
              </div>
              {preview.check.missing.length > 0 && <Alert kind="warn" title="Template columns missing">{preview.check.missing.join(", ")}. Those values will be blank (the engine also accepts some alternative key column names).</Alert>}
              <DataTable columns={preview.columns} rows={preview.rows} max={50} />
              {(preview.total ?? 0) > 50 && <p className="small muted">Showing the first 50 of {preview.total} records.</p>}
            </>
          )}
        </div>
      </div>

      {result && <ResultCard result={result} />}
    </div>
  );
}

function ResultCard({ result }: { result: { filename: string; report: Report; xml: string } }) {
  const r = result.report;
  const groups = useMemo(() => {
    const g = new Map<string, Report["warnings"]>();
    r.warnings.forEach((w) => g.set(w.code, [...(g.get(w.code) ?? []), w]));
    return [...g.entries()];
  }, [r.warnings]);
  const sheets = Object.entries(r.rows_per_sheet).sort((a, b) => b[1] - a[1]);

  return (
    <div className="card">
      <div className="card-head">
        <div><h2>2. Result</h2><p>{result.filename}</p></div>
        <button className="btn primary" onClick={() => saveBlob(new Blob([result.xml], { type: "application/xml" }), result.filename)}>⬇ Download SAP XML payload</button>
      </div>
      <div className="card-body stack">
        <div className="grid stats">
          <Stat label="Source records" value={r.source_records} />
          <Stat label="After wildcard expansion" value={r.expanded_records} />
          <Stat label="Rows written" value={r.total_rows} hint={`${sheets.length} sheets`} />
          <Stat label="Warnings" value={r.warnings.length} hint={r.warnings.length ? "see below" : "none"} />
        </div>
        {groups.map(([code, ws]) => (
          <details key={code} className="alert warn" style={{ display: "block" }}>
            <summary style={{ cursor: "pointer", fontWeight: 600 }}>{WARNING_TITLES[code] ?? code} ({ws.length})</summary>
            <ul style={{ margin: "8px 0 0", paddingLeft: 18, maxHeight: 220, overflow: "auto" }}>{ws.map((w, i) => <li key={i}>{w.message}</li>)}</ul>
          </details>
        ))}
        {r.total_rows === 0 && <Alert kind="err" title="No rows were written">Check that the source file has the record key column filled in and that fields are mapped.</Alert>}
        {sheets.length > 0 && (
          <div className="table-wrap" style={{ maxHeight: 320 }}>
            <table className="table"><thead><tr><th>Sheet</th><th className="num">Rows</th></tr></thead>
              <tbody>{sheets.map(([s, n]) => <tr key={s}><td>{s}</td><td className="num">{n}</td></tr>)}</tbody></table>
          </div>
        )}
      </div>
    </div>
  );
}

