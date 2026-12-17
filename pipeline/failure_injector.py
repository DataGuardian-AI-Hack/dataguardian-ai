"""Controlled synthetic pipeline failure injection."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import tempfile
from typing import Sequence

import pandas as pd

from .generate_data import DATA_DIR, ORDERS_FILE, generate_orders
from .pipeline import run_pipeline


def _backup(source: Path) -> Path:
    backup_dir = DATA_DIR / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    destination = backup_dir / f"{stamp}_{source.name}"
    shutil.copy2(source, destination)
    return destination


def _atomic_csv(frame: pd.DataFrame, destination: Path) -> None:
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


def inject(kind: str) -> None:
    """Inject one supported failure and preserve the prior orders file as a backup."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    allowed = {"rename_column", "duplicates", "reset"}
    if kind not in allowed:
        raise ValueError(f"Unknown failure injection kind: {kind}")

    if kind == "reset":
        if ORDERS_FILE.exists():
            _backup(ORDERS_FILE)
        generate_orders()
        quarantine = DATA_DIR / "quarantine_duplicates.csv"
        if quarantine.exists():
            quarantine.unlink()
        warehouse = DATA_DIR / "warehouse.csv"
        if warehouse.exists():
            warehouse.unlink()
        dashboard = DATA_DIR / "dashboard.json"
        if dashboard.exists():
            dashboard.unlink()
        return

    if not ORDERS_FILE.exists():
        generate_orders()
    _backup(ORDERS_FILE)
    frame = pd.read_csv(ORDERS_FILE)

    if kind == "rename_column":
        if "cust_id" not in frame.columns:
            raise ValueError(
                "Structured injection error: missing source column 'cust_id'; "
                "expected renamed column 'customer_id'"
            )
        frame = frame.rename(columns={"cust_id": "customer_id"})
        _atomic_csv(frame, ORDERS_FILE)
        return

    if "order_id" not in frame.columns:
        raise ValueError("orders.csv is missing order_id")
    first_rows = frame.head(25).copy()
    injected = pd.concat([frame, first_rows], ignore_index=True)
    _atomic_csv(injected, ORDERS_FILE)


def _result_as_dict(result: object) -> dict[str, object]:
    if isinstance(result, dict):
        return result
    incident = getattr(result, "incident", None)
    if hasattr(incident, "model_dump"):
        incident_data: object = incident.model_dump(mode="json")
    elif hasattr(incident, "dict"):
        incident_data = incident.dict()
    elif isinstance(incident, dict):
        incident_data = incident
    else:
        incident_data = None
    return {
        "success": bool(getattr(result, "success", False)),
        "stages": dict(getattr(result, "stages", {})),
        "incident": incident_data,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Inject a controlled DataGuardian AI pipeline failure."
    )
    parser.add_argument(
        "kind",
        choices=("rename_column", "duplicates", "reset"),
        help="Failure to inject.",
    )
    args = parser.parse_args(argv)

    try:
        inject(args.kind)
        result = run_pipeline()
        print(json.dumps(_result_as_dict(result), indent=2, default=str))
        return 0 if _result_as_dict(result)["success"] else 1
    except (FileNotFoundError, ValueError, KeyError, OSError) as exc:
        error = {
            "success": False,
            "failure_type": "injection_error",
            "error": str(exc),
        }
        print(json.dumps(error, indent=2))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
