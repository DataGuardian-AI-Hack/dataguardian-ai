"""Memory-gated prevention-rule proposals and acceptance controls."""

from collections.abc import Callable
from pathlib import Path
import re
import unicodedata
from typing import Any

from database.db import DB_PATH
from database import ledger


INCIDENT_THRESHOLD = 3
MAX_RULE_LENGTH = 500
_DETECTION_CUES = ("flag", "detect", "warn", "alert", "notify", "review", "identify")
_AUTOMATION_CLAIM = re.compile(
    r"\b(?:auto[\s-]*apply(?:ing|ies)?|"
    r"automatically\s+(?:apply(?:ing|ies)?|execute|run|fix|remediate)|"
    r"execute\s+automatically|without\s+(?:approval|review))\b",
    re.IGNORECASE,
)


def validate_rule_text(proposal: Any) -> str:
    """Validate a short, passive detection rule; prevention never runs fixes."""
    if not isinstance(proposal, str):
        raise TypeError("Reflected prevention rule must be text")
    rule_text = " ".join(proposal.split())
    if not rule_text:
        raise ValueError("Reflected prevention rule cannot be empty")
    if len(rule_text) > MAX_RULE_LENGTH:
        raise ValueError(
            f"Reflected prevention rule cannot exceed {MAX_RULE_LENGTH} characters"
        )
    if any(unicodedata.category(character) == "Cc" for character in rule_text):
        raise ValueError("Reflected prevention rule cannot contain control characters")
    if not any(
        re.search(rf"\b{re.escape(cue)}\b", rule_text, re.IGNORECASE)
        for cue in _DETECTION_CUES
    ):
        raise ValueError(
            "Prevention rule must describe flagging, detection, warning, or review"
        )
    if _AUTOMATION_CLAIM.search(rule_text):
        raise ValueError("Prevention rules may flag issues but must not auto-apply fixes")
    return rule_text


class PreventionService:
    """Use an injected reflection callback and the local SQLite safety ledger."""

    def __init__(
        self,
        reflect_callback: Callable[[str], str],
        db_path: str | Path = DB_PATH,
    ) -> None:
        if not callable(reflect_callback):
            raise TypeError("reflect_callback must be callable")
        self._reflect_callback = reflect_callback
        self._db_path = db_path

    def propose_rule(self, failure_type: str, memory_enabled: bool) -> str | None:
        """Reflect once per three-incident cohort, only when memory is enabled."""
        if not isinstance(memory_enabled, bool):
            raise TypeError("memory_enabled must be a bool")
        if not memory_enabled:
            return None
        if not isinstance(failure_type, str) or not failure_type.strip():
            raise ValueError("failure_type must be a non-empty string")

        incident_count = ledger.count_distinct_incidents(failure_type, self._db_path)
        if incident_count < INCIDENT_THRESHOLD:
            return None

        threshold_bucket = incident_count // INCIDENT_THRESHOLD
        claimed, existing_rule_id = ledger.claim_reflection_request(
            failure_type,
            threshold_bucket,
            incident_count,
            self._db_path,
        )
        if not claimed:
            return existing_rule_id

        try:
            rule_text = validate_rule_text(self._reflect_callback(failure_type))
            return ledger.complete_reflection_request(
                failure_type,
                threshold_bucket,
                rule_text,
                self._db_path,
            )
        except Exception as exc:
            ledger.fail_reflection_request(
                failure_type,
                threshold_bucket,
                f"{type(exc).__name__}: {exc}",
                self._db_path,
            )
            raise

    def accept_rule(self, rule_id: str) -> None:
        """Persist the user's explicit acceptance of a proposed rule."""
        ledger.accept_rule(rule_id, self._db_path)

    def dismiss_rule(self, rule_id: str) -> None:
        """Persist the user's dismissal of a proposed rule."""
        ledger.dismiss_rule(rule_id, self._db_path)

    def accepted_rules(
        self, failure_type: str | None = None
    ) -> list[dict[str, Any]]:
        """Expose accepted, advisory rules to pipeline/UI callers."""
        return ledger.list_accepted_rules(failure_type, self._db_path)

    def proposed_rules(
        self, failure_type: str | None = None
    ) -> list[dict[str, Any]]:
        """List proposals still awaiting an explicit user decision."""
        return ledger.list_proposed_rules(failure_type, self._db_path)


def get_accepted_rules(
    failure_type: str | None = None,
    db_path: str | Path = DB_PATH,
) -> list[dict[str, Any]]:
    """Read accepted prevention rules without constructing an AI client."""
    return ledger.list_accepted_rules(failure_type, db_path)
