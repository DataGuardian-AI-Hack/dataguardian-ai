"""Allowlist and argument checks for recovery actions."""

import re

from database.ledger import Ledger
from schemas import Action, Plan, SkippedAction


class PolicyError(ValueError):
    """Raised when a proposed action falls outside the approved contract."""


_COLUMN_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_ALLOWED_TOOLS = {"remap_columns", "quarantine_duplicates", "rerun_pipeline"}


def validate_action(action: Action) -> None:
    if action.tool not in _ALLOWED_TOOLS:
        raise PolicyError(f"Unknown recovery tool: {action.tool}")
    if not isinstance(action.args, dict):
        raise PolicyError("Action args must be an object")

    if action.tool == "remap_columns":
        if set(action.args) != {"mapping"}:
            raise PolicyError("remap_columns accepts only a mapping argument")
        mapping = action.args["mapping"]
        if not isinstance(mapping, dict) or not mapping:
            raise PolicyError("remap_columns mapping must be a non-empty object")
        for source, target in mapping.items():
            if not isinstance(source, str) or not isinstance(target, str):
                raise PolicyError("Column names must be strings")
            if not _COLUMN_NAME.fullmatch(source) or not _COLUMN_NAME.fullmatch(target):
                raise PolicyError("Column names must be simple identifiers, not paths")
        return

    if action.args:
        raise PolicyError(f"{action.tool} does not accept arguments")


def validate_plan(plan: Plan, failure_type: str, ledger: Ledger) -> None:
    for action in plan.actions:
        validate_action(action)
        if ledger.has_failed_tool(failure_type, action.tool):
            raise PolicyError(
                f"Tool {action.tool} previously failed for failure type {failure_type}"
            )


def remove_previously_failed_tools(plan: Plan, failure_type: str, ledger: Ledger) -> Plan:
    remaining = []
    skipped = list(plan.skipped)
    for action in plan.actions:
        validate_action(action)
        if ledger.has_failed_tool(failure_type, action.tool):
            skipped.append(
                SkippedAction(
                    action=action,
                    reason=f"Blocked because {action.tool} previously failed for this failure type",
                )
            )
        else:
            remaining.append(action)
    return plan.model_copy(update={"actions": remaining, "skipped": skipped})