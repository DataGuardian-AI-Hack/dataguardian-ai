"""Human-reviewed prevention-rule proposals backed by the local safety ledger."""

from collections.abc import Callable

from database.ledger import Ledger


Reflect = Callable[[str], str]


def propose_rule(
    failure_type: str,
    memory_enabled: bool,
    ledger: Ledger,
    reflect: Reflect,
) -> str | None:
    """Ask memory for a proposal only after three local incidents of this type."""
    if not memory_enabled or ledger.count_incidents(failure_type) < 3:
        return None
    existing = ledger.find_rule(failure_type)
    if existing is not None:
        return str(existing["rule_id"])
    try:
        suggestion = reflect(failure_type)
    except Exception:
        return None
    if not isinstance(suggestion, str) or not suggestion.strip():
        return None
    return ledger.save_rule_proposal(failure_type, suggestion.strip())


def accept_rule(rule_id: str, ledger: Ledger) -> None:
    """Mark a proposed rule accepted; acceptance never applies a recovery action."""
    if not ledger.accept_rule(rule_id):
        rule = ledger.get_rule(rule_id)
        if rule is None:
            raise ValueError(f"Unknown prevention rule ID: {rule_id}")
        if rule["status"] != "accepted":
            raise ValueError(f"Prevention rule {rule_id} cannot be accepted")


def get_rule(rule_id: str, ledger: Ledger) -> dict[str, object] | None:
    """Return a rule for dashboard display without applying it."""
    return ledger.get_rule(rule_id)


def list_rules(
    ledger: Ledger, status: str | None = None
) -> list[dict[str, object]]:
    """Return proposed or accepted rules for dashboard display."""
    return ledger.list_rules(status)