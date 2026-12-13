"""Compare scheduling policies with a simulated clock and deterministic outages."""

from dataclasses import dataclass

from backend.app.models import Monitor, MonitoringMode
from backend.app.monitoring import FAILURES_TO_OPEN
from backend.app.monitoring_policy import reset_interval, schedule_after_check


HORIZON = 900
BASELINE = 30
MINIMUM = 5
MAXIMUM = 120


@dataclass(frozen=True)
class Scenario:
    name: str
    outage_at: int | None = None
    restored_at: int | None = None


@dataclass(frozen=True)
class Result:
    probes: int
    failure_delay: int | None
    incident_delay: int | None
    recovery_delay: int | None
    missed_outages: int


def simulate(mode: MonitoringMode, scenario: Scenario) -> Result:
    monitor = Monitor(
        monitoring_mode=mode, interval_seconds=BASELINE, next_check_at=BASELINE,
        min_interval_seconds=MINIMUM if mode == "adaptive" else None,
        max_interval_seconds=MAXIMUM if mode == "adaptive" else None,
    )
    reset_interval(monitor)
    probes = consecutive_failures = 0
    failure_at = incident_at = recovery_at = None
    while monitor.next_check_at <= HORIZON:
        checked_at = int(monitor.next_check_at)
        healthy = (
            scenario.outage_at is None or checked_at < scenario.outage_at
            or (scenario.restored_at is not None and checked_at >= scenario.restored_at)
        )
        probes += 1
        schedule_after_check(
            monitor, healthy=healthy, scheduled=True, started_at=checked_at, checked_at=checked_at,
        )
        monitor.last_is_healthy = healthy
        if healthy:
            consecutive_failures = 0
            if failure_at is not None and recovery_at is None:
                recovery_at = checked_at
        else:
            consecutive_failures += 1
            if failure_at is None:
                failure_at = checked_at
            if consecutive_failures == FAILURES_TO_OPEN:
                incident_at = checked_at

    return Result(
        probes=probes,
        failure_delay=None if failure_at is None else failure_at - scenario.outage_at,
        incident_delay=None if incident_at is None else incident_at - scenario.outage_at,
        recovery_delay=None if recovery_at is None else recovery_at - scenario.restored_at,
        missed_outages=int(scenario.outage_at is not None and failure_at is None),
    )


def main() -> None:
    scenarios = (
        Scenario("Healthy"),
        Scenario("Persistent outage", outage_at=380),
        Scenario("Short outage", outage_at=380, restored_at=401),
        Scenario("Outage and recovery", outage_at=380, restored_at=500),
    )
    print(f"Simulation only | {HORIZON}s horizon | baseline {BASELINE}s | adaptive bounds {MINIMUM}-{MAXIMUM}s")
    print("Scenario | Mode | Probes | First failure delay (s) | Incident opening delay (s) | Recovery detection delay (s) | Missed outages")
    for scenario in scenarios:
        for mode in ("fixed", "adaptive"):
            result = simulate(mode, scenario)
            values = (
                scenario.name, mode, result.probes, result.failure_delay,
                result.incident_delay, result.recovery_delay, result.missed_outages,
            )
            print(" | ".join(str(value) if value is not None else "n/a" for value in values))


if __name__ == "__main__":
    main()
