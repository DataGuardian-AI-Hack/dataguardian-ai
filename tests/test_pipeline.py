import pandas as pd
import pytest

from pipeline import failure_injector, generate_data, pipeline, recovery_tools, validator


EXPECTED_COLUMNS = [
    "order_id",
    "cust_id",
    "product",
    "quantity",
    "unit_price",
    "order_date",
    "region",
]


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    """Keep every test's pipeline files isolated from the workspace data/ folder."""
    data = tmp_path / "data"
    data.mkdir()
    orders = data / "orders.csv"
    for module in (generate_data, failure_injector, pipeline, recovery_tools, validator):
        monkeypatch.setattr(module, "DATA_DIR", data)
        monkeypatch.setattr(module, "ORDERS_FILE", orders)
    return data


def _value(result, key):
    if isinstance(result, dict):
        return result[key]
    return getattr(result, key)


def _incident_value(incident, key):
    if isinstance(incident, dict):
        return incident[key]
    return getattr(incident, key)


def _apply(tool, args=None):
    recovery_tools.apply_action(
        {
            "tool": tool,
            "args": args or {},
            "reason": "pipeline test",
        }
    )


def test_clean_run_passes_all_stages_and_validation(data_dir):
    generate_data.generate_orders()

    result = pipeline.run_pipeline()
    validation = validator.validate()

    assert _value(result, "success") is True
    assert _value(result, "stages") == {
        "extract_orders": "PASSED",
        "validate_schema": "PASSED",
        "transform_orders": "PASSED",
        "load_warehouse": "PASSED",
        "refresh_dashboard": "PASSED",
    }
    assert _value(validation, "passed") is True
    assert _value(validation, "row_count") == 5000
    assert _value(validation, "duplicate_count") == 0
    assert _value(validation, "null_customer_count") == 0
    assert _value(validation, "types_ok") is True
    assert list(pd.read_csv(data_dir / "orders.csv").columns) == EXPECTED_COLUMNS


@pytest.mark.parametrize(
    ("kind", "failure_type", "error_parts"),
    [
        ("rename_column", "schema_rename", ("cust_id", "customer_id")),
        ("duplicates", "duplicate_order_ids", ("25", "duplicate")),
    ],
)
def test_failure_injection_is_detected_and_backed_up(
    data_dir, kind, failure_type, error_parts
):
    generate_data.generate_orders()

    failure_injector.inject(kind)
    result = pipeline.run_pipeline()

    assert _value(result, "success") is False
    incident = _value(result, "incident")
    assert _incident_value(incident, "failure_type") == failure_type
    error = _incident_value(incident, "error").lower()
    for part in error_parts:
        assert part.lower() in error
    backups = list((data_dir / "backups").glob("*_orders.csv"))
    assert len(backups) == 1
    assert pd.read_csv(backups[0]).shape[0] == 5000


def test_remap_restores_schema_and_keeps_all_input_records(data_dir):
    generate_data.generate_orders()
    original = pd.read_csv(data_dir / "orders.csv")
    failure_injector.inject("rename_column")

    _apply("remap_columns", {"mapping": {"customer_id": "cust_id"}})

    restored = pd.read_csv(data_dir / "orders.csv")
    pd.testing.assert_frame_equal(restored, original)
    assert list(restored.columns) == EXPECTED_COLUMNS
    assert len(list((data_dir / "backups").glob("*_orders.csv"))) == 2


def test_quarantine_preserves_every_row_and_accounts_for_input(data_dir):
    generate_data.generate_orders()
    failure_injector.inject("duplicates")
    injected_input = pd.read_csv(data_dir / "orders.csv")

    _apply("quarantine_duplicates")

    kept = pd.read_csv(data_dir / "orders.csv")
    quarantined = pd.read_csv(data_dir / "quarantine_duplicates.csv")
    assert len(kept) + len(quarantined) == len(injected_input) == 5025
    assert len(quarantined) == 25
    assert kept["order_id"].is_unique
    combined = pd.concat([kept, quarantined], ignore_index=True)
    pd.testing.assert_frame_equal(
        combined.sort_values(list(combined.columns)).reset_index(drop=True),
        injected_input.sort_values(list(injected_input.columns)).reset_index(drop=True),
    )


def test_validation_accepts_row_count_at_five_percent_boundary(data_dir):
    generate_data.generate_orders()
    frame = pd.read_csv(data_dir / "orders.csv")
    extra = frame.tail(250).copy()
    extra["order_id"] = [f"EXTRA-{index:04d}" for index in range(len(extra))]
    at_upper_boundary = pd.concat([frame, extra], ignore_index=True)
    at_upper_boundary.to_csv(data_dir / "warehouse.csv", index=False)

    result = validator.validate()

    assert _value(result, "passed") is True
    assert _value(result, "row_count") == 5250
    assert _value(result, "duplicate_count") == 0
    assert _value(result, "null_customer_count") == 0
    assert _value(result, "types_ok") is True


def test_validation_rejects_bad_row_count_duplicates_nulls_and_types(data_dir):
    generate_data.generate_orders()
    frame = pd.read_csv(data_dir / "orders.csv")
    extra = frame.tail(251).copy()
    extra["order_id"] = [f"EXTRA-{index:04d}" for index in range(len(extra))]
    frame = pd.concat([frame, extra], ignore_index=True)
    frame.loc[0, "cust_id"] = pd.NA
    frame["quantity"] = frame["quantity"].astype(object)
    frame.loc[1, "quantity"] = "not-a-number"
    frame.loc[2, "order_id"] = frame.loc[3, "order_id"]
    frame.to_csv(data_dir / "warehouse.csv", index=False)

    result = validator.validate()

    assert _value(result, "passed") is False
    assert _value(result, "row_count") == 5251
    assert _value(result, "duplicate_count") == 1
    assert _value(result, "null_customer_count") == 1
    assert _value(result, "types_ok") is False


def test_recovery_rejects_path_escape(data_dir, tmp_path):
    outside_path = tmp_path / "outside.csv"
    with pytest.raises(ValueError, match="inside data/"):
        recovery_tools._atomic_csv(
            pd.DataFrame({"value": [1]}),
            outside_path,
        )

    assert not outside_path.exists()
