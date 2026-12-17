from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest


APP_PATH = Path(__file__).resolve().parents[1] / "ui" / "dashboard.py"


def test_dashboard_renders_mock_state_and_required_controls():
    app = AppTest.from_file(str(APP_PATH)).run()

    assert not app.exception
    rendered = "\n".join(element.value for element in app.markdown)
    assert "MOCK DEMO" in rendered
    assert "extract orders" in rendered
    assert "refresh dashboard" in rendered
    assert any("No measured recovery runs yet" in item.value for item in app.caption)
    assert any(toggle.label == "Memory enabled" for toggle in app.toggle)
    assert any(button.label == "Run mock pipeline" for button in app.button)
    assert any(button.label == "Approve exact plan" for button in app.button) is False


def test_dashboard_failure_flow_has_plan_approval_and_mock_validation():
    app = AppTest.from_file(str(APP_PATH)).run()
    app.selectbox(key="failure_scenario").select("rename_column").run()
    app.button(key="run_demo").click().run()

    assert not app.exception
    assert any("Customer column rename detected" in item.value for item in app.error)
    assert any("schema_rename" in item.value for item in app.caption)
    assert any(button.label == "Approve exact plan" for button in app.button)
    assert any(button.label == "Reject plan" for button in app.button)
    assert any(tab.label == "Skipped actions" for tab in app.tabs)
    metrics = {item.label: item.value for item in app.metric}
    assert metrics["Passed"] == "No"
    assert metrics["Rows"] == "5000"
    assert metrics["Duplicates"] == "0"
    assert metrics["Null customer IDs"] == "0"
    assert metrics["Types"] == "OK"
    assert any(
        item.value == "Recalled incident · mock" for item in app.subheader
    )


def test_dashboard_memory_off_hides_recall_but_keeps_validation_visible():
    app = AppTest.from_file(str(APP_PATH)).run()
    app.selectbox(key="failure_scenario").select("rename_column").run()
    app.button(key="run_demo").click().run()
    app.toggle(key="memory_enabled").set_value(False).run()

    assert not app.exception
    assert not any(
        item.value == "Recalled incident · mock" for item in app.subheader
    )
    assert any("Memory OFF: no mock recall is shown." in item.value for item in app.info)
    assert any(item.label == "Rows" and item.value == "5000" for item in app.metric)


def test_dashboard_approval_is_invalidated_by_memory_toggle():
    app = AppTest.from_file(str(APP_PATH)).run()
    app.selectbox(key="failure_scenario").select("duplicates").run()
    app.button(key="run_demo").click().run()
    app.button(key="approve_plan").click().run()

    assert any("approved for this input" in success.value for success in app.success)

    app.toggle(key="memory_enabled").set_value(False).run()

    assert not app.exception
    assert any("approval was invalidated" in info.value for info in app.info)
    assert any("Memory OFF" in info.value for info in app.info)


def test_dashboard_mock_recovery_does_not_claim_to_edit_pipeline_files():
    app = AppTest.from_file(str(APP_PATH)).run()
    app.selectbox(key="failure_scenario").select("rename_column").run()
    app.button(key="run_demo").click().run()
    app.button(key="approve_plan").click().run()
    app.button(key="simulate_recovery").click().run()

    assert not app.exception
    assert any(
        "no pipeline files were edited" in success.value
        for success in app.success
    )


def test_rejecting_plan_never_offers_or_records_recovery_execution():
    app = AppTest.from_file(str(APP_PATH)).run()
    app.selectbox(key="failure_scenario").select("rename_column").run()
    app.button(key="run_demo").click().run()
    app.button(key="reject_plan").click().run()

    assert app.session_state["approval"]["decision"] == "REJECTED"
    assert app.session_state["mock_outcome"] is None
    assert not any(button.key == "simulate_recovery" for button in app.button)


def test_repeated_reruns_after_mock_recovery_do_not_repeat_the_outcome():
    app = AppTest.from_file(str(APP_PATH)).run()
    app.selectbox(key="failure_scenario").select("rename_column").run()
    app.button(key="run_demo").click().run()
    app.button(key="approve_plan").click().run()
    app.button(key="simulate_recovery").click().run()

    outcome = app.session_state["mock_outcome"]
    assert outcome is not None
    assert len(outcome["attempted_actions"]) == 1

    app.run()

    assert app.session_state["mock_outcome"] == outcome
    assert not any(button.key == "simulate_recovery" for button in app.button)


def test_mock_dashboard_does_not_claim_measured_recovery_or_live_band_usage():
    app = AppTest.from_file(str(APP_PATH)).run()
    rendered = "\n".join(element.value for element in app.markdown)

    assert "MOCK DEMO" in rendered
    assert "Band, or pipeline files are connected." in rendered
    assert any(
        "no timings are fabricated" in item.value.lower()
        for item in app.caption
    )
    assert any("No measured recovery runs yet." in item.value for item in app.caption)
    assert not any("Recovery time" == item.label for item in app.metric)


def test_live_dashboard_runs_approved_pipeline_recovery_in_temporary_storage(
    tmp_path, monkeypatch
):
    from agent.orchestrator import Orchestrator, configure_orchestrator
    from database.ledger import Ledger
    from pipeline import failure_injector, generate_data, pipeline, recovery_tools, validator
    from schemas import Action, Plan

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    orders_file = data_dir / "orders.csv"
    for module in (generate_data, failure_injector, pipeline, recovery_tools, validator):
        monkeypatch.setattr(module, "DATA_DIR", data_dir)
        monkeypatch.setattr(module, "ORDERS_FILE", orders_file)

    calls = {"recall": 0, "retain": 0}

    def make_plan(_incident, _memories):
        return Plan(
            root_cause="The synthetic input uses the previous customer column name.",
            confidence=0.9,
            actions=[
                Action(
                    tool="remap_columns",
                    args={"mapping": {"customer_id": "cust_id"}},
                    reason="Restore the pipeline's expected customer column.",
                )
            ],
            skipped=[],
            cited_incidents=[],
        )

    def memory_must_not_run(*_args):
        raise AssertionError("memory must remain disabled in this live UI test")

    agent = Orchestrator(
        ledger=Ledger(tmp_path / "ledger.sqlite"),
        run_pipeline=pipeline.run_pipeline,
        apply_action=recovery_tools.apply_action,
        validate=validator.validate,
        make_plan=make_plan,
        recall=lambda incident: calls.__setitem__("recall", calls["recall"] + 1)
        or memory_must_not_run(incident),
        retain=lambda *args: calls.__setitem__("retain", calls["retain"] + 1)
        or memory_must_not_run(*args),
        input_version=lambda: "live-ui-test-input",
        memory_mode=lambda: False,
    )
    configure_orchestrator(agent)
    try:
        app = AppTest.from_file(str(APP_PATH)).run()
        app.radio[0].set_value("Live pipeline").run()
        app.toggle(key="memory_enabled").set_value(False).run()
        app.selectbox(key="failure_scenario").select("rename_column").run()
        app.button(key="run_live").click().run()

        assert not app.exception
        assert any("Customer column rename detected" in item.value for item in app.error)
        assert any(button.key == "approve_live" for button in app.button)

        app.button(key="approve_live").click().run()

        assert not app.exception
        assert any("Recovery outcome: WORKED" in item.value for item in app.success)
        assert any(item.label == "Passed" and item.value == "Yes" for item in app.metric)
        assert list(pd.read_csv(orders_file).columns)[1] == "cust_id"
        assert calls == {"recall": 0, "retain": 0}
    finally:
        configure_orchestrator(None)
