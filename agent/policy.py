"""Allowlist and recheck policy for proposed recovery actions."""

from collections.abc import Mapping
from dataclasses import dataclass
from numbers import Real
from pathlib import Path
from typing import Any

from database.db import DB_PATH
from database.ledger import get_failed_tools, is_tool_blocked


_ACTION_FIELDS = {"tool", "args", "reason"}
_PLAN_FIELDS = {
    "root_cause",
    "confidence",
    "actions",
    "skipped",
    "cited_incidents",
}
_REMAP_ARGS = {"mapping": {"customer_id": "cust_id"}}
_ALLOWED_ACTIONS = {
    "remap_columns": _REMAP_ARGS,
    "quarantine_duplicates": {},
    "rerun_pipeline": {},
}


class PolicyViolation(ValueError):
    """Raised when an action fails policy validation before execution."""


@dataclass(frozen=True)
class PolicyDecision:
    """Filtered actions and explicit reasons for actions that were skipped."""

    approved_actions: tuple[Any, ...]
    skipped: tuple[dict[str, Any], ...]
    rejected: bool = False
    reason: str | None = None


def _field(value: Any, name: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        return value.get(name, default)
    return getattr(value, name, default)


def _as_mapping(value: Any) -> Mapping[str, Any] | None:
    if isinstance(value, Mapping):
        return value
    if hasattr(value, "model_dump"):
        dumped = value.model_dump()
        return dumped if isinstance(dumped, Mapping) else None
    if hasattr(value, "dict"):
        dumped = value.dict()
        return dumped if isinstance(dumped, Mapping) else None
    if hasattr(value, "__dict__"):
        return vars(value)
    return None


def _plan_rejection_reason(plan: Any) -> str | None:
    plan_fields = _as_mapping(plan)
    if plan_fields is not None and set(plan_fields) - _PLAN_FIELDS:
        extras = ", ".join(sorted(set(plan_fields) - _PLAN_FIELDS))
        return f"Plan contains unsupported fields: {extras}"

    root_cause = _field(plan, "root_cause")
    if not isinstance(root_cause, str) or not root_cause.strip():
        return "Plan root_cause must be a non-empty string"

    confidence = _field(plan, "confidence")
    if isinstance(confidence, bool) or not isinstance(confidence, Real):
        return "Plan confidence must be a number from 0 to 1"
    if not 0 <= confidence <= 1:
        return "Plan confidence must be a number from 0 to 1"

    actions = _field(plan, "actions")
    if not isinstance(actions, (list, tuple)):
        return "Plan actions must be a list"

    skipped = _field(plan, "skipped", [])
    if not isinstance(skipped, (list, tuple)):
        return "Plan skipped must be a list"

    cited_incidents = _field(plan, "cited_incidents", [])
    if not isinstance(cited_incidents, (list, tuple)) or any(
        not isinstance(item, str) or not item.strip() for item in cited_incidents
    ):
        return "Plan cited_incidents must contain non-empty incident IDs"
    return None


def _action_rejection_reason(action: Any) -> str | None:
    action_fields = _as_mapping(action)
    if action_fields is None:
        return "Action must be a mapping or shared Action model"
    if set(action_fields) != _ACTION_FIELDS:
        missing = _ACTION_FIELDS - set(action_fields)
        extra = set(action_fields) - _ACTION_FIELDS
        details = []
        if missing:
            details.append(f"missing fields: {', '.join(sorted(missing))}")
        if extra:
            details.append(f"unsupported fields: {', '.join(sorted(extra))}")
        return f"Action has invalid fields ({'; '.join(details)})"

    tool = action_fields["tool"]
    if not isinstance(tool, str) or tool not in _ALLOWED_ACTIONS:
        return f"Unknown or disallowed tool: {tool!r}"

    args = action_fields["args"]
    if not isinstance(args, Mapping):
        return f"Arguments for {tool} must be a mapping"
    expected_args = _ALLOWED_ACTIONS[tool]
    if dict(args) != expected_args:
        return f"Arguments for {tool} do not exactly match the allowlisted shape"

    reason = action_fields["reason"]
    if not isinstance(reason, str) or not reason.strip():
        return "Action reason must be a non-empty string"
    return None


def _rejected_plan(plan: Any, reason: str) -> PolicyDecision:
    actions = _field(plan, "actions", [])
    if not isinstance(actions, (list, tuple)):
        actions = []
    skipped = tuple({"action": action, "reason": f"Plan rejected: {reason}"} for action in actions)
    return PolicyDecision((), skipped, rejected=True, reason=reason)


def _failure_type_error(failure_type: Any) -> str | None:
    if not isinstance(failure_type, str) or not failure_type.strip():
        return "failure_type must be a non-empty string"
    return None


def evaluate_plan(
    plan: Any,
    failure_type: str,
    db_path: str | Path = DB_PATH,
) -> PolicyDecision:
    """Filter unsafe and previously failed actions; preserve explicit skip reasons."""
    failure_type_error = _failure_type_error(failure_type)
    if failure_type_error is not None:
        return _rejected_plan(plan, failure_type_error)
    plan_error = _plan_rejection_reason(plan)
    if plan_error is not None:
        return _rejected_plan(plan, plan_error)

    failed_tools = get_failed_tools(failure_type, db_path)
    approved_actions = []
    skipped = []
    for action in _field(plan, "actions"):
        reason = _action_rejection_reason(action)
        if reason is None:
            tool = _field(action, "tool")
            if tool in failed_tools:
                reason = (
                    f"Tool {tool!r} previously failed for failure type "
                    f"{failure_type!r}"
                )
        if reason is None:
            approved_actions.append(action)
        else:
            skipped.append({"action": action, "reason": reason})

    return PolicyDecision(tuple(approved_actions), tuple(skipped))


def recheck_before_execution(
    action: Any,
    failure_type: str,
    db_path: str | Path = DB_PATH,
) -> None:
    """Revalidate an action and query the latest failure ledger before execution."""
    failure_type_error = _failure_type_error(failure_type)
    if failure_type_error is not None:
        raise PolicyViolation(failure_type_error)
    reason = _action_rejection_reason(action)
    if reason is not None:
        raise PolicyViolation(reason)

    tool = _field(action, "tool")
    if is_tool_blocked(failure_type, tool, db_path):
        raise PolicyViolation(
            f"Tool {tool!r} previously failed for failure type {failure_type!r}"
        )
