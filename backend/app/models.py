from typing import Literal

from sqlalchemy import CheckConstraint, Double, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


MonitorState = Literal["active", "paused", "archived"]
MonitoringMode = Literal["fixed", "adaptive"]
IntervalReason = Literal[
    "fixed_interval", "baseline", "settings_changed", "resumed", "stable_history",
    "failure", "recovery", "schedule_gap", "stable_sample", "at_maximum", "manual_success",
]


class Base(DeclarativeBase):
    type_annotation_map = {float: Double()}


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(32), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    token_version: Mapped[int] = mapped_column(default=0, server_default="0")


class Monitor(Base):
    __tablename__ = "monitors"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    url: Mapped[str] = mapped_column(String(2048))
    expected_status: Mapped[int]
    interval_seconds: Mapped[int]
    monitoring_mode: Mapped[MonitoringMode] = mapped_column(String(8), default="fixed", server_default="fixed")
    min_interval_seconds: Mapped[int | None]
    max_interval_seconds: Mapped[int | None]
    effective_interval_seconds: Mapped[int] = mapped_column(server_default="30")
    adaptive_success_streak: Mapped[int] = mapped_column(default=0, server_default="0")
    interval_reason: Mapped[IntervalReason] = mapped_column(String(24), default="fixed_interval", server_default="fixed_interval")
    state: Mapped[MonitorState] = mapped_column(String(8), default="active", server_default="active")
    next_check_at: Mapped[float] = mapped_column(index=True)
    last_checked_at: Mapped[float | None]
    last_is_healthy: Mapped[bool | None]
    failure_streak: Mapped[int] = mapped_column(default=0)
    first_failed_at: Mapped[float | None]

    __table_args__ = (
        CheckConstraint("state IN ('active', 'paused', 'archived')", name="ck_monitors_state"),
        Index("ix_monitors_state_next_check_at", "state", "next_check_at"),
    )


class MonitorOwnership(Base):
    __tablename__ = "monitor_ownership"

    monitor_id: Mapped[int] = mapped_column(ForeignKey("monitors.id"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)


class MonitorCheck(Base):
    __tablename__ = "monitor_checks"

    id: Mapped[int] = mapped_column(primary_key=True)
    monitor_id: Mapped[int] = mapped_column(ForeignKey("monitors.id"))
    checked_at: Mapped[float]
    status_code: Mapped[int | None]
    response_time_ms: Mapped[float | None]
    is_healthy: Mapped[bool]
    error: Mapped[str | None] = mapped_column(String(32))
    effective_interval_seconds: Mapped[int | None]
    next_interval_seconds: Mapped[int | None]
    interval_reason: Mapped[IntervalReason | None] = mapped_column(String(24))

    __table_args__ = (Index("ix_monitor_checks_monitor_time", "monitor_id", "checked_at"),)


class SentryEvent(Base):
    __tablename__ = "sentry_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    monitor_id: Mapped[int] = mapped_column(ForeignKey("monitors.id"))
    event_id: Mapped[str] = mapped_column(String(32))
    occurred_at: Mapped[float]
    title: Mapped[str] = mapped_column(String(300))
    exception_type: Mapped[str | None] = mapped_column(String(120))
    issue_id: Mapped[str | None] = mapped_column(String(32))
    project: Mapped[str] = mapped_column(String(128))
    service: Mapped[str | None] = mapped_column(String(128))
    environment: Mapped[str | None] = mapped_column(String(128))

    __table_args__ = (
        UniqueConstraint("monitor_id", "event_id", name="uq_sentry_events_monitor_event"),
        Index("ix_sentry_events_monitor_time", "monitor_id", "occurred_at"),
    )


class SecurityEvent(Base):
    __tablename__ = "security_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    monitor_id: Mapped[int] = mapped_column(ForeignKey("monitors.id"))
    event_id: Mapped[str] = mapped_column(String(36))
    event_type: Mapped[str] = mapped_column(String(32))
    request_method: Mapped[str | None] = mapped_column(String(4))
    request_rule: Mapped[str | None] = mapped_column(String(32))
    source_fingerprint: Mapped[str] = mapped_column(String(64))
    received_at: Mapped[float]

    __table_args__ = (
        UniqueConstraint("monitor_id", "event_id", name="uq_security_events_monitor_event"),
        Index("ix_security_events_monitor_source_time", "monitor_id", "source_fingerprint", "received_at"),
    )


class SecurityAlert(Base):
    __tablename__ = "security_alerts"

    id: Mapped[int] = mapped_column(primary_key=True)
    monitor_id: Mapped[int] = mapped_column(ForeignKey("monitors.id"))
    alert_type: Mapped[str] = mapped_column(String(40))
    request_method: Mapped[str | None] = mapped_column(String(4))
    request_rule: Mapped[str | None] = mapped_column(String(32))
    source_fingerprint: Mapped[str] = mapped_column(String(64))
    triggered_at: Mapped[float]
    failure_count: Mapped[int]

    __table_args__ = (
        Index("ix_security_alerts_monitor_time", "monitor_id", "triggered_at"),
        Index("ix_security_alerts_monitor_source_time", "monitor_id", "source_fingerprint", "triggered_at"),
    )


class Incident(Base):
    __tablename__ = "incidents"

    id: Mapped[int] = mapped_column(primary_key=True)
    monitor_id: Mapped[int] = mapped_column(ForeignKey("monitors.id"), index=True)
    started_at: Mapped[float]
    opened_at: Mapped[float]
    resolved_at: Mapped[float | None]

    @property
    def status(self) -> Literal["open", "resolved"]:
        return "open" if self.resolved_at is None else "resolved"


Index(
    "uq_incidents_one_open_per_monitor",
    Incident.monitor_id,
    unique=True,
    postgresql_where=Incident.resolved_at.is_(None),
    sqlite_where=Incident.resolved_at.is_(None),
)
