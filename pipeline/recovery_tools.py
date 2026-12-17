"""Safe, approved recovery actions for pipeline data."""

from datetime import datetime, timezone
import os
from pathlib import Path
import shutil
import tempfile
from typing import Any

import pandas as pd

from .generate_data import DATA_DIR, ORDERS_FILE


def _action_fields(action: Any) -> tuple[str, dict[str, Any]]:
    if hasattr(action, "tool"):
        return str(action.tool), dict(getattr(action, "args", {}) or {})
    if isinstance(action, dict):
        return str(action.get("tool", "")), dict(action.get("args", {}) or {})
    raise TypeError("Action must be an Action model or mapping")


def _backup(source: Path) -> Path:
    backup_dir = DATA_DIR / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    destination = backup_dir / f"{stamp}_{source.name}"
    shutil.copy2(source, destination)
    return destination


def _atomic_csv(frame: pd.DataFrame, destination: Path) -> None:
    """Replace a CSV only after it has been written and closed successfully."""
    destination = destination.resolve()
    data_dir = DATA_DIR.resolve()
    if destination != data_dir and data_dir not in destination.parents:
        raise ValueError("Recovery file paths must remain inside data/")
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    try:
        descriptor, temporary_name = tempfile.mkstemp(
            dir=str(destination.parent),
            prefix=f".{destination.name}.",
            suffix=".tmp",
        )
        os.close(descriptor)
        temporary_path = Path(temporary_name)
        frame.to_csv(temporary_path, index=False)
        os.replace(str(temporary_path), str(destination))
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()


def apply_action(action: Any) -> None:
    """Apply an approved remap or duplicate-quarantine action."""
    tool, args = _action_fields(action)
    if tool not in {
        "remap_columns",
        "quarantine_duplicates",
    }:
        raise ValueError(f"Unknown or unsafe recovery tool: {tool}")

    if tool == "remap_columns":
        if set(args) != {"mapping"} or not isinstance(args["mapping"], dict):
            raise ValueError("remap_columns requires only an exact mapping argument")
        mapping = args["mapping"]
        if mapping != {"customer_id": "cust_id"}:
            raise ValueError("Unsafe column mapping")
        if not ORDERS_FILE.exists():
            raise FileNotFoundError("data/orders.csv does not exist")
        frame = pd.read_csv(ORDERS_FILE)
        if "customer_id" not in frame.columns:
            raise ValueError("Source customer_id column is missing")
        _backup(ORDERS_FILE)
        frame = frame.rename(columns=mapping)
        _atomic_csv(frame, ORDERS_FILE)
        return

    if tool == "quarantine_duplicates":
        if args:
            raise ValueError("quarantine_duplicates does not accept arguments")
        if not ORDERS_FILE.exists():
            raise FileNotFoundError("data/orders.csv does not exist")
        frame = pd.read_csv(ORDERS_FILE)
        if "order_id" not in frame.columns:
            raise ValueError("orders.csv is missing order_id")

        duplicate_mask = frame.duplicated(subset=["order_id"], keep="first")
        quarantined = frame.loc[duplicate_mask].copy()
        kept = frame.loc[~duplicate_mask].copy()
        quarantine_file = DATA_DIR / "quarantine_duplicates.csv"
        quarantine_file.parent.mkdir(parents=True, exist_ok=True)
        if quarantine_file.exists():
            prior = pd.read_csv(quarantine_file)
            quarantined = pd.concat([prior, quarantined], ignore_index=True)
        _backup(ORDERS_FILE)
        _atomic_csv(quarantined, quarantine_file)
        _atomic_csv(kept, ORDERS_FILE)
