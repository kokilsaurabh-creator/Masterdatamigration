import { NavLink, Navigate, useNavigate, useParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { api, ApiError } from "../lib/api";
import { useAuth } from "../lib/auth";
import { Alert, Empty, Progress, Skeleton, Stat } from "../components/ui";
import { Mapping } from "./workspace/Mapping";
import { Rules } from "./workspace/Rules";
import { Generate } from "./workspace/Generate";

const TABS = [
  { id: "overview", label: "Overview" },
  { id: "mapping", label: "1 · Field Mapping" },
  { id: "rules", label: "2 · Rules" },
  { id: "generate", label: "3 · Generate XML" },
];

export function Workspace() {
  const { project = "", master = "", tab } = useParams();
  const { user } = useAuth();
  const nav = useNavigate();
  const projects = useQuery({ queryKey: ["projects"], queryFn: api.projects });
  const proj = projects.data?.find((p) => p.project_name === project);

  if (!tab) return <Navigate to="overview" replace />;
  if (projects.data && !proj) {
    return <main className="page"><div className="card"><Empty title="Project not available" action={<button className="btn" onClick={() => nav("/")}>Back to projects</button>}>
      "{project}" doesn't exist or you don't have access to it.</Empty></div></main>;
  }
  if (proj && !proj.masters.includes(master)) {
    return <main className="page"><div className="card"><Empty title="No access to this master" action={<button className="btn" onClick={() => nav("/")}>Back to projects</button>}>
      You don't have access to {master} in {project}. Ask an Administrator.</Empty></div></main>;
  }
  const base = `/p/${encodeURIComponent(project)}/${encodeURIComponent(master)}`;

  return (
    <main className="page">
      <div className="page-head">
        <div>
          <h1>{project}</h1>
          <p>{master} workspace{user?.role === "Admin" ? "" : " · your assigned module"}</p>
        </div>
        {proj && proj.masters.length > 1 && (
          <div className="segmented" role="group" aria-label="Master data object">
            {proj.masters.map((m) => (
              <button key={m} aria-pressed={m === master} onClick={() => nav(`/p/${encodeURIComponent(project)}/${encodeURIComponent(m)}/${tab}`)}>
                {m.replace(" Master", "")}
              </button>
            ))}
          </div>
        )}
      </div>
      <nav className="tabs">
        {TABS.map((t) => <NavLink key={t.id} to={`${base}/${t.id}`} className={({ isActive }) => (isActive ? "active" : "")}>{t.label}</NavLink>)}
      </nav>
      {tab === "overview" && <Overview project={project} master={master} base={base} />}
      {tab === "mapping" && <Mapping key={`${project}|${master}`} project={project} master={master} />}
      {tab === "rules" && <Rules key={`${project}|${master}`} project={project} master={master} base={base} />}
      {tab === "generate" && <Generate key={`${project}|${master}`} project={project} master={master} base={base} />}
      {!TABS.some((t) => t.id === tab) && <Navigate to={`${base}/overview`} replace />}
    </main>
  );
}

function Overview({ project, master, base }: { project: string; master: string; base: string }) {
  const nav = useNavigate();
  const q = useQuery({ queryKey: ["summary", project, master], queryFn: () => api.summary(project, master) });
  if (q.isLoading) return <div className="grid stats">{[0, 1, 2, 3].map((i) => <div key={i} className="card stat"><Skeleton h={14} w="50%" /><div style={{ height: 10 }} /><Skeleton h={26} w="40%" /></div>)}</div>;
  if (q.error) return <Alert kind="err" title="Couldn't load the workspace">{(q.error as ApiError).message}</Alert>;
  const s = q.data!;
  const t = s.totals;
  const mandPct = t.mandatory ? Math.round((t.mandatory_mapped / t.mandatory) * 100) : 100;
  const needsRules = s.rule_fields.length > 0;
  const steps = [
    { done: mandPct === 100, title: "Map every mandatory field", text: `${t.mandatory_mapped} of ${t.mandatory} mandatory fields mapped across ${s.views.length} SAP views.`, to: "mapping", cta: "Open Field Mapping" },
    { done: !needsRules || s.rules_count > 0, title: "Load the rules dataset", text: needsRules ? `${s.rule_fields.length} fields use "Based on Fixed Rules". ${s.rules_count} rule rows saved.` : "No fields use rules yet, so nothing to load.", to: "rules", cta: "Open Rules" },
    { done: false, title: "Generate the XML payload", text: s.last_run
        ? `Last generated ${new Date(s.last_run.at).toLocaleString()} by ${s.last_run.username ?? "unknown"}: ${s.last_run.total_rows} rows from ${s.last_run.source_records} records.`
        : "Download the source template, fill it in and upload it to build the SAP Migration Cockpit file.", to: "generate", cta: "Open Generate XML" },
  ];
  const next = steps.find((x) => !x.done) ?? steps[2];

  return (
    <div className="stack">
      <div className="grid stats">
        <Stat label="Mandatory mapped" value={`${mandPct}%`} hint={`${t.mandatory_mapped} / ${t.mandatory} fields`} />
        <Stat label="Fields configured" value={t.configured} hint={`of ${t.fields} fields`} />
        <Stat label="Rule rows" value={s.rules_count} hint={`${s.rule_fields.length} rule-driven fields`} />
        {s.storage_locations !== undefined
          ? <Stat label="Storage locations" value={s.storage_locations} hint="Plant → SLoc mappings" />
          : <Stat label="User-input fields" value={s.input_fields.length} hint="come from the source file" />}
      </div>

      <div className="card">
        <div className="card-head"><div><h2>Next step</h2><p>{next.title}</p></div><button className="btn primary" onClick={() => nav(`${base}/${next.to}`)}>{next.cta} →</button></div>
        <div className="card-body stack" style={{ gap: 12 }}>
          {steps.map((x, i) => (
            <div key={i} className="row" style={{ alignItems: "flex-start", flexWrap: "nowrap" }}>
              <span className={`badge ${x.done ? "ok" : x === next ? "brand" : ""}`} style={{ minWidth: 26, justifyContent: "center" }}>{x.done ? "✓" : i + 1}</span>
              <div><div style={{ fontWeight: 600 }}>{x.title}</div><div className="muted small">{x.text}</div></div>
            </div>
          ))}
        </div>
      </div>

      <div className="card">
        <div className="card-head"><div><h2>SAP views</h2><p>Mapping completeness per view</p></div></div>
        <div className="table-wrap" style={{ border: 0, borderRadius: 0 }}>
          <table className="table">
            <thead><tr><th>View</th><th className="num">Fields</th><th className="num">Configured</th><th style={{ width: "30%" }}>Mandatory mapped</th><th /></tr></thead>
            <tbody>
              {s.views.map((v) => (
                <tr key={v.name}>
                  <td><span className={`dot ${v.mandatory_mapped === v.mandatory ? "ok" : v.mandatory_mapped ? "warn" : "err"}`} style={{ display: "inline-block", marginRight: 8 }} />{v.name}</td>
                  <td className="num">{v.fields}</td>
                  <td className="num">{v.configured}</td>
                  <td><div className="row" style={{ flexWrap: "nowrap" }}><div className="grow"><Progress value={v.mandatory_mapped} max={v.mandatory || 1} /></div><span className="small muted" style={{ minWidth: 48, textAlign: "right" }}>{v.mandatory_mapped}/{v.mandatory}</span></div></td>
                  <td className="num"><button className="btn sm ghost" onClick={() => nav(`${base}/mapping?view=${encodeURIComponent(v.name)}`)}>Edit</button></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
