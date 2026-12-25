"""SAP migration payload engine.

This is the XML-generation logic from ui/dashboard.py (backup commit 935a151,
lines 579-906), moved into plain functions with no Streamlit or database code.
tests/test_engine_parity.py checks that it produces the same XML as the
original code.

Pipeline:
    1. expand_sales_wildcards     Plant / Distribution Channel / Division "*"
    2. expand_storage_locations   Storage Location "*" (Material Master)
    3. resolve_records            mapping types + rules -> one row per sheet
    4. fill_primary_keys          copy the record key into every sheet row
    5. inject_into_template       Output Tax split, dedupe, write XML rows
"""
from __future__ import annotations

import re
import xml.sax.saxutils as saxutils
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import pandas as pd

from core.masters import MasterConfig, get_legacy_view_info, get_master_config, template_path as default_template_path

# Columns checked (in this order) when a row's configured primary key is blank.
PK_FALLBACK_COLUMNS = ["Vendor Code", "Vendor code", "Supplier Number", "Vendor Number", "Supplier",
                       "Product Number", "Customer Number", "Product", "Customer", "Vendor"]
PK_ALIASES = ["Customer Number", "Product Number", "Vendor Code", "KUNNR", "MATNR", "LIFNR"]
HEADER_SHEETS = {"Basic Data", "General Data"}
RECON_FIELDS = ("Reconciliation Account", "AKONT")


@dataclass
class Warning_:
    code: str
    record: str
    message: str


@dataclass
class GenerationReport:
    source_records: int = 0
    expanded_records: int = 0
    rules_loaded: int = 0
    rows_per_sheet: dict[str, int] = field(default_factory=dict)
    warnings: list[Warning_] = field(default_factory=list)
    # {sheet: {"missing_mandatory": {field: rows}, "too_long": {field: {...}}}}
    quality: dict[str, dict] = field(default_factory=dict)

    def warn(self, code: str, record: Any, message: str) -> None:
        self.warnings.append(Warning_(code=code, record=str(record), message=message))

    def to_dict(self) -> dict:
        return {
            "source_records": self.source_records,
            "expanded_records": self.expanded_records,
            "rules_loaded": self.rules_loaded,
            "rows_per_sheet": dict(self.rows_per_sheet),
            "total_rows": sum(self.rows_per_sheet.values()),
            "warnings": [w.__dict__ for w in self.warnings],
            "quality": self.quality,
        }


# ---------------------------------------------------------------------------
# Value helpers
# ---------------------------------------------------------------------------
def normalize_val(v: Any) -> str:
    """Stringify a cell, strip it, and drop a trailing '.0' added by Excel."""
    if pd.isna(v) or v is None:
        return ""
    s = str(v).strip()
    return s[:-2] if s.endswith(".0") else s


_CUSTOMER_ALTS = ["Customer Number", "Customer Number*", "Customer", "Customer Code", "Customer No", "KUNNR"]
_VENDOR_ALTS = ["Vendor Code", "Vendor Code*", "Vendor Number", "Supplier Number", "Supplier", "LIFNR"]
_PRODUCT_ALTS = ["Product Number", "Product Number*", "Material Number", "Material", "MATNR"]


def get_record_value(record: dict, fname: str, primary_key: str) -> str:
    """Reads a column from a source record, tolerating '*' suffixes, case and
    common alternative names for the record key."""
    if not isinstance(record, dict):
        return ""
    v = record.get(fname)
    if v is not None and str(v).strip() != "":
        return normalize_val(v)

    fname_clean = str(fname).replace("*", "").strip().lower()
    for k, val in record.items():
        k_clean = str(k).replace("*", "").strip().lower()
        if k_clean == fname_clean and val is not None and str(val).strip() != "":
            return normalize_val(val)

    for names, alts in (
        (["Customer Number", "Customer", "KUNNR", primary_key], _CUSTOMER_ALTS),
        (["Vendor Code", "Vendor", "Supplier", "LIFNR", primary_key], _VENDOR_ALTS),
        (["Product Number", "Material", "MATNR", primary_key], _PRODUCT_ALTS),
    ):
        if fname in names:
            for alt in alts:
                alt_v = record.get(alt)
                if alt_v is not None and str(alt_v).strip() != "":
                    return normalize_val(alt_v)
    return ""


def sheet_name_for_view(view_name: str, schema: dict | None = None) -> str:
    """DB view name -> schema sheet name, e.g. '3. Sales Data' -> 'Sales Data'.

    Looks the name up in the schema first. The original code only split on
    '. ', which missed '1.1 Additional Addresses' and silently dropped that
    sheet from Customer payloads.
    """
    if schema is not None:
        for sheet in schema:
            if get_legacy_view_info(sheet)[0] == view_name:
                return sheet
    return view_name.split(". ", 1)[-1] if ". " in view_name else view_name


# ---------------------------------------------------------------------------
# 1-2. Wildcard expansion
# ---------------------------------------------------------------------------
def _is_wild(record: dict, key: str) -> bool:
    """'*' in a cell, ignoring surrounding spaces (the original needed an exact '*')."""
    v = record.get(key)
    return isinstance(v, str) and v.strip() == "*"


def _expand_pair(record: dict, rules: list[dict], key_a: str, key_b: str) -> list[tuple[str, str]]:
    sales_org = normalize_val(record.get("Sales Organization", ""))
    rec_a = normalize_val(record.get(key_a, ""))
    rec_b = normalize_val(record.get(key_b, ""))
    # Ordered by first appearance in the rules. The original used a set, whose
    # order changed from run to run; a fixed order makes runs repeatable.
    combos: dict[tuple[str, str], None] = {}
    for rule in rules:
        if normalize_val(rule.get("Sales Organization", "")) != sales_org:
            continue
        r_a = normalize_val(rule.get(key_a, ""))
        r_b = normalize_val(rule.get(key_b, ""))
        if rec_a != "*" and rec_a != r_a:
            continue
        if rec_b != "*" and rec_b != r_b:
            continue
        combos[(r_a, r_b)] = None
    return list(combos)


def expand_sales_wildcards(records: list[dict], rules: list[dict], cfg: MasterConfig,
                           report: GenerationReport) -> list[dict]:
    """Material: Plant / Distribution Channel '*'. Customer: Distribution Channel / Division '*'.
    Each '*' is replaced by every combination found in the rules for the record's Sales Org."""
    out: list[dict] = []
    for rec in records:
        if cfg.name == "Material Master" and (_is_wild(rec, "Plant") or _is_wild(rec, "Distribution Channel")):
            combos = _expand_pair(rec, rules, "Plant", "Distribution Channel")
            if not combos:
                sales_org = normalize_val(rec.get("Sales Organization", ""))
                report.warn("no_plant_dc", rec.get(cfg.primary_key, "Unknown"),
                            f"No mapped Plant/Distribution Channel found for Sales Organization '{sales_org}' "
                            f"(Record: {rec.get(cfg.primary_key, 'Unknown')}). Skipping XML generation for this record.")
                continue
            for plant, dc in combos:
                new = rec.copy()
                new["Plant"] = plant
                new["Distribution Channel"] = dc
                new["Valuation Area"] = plant
                out.append(new)

        elif cfg.name == "Customer Master" and (_is_wild(rec, "Distribution Channel") or _is_wild(rec, "Division")):
            combos = _expand_pair(rec, rules, "Distribution Channel", "Division")
            if not combos:
                sales_org = normalize_val(rec.get("Sales Organization", ""))
                report.warn("no_dc_division", rec.get(cfg.primary_key, "Unknown"),
                            f"No mapped Distribution Channel/Division found for Sales Organization '{sales_org}' "
                            f"(Record: {rec.get(cfg.primary_key, 'Unknown')}). Skipping XML generation for this record.")
                continue
            for dc, div in combos:
                new = rec.copy()
                new["Distribution Channel"] = dc
                new["Division"] = div
                out.append(new)

        else:
            if cfg.name == "Material Master":
                plant = normalize_val(rec.get("Plant", ""))
                if plant and plant != "*":
                    rec["Valuation Area"] = plant
            out.append(rec)
    return out


def expand_storage_locations(records: list[dict], sloc_mappings: list[dict], cfg: MasterConfig,
                             report: GenerationReport) -> list[dict]:
    """Material Master: Storage Location '*' -> every SLoc mapped to the record's Plant."""
    out: list[dict] = []
    for rec in records:
        if cfg.name == "Material Master" and _is_wild(rec, "Storage Location"):
            plant = normalize_val(rec.get("Plant", ""))
            slocs = list(dict.fromkeys(normalize_val(m.get("storage_location_code", ""))
                                       for m in sloc_mappings if normalize_val(m.get("plant_code", "")) == plant))
            if not slocs:
                report.warn("no_storage_location", rec.get(cfg.primary_key, "Unknown"),
                            f"No mapped Storage Location found for Plant '{plant}' "
                            f"(Record: {rec.get(cfg.primary_key, 'Unknown')}). Skipping XML generation for this record.")
                continue
            for sloc in slocs:
                new = rec.copy()
                new["Storage Location"] = sloc
                out.append(new)
        else:
            out.append(rec)
    return out


# ---------------------------------------------------------------------------
# 3. Resolve mapped values
# ---------------------------------------------------------------------------
def match_rule(record: dict, rules: list[dict], rule_keys: Iterable[str]) -> dict:
    """First rule whose non-blank key columns all equal the record's. Blank = wildcard."""
    for rule in rules:
        if all(not (r := normalize_val(rule.get(k, ""))) or r == normalize_val(record.get(k, ""))
               for k in rule_keys):
            return rule
    return {}


def _recon_account(record: dict, rules: list[dict], field_name: str) -> str:
    comp_code = normalize_val(record.get("Company Code", ""))
    for rule in rules:
        if normalize_val(rule.get("Company Code", "")) == comp_code:
            v = normalize_val(rule.get(field_name, rule.get("Reconciliation Account", rule.get("AKONT", ""))))
            if v:
                return v
    return ""


def resolve_records(records: list[dict], mappings: list[dict], rules: list[dict], schema: dict,
                    cfg: MasterConfig) -> dict[str, list[dict]]:
    """Builds {sheet name: [row per record]} from the saved field mappings."""
    data: dict[str, list[dict]] = {}
    for idx, rec in enumerate(records):
        matched = match_rule(rec, rules, cfg.rule_keys)
        for m in mappings:
            sheet = sheet_name_for_view(m["view_name"], schema)
            if sheet not in schema:
                continue
            field_name = m["field_name"]
            mtype = m["mapping_type"]
            rows = data.setdefault(sheet, [])
            while len(rows) <= idx:
                rows.append({})

            value: Any = ""
            if mtype in ("Blank (Default)", "Keep Blank"):
                value = ""
            elif mtype == "Fixed Values":
                value = m.get("fixed_value", "")
            elif mtype == "Based on Fixed Rules":
                if cfg.name == "Customer Master" and field_name in RECON_FIELDS:
                    value = _recon_account(rec, rules, field_name)
                else:
                    value = normalize_val(matched.get(field_name, ""))
            elif mtype == "Based on User Input" or field_name in cfg.base_columns:
                value = get_record_value(rec, field_name, cfg.primary_key)

            if pd.isna(value) or value is None:
                value = ""
            if cfg.name == "Material Master" and field_name == "Valuation Area" and not value:
                value = normalize_val(rec.get("Valuation Area", rec.get("Plant", "")))
            if cfg.name == "Customer Master" and field_name in RECON_FIELDS and not value:
                value = _recon_account(rec, rules, field_name)

            if value != "":
                rows[idx][field_name] = value
            elif field_name not in rows[idx]:
                rows[idx][field_name] = ""
    return data


# ---------------------------------------------------------------------------
# 4. Primary keys
# ---------------------------------------------------------------------------
def fill_primary_keys(data: dict[str, list[dict]], records: list[dict], cfg: MasterConfig) -> None:
    pk = cfg.primary_key
    for rows in data.values():
        for idx, rec in enumerate(records):
            if len(rows) <= idx:
                continue
            pk_v = get_record_value(rec, pk, pk)
            if not pk_v:
                continue
            row = rows[idx]
            for alias in [pk] + PK_ALIASES:
                if alias in row and not row[alias]:
                    row[alias] = pk_v
            if pk not in row or not row[pk]:
                row[pk] = pk_v


# ---------------------------------------------------------------------------
# 5. Post-process and write XML
# ---------------------------------------------------------------------------
def _row_key(row: dict, primary_key: str) -> str:
    val = str(row.get(primary_key, "")).strip()
    if val:
        return val
    for alt in PK_FALLBACK_COLUMNS:
        val = str(row.get(alt, "")).strip()
        if val:
            return val
    return ""


def split_output_tax(rows: list[dict]) -> list[dict]:
    """Customer 'Output Tax': 'MWST/ZTAX' + '1/0' -> one row per pair."""
    out: list[dict] = []
    for r in rows:
        cat_val = str(r.get("Tax Category", r.get("TATYP", ""))).strip()
        class_val = str(r.get("Tax Classification", r.get("TAXKD", ""))).strip()
        cats = [x.strip() for x in cat_val.split("/") if x.strip()] if "/" in cat_val else ([cat_val] if cat_val else [])
        classes = [x.strip() for x in class_val.split("/") if x.strip()] if "/" in class_val else ([class_val] if class_val else [])
        n = max(len(cats), len(classes))
        if n <= 1:
            out.append(r)
            continue
        for i in range(n):
            new = r.copy()
            if cats:
                c = cats[i] if i < len(cats) else cats[-1]
                new["Tax Category"] = c
                new["TATYP"] = c
            if classes:
                cl = classes[i] if i < len(classes) else classes[-1]
                new["Tax Classification"] = cl
                new["TAXKD"] = cl
            out.append(new)
    return out


def dedupe_rows(rows: list[dict], columns: list[str], sheet: str, primary_key: str) -> list[dict]:
    """Header sheets keep one row per key; every sheet drops exact duplicate rows."""
    out: list[dict] = []
    seen_keys: set[str] = set()
    seen_tuples: set[tuple] = set()
    is_header = sheet in HEADER_SHEETS
    for r in rows:
        pk_val = _row_key(r, primary_key)
        if is_header and pk_val:
            if pk_val in seen_keys:
                continue
            seen_keys.add(pk_val)
        t = tuple(str(r.get(f, "")).strip() for f in columns)
        if t in seen_tuples:
            continue
        seen_tuples.add(t)
        out.append(r)
    return out


def check_quality(rows: list[dict], fields: list[dict]) -> dict:
    """Pre-import checks on the rows written to one sheet (report only, the XML is unchanged):
    mandatory fields left blank, and values longer than the SAP field (when the schema gives a length)."""
    missing: dict[str, int] = {}
    too_long: dict[str, dict] = {}
    seen: set[str] = set()
    for f in fields:
        col = f.get("description", f.get("field_name"))
        if col in seen:
            continue
        seen.add(col)
        try:
            max_len = int(str(f.get("length", "")).strip())
        except ValueError:
            max_len = 0
        blanks = 0
        for r in rows:
            v = str(r.get(col, "")).strip()
            if not v:
                blanks += 1
            elif max_len and len(v) > max_len:
                t = too_long.setdefault(col, {"rows": 0, "max_length": max_len, "example": v[:120]})
                t["rows"] += 1
        if f.get("is_mandatory") and blanks:
            missing[col] = blanks
    out: dict = {}
    if missing:
        out["missing_mandatory"] = missing
    if too_long:
        out["too_long"] = too_long
    return out


def sheet_columns(schema: dict, sheet: str) -> list[str]:
    return [f.get("description", f.get("field_name")) for f in schema[sheet]]


_ILLEGAL_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")


def xml_text(value: Any) -> str:
    """Escapes a cell for XML and drops control characters XML 1.0 forbids."""
    return saxutils.escape(_ILLEGAL_XML.sub("", str(value)))


def _rows_xml(rows: list[dict], columns: list[str]) -> str:
    parts = []
    for row in rows:
        parts.append("    <Row>\n")
        for col in columns:
            parts.append(f'        <Cell><Data ss:Type="String">{xml_text(row.get(col, ""))}</Data></Cell>\n')
        parts.append("    </Row>\n")
    return "".join(parts)


def inject_into_template(xml_content: str, data: dict[str, list[dict]], schema: dict, cfg: MasterConfig,
                         report: GenerationReport) -> str:
    for sheet, rows in data.items():
        start_tag = f'<Worksheet ss:Name="{sheet}"'
        if start_tag not in xml_content:
            continue
        rows = [r for r in rows if _row_key(r, cfg.primary_key)]
        if not rows:
            continue
        if cfg.name == "Customer Master" and sheet == "Output Tax":
            rows = split_output_tax(rows)
        columns = sheet_columns(schema, sheet)
        rows = dedupe_rows(rows, columns, sheet, cfg.primary_key)
        if not rows:
            continue

        before, sheet_and_after = xml_content.split(start_tag, 1)
        inside, after = sheet_and_after.split("</Table>", 1)
        n = len(rows)
        inside = re.sub(r'ss:ExpandedRowCount="(\d+)"',
                        lambda mt: f'ss:ExpandedRowCount="{int(mt.group(1)) + n}"', inside, count=1)
        xml_content = before + start_tag + inside + _rows_xml(rows, columns) + "</Table>" + after
        report.rows_per_sheet[sheet] = n
        if q := check_quality(rows, schema[sheet]):
            report.quality[sheet] = q
    return xml_content


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
def generate_payload(master_type: str, source: pd.DataFrame | list[dict], mappings: list[dict],
                     rules: list[dict], schema: dict, sloc_mappings: list[dict] | None = None,
                     template: str | Path | None = None) -> tuple[str, GenerationReport]:
    """Runs the full pipeline and returns (xml string, report).

    `mappings` must already be filtered to this master's views (as the
    dashboard did with valid_master_db_views).
    """
    cfg = get_master_config(master_type)
    records = source.to_dict(orient="records") if isinstance(source, pd.DataFrame) else [dict(r) for r in source]
    report = GenerationReport(source_records=len(records), rules_loaded=len(rules))

    records = expand_sales_wildcards(records, rules, cfg, report)
    records = expand_storage_locations(records, sloc_mappings or [], cfg, report)
    report.expanded_records = len(records)

    data = resolve_records(records, mappings, rules, schema, cfg)
    fill_primary_keys(data, records, cfg)

    path = Path(template) if template else default_template_path(master_type)
    xml_content = path.read_text(encoding="utf-8")
    return inject_into_template(xml_content, data, schema, cfg, report), report
