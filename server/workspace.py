"""Workspace logic shared by the API routes: schema views, mapping validation,
Excel templates and upload parsing. Behaviour matches the original dashboard."""
from __future__ import annotations

import io
import math
from datetime import date, datetime

import pandas as pd

from core.masters import (MAPPING_TYPES, get_legacy_view_info, get_master_config, load_schema,
                          valid_db_views)


def schema_views(master: str) -> list[dict]:
    """Views with fields deduplicated by description, as the mapping grid showed them."""
    schema = load_schema(master)
    views = []
    for view, fields in schema.items():
        db_view, struct = get_legacy_view_info(view)
        seen, out = set(), []
        for f in fields:
            code = f.get("field_name", "")
            desc = f.get("description", code)
            if desc in seen:
                continue
            seen.add(desc)
            out.append({"code": code, "description": desc, "is_mandatory": bool(f.get("is_mandatory", False))})
        views.append({"name": view, "db_view": db_view, "sap_structure": struct, "fields": out})
    return views


def mappings_for_master(repo, project: str, master: str) -> list[dict]:
    """Saved mappings restricted to this master's views (the old valid_master_db_views filter)."""
    views = set(valid_db_views(load_schema(master)))
    return [m for m in repo.list_mappings(project, master) if m.get("view_name") in views]


class ValidationError(Exception):
    def __init__(self, errors: list[dict]):
        super().__init__("validation failed")
        self.errors = errors


def build_mapping_rows(project: str, master: str, view_name: str, items: list[dict]) -> list[dict]:
    """Validates one view's edits and returns rows ready to upsert.

    Same rules as the original Save Mapping button: mandatory fields can't stay
    'Blank (Default)' and 'Fixed Values' needs a value. Field metadata comes from
    the schema, never from the client.
    """
    view = next((v for v in schema_views(master) if v["name"] == view_name), None)
    if view is None:
        raise ValidationError([{"field": None, "message": f"Unknown SAP view '{view_name}'."}])
    fields = {f["description"]: f for f in view["fields"]}
    submitted = {i["field_name"]: i for i in items}
    errors, rows = [], []
    for desc, meta in fields.items():
        item = submitted.get(desc, {})
        mtype = item.get("mapping_type") or "Blank (Default)"
        value = item.get("fixed_value")
        value = "" if value is None else str(value)
        if mtype not in MAPPING_TYPES:
            errors.append({"field": desc, "message": f"Unknown mapping type '{mtype}'."})
            continue
        if meta["is_mandatory"] and mtype == "Blank (Default)":
            errors.append({"field": desc, "message": "Mandatory field needs a mapping."})
        if mtype == "Fixed Values" and not value.strip():
            errors.append({"field": desc, "message": "Enter the fixed value."})
        rows.append({
            "project_name": project, "master_type": master, "sap_structure": view["sap_structure"],
            "view_name": view["db_view"], "field_name": desc, "is_mandatory": meta["is_mandatory"],
            "mapping_type": mtype, "fixed_value": value if mtype == "Fixed Values" else None,
        })
    unknown = sorted(set(submitted) - set(fields))
    errors += [{"field": f, "message": "Not a field of this view."} for f in unknown]
    if errors:
        raise ValidationError(errors)
    return rows


def mapping_summary(repo, project: str, master: str) -> dict:
    saved = {(m["view_name"], m["field_name"]): m for m in mappings_for_master(repo, project, master)}
    views, totals = [], {"fields": 0, "mandatory": 0, "mandatory_mapped": 0, "configured": 0}
    for v in schema_views(master):
        mand = [f for f in v["fields"] if f["is_mandatory"]]
        types = [saved.get((v["db_view"], f["description"]), {}).get("mapping_type", "Blank (Default)")
                 for f in v["fields"]]
        mand_mapped = sum(1 for f in mand
                          if saved.get((v["db_view"], f["description"]), {}).get("mapping_type", "Blank (Default)")
                          != "Blank (Default)")
        configured = sum(1 for t in types if t != "Blank (Default)")
        item = {"name": v["name"], "fields": len(v["fields"]), "mandatory": len(mand),
                "mandatory_mapped": mand_mapped, "configured": configured}
        views.append(item)
        for k in totals:
            totals[k] += item[k]
    return {"views": views, "totals": totals}


def rule_fields(repo, project: str, master: str) -> list[str]:
    cfg = get_master_config(master)
    out: list[str] = []
    for m in mappings_for_master(repo, project, master):
        f = m["field_name"]
        if m["mapping_type"] == "Based on Fixed Rules" and f not in cfg.base_columns and f not in out:
            out.append(f)
    return out


def input_fields(repo, project: str, master: str) -> list[str]:
    cfg = get_master_config(master)
    out: list[str] = []
    for m in mappings_for_master(repo, project, master):
        f = m["field_name"]
        if m["mapping_type"] == "Based on User Input" and f not in cfg.base_columns and f not in out:
            out.append(f)
    return out


def rules_template_columns(repo, project, master) -> list[str]:
    return list(get_master_config(master).rule_keys) + rule_fields(repo, project, master)


def source_template_columns(repo, project, master) -> list[str]:
    return list(get_master_config(master).base_columns) + input_fields(repo, project, master)


def excel_template(columns: list[str], sheet: str) -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        pd.DataFrame(columns=columns).to_excel(writer, index=False, sheet_name=sheet)
        ws = writer.sheets[sheet]
        for i, col in enumerate(columns):
            ws.column_dimensions[ws.cell(row=1, column=i + 1).column_letter].width = max(len(col) + 2, 15)
    return buf.getvalue()


def read_excel_upload(data: bytes) -> pd.DataFrame:
    """Reads the first sheet of an uploaded workbook with every cell as text.

    The original app let pandas guess types, which turned text such as '00'
    (Division) or '0100' (Company Code) into numbers and lost the leading
    zeros. Reading as text keeps exactly what is in the cell. Empty cells and
    the usual NA markers still become '' as before.
    """
    try:
        df = pd.read_excel(io.BytesIO(data), dtype=str)
    except Exception as exc:  # pandas raises many types for bad files
        raise ValidationError([{"field": None, "message": f"Could not read the Excel file: {exc}"}]) from exc
    return df.astype(object).fillna("")


def numeric_rule_columns(rules: list[dict], master: str) -> list[str]:
    """Key columns holding numbers in rules saved before the leading-zero fix.

    Such rules were read with type guessing, so '00' was stored as 0. They no
    longer match source values like '00' and should be uploaded again.
    """
    keys = get_master_config(master).rule_keys
    return [k for k in keys
            if any(isinstance(r.get(k), (int, float)) and not isinstance(r.get(k), bool) for r in rules)]


def _json_safe(v):
    if isinstance(v, (datetime, date, pd.Timestamp)):
        return v.isoformat()
    if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
        return ""
    if hasattr(v, "item"):  # numpy scalar
        return v.item()
    return v


def records(df: pd.DataFrame) -> list[dict]:
    return [{str(k): _json_safe(v) for k, v in r.items()} for r in df.to_dict(orient="records")]


def column_check(columns: list[str], expected: list[str]) -> dict:
    cols = [str(c) for c in columns]
    return {"missing": [c for c in expected if c not in cols], "extra": [c for c in cols if c not in expected]}


def mapping_spec(repo, project: str, master: str) -> bytes:
    """Excel mapping specification: one row per SAP field with its mapping, plus a summary sheet."""
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    schema = load_schema(master)
    saved = {(m["view_name"], m["field_name"]): m for m in mappings_for_master(repo, project, master)}
    rows = []
    for view, fields in schema.items():
        db_view, struct = get_legacy_view_info(view)
        seen = set()
        for f in fields:
            desc = f.get("description", f.get("field_name", ""))
            if desc in seen:
                continue
            seen.add(desc)
            m = saved.get((db_view, desc), {})
            rows.append({
                "SAP View": view, "SAP Structure": struct, "Field Code": f.get("field_name", ""),
                "Field Description": desc, "Mandatory": "Yes" if f.get("is_mandatory") else "No",
                "Data Type": f.get("data_type", ""), "Length": f.get("length", ""),
                "Mapping Logic": m.get("mapping_type", "Blank (Default)"),
                "Fixed Value": m.get("fixed_value") or "",
            })
    summary = mapping_summary(repo, project, master)
    summary_rows = [{"SAP View": v["name"], "Fields": v["fields"], "Configured": v["configured"],
                     "Mandatory": v["mandatory"], "Mandatory Mapped": v["mandatory_mapped"]} for v in summary["views"]]

    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        for name, data in (("Field Mapping", rows), ("Summary", summary_rows)):
            df = pd.DataFrame(data)
            df.to_excel(writer, index=False, sheet_name=name)
            sheet = writer.sheets[name]
            for cell in sheet[1]:
                cell.font = Font(bold=True, color="FFFFFF")
                cell.fill = PatternFill("solid", fgColor="0056B3")
            for i, col in enumerate(df.columns, start=1):
                width = max([len(str(col))] + [len(str(v)) for v in df[col].head(500)]) + 2
                sheet.column_dimensions[get_column_letter(i)].width = min(max(width, 10), 60)
            sheet.freeze_panes = "A2"
            sheet.auto_filter.ref = sheet.dimensions
        info = writer.book.create_sheet("About", 0)
        for r in ([("Project", project), ("Master", master), ("Fields", len(rows)),
                   ("Mandatory mapped", f"{summary['totals']['mandatory_mapped']} / {summary['totals']['mandatory']}")]):
            info.append(r)
        info.column_dimensions["A"].width = 20
        info.column_dimensions["B"].width = 40
        for c in info["A"]:
            c.font = Font(bold=True)
    return buf.getvalue()
