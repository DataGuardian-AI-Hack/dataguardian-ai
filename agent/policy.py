"""Allowlist and recheck policy for proposed recovery actions."""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from database.db import DEFAULT_DB_PATH
from database.ledger import Ledger, get_failed_tools, is_tool_blocked
from schemas import Action, Plan, SkippedAction


class PolicyError(ValueError):
    """Raised when a proposed action falls outside the approved contract."""


class PolicyViolation(PolicyError):
    """Raised when an action fails policy validation before execution."""


@dataclass(frozen=True)
class PolicyDecision:
    """Filtered actions and explicit reasons for actions that were skipped."""

    approved_actions: tuple[Any, ...]
    skipped: tuple[dict[str, Any], ...]
    rejected: bool = False
    reason: str | None = None


_ALLOWED_ARGS: dict[str, dict[str, Any]] = {
    "remap_columns": {"mapping": {"customer_id": "cust_id"}},
    "quarantine_duplicates": {},
    "rerun_pipeline": {},
}
_ACTION_FIELDS = {"tool", "args", "reason"}
_PLAN_FIELDS = {"root_cause", "confidence", "actions", "skipped", "cited_incidents"}


def _field(value: Any, name: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        return value.get(name, default)
    return getattr(value, name, default)


def _as_mapping(value: Any) -> Mapping[str, Any] | None:
    if isinstance(value, Mapping):
        return value
    if hasattr(value, "model_dump"):
        result = value.model_dump()
        return result if isinstance(result, Mapping) else None
    if hasattr(value, "dict"):
        result = value.dict()
        return result if isinstance(result, Mapping) else None
    if hasattr(value, "__dict__"):
        return vars(value)
    return None


def _action_error(action: Any) -> str | None:
    fields = _as_mapping(action)
    if fields is None:
        return "Action must be a mapping or shared Action model"
    if set(fields) != _ACTION_FIELDS:
        missing = _ACTION_FIELDS - set(fields)
        extra = set(fields) - _ACTION_FIELDS
        details = []
        if missing:
            details.append("missing fields: " + ", ".join(sorted(missing)))
        if extra:
            details.append("unsupported fields: " + ", ".join(sorted(extra)))
        return "Action has invalid fields (" + "; ".join(details) + ")"
    tool = fields["tool"]
    if not isinstance(tool, str) or tool not in _ALLOWED_ARGS:
        return f"Unknown or disallowed tool: {tool!r}"
    args = fields["args"]
    if not isinstance(args, Mapping) or dict(args) != _ALLOWED_ARGS[tool]:
        return f"Arguments for {tool} do not exactly match the allowlisted shape"
    reason = fields["reason"]
    if not isinstance(reason, str) or not reason.strip():
        return "Action reason must be a non-empty string"
    return None


def validate_action(action: Action) -> None:
    """Raise when an action is unknown, malformed, or outside the exact allowlist."""
    reason = _action_error(action)
    if reason is not None:
        raise PolicyError(reason)


def _plan_error(plan: Any) -> str | None:
    fields = _as_mapping(plan)
    if fields is not None and set(fields) - _PLAN_FIELDS:
        return "Plan contains unsupported fields: " + ", ".join(sorted(set(fields) - _PLAN_FIELDS))
    root_cause = _field(plan, "root_cause")
    if not isinstance(root_cause, str) or not root_cause.strip():
        return "Plan root_cause must be a non-empty string"
    confidence = _field(plan, "confidence")
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)) or not 0 <= confidence <= 1:
        return "Plan confidence must be a number from 0 to 1"
    actions = _field(plan, "actions")
    if not isinstance(actions, (list, tuple)):
        return "Plan actions must be a list"
    skipped = _field(plan, "skipped", [])
    if not isinstance(skipped, (list, tuple)):
        return "Plan skipped must be a list"
    citations = _field(plan, "cited_incidents", [])
    if not isinstance(citations, (list, tuple)) or any(not isinstance(item, str) or not item.strip() for item in citations):
        return "Plan cited_incidents must contain non-empty incident IDs"
    return None


def _is_failed(ledger: Any, failure_type: str, tool: str) -> bool:
    if hasattr(ledger, "has_failed_tool"):
        return bool(ledger.has_failed_tool(failure_type, tool))
    return is_tool_blocked(failure_type, tool)


def validate_plan(plan: Plan, failure_type: str, ledger: Ledger) -> None:
    """Validate every approved action and confirm no tool has since failed."""
    reason = _plan_error(plan)
    if reason is not None:
        raise PolicyError(reason)
    if not isinstance(failure_type, str) or not failure_type.strip():
        raise PolicyError("failure_type must be a non-empty string")
    for action in plan.actions:
        validate_action(action)
        if _is_failed(ledger, failure_type, action.tool):
            raise PolicyViolation(
                f"Tool {action.tool!r} previously failed for failure type {failure_type!r}"
            )


def remove_previously_failed_tools(plan: Plan, failure_type: str, ledger: Ledger) -> Plan:
    """Filter invalid/previously failed actions and keep explicit skip reasons."""
    remaining: list[Action] = []
    skipped = list(plan.skipped)
    for action in plan.actions:
        reason = _action_error(action)
        if reason is not None:
            raise PolicyViolation(reason)
        if _is_failed(ledger, failure_type, action.tool):
            reason = f"Blocked because {action.tool} previously failed for this failure type"
        if reason is None:
            remaining.append(action)
        else:
            skipped.append(SkippedAction(action=action, reason=reason))
    return plan.model_copy(update={"actions": remaining, "skipped": skipped})


def evaluate_plan(
    plan: Any, failure_type: str, db_path: str | Path = DEFAULT_DB_PATH
) -> PolicyDecision:
    """Filter a mapping or shared Plan into allowed and skipped action lists."""
    if not isinstance(failure_type, str) or not failure_type.strip():
        return PolicyDecision((), (), True, "failure_type must be a non-empty string")
    reason = _plan_error(plan)
    if reason is not None:
        actions = _field(plan, "actions", [])
        skipped = ()
        if isinstance(actions, (list, tuple)):
            skipped = tuple(
                {"action": action, "reason": f"Plan rejected: {reason}"}
                for action in actions
            )
        return PolicyDecision((), skipped, True, reason)
    failed_tools = get_failed_tools(failure_type, db_path)
    approved: list[Any] = []
    skipped: list[dict[str, Any]] = []
    for action in _field(plan, "actions"):
        action_error = _action_error(action)
        tool = _field(action, "tool")
        if action_error is None and tool in failed_tools:
            action_error = f"Tool {tool!r} previously failed for failure type {failure_type!r}"
        if action_error is None:
            approved.append(action)
        else:
            skipped.append({"action": action, "reason": action_error})
    return PolicyDecision(tuple(approved), tuple(skipped))


def recheck_before_execution(
    action: Any, failure_type: str, db_path: str | Path = DEFAULT_DB_PATH
) -> None:
    """Revalidate the action and query persistent failure history immediately before dispatch."""
    if not isinstance(failure_type, str) or not failure_type.strip():
        raise PolicyViolation("failure_type must be a non-empty string")
    reason = _action_error(action)
    if reason is not None:
        raise PolicyViolation(reason)
    tool = _field(action, "tool")
    if is_tool_blocked(failure_type, tool, db_path):
        raise PolicyViolation(
            f"Tool {tool!r} previously failed for failure type {failure_type!r}"
        )