"""Validate pipeline output and quarantine accounting."""

from typing import Any

from pathlib import Path

import pandas as pd

from .generate_data import ORDERS_FILE, DATA_DIR, ROW_COUNT


def _customer_column(frame: pd.DataFrame) -> pd.Series | None:
    if "cust_id" in frame.columns:
        return frame["cust_id"]
    if "customer_id" in frame.columns:
        return frame["customer_id"]
    return None


def validate() -> Any:
    """Validate warehouse data against the MVP data quality contract."""
    warehouse_file = DATA_DIR / "warehouse.csv"
    kept_file = warehouse_file if warehouse_file.exists() else ORDERS_FILE
    if not kept_file.exists():
        result = {
            "passed": False,
            "row_count": 0,
            "duplicate_count": 0,
            "null_customer_count": 0,
            "types_ok": False,
            "details": "No pipeline output found",
        }
    else:
        frame = pd.read_csv(kept_file)
        row_count = int(len(frame))
        duplicate_count = int(
            frame["order_id"].duplicated().sum()
        ) if "order_id" in frame.columns else row_count
        customer_column = _customer_column(frame)
        null_customer_count = (
            int(customer_column.isna().sum())
            if customer_column is not None
            else row_count
        )

        types_ok = True
        if "quantity" not in frame.columns or "unit_price" not in frame.columns:
            types_ok = False
        else:
            types_ok = (
                pd.to_numeric(frame["quantity"], errors="coerce").notna().all()
                and pd.to_numeric(frame["unit_price"], errors="coerce").notna().all()
            )

        quarantine_file = DATA_DIR / "quarantine_duplicates.csv"
        quarantine_count = 0
        if quarantine_file.exists():
            quarantine_count = int(len(pd.read_csv(quarantine_file)))

        original_count = row_count + quarantine_count
        count_ok = abs(original_count - ROW_COUNT) <= ROW_COUNT * 0.05
        passed = (
            count_ok
            and duplicate_count == 0
            and null_customer_count == 0
            and bool(types_ok)
        )
        details = (
            f"kept={row_count}, quarantine={quarantine_count}, "
            f"duplicates={duplicate_count}, null_customers={null_customer_count}"
        )
        result = {
            "passed": passed,
            "row_count": row_count,
            "duplicate_count": duplicate_count,
            "null_customer_count": null_customer_count,
            "types_ok": bool(types_ok),
            "details": details,
        }

    try:
        from schemas import ValidationResult

        return ValidationResult(**result)
    except (ImportError, TypeError, ValueError):
        return result
