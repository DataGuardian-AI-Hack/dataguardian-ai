"""Mock-first Streamlit dashboard for the DataGuardian AI pipeline."""

import json
from typing import Any

import plotly.graph_objects as go
import streamlit as st


STAGES = (
    "extract_orders",
    "validate_schema",
    "transform_orders",
    "load_warehouse",
    "refresh_dashboard",
)

SCENARIOS = {
    "clean": "Clean run",
    "rename_column": "Rename column (cust_id -> customer_id)",
    "duplicates": "Duplicate order IDs",
}

_MOCK_RULE = (
    "Flag a likely rename when customer_id replaces cust_id and request human review."
)
_MOCK_RECALL = {
    "incident_id": "DEMO-INCIDENT-017",
    "failure_type": "schema_rename",
    "text": "A prior synthetic run found customer_id where cust_id was expected.",
    "outcome": "WORKED",
}


def _initialize_state() -> None:
    defaults = {
        "memory_enabled": True,
        "failure_scenario": "clean",
        "demo_run_count": 0,
        "pipeline_result": None,
        "approval": None,
        "approver_note": "",
        "mock_outcome": None,
        "rule_status": "PROPOSED",
        "demo_notice": None,
    }
    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value


def _result_for(scenario: str, run_number: int) -> dict[str, Any]:
    input_version = f"MOCK-INPUT-{run_number:03d}"
    stages = {stage: "NOT_RUN" for stage in STAGES}
    stages["extract_orders"] = "PASSED"

    if scenario == "clean":
        stages.update({stage: "PASSED" for stage in STAGES})
        return {
            "success": True,
            "stages": stages,
            "incident": None,
            "plan": None,
            "validation": {
                "passed": True,
                "row_count": 5000,
                "duplicate_count": 0,
                "null_customer_count": 0,
                "types_ok": True,
            },
            "input_version": input_version,
        }

    stages["validate_schema"] = "FAILED"
    if scenario == "rename_column":
        incident = {
            "id": f"DEMO-INCIDENT-{run_number:03d}",
            "failure_type": "schema_rename",
            "failed_step": "validate_schema",
            "error": "Customer column rename detected: expected 'cust_id', found 'customer_id'",
            "input_version": input_version,
        }
        plan = {
            "id": f"DEMO-PLAN-{run_number:03d}",
            "root_cause": "The input column cust_id was renamed to customer_id.",
            "confidence": 0.94,
            "actions": [
                {
                    "tool": "remap_columns",
                    "args": {"mapping": {"customer_id": "cust_id"}},
                    "reason": "Restore the pipeline's expected customer column.",
                }
            ],
            "skipped": [
                {
                    "action": {"tool": "quarantine_duplicates", "args": {}},
                    "reason": "This incident contains no duplicate order IDs.",
                }
            ],
        }
    else:
        incident = {
            "id": f"DEMO-INCIDENT-{run_number:03d}",
            "failure_type": "duplicate_order_ids",
            "failed_step": "validate_schema",
            "error": "Duplicate order IDs detected: found 25 duplicate rows",
            "input_version": input_version,
        }
        plan = {
            "id": f"DEMO-PLAN-{run_number:03d}",
            "root_cause": "The synthetic input includes 25 repeated order rows.",
            "confidence": 0.91,
            "actions": [
                {
                    "tool": "quarantine_duplicates",
                    "args": {},
                    "reason": "Preserve duplicate rows in quarantine.",
                }
            ],
            "skipped": [
                {
                    "action": {
                        "tool": "remap_columns",
                        "args": {"mapping": {"customer_id": "cust_id"}},
                    },
                    "reason": "The customer column schema is unchanged.",
                }
            ],
        }

    return {
        "success": False,
        "stages": stages,
        "incident": incident,
        "plan": plan,
        "validation": {
            "passed": False,
            "row_count": 5025 if scenario == "duplicates" else 5000,
            "duplicate_count": 25 if scenario == "duplicates" else 0,
            "null_customer_count": 0,
            "types_ok": True,
        },
        "input_version": input_version,
    }


def _approval_signature(result: dict[str, Any]) -> tuple[str, str, bool]:
    return (
        result["plan"]["id"],
        result["input_version"],
        bool(st.session_state["memory_enabled"]),
    )


def _memory_changed() -> None:
    st.session_state["approval"] = None
    st.session_state["mock_outcome"] = None
    st.session_state["demo_notice"] = (
        "Memory mode changed. Any prior demo approval was invalidated."
    )


def _run_demo() -> None:
    st.session_state["demo_run_count"] += 1
    st.session_state["pipeline_result"] = _result_for(
        st.session_state["failure_scenario"],
        st.session_state["demo_run_count"],
    )
    st.session_state["approval"] = None
    st.session_state["mock_outcome"] = None
    st.session_state["demo_notice"] = "Mock pipeline run completed."


def _reset_demo() -> None:
    st.session_state["pipeline_result"] = None
    st.session_state["approval"] = None
    st.session_state["approver_note"] = ""
    st.session_state["mock_outcome"] = None
    st.session_state["rule_status"] = "PROPOSED"
    st.session_state["demo_notice"] = (
        "Demo reset. No pipeline files or database records were changed."
    )


def _render_styles() -> None:
    st.markdown(
        """
        <style>
        .stApp {
            --primary-color: #27a995;
            background: #071d21;
            color: #e6f4f1;
        }
        [data-testid="stSidebar"] { background: #0b292e; }
        [data-testid="stHeader"] { background: rgba(7, 29, 33, 0.92); }
        h1, h2, h3 { color: #dcf4ee !important; }
        .mock-banner {
            background: #163d42; border: 1px solid #42c8b5;
            border-radius: 10px; padding: 12px 16px; margin-bottom: 16px;
            color: #c9fff4; font-weight: 650;
        }
        .stage-card {
            border: 1px solid #24545a; border-radius: 10px;
            padding: 12px 8px; min-height: 76px; text-align: center;
            background: #0d2b30;
        }
        .stage-name { color: #d7ece8; font-size: 0.72rem; }
        .stage-status { font-weight: 700; margin-top: 6px; }
        .passed { color: #60d9ae; }
        .failed { color: #ff887b; }
        .not-run { color: #a7bec0; }
        .mock-card {
            background: #0d2b30; border: 1px solid #24545a;
            border-radius: 10px; padding: 16px; margin: 8px 0;
        }
        div.stButton > button {
            border-radius: 8px; border: 1px solid #27a995;
        }
        div.stButton > button[kind="primary"] {
            background: #147d71;
            color: #ffffff;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def _render_stage_strip(stages: dict[str, str]) -> None:
    columns = st.columns(len(STAGES))
    for column, stage in zip(columns, STAGES):
        status = stages.get(stage, "NOT_RUN")
        status_class = status.lower().replace("_", "-")
        column.markdown(
            f"""
            <div class="stage-card">
              <div class="stage-name">{stage.replace("_", " ")}</div>
              <div class="stage-status {status_class}">{status.replace("_", " ")}</div>
            </div>
            """,
            unsafe_allow_html=True,
        )


def _render_incident(incident: dict[str, Any]) -> None:
    st.subheader("Incident card · mock")
    st.error(incident["error"])
    details = st.columns(4)
    details[0].caption(f"Type: `{incident['failure_type']}`")
    details[1].caption(f"Failed step: `{incident['failed_step']}`")
    details[2].caption(f"Incident: `{incident['id']}`")
    details[3].caption(f"Input version: `{incident['input_version']}`")


def _render_plan(result: dict[str, Any]) -> None:
    plan = result["plan"]
    st.subheader("Recovery plan · mock")
    st.write(f"**Root cause:** {plan['root_cause']}")
    st.metric("Confidence", f"{plan['confidence']:.0%}")
    st.caption(
        f"Plan `{plan['id']}` is bound to input `{result['input_version']}`."
    )

    approved_actions, skipped_actions = st.tabs(
        ["Proposed actions", "Skipped actions"]
    )
    with approved_actions:
        if plan["actions"]:
            for action in plan["actions"]:
                st.markdown(f"**{action['tool']}** — {action['reason']}")
                st.code(json.dumps(action["args"], indent=2), language="json")
        else:
            st.info("No actions proposed.")
    with skipped_actions:
        if plan["skipped"]:
            for item in plan["skipped"]:
                st.warning(
                    f"{item['action'].get('tool', 'Action')}: {item['reason']}"
                )
        else:
            st.info("No actions were skipped.")

    st.text_area(
        "Approver note",
        key="approver_note",
        placeholder="Optional note for this exact mock plan",
    )
    approval = st.session_state.get("approval")
    signature = _approval_signature(result)
    if approval and approval["signature"] == signature:
        st.success(f"Plan {approval['decision'].lower()} for this input and memory mode.")
    else:
        st.info("This plan has no current approval.")

    approve_col, reject_col = st.columns(2)
    with approve_col:
        if st.button("Approve exact plan", key="approve_plan"):
            st.session_state["approval"] = {
                "decision": "APPROVED",
                "signature": signature,
                "note": st.session_state.get("approver_note", ""),
            }
            st.session_state["mock_outcome"] = None
            st.rerun()
    with reject_col:
        if st.button("Reject plan", key="reject_plan"):
            st.session_state["approval"] = {
                "decision": "REJECTED",
                "signature": signature,
                "note": st.session_state.get("approver_note", ""),
            }
            st.session_state["mock_outcome"] = None
            st.rerun()

    current_approval = st.session_state.get("approval")
    if (
        current_approval
        and current_approval["decision"] == "APPROVED"
        and current_approval["signature"] == signature
        and st.session_state.get("mock_outcome") is None
    ):
        if st.button("Simulate approved recovery · mock only", key="simulate_recovery"):
            st.session_state["mock_outcome"] = {
                "status": "WORKED",
                "approver_note": current_approval["note"],
                "attempted_actions": plan["actions"],
                "validation": {
                    "passed": True,
                    "row_count": 5000,
                    "duplicate_count": 0,
                    "null_customer_count": 0,
                    "types_ok": True,
                },
            }
            st.rerun()


def _render_validation(result: dict[str, Any] | None) -> None:
    st.subheader("Validation")
    if result is None:
        st.info("Run the mock pipeline to see validation results.")
        return
    validation = result.get("validation")
    outcome = st.session_state.get("mock_outcome")
    if outcome is not None:
        validation = outcome["validation"]
    if validation is None:
        st.info("No validation result available.")
        return
    metrics = st.columns(5)
    metrics[0].metric("Passed", "Yes" if validation["passed"] else "No")
    metrics[1].metric("Rows", validation["row_count"])
    metrics[2].metric("Duplicates", validation["duplicate_count"])
    metrics[3].metric("Null customer IDs", validation["null_customer_count"])
    metrics[4].metric("Types", "OK" if validation["types_ok"] else "Invalid")
    if outcome is not None:
        st.success(
            "Mock outcome: WORKED. This simulation changed session state only; "
            "no pipeline files were edited."
        )


def _render_recovery_chart() -> None:
    st.subheader("Recovery time")
    st.caption(
        "Measured recovery data is not connected in mock mode; no timings are fabricated."
    )
    st.caption("No measured recovery runs yet.")
    figure = go.Figure()
    figure.add_annotation(
        text="No measured recovery runs yet",
        x=0.5,
        y=0.5,
        xref="paper",
        yref="paper",
        showarrow=False,
        font={"color": "#b6d2cf", "size": 15},
    )
    figure.update_layout(
        height=260,
        margin={"l": 18, "r": 18, "t": 18, "b": 18},
        paper_bgcolor="#0d2b30",
        plot_bgcolor="#0d2b30",
        font={"color": "#d7ece8"},
        xaxis={"visible": False},
        yaxis={"visible": False},
    )
    st.plotly_chart(figure, width="stretch", key="recovery_chart")


def _render_rule_controls() -> None:
    st.subheader("Prevention rule · mock")
    st.markdown(
        f'<div class="mock-card">{_MOCK_RULE}</div>',
        unsafe_allow_html=True,
    )
    st.caption("Advisory only. Accepting this mock rule never applies a fix.")
    status = st.session_state["rule_status"]
    st.write(f"Rule status: **{status}**")
    if status == "PROPOSED":
        accept_col, dismiss_col = st.columns(2)
        with accept_col:
            if st.button("Accept mock rule", key="accept_rule"):
                st.session_state["rule_status"] = "ACCEPTED"
                st.rerun()
        with dismiss_col:
            if st.button("Dismiss mock rule", key="dismiss_rule"):
                st.session_state["rule_status"] = "DISMISSED"
                st.rerun()


def _model_data(value: Any) -> dict[str, Any]:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    return dict(value)


def _set_live_memory() -> None:
    from agent.orchestrator import set_memory_enabled

    set_memory_enabled(bool(st.session_state["memory_enabled"]))


def _run_live_pipeline() -> None:
    from agent import orchestrator
    from pipeline.failure_injector import inject
    from pipeline.validator import validate

    try:
        inject("reset")
        scenario = st.session_state["failure_scenario"]
        if scenario != "clean":
            inject(scenario)
        orchestrator.set_memory_enabled(bool(st.session_state["memory_enabled"]))
        pipeline_result = orchestrator.run()
        result = _model_data(pipeline_result)
        result["validation"] = _model_data(validate())
        result["diagnosis"] = None
        if pipeline_result.incident is not None:
            diagnosis = orchestrator.diagnose(
                pipeline_result.incident,
                memory_enabled=bool(st.session_state["memory_enabled"]),
            )
            result["diagnosis"] = _model_data(diagnosis)
        st.session_state["live_result"] = result
        st.session_state["live_recovery"] = None
        st.session_state["demo_notice"] = "Live synthetic pipeline run completed."
    except Exception as error:
        st.session_state["demo_notice"] = (
            f"Live run failed ({type(error).__name__}); check the local application logs."
        )


def _approve_live_plan() -> None:
    from agent.orchestrator import approve

    result = st.session_state.get("live_result")
    if not result or not result.get("diagnosis"):
        return
    try:
        recovery = approve(
            result["diagnosis"]["plan_id"],
            st.session_state.get("approver_note", ""),
        )
        st.session_state["live_recovery"] = _model_data(recovery)
        st.session_state["demo_notice"] = "Approved plan executed and validation completed."
    except Exception as error:
        st.session_state["demo_notice"] = (
            f"Approval was not executed ({type(error).__name__}); diagnose the current input again."
        )


def _reject_live_plan() -> None:
    from agent.orchestrator import reject

    result = st.session_state.get("live_result")
    if not result or not result.get("diagnosis"):
        return
    try:
        reject(
            result["diagnosis"]["plan_id"],
            st.session_state.get("approver_note", ""),
        )
        st.session_state["live_recovery"] = {"rejected": True}
        st.session_state["demo_notice"] = "Plan rejected; no recovery action was run."
    except Exception as error:
        st.session_state["demo_notice"] = f"Rejection was not recorded ({type(error).__name__})."


def _render_live() -> None:
    from agent import orchestrator
    from database.db import DEFAULT_DB_PATH, connect

    st.caption("Live mode operates only on synthetic files under data/ and the local SQLite ledger.")
    with st.sidebar:
        st.toggle(
            "Memory enabled",
            key="memory_enabled",
            help="When off, the orchestrator makes no Hindsight calls.",
            on_change=_set_live_memory,
        )
        st.selectbox(
            "Failure scenario",
            options=list(SCENARIOS),
            format_func=lambda value: SCENARIOS[value],
            key="failure_scenario",
        )
        st.button("Run live pipeline", key="run_live", type="primary", on_click=_run_live_pipeline)

    result = st.session_state.get("live_result")
    if result is None:
        st.info("Choose a scenario and run the synthetic pipeline.")
        return

    st.subheader("Pipeline stages")
    _render_stage_strip(result["stages"])
    left, right = st.columns([1.2, 1])
    with left:
        incident = result.get("incident")
        diagnosis = result.get("diagnosis")
        if incident:
            _render_incident(incident)
            if st.session_state["memory_enabled"] and diagnosis:
                st.subheader("Recalled incidents")
                for record in diagnosis["recalled_records"]:
                    st.info(
                        f"`{record['incident_id']}` · {record['failure_type']} · "
                        f"{record['outcome']}\n\n{record['text']}"
                    )
                for notice in diagnosis["notices"]:
                    st.caption(notice)
            elif not st.session_state["memory_enabled"]:
                st.info("Memory OFF: no Hindsight recall or retention was requested.")
            if diagnosis:
                plan = diagnosis["plan"]
                st.subheader("Recovery plan")
                st.write(f"**Root cause:** {plan['root_cause']}")
                st.metric("Confidence", f"{plan['confidence']:.0%}")
                st.caption(f"Plan `{diagnosis['plan_id']}` is bound to this input version.")
                for action in plan["actions"]:
                    st.markdown(f"**{action['tool']}** · {action['reason']}")
                    st.code(json.dumps(action["args"], indent=2), language="json")
                for skipped in plan["skipped"]:
                    st.warning(f"{skipped['action']['tool']}: {skipped['reason']}")
                st.text_area("Approver note", key="approver_note")
                recovery = st.session_state.get("live_recovery")
                if recovery is None:
                    approve_col, reject_col = st.columns(2)
                    with approve_col:
                        if st.button("Execute approved plan", key="approve_live"):
                            _approve_live_plan()
                            st.rerun()
                    with reject_col:
                        if st.button("Reject plan", key="reject_live"):
                            _reject_live_plan()
                            st.rerun()
                elif recovery.get("rejected"):
                    st.info("This plan was rejected; it cannot be executed.")
                else:
                    st.success(f"Recovery outcome: {recovery['outcome']['status']}")
                    for notice in recovery["notices"]:
                        st.caption(notice)
        else:
            st.success("Live pipeline completed without an incident.")

    with right:
        recovery = st.session_state.get("live_recovery")
        validation = (
            recovery["validation"]
            if recovery and not recovery.get("rejected")
            else result["validation"]
        )
        st.subheader("Validation")
        metrics = st.columns(5)
        metrics[0].metric("Passed", "Yes" if validation["passed"] else "No")
        metrics[1].metric("Rows", validation["row_count"])
        metrics[2].metric("Duplicates", validation["duplicate_count"])
        metrics[3].metric("Null customer IDs", validation["null_customer_count"])
        metrics[4].metric("Types", "OK" if validation["types_ok"] else "Invalid")

        st.subheader("Recent recovery time")
        connection = connect(DEFAULT_DB_PATH)
        try:
            rows = connection.execute(
                "SELECT recorded_at, seconds_to_recover FROM outcomes ORDER BY recorded_at DESC LIMIT 20"
            ).fetchall()
        finally:
            connection.close()
        if rows:
            figure = go.Figure(
                go.Scatter(
                    x=[row["recorded_at"] for row in reversed(rows)],
                    y=[row["seconds_to_recover"] for row in reversed(rows)],
                    mode="lines+markers",
                )
            )
            figure.update_layout(
                height=260,
                margin={"l": 18, "r": 18, "t": 18, "b": 18},
                yaxis_title="Seconds",
            )
            st.plotly_chart(figure, width="stretch", key="live_recovery_chart")
        else:
            st.caption("No completed recovery outcomes recorded yet.")

    if incident:
        st.subheader("Prevention rules")
        failure_type = incident["failure_type"]
        if st.button("Propose advisory rule", key="propose_live_rule"):
            rule_id = orchestrator.propose_rule(
                failure_type, bool(st.session_state["memory_enabled"])
            )
            st.session_state["demo_notice"] = (
                f"Advisory rule proposed: {rule_id}"
                if rule_id
                else "No rule proposal is available yet."
            )
            st.rerun()
        for rule in orchestrator.prevention_rules("proposed"):
            if rule["failure_type"] == failure_type:
                st.write(rule["rule_text"])
                if st.button("Accept rule", key=f"accept_{rule['rule_id']}"):
                    orchestrator.accept_rule(rule["rule_id"])
                    st.rerun()
        for rule in orchestrator.prevention_rules("accepted"):
            if rule["failure_type"] == failure_type:
                st.caption(f"Accepted advisory: {rule['rule_text']}")


def render() -> None:
    """Render a clearly labeled, self-contained mock dashboard."""
    st.set_page_config(
        page_title="DataGuardian AI · Demo",
        layout="wide",
    )
    _initialize_state()
    _render_styles()

    mode = st.radio("Workflow", ("Mock demo", "Live pipeline"), horizontal=True)
    if mode == "Live pipeline":
        st.title("DataGuardian AI")
        _render_live()
        return

    st.title("DataGuardian AI")
    st.markdown(
        '<div class="mock-banner">MOCK DEMO — no orchestrator, database, AI, '
        "Hindsight, Band, or pipeline files are connected.</div>",
        unsafe_allow_html=True,
    )
    st.caption("Synthetic UI state only. Use explicit approval controls to explore the workflow.")

    with st.sidebar:
        st.header("Demo controls")
        st.toggle(
            "Memory enabled",
            key="memory_enabled",
            help="Mock display toggle only; it does not call Hindsight.",
            on_change=_memory_changed,
        )
        st.selectbox(
            "Failure scenario",
            options=list(SCENARIOS),
            format_func=lambda value: SCENARIOS[value],
            key="failure_scenario",
        )
        st.button(
            "Run mock pipeline",
            key="run_demo",
            type="primary",
            on_click=_run_demo,
            width="stretch",
        )
        st.button(
            "Reset demo",
            key="reset_demo",
            on_click=_reset_demo,
            width="stretch",
        )
        st.caption("Controls update mock session state; they do not execute recovery tools.")

    notice = st.session_state.get("demo_notice")
    if notice:
        st.info(notice)

    result = st.session_state.get("pipeline_result")
    st.subheader("Pipeline stages")
    _render_stage_strip(
        result["stages"] if result else {stage: "NOT_RUN" for stage in STAGES}
    )

    left, right = st.columns([1.2, 1])
    with left:
        if result and result["incident"]:
            _render_incident(result["incident"])
            if st.session_state["memory_enabled"]:
                st.subheader("Recalled incident · mock")
                st.info(
                    f"`{_MOCK_RECALL['incident_id']}` — {_MOCK_RECALL['text']} "
                    f"Outcome: **{_MOCK_RECALL['outcome']}**"
                )
            else:
                st.info("Memory OFF: no mock recall is shown.")
            _render_plan(result)
        elif result:
            st.success("Clean mock run completed; no incident was created.")
        else:
            st.info("Select a scenario and run the mock pipeline.")
    with right:
        _render_validation(result)
        _render_recovery_chart()

    st.divider()
    _render_rule_controls()


if __name__ == "__main__":
    render()
