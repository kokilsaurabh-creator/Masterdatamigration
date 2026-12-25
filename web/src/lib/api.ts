// Thin client for the FastAPI backend. All requests go to /api on the same origin.
export type Role = "Admin" | "User";
export interface User { id: number | string; username: string; role: Role; is_locked: boolean; failed_attempts: number; created_at?: string }
export interface Project { project_name: string; primary_master: string; masters: string[] }
export interface Field { code: string; description: string; is_mandatory: boolean }
export interface View { name: string; db_view: string; sap_structure: string; fields: Field[] }
export interface Mapping { view_name: string; field_name: string; mapping_type: string; fixed_value: string | null; is_mandatory: boolean }
export interface ViewSummary { name: string; fields: number; mandatory: number; mandatory_mapped: number; configured: number }
export interface Summary {
  views: ViewSummary[];
  totals: { fields: number; mandatory: number; mandatory_mapped: number; configured: number };
  rules_count: number; rules_numeric_keys: string[]; rule_fields: string[]; input_fields: string[]; storage_locations?: number;
  last_run: Run | null;
}
export interface ColumnCheck { missing: string[]; extra: string[] }
export interface Preview { columns: string[]; rows: Record<string, unknown>[]; check: ColumnCheck; total?: number; current_count?: number }
export interface Report {
  source_records: number; expanded_records: number; rules_loaded: number;
  rows_per_sheet: Record<string, number>; total_rows: number;
  warnings: { code: string; record: string; message: string }[];
  quality: Record<string, { missing_mandatory?: Record<string, number>; too_long?: Record<string, { rows: number; max_length: number; example: string }> }>;
}
export interface Run { id: number | string; at: string; username: string | null; filename: string; source_records: number; total_rows: number; warnings: number }
export interface RuleSnapshot { id: number | string; at: string; username: string | null; row_count: number }
export interface Permission { id: number | string; user_id: number | string; username: string; project_name: string; master_type: string }
export interface AuditEntry { id: number; at: string; username: string | null; action: string; project_name: string | null; master_type: string | null; details: Record<string, unknown> }

export const MASTERS = ["Material Master", "Vendor Master", "Customer Master"] as const;
export const MAPPING_TYPES = ["Blank (Default)", "Keep Blank", "Fixed Values", "Based on Fixed Rules", "Based on User Input"];

const TOKEN_KEY = "mdh.token";

export class ApiError extends Error {
  constructor(message: string, public status: number, public errors?: { field: string | null; message: string }[]) {
    super(message);
  }
}

export const session = {
  get token(): string | null {
    try { return localStorage.getItem(TOKEN_KEY); } catch { return null; }
  },
  set(token: string | null) {
    try { token ? localStorage.setItem(TOKEN_KEY, token) : localStorage.removeItem(TOKEN_KEY); } catch { /* storage blocked */ }
  },
  onExpired: () => {},
};

async function request<T>(method: string, path: string, body?: unknown, raw = false): Promise<T> {
  const headers: Record<string, string> = {};
  if (session.token) headers.Authorization = `Bearer ${session.token}`;
  let payload: BodyInit | undefined;
  if (body instanceof FormData) payload = body;
  else if (body !== undefined) { headers["Content-Type"] = "application/json"; payload = JSON.stringify(body); }

  let res: Response;
  try {
    res = await fetch(`/api${path}`, { method, headers, body: payload });
  } catch {
    throw new ApiError("Can't reach the server. Check your connection and try again.", 0);
  }
  if (res.status === 401 && path !== "/auth/login") session.onExpired();
  if (!res.ok) {
    let data: { detail?: unknown; errors?: ApiError["errors"] } = {};
    try { data = await res.json(); } catch { /* not json */ }
    const detail = typeof data.detail === "string" ? data.detail
      : Array.isArray(data.detail) ? "Some values are invalid." : `Request failed (${res.status}).`;
    throw new ApiError(detail, res.status, data.errors);
  }
  if (raw) return res as unknown as T;
  return res.status === 204 ? (undefined as T) : res.json();
}

const enc = encodeURIComponent;
const ws = (p: string, m: string) => `/projects/${enc(p)}/masters/${enc(m)}`;
const upload = (file: File) => { const f = new FormData(); f.append("file", file); return f; };

async function download(path: string, fallbackName: string) {
  const res = await request<Response>("GET", path, undefined, true);
  const cd = res.headers.get("Content-Disposition") || "";
  const m = /filename\*=UTF-8''([^;]+)/.exec(cd);
  saveBlob(await res.blob(), m ? decodeURIComponent(m[1]) : fallbackName);
}

export function saveBlob(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url; a.download = name; document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export const api = {
  login: (username: string, password: string) =>
    request<{ token: string; user: User; expires_in: number }>("POST", "/auth/login", { username, password }),
  me: () => request<User>("GET", "/auth/me"),
  changePassword: async (current_password: string, new_password: string) => {
    const res = await request<{ ok: boolean; token: string }>("POST", "/auth/change-password", { current_password, new_password });
    session.set(res.token); // other sessions are signed out; this one continues
    return res;
  },

  projects: () => request<Project[]>("GET", "/projects"),
  createProject: (project_name: string, master_type: string) => request<Project>("POST", "/projects", { project_name, master_type }),
  progress: (p: string) => request<{ master: string; mandatory: number; mandatory_mapped: number; configured: number; rules_count: number; last_run_at: string | null }[]>("GET", `/projects/${enc(p)}/progress`),

  schema: (p: string, m: string) => request<{ views: View[]; mapping_types: string[] }>("GET", `${ws(p, m)}/schema`),
  summary: (p: string, m: string) => request<Summary>("GET", `${ws(p, m)}/summary`),
  mappings: (p: string, m: string) => request<Mapping[]>("GET", `${ws(p, m)}/mappings`),
  saveMappings: (p: string, m: string, view: string, items: { field_name: string; mapping_type: string; fixed_value: string | null }[]) =>
    request<{ saved: number }>("PUT", `${ws(p, m)}/mappings`, { view, items }),
  copyMappings: (p: string, m: string, from_project: string) => request<{ copied: number }>("POST", `${ws(p, m)}/mappings/copy`, { from_project }),
  exportMappings: (p: string, m: string) => download(`${ws(p, m)}/mappings/export`, "Mapping_Spec.xlsx"),

  rules: (p: string, m: string) => request<{ columns: string[]; rows: Record<string, unknown>[] }>("GET", `${ws(p, m)}/rules`),
  rulesTemplate: (p: string, m: string) => download(`${ws(p, m)}/rules/template`, "Rules_Template.xlsx"),
  previewRules: (p: string, m: string, file: File) => request<Preview>("POST", `${ws(p, m)}/rules/preview`, upload(file)),
  saveRules: (p: string, m: string, file: File) => request<{ saved: number }>("PUT", `${ws(p, m)}/rules`, upload(file)),
  rulesHistory: (p: string, m: string) => request<RuleSnapshot[]>("GET", `${ws(p, m)}/rules/history`),
  restoreRules: (p: string, m: string, id: RuleSnapshot["id"]) => request<{ restored: number }>("POST", `${ws(p, m)}/rules/history/${enc(String(id))}/restore`),

  sourceTemplate: (p: string, m: string) => download(`${ws(p, m)}/source-template`, "Upload_Template.xlsx"),
  previewSource: (p: string, m: string, file: File) => request<Preview>("POST", `${ws(p, m)}/source/preview`, upload(file)),
  generate: (p: string, m: string, file: File) =>
    request<{ filename: string; report: Report; xml: string; run_id: Run["id"] | null }>("POST", `${ws(p, m)}/generate`, upload(file)),
  runs: (p: string, m: string) => request<Run[]>("GET", `${ws(p, m)}/runs`),
  run: (p: string, m: string, id: Run["id"]) => request<Run & { report: Report; source_file?: string }>("GET", `${ws(p, m)}/runs/${enc(String(id))}`),
  downloadRun: (p: string, m: string, run: Run) => download(`${ws(p, m)}/runs/${enc(String(run.id))}/xml`, run.filename),

  users: () => request<User[]>("GET", "/admin/users"),
  createUser: (username: string, password: string, role: Role) => request<User>("POST", "/admin/users", { username, password, role }),
  updateUser: (id: User["id"], patch: Partial<Pick<User, "role" | "is_locked" | "username">>) =>
    request<User>("PATCH", `/admin/users/${enc(String(id))}`, patch),
  resetPassword: (id: User["id"], new_password: string) => request("POST", `/admin/users/${enc(String(id))}/reset-password`, { new_password }),
  permissions: () => request<Permission[]>("GET", "/admin/permissions"),
  grant: (user_id: User["id"], projects: string[], masters: string[]) => request<{ granted: number }>("POST", "/admin/permissions", { user_id, projects, masters }),
  revoke: (id: Permission["id"]) => request("DELETE", `/admin/permissions/${enc(String(id))}`),
  storageLocations: (p: string) => request<{ plant_code: string; storage_location_code: string; created_at?: string }[]>("GET", `/admin/projects/${enc(p)}/storage-locations`),
  storageTemplate: () => download("/admin/storage-locations/template", "plant_sloc_template.csv"),
  uploadStorage: (p: string, file: File) => request<{ processed: number; added: number }>("POST", `/admin/projects/${enc(p)}/storage-locations`, upload(file)),
  audit: (limit = 200) => request<AuditEntry[]>("GET", `/admin/audit?limit=${limit}`),
};
