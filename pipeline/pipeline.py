"""Execute the five-stage order pipeline."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile
from typing import Any
import uuid

import pandas as pd

from .generate_data import ORDERS_FILE, DATA_DIR, generate_orders


STAGES = (
    "extract_orders",
    "validate_schema",
    "transform_orders",
    "load_warehouse",
    "refresh_dashboard",
)

EXPECTED_COLUMNS = (
    "order_id",
    "cust_id",
    "product",
    "quantity",
    "unit_price",
    "order_date",
    "region",
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _incident(failure_type: str, failed_step: str, error: str, input_version: str) -> Any:
    try:
        from schemas import Incident

        return Incident(
            id=str(uuid.uuid4()),
            timestamp=_utc_now(),
            failure_type=failure_type,
            failed_step=failed_step,
            error=error,
            input_version=input_version,
        )
    except (ImportError, TypeError, ValueError):
        return {
            "id": str(uuid.uuid4()),
            "timestamp": _utc_now(),
            "failure_type": failure_type,
            "failed_step": failed_step,
            "error": error,
            "input_version": input_version,
        }


def _pipeline_result(success: bool, stages: dict[str, str], incident: Any = None) -> Any:
    try:
        from schemas import PipelineResult

        return PipelineResult(success=success, stages=stages, incident=incident)
    except (ImportError, TypeError, ValueError):
        return {
            "success": success,
            "stages": stages,
            "incident": incident,
        }


def _failed_result(failure_type: str, failed_step: str, error: str) -> Any:
    stages = {stage: "NOT_RUN" for stage in STAGES}
    for stage in STAGES:
        if stage == failed_step:
            stages[stage] = "FAILED"
            break
        stages[stage] = "PASSED"

    source = ORDERS_FILE
    input_version = (
        str(source.stat().st_mtime_ns) if source.exists() else "missing-input"
    )
    return _pipeline_result(
        False,
        stages,
        _incident(failure_type, failed_step, error, input_version),
    )


def _ensure_data_paths() -> None:
    ORDERS_FILE.parent.mkdir(parents=True, exist_ok=True)


def _atomic_write_text(destination: Path, text: str) -> None:
    destination = destination.resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        dir=str(destination.parent),
        prefix=f".{destination.name}.",
        suffix=".tmp",
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(str(temporary_path), str(destination))
    finally:
        if temporary_path.exists():
            temporary_path.unlink()


def _atomic_write_csv(frame: pd.DataFrame, destination: Path) -> None:
    destination = destination.resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        dir=str(destination.parent),
        prefix=f".{destination.name}.",
        suffix=".tmp",
    )
    os.close(descriptor)
    temporary_path = Path(temporary_name)
    try:
        frame.to_csv(temporary_path, index=False)
        os.replace(str(temporary_path), str(destination))
    finally:
        if temporary_path.exists():
            temporary_path.unlink()


def run_pipeline() -> Any:
    """Run extract, validate, transform, load and dashboard stages once."""
    stages = {stage: "NOT_RUN" for stage in STAGES}
    _ensure_data_paths()

    if not ORDERS_FILE.exists():
        generate_orders()

    try:
        frame = pd.read_csv(ORDERS_FILE)
    except Exception as exc:
        return _failed_result("input_read_error", "extract_orders", str(exc))
    stages["extract_orders"] = "PASSED"

    missing = [column for column in EXPECTED_COLUMNS if column not in frame.columns]
    has_customer_id = "customer_id" in frame.columns
    has_cust_id = "cust_id" in frame.columns
    if has_customer_id and not has_cust_id:
        missing = [column for column in missing if column != "cust_id"]
        return _failed_result(
            "schema_rename",
            "validate_schema",
            "Customer column rename detected: expected 'cust_id', found 'customer_id'",
        )
    if missing:
        return _failed_result(
            "missing_columns",
            "validate_schema",
            f"Missing required columns: {', '.join(missing)}",
        )

    stages["validate_schema"] = "NOT_RUN"
    if frame["order_id"].isna().any():
        return _failed_result("null_order_ids", "validate_schema", "Order IDs contain null values")
    if frame["cust_id"].isna().any():
        return _failed_result(
            "null_customer_ids",
            "validate_schema",
            "Customer IDs contain null values",
        )
    duplicate_count = int(frame["order_id"].duplicated().sum())
    if duplicate_count:
        return _failed_result(
            "duplicate_order_ids",
            "validate_schema",
            f"Duplicate order IDs detected: found {duplicate_count} duplicate rows",
        )

    try:
        numeric_quantity = pd.to_numeric(frame["quantity"], errors="coerce")
        numeric_price = pd.to_numeric(frame["unit_price"], errors="coerce")
        if numeric_quantity.isna().any() or numeric_price.isna().any():
            raise ValueError("quantity and unit_price must be numeric")
        if frame["quantity"].dtype == object or frame["unit_price"].dtype == object:
            raise ValueError("quantity and unit_price must have numeric types")
        pd.to_datetime(frame["order_date"], errors="raise")
    except Exception as exc:
        return _failed_result("invalid_types", "validate_schema", str(exc))

    stages["validate_schema"] = "PASSED"
    stages["transform_orders"] = "PASSED"

    warehouse_file = DATA_DIR / "warehouse.csv"
    warehouse_file.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write_csv(frame, warehouse_file)
    stages["load_warehouse"] = "PASSED"

    dashboard_file = DATA_DIR / "dashboard.json"
    stages["refresh_dashboard"] = "PASSED"
    dashboard = {
        "row_count": int(len(frame)),
        "duplicate_count": 0,
        "null_customer_count": int(frame["cust_id"].isna().sum()),
        "stages": stages,
        "updated_at": _utc_now(),
    }
    _atomic_write_text(dashboard_file, json.dumps(dashboard, indent=2))

    return _pipeline_result(True, stages, None)


def _result_as_dict(result: Any) -> dict[str, Any]:
    if isinstance(result, dict):
        return result
    incident = getattr(result, "incident", None)
    if hasattr(incident, "model_dump"):
        incident_data = incident.model_dump(mode="json")
    elif hasattr(incident, "dict"):
        incident_data = incident.dict()
    else:
        incident_data = incident
    return {
        "success": bool(getattr(result, "success", False)),
        "stages": dict(getattr(result, "stages", {})),
        "incident": incident_data,
    }


def main() -> int:
    """Run the local pipeline from ``python -m pipeline.pipeline``."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    result = _result_as_dict(run_pipeline())
    print(json.dumps(result, indent=2, default=str))
    return 0 if result["success"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
