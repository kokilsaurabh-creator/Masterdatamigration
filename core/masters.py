"""Static configuration for each master data object.

Moved out of ui/dashboard.py unchanged. Nothing in here depends on Streamlit or
the database, so the API, the old Streamlit UI and the tests all share it.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"

MASTER_TYPES = ["Material Master", "Vendor Master", "Customer Master"]

# Maps clean JSON view names to the historical (DB view name, SAP structure).
LEGACY_VIEW_MAP = {
    # Material Master Views
    "Basic Data": ("1. Basic Data", "S_MARA"),
    "Additional Descriptions": ("2. Additional Descriptions", "S_MAKT"),
    "Alternative Units of Measure": ("3. Alternative Units of Measure", "S_MARM"),
    "Additional GTINs": ("4. Additional GTINs", "S_MEAN"),
    "Warehouse Product": ("5. Warehouse Product", "S_MATLWH"),
    "Warehouse Product Storage Type": ("6. Warehouse Product Storage Type", "S_MATLWHST"),
    "Distribution Chains": ("7. Distribution Chains", "S_MVKE"),
    "Tax Classification": ("8. Tax Classification", "S_MLAN"),
    "Plant Data": ("9. Plant Data", "S_MARC"),
    "Forecasting Data": ("13. Forecasting Data", "S_MPOP"),
    "Storage Locations": ("10. Storage Locations", "S_MARD"),
    "Production Resources Tools": ("14. Production Resources Tools", "S_PRT"),
    "Inspection Setup Data": ("15. Inspection Setup Data", "S_QMAT"),
    "MRP Area": ("11. MRP Area", "S_MRP_AREA"),
    "Valuation Data": ("12. Valuation Data", "S_MBEW"),
    "Valuation Current Period": ("16. Valuation Current Period", "S_MBEW_CURR"),
    "Valuation Future Price": ("17. Valuation Future Price", "S_MBEW_FUT"),
    # Customer Master Views
    "General Data": ("1. General Data", "S_CUST_GEN"),
    "Additional Addresses": ("1.1 Additional Addresses", "S_CUST_ADDR"),
    "Company Data": ("2. Company Data", "S_CUST_COMPANY"),
    "Sales Data": ("3. Sales Data", "S_CUST_SALES_DATA"),
    "Sales Partner": ("4. Sales Partner", "S_CUST_SALES_PARTNER"),
    "Output Tax": ("5. Output Tax", "S_CUST_TAX"),
    # Vendor Master Views
    "Purchasing Data": ("3. Purchasing Data", "S_VEND_PURCHASING"),
    "Partner Functions": ("4. Partner Functions", "S_VEND_PARTNER"),
    "Withholding Tax": ("5. Withholding Tax", "S_VEND_WTAX"),
}

SCHEMA_FILES = {
    "Material Master": "material_fields.json",
    "Vendor Master": "vendor_fields.json",
    "Customer Master": "customer_fields.json",
}

MAPPING_TYPES = ["Blank (Default)", "Keep Blank", "Fixed Values", "Based on Fixed Rules", "Based on User Input"]


@dataclass(frozen=True)
class MasterConfig:
    name: str
    base_columns: tuple[str, ...]
    rule_keys: tuple[str, ...]
    primary_key: str
    xml_template_file: str


def _vendor_template() -> str:
    return ("Source data for Supplier.xml"
            if (TEMPLATES_DIR / "Source data for Supplier.xml").exists()
            else "Source data for Vendor.xml")


MASTER_CONFIGS = {
    "Material Master": MasterConfig(
        name="Material Master",
        base_columns=("Product Number", "Product Description", "Product Type", "Product Group",
                      "Plant", "Sales Organization", "Distribution Channel"),
        rule_keys=("Product Type", "Product Group", "Plant", "Sales Organization", "Distribution Channel"),
        primary_key="Product Number",
        xml_template_file="Source data for Product.xml",
    ),
    "Customer Master": MasterConfig(
        name="Customer Master",
        base_columns=("Customer Number", "Customer Name", "BP Grouping", "Customer Account Group",
                      "Company Code", "Sales Organization", "Distribution Channel", "Division"),
        rule_keys=("BP Grouping", "Customer Account Group", "Company Code",
                   "Sales Organization", "Distribution Channel", "Division"),
        primary_key="Customer Number",
        xml_template_file="Source data for Customer.xml",
    ),
    "Vendor Master": MasterConfig(
        name="Vendor Master",
        base_columns=("Vendor Code", "BP Grouping", "Account Group", "BP Type",
                      "Purchasing Organization", "Company Code"),
        rule_keys=("BP Grouping", "Account Group", "BP Type", "Purchasing Organization", "Company Code"),
        primary_key="Vendor Code",
        xml_template_file=_vendor_template(),
    ),
}


def get_master_config(master_type: str) -> MasterConfig:
    try:
        return MASTER_CONFIGS[master_type]
    except KeyError:
        raise ValueError(f"Unknown master type: {master_type}") from None


def get_legacy_view_info(json_view_name: str) -> tuple[str, str]:
    """Returns (historical DB view name, SAP structure) for a schema view."""
    if json_view_name in LEGACY_VIEW_MAP:
        return LEGACY_VIEW_MAP[json_view_name]
    clean_struct = re.sub(r"[^A-Za-z0-9_]", "", json_view_name.replace(" ", "_")).upper()
    return (json_view_name, f"S_{clean_struct}")


class SchemaError(Exception):
    pass


@lru_cache(maxsize=None)
def _load_schema_cached(master_type: str) -> str:
    filename = SCHEMA_FILES.get(master_type)
    if not filename:
        raise SchemaError(f"Schema configuration for {master_type} not found.")
    path = TEMPLATES_DIR / filename
    if not path.exists():
        raise SchemaError(f"JSON file not found: {path}")
    if os.path.getsize(path) == 0:
        raise SchemaError(f"JSON file is empty: {path}")
    return path.read_text(encoding="utf-8")


def load_schema(master_type: str) -> dict:
    """Loads the master's field schema: {view name: [field dicts]}.

    Applies the same normalisation the dashboard did (a list wrapping a dict
    is unwrapped). Returns a fresh copy so callers can't corrupt the cache.
    """
    try:
        schema = json.loads(_load_schema_cached(master_type))
    except json.JSONDecodeError as err:
        raise SchemaError(f"Formatting error in schema (line {err.lineno}, col {err.colno}): {err.msg}") from err
    if isinstance(schema, list) and schema and isinstance(schema[0], dict):
        schema = schema[0]
    if not isinstance(schema, dict):
        raise SchemaError("Schema must be a JSON object keyed by SAP view name.")
    return schema


def valid_db_views(schema: dict) -> list[str]:
    return [get_legacy_view_info(view)[0] for view in schema.keys()]


def template_path(master_type: str) -> Path:
    return TEMPLATES_DIR / get_master_config(master_type).xml_template_file
