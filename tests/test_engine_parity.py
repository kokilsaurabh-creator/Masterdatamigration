"""The new engine must produce exactly the XML (and warnings) the pre-revamp code did.

Each case builds a random but seeded project: field mappings, a rules table,
storage locations and a source file with wildcards, Excel-style '.0' numbers,
duplicates, blank keys and Output Tax slash values. Both engines run on it
and the outputs are compared byte for byte.
"""
import random

import pandas as pd
import pytest

from core import engine
from core.masters import (MAPPING_TYPES, MASTER_TYPES, get_legacy_view_info, get_master_config,
                          load_schema, template_path, valid_db_views)
from tests.legacy.legacy_engine import run_legacy

SEEDS = range(12)


def _fields(schema):
    """(view, description) pairs, deduped by description per view like the mapping grid."""
    for view, fields in schema.items():
        seen = set()
        for f in fields:
            desc = f.get("description", f.get("field_name", ""))
            if desc in seen:
                continue
            seen.add(desc)
            yield view, desc


def build_case(master, seed):
    rnd = random.Random(f"{master}-{seed}")
    cfg = get_master_config(master)
    schema = load_schema(master)

    def val(pool):
        return rnd.choice(pool)

    key_domain = {k: ["", f"{k[:2].upper()}1", f"{k[:2].upper()}2", "10", "10.0", 20] for k in cfg.rule_keys}
    key_domain["Company Code"] = ["1000", "2000", "1000.0", ""]
    key_domain["Sales Organization"] = ["S100", "S200", "S300"]
    for k in ("Plant", "Distribution Channel", "Division"):
        key_domain[k] = [f"{k[0]}1", f"{k[0]}2", f"{k[0]}3", "10"]

    mappings, rule_fields, input_fields = [], [], []
    weights = [3, 2, 2, 3, 3]
    for view, desc in _fields(schema):
        mtype = rnd.choices(MAPPING_TYPES, weights)[0]
        if desc in cfg.base_columns and rnd.random() < 0.5:
            mtype = "Blank (Default)"  # base columns resolve from source regardless
        db_view, struct = get_legacy_view_info(view)
        fixed = None
        if mtype == "Fixed Values":
            fixed = rnd.choice(["X", "001", "A&B <c>", None, ""])
        mappings.append({"project_name": "P", "sap_structure": struct, "view_name": db_view,
                         "field_name": desc, "is_mandatory": False, "mapping_type": mtype,
                         "fixed_value": fixed})
        if mtype == "Based on Fixed Rules" and desc not in cfg.base_columns:
            rule_fields.append(desc)
        if mtype == "Based on User Input" and desc not in cfg.base_columns:
            input_fields.append(desc)

    # Same filter the dashboard applied before generating.
    views = valid_db_views(schema)
    mappings = [m for m in mappings if m["view_name"] in views]
    rnd.shuffle(mappings)

    rules = []
    for _ in range(rnd.randint(0, 25)):
        r = {k: val(key_domain[k]) for k in cfg.rule_keys}
        for f in rule_fields:
            r[f] = val(["", "R1", "R2", 7, "7.0", "Q/W"])
        if master == "Customer Master":
            r["Reconciliation Account"] = val(["", "140000", "150000.0"])
        rules.append(r)

    slocs = [{"plant_code": val(key_domain.get("Plant", ["P1"])), "storage_location_code": val(["SL01", "SL02", "0001"])}
             for _ in range(rnd.randint(0, 6))]

    rows = []
    for i in range(rnd.randint(1, 30)):
        row = {}
        for c in cfg.base_columns:
            row[c] = val(key_domain[c]) if c in key_domain else f"{c[:3]}{i}"
        pk_style = rnd.random()
        if pk_style < 0.1:
            row[cfg.primary_key] = ""
        elif pk_style < 0.2:
            row[cfg.primary_key] = float(1000 + i)
        else:
            row[cfg.primary_key] = f"K{i % 9}"
        for c in ("Plant", "Distribution Channel", "Division"):
            if c in row and rnd.random() < 0.25:
                row[c] = "*"
        if master == "Material Master" and rnd.random() < 0.4:
            row["Storage Location"] = val(["*", "SL01", ""])
        for f in input_fields:
            row[f] = val(["", "u1", 3.0, "u&2", "MWST/ZTAX", "1/0"])
        if master == "Customer Master":
            row["Tax Category"] = val(["", "MWST", "MWST/ZTAX", "A/B/C"])
            row["Tax Classification"] = val(["", "1", "1/0"])
        rows.append(row)
    if rows and rnd.random() < 0.5:
        rows.append(dict(rows[0]))  # duplicate record
    df = pd.DataFrame(rows).fillna("")
    return cfg, schema, df, mappings, rules, slocs


@pytest.mark.parametrize("master", MASTER_TYPES)
@pytest.mark.parametrize("seed", SEEDS)
def test_matches_legacy(master, seed):
    cfg, schema, df, mappings, rules, slocs = build_case(master, seed)
    tpl = template_path(master)

    legacy_xml, legacy_warnings = run_legacy(
        df.copy(), rules, mappings, slocs, schema, list(cfg.rule_keys), list(cfg.base_columns),
        cfg.primary_key, str(tpl), master)
    new_xml, report = engine.generate_payload(master, df.copy(), mappings, rules, schema, slocs, tpl)

    assert [w.message for w in report.warnings] == legacy_warnings
    assert new_xml == legacy_xml


def test_cases_exercise_the_engine():
    """Guards against a generator that silently produces trivial cases."""
    total_rows = 0
    for master in MASTER_TYPES:
        for seed in SEEDS:
            _, schema, df, mappings, rules, slocs = build_case(master, seed)
            _, report = engine.generate_payload(master, df, mappings, rules, schema, slocs)
            total_rows += sum(report.rows_per_sheet.values())
    assert total_rows > 500
