from .models import IntervalReason, Monitor


# A small, consecutive sample is a scheduling heuristic, not a reliability guarantee.
STABLE_CHECKS = 5


def reset_interval(monitor: Monitor, reason: IntervalReason = "baseline") -> None:
    monitor.effective_interval_seconds = monitor.interval_seconds
    monitor.adaptive_success_streak = 0
    monitor.interval_reason = reason if monitor.monitoring_mode == "adaptive" else "fixed_interval"


def schedule_after_check(
    monitor: Monitor, *, healthy: bool, scheduled: bool, started_at: float, checked_at: float,
) -> IntervalReason:
    if monitor.monitoring_mode == "fixed":
        monitor.next_check_at = checked_at + monitor.interval_seconds
        return "fixed_interval"

    minimum = monitor.min_interval_seconds
    maximum = monitor.max_interval_seconds
    assert minimum is not None and maximum is not None

    if not healthy:
        monitor.effective_interval_seconds = minimum
        monitor.adaptive_success_streak = 0
        monitor.interval_reason = "failure"
        due_at = checked_at + minimum
        monitor.next_check_at = due_at if scheduled else min(monitor.next_check_at, due_at)
        return "failure"

    if monitor.last_is_healthy is False:
        reset_interval(monitor, "recovery")
        decision = "recovery"
    elif not scheduled:
        return "manual_success"
    elif started_at > monitor.next_check_at + monitor.effective_interval_seconds:
        reset_interval(monitor, "schedule_gap")
        monitor.adaptive_success_streak = 1
        decision = "schedule_gap"
    elif monitor.effective_interval_seconds == maximum:
        decision = "at_maximum"
    else:
        monitor.adaptive_success_streak += 1
        decision = "stable_sample"
        if monitor.adaptive_success_streak == STABLE_CHECKS:
            # Integer arithmetic rounds 1.5 times the interval up to a full second.
            monitor.effective_interval_seconds = min(maximum, (3 * monitor.effective_interval_seconds + 1) // 2)
            monitor.adaptive_success_streak = 0
            monitor.interval_reason = "stable_history"
            decision = "stable_history"

    monitor.next_check_at = checked_at + monitor.effective_interval_seconds
    return decision
