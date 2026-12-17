from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from config import load_config
from schemas import Action, Incident, Plan


def test_shared_contracts_construct_and_validate() -> None:
    incident = Incident(
        failure_type="schema_mismatch",
        failed_step="validate_schema",
        error="Missing customer_id column",
        input_version="test-version-1",
    )
    action = Action(
        tool="remap_columns",
        args={"mapping": {"customer_id": "cust_id"}},
        reason="Restore the expected customer identifier column",
    )
    plan = Plan(
        root_cause="The input column uses the previous name",
        confidence=0.9,
        actions=[action],
        skipped=[],
        cited_incidents=[],
    )

    assert incident.timestamp.tzinfo == timezone.utc
    assert plan.actions[0].tool == "remap_columns"


def test_incident_rejects_naive_timestamps() -> None:
    with pytest.raises(ValidationError):
        Incident(
            timestamp=datetime(2026, 12, 17),
            failure_type="schema_mismatch",
            failed_step="validate_schema",
            error="Missing customer_id column",
            input_version="test-version-1",
        )


def test_config_loads_optional_environment_values(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("config.load_dotenv", lambda: None)
    monkeypatch.setenv("GROQ_MODEL", "test-model")
    monkeypatch.delenv("GROQ_API_KEY", raising=False)

    settings = load_config()

    assert settings.groq_model == "test-model"
    assert settings.groq_api_key is None