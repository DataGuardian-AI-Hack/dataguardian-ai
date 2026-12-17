"""Deterministic generation of synthetic order data."""

import argparse
import os
from pathlib import Path
import tempfile
from typing import Final

import pandas as pd


DATA_DIR: Path = Path(__file__).resolve().parents[1] / "data"
ORDERS_FILE: Path = DATA_DIR / "orders.csv"

ROW_COUNT: Final[int] = 5_000
PRODUCTS: Final[tuple[str, ...]] = (
    "Laptop",
    "Phone",
    "Tablet",
    "Headphones",
    "Monitor",
    "Keyboard",
    "Mouse",
    "Printer",
)
REGIONS: Final[tuple[str, ...]] = ("North", "South", "East", "West", "Central")


def generate_orders() -> None:
    """Generate 5,000 reproducible synthetic orders in data/orders.csv."""
    data_dir = ORDERS_FILE.parent
    data_dir.mkdir(parents=True, exist_ok=True)

    # A local Random instance advances deterministically across the whole dataset.
    seed = __import__("random").Random(42)
    rows = []
    for index in range(ROW_COUNT):
        order_number = index + 1
        rows.append(
            {
                "order_id": f"ORD-{order_number:05d}",
                "cust_id": f"CUST-{(index % 500) + 1:04d}",
                "product": PRODUCTS[seed.randrange(len(PRODUCTS))],
                "quantity": seed.randint(1, 10),
                "unit_price": round(seed.uniform(49.0, 1499.0), 2),
                "order_date": (
                    pd.Timestamp("2026-01-01") + pd.Timedelta(days=seed.randrange(365))
                ).strftime("%Y-%m-%d"),
                "region": REGIONS[seed.randrange(len(REGIONS))],
            }
        )

    frame = pd.DataFrame(rows, columns=[
        "order_id",
        "cust_id",
        "product",
        "quantity",
        "unit_price",
        "order_date",
        "region",
    ])
    descriptor, temporary_name = tempfile.mkstemp(
        dir=str(data_dir),
        prefix=".orders.",
        suffix=".tmp",
    )
    os.close(descriptor)
    temporary_path = Path(temporary_name)
    try:
        frame.to_csv(temporary_path, index=False)
        os.replace(str(temporary_path), str(ORDERS_FILE.resolve()))
    finally:
        if temporary_path.exists():
            temporary_path.unlink()


def main() -> int:
    """Generate the local synthetic dataset from ``python -m pipeline.generate_data``."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    generate_orders()
    print(f"Generated {ROW_COUNT} synthetic orders: {ORDERS_FILE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
