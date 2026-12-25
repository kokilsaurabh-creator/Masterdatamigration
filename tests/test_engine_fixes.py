"""Tests for the intentional behaviour fixes in core/engine.py."""
import subprocess
import sys
import re

from core import engine
from core.masters import get_legacy_view_info, load_schema


def _mapping(sheet, field, mtype="Based on User Input", value=None):
    return {"view_name": get_legacy_view_info(sheet)[0], "field_name": field, "mapping_type": mtype, "fixed_value": value}


def _material_case():
    schema = load_schema("Material Master")
    rules = [{"Sales Organization": "S1", "Plant": p, "Distribution Channel": d} for p, d in
             [("P3", "10"), ("P1", "10"), ("P2", "20"), ("P1", "20")]]
    mappings = [_mapping("Plant Data", "Plant"), _mapping("Basic Data", "Product Number")]
    source = [{"Product Number": "M1", "Sales Organization": "S1", "Plant": " * ", "Distribution Channel": "*"}]
    return schema, rules, mappings, source


def test_wildcard_expansion_follows_rule_order_and_tolerates_spaces():
    schema, rules, mappings, source = _material_case()
    xml, report = engine.generate_payload("Material Master", source, mappings, rules, schema)
    assert report.expanded_records == 4
    plant_sheet = xml.split('<Worksheet ss:Name="Plant Data"', 1)[1].split("</Table>", 1)[0]
    order = [p for p in ("P3", "P1", "P2") if f">{p}<" in plant_sheet]
    positions = [plant_sheet.index(f">{p}<") for p in order]
    assert order == ["P3", "P1", "P2"] and positions == sorted(positions)


def test_output_identical_across_processes():
    """Same input must give the same XML even with different hash seeds."""
    code = ("from tests.test_engine_fixes import _material_case; from core import engine; import hashlib;"
            "s,r,m,src=_material_case(); x,_=engine.generate_payload('Material Master',src,m,r,s);"
            "print(hashlib.sha256(x.encode()).hexdigest())")
    outs = {subprocess.check_output([sys.executable, "-c", code], env={"PYTHONHASHSEED": seed, "PATH": ""},
                                    text=True).strip() for seed in ("1", "2", "3", "4")}
    assert len(outs) == 1


def test_control_characters_are_removed_so_xml_stays_valid():
    schema = load_schema("Customer Master")
    mappings = [_mapping("General Data", "Customer Number"),
                _mapping("General Data", "Name", "Fixed Values", "Acme\x0bGmbH & <Co>\x01")]
    xml, _ = engine.generate_payload("Customer Master", [{"Customer Number": "C1"}], mappings, [], schema)
    assert ">AcmeGmbH &amp; &lt;Co&gt;<" in xml
    # (The SAP template itself is not strict XML, so check characters, not a full parse.)
    assert not re.search("[\x00-\x08\x0b\x0c\x0e-\x1f]", xml)


def test_quality_report_flags_blank_mandatory_and_too_long_values():
    schema = load_schema("Material Master")
    basic = schema["Basic Data"]
    long_field = next(f for f in basic if str(f.get("length", "")).isdigit() and int(f["length"]) < 20
                      and not f.get("is_mandatory"))
    mand = [f for f in basic if f.get("is_mandatory") and f["description"] != "Product Number"]
    mappings = [_mapping("Basic Data", "Product Number"),
                _mapping("Basic Data", long_field["description"], "Fixed Values", "X" * (int(long_field["length"]) + 5))]
    _, report = engine.generate_payload("Material Master", [{"Product Number": "M1"}, {"Product Number": "M2"}],
                                        mappings, [], schema)
    q = report.quality["Basic Data"]
    assert q["too_long"][long_field["description"]]["rows"] == 2
    assert q["too_long"][long_field["description"]]["max_length"] == int(long_field["length"])
    assert all(q["missing_mandatory"][f["description"]] == 2 for f in mand)
    assert "Product Number" not in q["missing_mandatory"]
