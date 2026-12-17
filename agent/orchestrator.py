"""Synchronous recovery orchestration with injectable dependencies."""

import hashlib
import os
from pathlib import Path
import time
from typing import Callable

from database.db import DEFAULT_DB_PATH
from database.ledger import (
    Ledger,
    PlanNotPendingError,
    StalePlanError,
    canonical_json,
    record_outcome,
)
from schemas import (
    Action,
    ActionAttempt,
    DiagnosisResult,
    Incident,
    MemoryRecord,
    Outcome,
    PipelineResult,
    Plan,
    RecoveryResult,
    ValidationResult,
)
from agent.policy import (
    PolicyError,
    PolicyViolation,
    recheck_before_execution,
    remove_previously_failed_tools,
    validate_plan,
)
from agent.prevention import accept_rule as accept_prevention_rule
from agent.prevention import propose_rule as propose_prevention_rule


PipelineRunner = Callable[[], PipelineResult]
ActionRunner = Callable[[Action], None]
Validator = Callable[[], ValidationResult]
Planner = Callable[[Incident, list[MemoryRecord]], Plan]
Recall = Callable[[Incident], list[MemoryRecord]]
Retain = Callable[[Outcome, Incident, Plan], None]
Reflect = Callable[[str], str]


def _data_fingerprint() -> str:
    """Hash regular files under data/ without including the SQLite safety ledger."""
    root = Path("data")
    digest = hashlib.sha256()
    if not root.exists():
        return digest.hexdigest()
    ignored_suffixes = {".db", ".sqlite", ".sqlite3", ".db-journal", ".db-wal", ".db-shm"}
    for current_root, directories, filenames in os.walk(root, followlinks=False):
        directories[:] = sorted(
            directory
            for directory in directories
            if not (Path(current_root) / directory).is_symlink()
        )
        for filename in sorted(filenames):
            path = Path(current_root) / filename
            if path.is_symlink() or path.suffix.lower() in ignored_suffixes:
                continue
            relative_path = path.relative_to(root).as_posix()
            digest.update(relative_path.encode("utf-8"))
            with path.open("rb") as file:
                for block in iter(lambda: file.read(65536), b""):
                    digest.update(block)
    return digest.hexdigest()


class Orchestrator:
    """Owns plan state transitions; injected functions isolate external modules."""

    def __init__(
        self,
        ledger: Ledger,
        run_pipeline: PipelineRunner,
        apply_action: ActionRunner,
        validate: Validator,
        make_plan: Planner,
        recall: Recall,
        retain: Retain,
        input_version: Callable[[], str] | None = None,
        memory_mode: Callable[[], bool] | None = None,
        reflect: Reflect | None = None,
    ) -> None:
        self.ledger = ledger
        self._run_pipeline = run_pipeline
        self._apply_action = apply_action
        self._validate = validate
        self._make_plan = make_plan
        self._recall = recall
        self._retain = retain
        self._input_version = input_version or _data_fingerprint
        self._memory_mode = memory_mode
        self._reflect = reflect or _default_reflect
        self._last_memory_mode = False
        self._memory_override: bool | None = None

    def _is_memory_enabled(self) -> bool:
        if self._memory_override is not None:
            return self._memory_override
        if self._memory_mode is not None:
            return bool(self._memory_mode())
        return self._last_memory_mode

    def set_memory_enabled(self, enabled: bool) -> None:
        was_enabled = self._is_memory_enabled()
        self._memory_override = bool(enabled)
        self._last_memory_mode = bool(enabled)
        if was_enabled != bool(enabled):
            self.ledger.invalidate_pending_plans("Memory mode changed")

    def _input_hash(self, incident: Incident, memory_enabled: bool) -> str:
        version = self._input_version()
        if not isinstance(version, str):
            raise TypeError("input_version dependency must return a string")
        material = {
            "incident_input_version": incident.input_version,
            "failure_type": incident.failure_type,
            "failed_step": incident.failed_step,
            "current_input_version": version,
            "memory_enabled": memory_enabled,
        }
        return hashlib.sha256(canonical_json(material).encode("utf-8")).hexdigest()

    def run(self) -> PipelineResult:
        self.ledger.invalidate_pending_plans("A new pipeline run started")
        try:
            result = self._run_pipeline()
        except Exception as error:
            result = PipelineResult(
                success=False,
                stages={"pipeline": "failed"},
                incident=Incident(
                    failure_type="pipeline_unavailable",
                    failed_step="pipeline",
                    error=f"{type(error).__name__}: {error}",
                    input_version=self._input_version(),
                ),
            )
        if result.incident is not None:
            self.ledger.record_incident(result.incident)
        return result

    def diagnose(self, incident: Incident, memory_enabled: bool) -> DiagnosisResult:
        self._last_memory_mode = memory_enabled
        self.ledger.record_incident(incident)
        notices: list[str] = []
        memories: list[MemoryRecord] = []

        if memory_enabled:
            try:
                memories = [
                    record
                    if isinstance(record, MemoryRecord)
                    else MemoryRecord.model_validate(record)
                    for record in self._recall(incident)
                ]
            except Exception as error:
                notices.append(f"Memory recall was unavailable: {error}")

        try:
            proposed_plan = self._make_plan(incident, memories)
            if not isinstance(proposed_plan, Plan):
                proposed_plan = Plan.model_validate(proposed_plan)
        except Exception as error:
            plan = Plan(
                root_cause="Planning was unavailable; manual intervention is required.",
                confidence=0,
                actions=[],
                skipped=[],
                cited_incidents=[],
            )
            notices.append(f"No recovery actions were offered: {error}")
        else:
            plan = remove_previously_failed_tools(
                proposed_plan, incident.failure_type, self.ledger
            )
        result = DiagnosisResult(
            plan=plan,
            recalled_records=memories,
            notices=notices,
        )
        self.ledger.save_pending_plan(
            incident=incident,
            plan_id=result.plan_id,
            plan=result.plan,
            input_hash=self._input_hash(incident, memory_enabled),
            memory_enabled=memory_enabled,
        )
        return result

    def approve(self, plan_id: str, note: str) -> RecoveryResult:
        saved = self.ledger.load_plan(plan_id)
        incident = Incident.model_validate_json(saved["incident_json"])
        plan = Plan.model_validate_json(saved["plan_json"])
        memory_enabled = self._is_memory_enabled()

        if not plan.actions:
            raise PolicyError("This plan has no executable actions to approve")
        validate_plan(plan, incident.failure_type, self.ledger)
        input_hash = self._input_hash(incident, memory_enabled)
        claimed = self.ledger.claim_plan(plan_id, input_hash, memory_enabled, note)
        if claimed["status"] == "completed":
            return RecoveryResult.model_validate_json(claimed["result_json"])

        started = time.monotonic()
        notices: list[str] = []
        attempts: list[ActionAttempt] = []
        action_failure_seen = False

        for action in plan.actions:
            if action.tool == "rerun_pipeline":
                continue
            if action_failure_seen:
                attempt = ActionAttempt(
                    action=action,
                    status="SKIPPED",
                    details="Not run because an earlier approved action failed",
                )
                attempts.append(attempt)
                self.ledger.record_attempt(
                    incident, action.tool, attempt.status, attempt.details
                )
                continue
            try:
                recheck_before_execution(action, incident.failure_type, self.ledger.db_path)
                self._apply_action(action)
            except PolicyViolation as error:
                attempt = ActionAttempt(
                    action=action,
                    status="SKIPPED",
                    details=str(error),
                )
            except Exception as error:
                action_failure_seen = True
                attempt = ActionAttempt(
                    action=action,
                    status="FAILED",
                    details=f"{type(error).__name__}: {error}",
                )
            else:
                attempt = ActionAttempt(action=action, status="WORKED")
            attempts.append(attempt)
            self.ledger.record_attempt(
                incident, action.tool, attempt.status, attempt.details
            )

        self.ledger.invalidate_pending_plans(
            "An approved recovery may have changed the pipeline input"
        )
        rerun_action = next(
            (action for action in plan.actions if action.tool == "rerun_pipeline"),
            Action(
                tool="rerun_pipeline",
                args={},
                reason="Verify the approved recovery",
            ),
        )
        pipeline_result: PipelineResult | None = None
        try:
            pipeline_result = self._run_pipeline()
            pipeline_succeeded = pipeline_result.success
            if pipeline_result.incident is not None:
                self.ledger.record_incident(pipeline_result.incident)
            rerun_details = ""
            if not pipeline_succeeded:
                rerun_details = "Pipeline still reports a failure after recovery"
        except Exception as error:
            pipeline_succeeded = False
            rerun_details = f"{type(error).__name__}: {error}"
            notices.append(f"Pipeline rerun failed: {rerun_details}")

        rerun_attempt = ActionAttempt(
            action=rerun_action,
            status="WORKED" if pipeline_succeeded else "FAILED",
            details=rerun_details,
        )
        attempts.append(rerun_attempt)

        try:
            validation = self._validate()
        except Exception as error:
            validation = ValidationResult(
                passed=False,
                row_count=0,
                duplicate_count=0,
                null_customer_count=0,
                types_ok=False,
                details={"error": f"{type(error).__name__}: {error}"},
            )
            notices.append(f"Validation could not complete: {error}")

        if not validation.passed:
            status = "FAILED"
        elif not pipeline_succeeded or action_failure_seen:
            status = "PARTIAL"
        else:
            status = "WORKED"

        outcome = Outcome(
            incident_id=incident.id,
            status=status,
            seconds_to_recover=max(0.0, time.monotonic() - started),
            approver_note=note,
            attempted_actions=attempts,
        )
        result = RecoveryResult(outcome=outcome, validation=validation, notices=notices)
        record_outcome(outcome, self.ledger.db_path)
        self.ledger.complete_plan(plan_id, result.model_dump_json())
        retention_deferred = False

        if status in {"FAILED", "PARTIAL"}:
            next_incident = (
                pipeline_result.incident
                if pipeline_result is not None
                and pipeline_result.incident is not None
                else incident
            )
            try:
                follow_up = self.diagnose(
                    next_incident, memory_enabled=self._is_memory_enabled()
                )
                retention_deferred = bool(follow_up.plan.actions)
                result.notices.append(
                    f"Follow-up plan created with ID {follow_up.plan_id}; "
                    "it still requires explicit approval."
                    if follow_up.plan.actions
                    else "Follow-up diagnosis found no safe actions; manual intervention is required."
                )
            except Exception as error:
                result.notices.append(f"Follow-up diagnosis could not be saved: {error}")
            self.ledger.update_completed_result(plan_id, result.model_dump_json())

        if memory_enabled:
            try:
                self.ledger.save_retention_payload(
                    incident.id,
                    {
                        "incident": incident.model_dump(mode="json"),
                        "plan": plan.model_dump(mode="json"),
                        "outcome": outcome.model_dump(mode="json"),
                    },
                )
            except Exception as error:
                result.notices.append(
                    f"Recovery is saved locally, but its retention record could not be saved: {error}"
                )
                self.ledger.update_completed_result(plan_id, result.model_dump_json())
                return result
            if retention_deferred:
                result.notices.append(
                    "Partial outcome is saved locally; Hindsight retention is deferred "
                    "until the approved follow-up is resolved."
                )
                self.ledger.update_completed_result(plan_id, result.model_dump_json())
            elif self._is_memory_enabled():
                retention_notice = self._retain_pending(incident.id)
                if retention_notice:
                    result.notices.append(retention_notice)
                    self.ledger.update_completed_result(
                        plan_id, result.model_dump_json()
                    )
            else:
                result.notices.append(
                    "Memory was disabled before retention; the local outcome was saved."
                )
                self.ledger.update_completed_result(plan_id, result.model_dump_json())
        return result

    def reject(self, plan_id: str, note: str) -> None:
        self.ledger.reject_plan(plan_id, note)

    def pending_diagnosis(self, plan_id: str) -> DiagnosisResult:
        saved = self.ledger.load_plan(plan_id)
        if saved["status"] != "pending":
            raise PlanNotPendingError(f"This plan is {saved['status']} and is not pending")
        return DiagnosisResult(
            plan=Plan.model_validate_json(saved["plan_json"]),
            recalled_records=[],
            notices=["Loaded from the local approval ledger."],
            plan_id=plan_id,
        )

    def propose_rule(self, failure_type: str, memory_enabled: bool) -> str | None:
        return propose_prevention_rule(
            failure_type, memory_enabled, self.ledger, self._reflect
        )

    def accept_rule(self, rule_id: str) -> None:
        accept_prevention_rule(rule_id, self.ledger)

    def prevention_rules(self, status: str | None = None) -> list[dict[str, object]]:
        from agent.prevention import list_rules

        return list_rules(self.ledger, status)

    def retry_retention(self, incident_id: str) -> str | None:
        """Retry a locally saved Hindsight write only while memory is enabled."""
        if not self._is_memory_enabled():
            return "Memory is disabled; no retention call was made."
        payload = self.ledger.load_retention_payload(incident_id)
        if payload is None:
            return "No local retention record exists for this incident."
        if not self.ledger.claim_retention(incident_id):
            return "Retention is already complete or another attempt is in progress."
        try:
            payload = self.ledger.load_retention_payload(incident_id)
            if payload is None:
                raise ValueError("Local retention payload disappeared")
            incident = Incident.model_validate(payload["incident"])
            plan = Plan.model_validate(payload["plan"])
            outcome = Outcome.model_validate(payload["outcome"])
            self._retain(outcome, incident, plan)
        except Exception as error:
            try:
                self.ledger.finish_retention(incident_id, str(error))
            except Exception as ledger_error:
                return (
                    f"Hindsight retention retry failed: {error}; "
                    f"local retry state could not be updated: {ledger_error}"
                )
            return f"Hindsight retention retry failed: {error}"
        self.ledger.finish_retention(incident_id)
        return None

    def _retain_pending(self, incident_id: str) -> str | None:
        if not self.ledger.claim_retention(incident_id):
            return None
        try:
            payload = self.ledger.load_retention_payload(incident_id)
            if payload is None:
                raise ValueError("Local retention payload disappeared")
            incident = Incident.model_validate(payload["incident"])
            plan = Plan.model_validate(payload["plan"])
            outcome = Outcome.model_validate(payload["outcome"])
            self._retain(outcome, incident, plan)
        except Exception as error:
            try:
                self.ledger.finish_retention(incident_id, str(error))
            except Exception as ledger_error:
                return (
                    f"Local outcome saved; Hindsight retention failed: {error}; "
                    f"retry state could not be updated: {ledger_error}"
                )
            return f"Local outcome saved; Hindsight retention failed: {error}"
        self.ledger.finish_retention(incident_id)
        return None


_DEFAULT_ORCHESTRATOR: Orchestrator | None = None


def _default_run_pipeline() -> PipelineResult:
    from pipeline.pipeline import run_pipeline

    return run_pipeline()


def _default_apply_action(action: Action) -> None:
    from pipeline.recovery_tools import apply_action

    apply_action(action)


def _default_validate() -> ValidationResult:
    from pipeline.validator import validate

    return validate()


def _default_make_plan(incident: Incident, memories: list[MemoryRecord]) -> Plan:
    from ai.planner import make_plan

    return make_plan(incident, memories)


def _default_recall(incident: Incident) -> list[MemoryRecord]:
    from ai.hindsight_client import recall

    return recall(incident)


def _default_retain(outcome: Outcome, incident: Incident, plan: Plan) -> None:
    from ai.hindsight_client import retain

    retain(outcome, incident, plan)


def _default_reflect(failure_type: str) -> str:
    from ai.hindsight_client import reflect

    return reflect(failure_type)


def configure_orchestrator(orchestrator: Orchestrator | None) -> None:
    """Install an injected orchestrator for an app or integration test."""
    global _DEFAULT_ORCHESTRATOR
    _DEFAULT_ORCHESTRATOR = orchestrator


def _get_orchestrator() -> Orchestrator:
    global _DEFAULT_ORCHESTRATOR
    if _DEFAULT_ORCHESTRATOR is None:
        _DEFAULT_ORCHESTRATOR = Orchestrator(
            ledger=Ledger(DEFAULT_DB_PATH),
            run_pipeline=_default_run_pipeline,
            apply_action=_default_apply_action,
            validate=_default_validate,
            make_plan=_default_make_plan,
            recall=_default_recall,
            retain=_default_retain,
            reflect=_default_reflect,
        )
    return _DEFAULT_ORCHESTRATOR


def run() -> PipelineResult:
    return _get_orchestrator().run()


def diagnose(incident: Incident, memory_enabled: bool) -> DiagnosisResult:
    return _get_orchestrator().diagnose(incident, memory_enabled)


def approve(plan_id: str, note: str) -> RecoveryResult:
    return _get_orchestrator().approve(plan_id, note)


def reject(plan_id: str, note: str) -> None:
    _get_orchestrator().reject(plan_id, note)


def set_memory_enabled(enabled: bool) -> None:
    """Set the dashboard memory mode and invalidate pending plans on changes."""
    _get_orchestrator().set_memory_enabled(enabled)


def retry_retention(incident_id: str) -> str | None:
    """Retry one locally persisted Hindsight write when memory is enabled."""
    return _get_orchestrator().retry_retention(incident_id)


def pending_diagnosis(plan_id: str) -> DiagnosisResult:
    """Reload a pending plan for a UI after navigating or refreshing."""
    return _get_orchestrator().pending_diagnosis(plan_id)


def propose_rule(failure_type: str, memory_enabled: bool) -> str | None:
    """Create a human-reviewed prevention proposal after three incidents."""
    return _get_orchestrator().propose_rule(failure_type, memory_enabled)


def accept_rule(rule_id: str) -> None:
    """Accept a prevention rule for display/flagging; never applies a fix."""
    _get_orchestrator().accept_rule(rule_id)


def prevention_rules(status: str | None = None) -> list[dict[str, object]]:
    """List local prevention proposals for the dashboard."""
    return _get_orchestrator().prevention_rules(status)