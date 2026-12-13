from datetime import datetime
from os import getenv
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from .models import IntervalReason, MonitoringMode, MonitorState

DEFAULT_TARGETS = "http://127.0.0.1:8001/health,http://127.0.0.1:8001/unavailable"
ALLOWED_TARGETS = frozenset(
    url.strip()
    for url in getenv("PULSEGUARD_ALLOWED_URLS", DEFAULT_TARGETS).split(",")
    if url.strip()
)


def validate_target(url: str) -> str:
    if url not in ALLOWED_TARGETS:
        raise ValueError("URL is outside the monitoring allowlist")
    return url


AllowedURL = Annotated[
    str,
    Field(
        max_length=2048,
        description="Exact URL from the server's monitoring allowlist",
        examples=["http://127.0.0.1:8001/health"],
    ),
    AfterValidator(validate_target),
]
CheckError = Literal["timeout", "request_failed", "target_not_allowed"]
IncidentStatus = Literal["open", "resolved"]


class CheckRequest(BaseModel):
    url: AllowedURL


class CheckResult(BaseModel):
    url: str
    status_code: int | None = None
    response_time_ms: float | None = None
    is_healthy: bool = False
    error: CheckError | None = None


MonitorInterval = Annotated[int, Field(ge=5, le=86400)]


class MonitorSettings(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    url: str
    expected_status: int = Field(default=200, ge=200, le=599)
    interval_seconds: MonitorInterval = 30
    monitoring_mode: MonitoringMode = "fixed"
    min_interval_seconds: MonitorInterval | None = None
    max_interval_seconds: MonitorInterval | None = None


class MonitorUpdate(MonitorSettings):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    url: AllowedURL


class MonitorCreate(MonitorUpdate):
    @model_validator(mode="after")
    def validate_interval_bounds(self):
        minimum, maximum = self.min_interval_seconds, self.max_interval_seconds
        if self.monitoring_mode == "fixed":
            if minimum is not None or maximum is not None:
                raise ValueError("Interval bounds are only used in adaptive mode")
        elif minimum is None or maximum is None or not minimum <= self.interval_seconds <= maximum:
            raise ValueError("Adaptive mode requires minimum <= configured interval <= maximum")
        return self


class MonitorStateUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    state: MonitorState


class MonitorRead(MonitorSettings):
    model_config = ConfigDict(from_attributes=True)

    id: int
    state: MonitorState
    effective_interval_seconds: int
    interval_reason: IntervalReason
    next_check_at: datetime
    last_checked_at: datetime | None
    last_is_healthy: bool | None


class CheckRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    monitor_id: int
    checked_at: datetime
    status_code: int | None
    response_time_ms: float | None
    is_healthy: bool
    error: CheckError | None
    effective_interval_seconds: int | None = None
    next_interval_seconds: int | None = None
    interval_reason: IntervalReason | None = None


class IncidentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    monitor_id: int
    status: IncidentStatus
    started_at: datetime
    opened_at: datetime
    resolved_at: datetime | None


class IncidentDetail(BaseModel):
    incident: IncidentRead
    checks: list[CheckRead]


class SentryEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    event_id: str
    monitor_id: int
    occurred_at: datetime
    title: str
    exception_type: str | None
    issue_id: str | None
    project: str
    service: str | None
    environment: str | None


class SentrySyncRead(BaseModel):
    imported: int
    already_saved: int
    skipped_invalid: int
    skipped_unmatched: int
    verified_existing: int
    has_more: bool


RequestMethod = Literal["GET", "POST"]
RequestRule = Literal["invalid_identifier", "invalid_shape", "input_too_long"]


class SecurityEventCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: UUID
    event_type: Literal["login_failed", "suspicious_request"] = "login_failed"
    source_fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")
    request_method: RequestMethod | None = None
    request_rule: RequestRule | None = None

    @model_validator(mode="after")
    def validate_request_metadata(self):
        if self.event_type == "suspicious_request":
            if self.request_method is None or self.request_rule is None:
                raise ValueError("Suspicious requests require a method and a rule")
        elif self.request_method is not None or self.request_rule is not None:
            raise ValueError("Failed-login events do not take request metadata")
        return self


class SecurityEventRead(SecurityEventCreate):
    model_config = ConfigDict(from_attributes=True)

    monitor_id: int
    received_at: datetime


class SecurityIngestRead(BaseModel):
    recorded: bool
    alert_id: int | None = None


class SecurityAlertRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    monitor_id: int
    alert_type: Literal["repeated_login_failures", "suspicious_request"]
    request_method: RequestMethod | None
    request_rule: RequestRule | None
    source_fingerprint: str
    triggered_at: datetime
    failure_count: int


class CheckEvidence(BaseModel):
    source: Literal["health_check"] = "health_check"
    occurred_at: datetime
    check: CheckRead


class SentryEvidence(BaseModel):
    source: Literal["sentry"] = "sentry"
    occurred_at: datetime
    event: SentryEventRead


class SecurityEvidence(BaseModel):
    source: Literal["security_alert"] = "security_alert"
    occurred_at: datetime
    alert: SecurityAlertRead


IncidentEvidence = Annotated[
    CheckEvidence | SentryEvidence | SecurityEvidence, Field(discriminator="source")
]


class IncidentAnalysisRequest(BaseModel):
    use_ai: bool = Field(default=False, description="Request an optional OpenAI explanation of the incident counts")


class FailedStatusCount(BaseModel):
    status_code: int
    count: int


class CheckErrorCount(BaseModel):
    error: CheckError
    count: int


class IncidentFacts(BaseModel):
    status: IncidentStatus
    started_at: datetime
    evidence_through: datetime
    resolved_at: datetime | None
    failed_checks: int
    successful_checks: int
    failed_status_codes: list[FailedStatusCount]
    check_errors: list[CheckErrorCount]
    sentry_errors: int
    security_alerts: int


class AIInterpretation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    interpretation: str = Field(min_length=1, max_length=600)
    next_steps: list[Annotated[str, Field(min_length=1, max_length=180)]] = Field(min_length=1, max_length=4)


class IncidentAnalysis(BaseModel):
    incident_id: int
    facts: IncidentFacts
    summary: str
    next_steps: list[str]
    ai_status: Literal["not_requested", "not_configured", "unavailable", "generated"] = "not_requested"
    ai: AIInterpretation | None = None


class UptimeRead(BaseModel):
    monitor_id: int
    hours: int
    total_checks: int
    successful_checks: int
    uptime_percent: float | None


class DashboardSummary(BaseModel):
    total_monitors: int
    healthy_monitors: int
    unhealthy_monitors: int
    pending_monitors: int
    open_incidents: int
