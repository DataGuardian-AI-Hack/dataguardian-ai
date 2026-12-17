"""Memory-gated prevention proposals that remain advisory until accepted."""

from collections.abc import Callable
from pathlib import Path
import re
import unicodedata
from typing import Any

from database.db import DEFAULT_DB_PATH
from database import ledger


Reflect = Callable[[str], str]
INCIDENT_THRESHOLD = 3
MAX_RULE_LENGTH = 500
_DETECTION_CUES = ("flag", "detect", "warn", "alert", "notify", "review", "identify")
_AUTOMATION_CLAIM = re.compile(
    r"\b(?:auto[\s-]*apply(?:ing|ies)?|automatically\s+(?:apply(?:ing|ies)?|execute|run|fix|remediate)|execute\s+automatically|without\s+(?:approval|review))\b",
    re.IGNORECASE,
)


def validate_rule_text(proposal: Any) -> str:
    """Require a short, passive detection rule; prevention never runs fixes."""
    if not isinstance(proposal, str):
        raise TypeError("Reflected prevention rule must be text")
    rule_text = " ".join(proposal.split())
    if not rule_text:
        raise ValueError("Reflected prevention rule cannot be empty")
    if len(rule_text) > MAX_RULE_LENGTH:
        raise ValueError(f"Reflected prevention rule cannot exceed {MAX_RULE_LENGTH} characters")
    if any(unicodedata.category(character) == "Cc" for character in rule_text):
        raise ValueError("Prevention rule cannot contain control characters")
    if not any(re.search(rf"\b{re.escape(cue)}\b", rule_text, re.IGNORECASE) for cue in _DETECTION_CUES):
        raise ValueError("Prevention rule must describe flagging, detection, warning, or review")
    if _AUTOMATION_CLAIM.search(rule_text):
        raise ValueError("Prevention rules may flag issues but must not auto-apply fixes")
    return rule_text


class PreventionService:
    """Use a reflection callback and the local ledger for proposal/acceptance state."""

    def __init__(
        self, reflect_callback: Reflect, db_path: str | Path = DEFAULT_DB_PATH
    ) -> None:
        if not callable(reflect_callback):
            raise TypeError("reflect_callback must be callable")
        self._reflect_callback = reflect_callback
        self._db_path = db_path

    def propose_rule(self, failure_type: str, memory_enabled: bool) -> str | None:
        if not isinstance(memory_enabled, bool):
            raise TypeError("memory_enabled must be a bool")
        if not memory_enabled:
            return None
        if not isinstance(failure_type, str) or not failure_type.strip():
            raise ValueError("failure_type must be a non-empty string")
        count = ledger.count_distinct_incidents(failure_type, self._db_path)
        if count < INCIDENT_THRESHOLD:
            return None
        bucket = count // INCIDENT_THRESHOLD
        claimed, existing_id = ledger.claim_reflection_request(
            failure_type, bucket, count, self._db_path
        )
        if not claimed:
            return existing_id
        try:
            rule_text = validate_rule_text(self._reflect_callback(failure_type))
            return ledger.complete_reflection_request(
                failure_type, bucket, rule_text, self._db_path
            )
        except Exception as error:
            ledger.fail_reflection_request(
                failure_type, bucket, f"{type(error).__name__}: {error}", self._db_path
            )
            raise

    def accept_rule(self, rule_id: str) -> None:
        ledger.accept_rule(rule_id, self._db_path)

    def dismiss_rule(self, rule_id: str) -> None:
        ledger.dismiss_rule(rule_id, self._db_path)

    def accepted_rules(self, failure_type: str | None = None) -> list[dict[str, Any]]:
        return ledger.list_accepted_rules(failure_type, self._db_path)

    def proposed_rules(self, failure_type: str | None = None) -> list[dict[str, Any]]:
        return ledger.list_proposed_rules(failure_type, self._db_path)


def propose_rule(
    failure_type: str,
    memory_enabled: bool,
    repository: Any,
    reflect: Reflect,
) -> str | None:
    """Propose through the core Ledger interface for orchestrator compatibility."""
    if not memory_enabled:
        return None
    if repository.count_incidents(failure_type) < INCIDENT_THRESHOLD:
        return None
    existing = repository.find_rule(failure_type)
    if existing is not None:
        return str(existing["rule_id"])
    try:
        suggestion = validate_rule_text(reflect(failure_type))
    except Exception:
        return None
    return repository.save_rule_proposal(failure_type, suggestion)


def accept_rule(rule_id: str, repository: Any) -> None:
    """Accept a proposed rule; acceptance never dispatches recovery actions."""
    if not repository.accept_rule(rule_id):
        rule = repository.get_rule(rule_id)
        if rule is None:
            raise ValueError(f"Unknown prevention rule ID: {rule_id}")
        if str(rule["status"]).lower() != "accepted":
            raise ValueError(f"Prevention rule {rule_id} cannot be accepted")


def get_rule(rule_id: str, repository: Any) -> dict[str, object] | None:
    return repository.get_rule(rule_id)


def list_rules(
    repository: Any, status: str | None = None
) -> list[dict[str, object]]:
    return repository.list_rules(status)


def get_accepted_rules(
    failure_type: str | None = None,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> list[dict[str, Any]]:
    """Read accepted advisory rules without initializing any AI client."""
    return ledger.list_accepted_rules(failure_type, db_path)