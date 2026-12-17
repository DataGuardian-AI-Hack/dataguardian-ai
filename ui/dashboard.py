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


def render() -> None:
    """Render a clearly labeled, self-contained mock dashboard."""
    st.set_page_config(
        page_title="DataGuardian AI · Demo",
        layout="wide",
    )
    _initialize_state()
    _render_styles()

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
