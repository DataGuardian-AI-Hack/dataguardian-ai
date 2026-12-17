"""Shared Pydantic contracts for the DataGuardian AI MVP."""

from datetime import datetime, timezone
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ContractModel(BaseModel):
    """Base model that rejects undeclared fields to keep interfaces explicit."""

    model_config = ConfigDict(extra="forbid")


class Incident(ContractModel):
    id: str = Field(default_factory=lambda: str(uuid4()))
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    failure_type: str
    failed_step: str
    error: str
    input_version: str

    @field_validator("timestamp")
    @classmethod
    def timestamp_must_be_timezone_aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("timestamp must include a UTC offset")
        return value.astimezone(timezone.utc)


class PipelineResult(ContractModel):
    success: bool
    stages: dict[str, str]
    incident: Incident | None = None


class Action(ContractModel):
    tool: str
    args: dict[str, Any]
    reason: str


class SkippedAction(ContractModel):
    action: Action
    reason: str


class Plan(ContractModel):
    root_cause: str
    confidence: float = Field(ge=0, le=1)
    actions: list[Action]
    skipped: list[SkippedAction]
    cited_incidents: list[str]


class ValidationResult(ContractModel):
    passed: bool
    row_count: int = Field(ge=0)
    duplicate_count: int = Field(ge=0)
    null_customer_count: int = Field(ge=0)
    types_ok: bool
    details: dict[str, str]


class ActionAttempt(ContractModel):
    action: Action
    status: Literal["WORKED", "FAILED", "SKIPPED"]
    details: str = ""


class Outcome(ContractModel):
    incident_id: str
    status: Literal["WORKED", "FAILED", "PARTIAL"]
    seconds_to_recover: float = Field(ge=0)
    approver_note: str
    attempted_actions: list[ActionAttempt]


class MemoryRecord(ContractModel):
    incident_id: str
    failure_type: str
    text: str
    outcome: str


class DiagnosisResult(ContractModel):
    plan: Plan
    recalled_records: list[MemoryRecord]
    notices: list[str]
    plan_id: str = Field(default_factory=lambda: str(uuid4()))


class RecoveryResult(ContractModel):
    outcome: Outcome
    validation: ValidationResult
    notices: list[str]