"""Deterministic rolling EPG refresh scheduler."""

HOUR = 3600

REFRESH_INTERVAL = 12 * HOUR
FRESHNESS_MARGIN = 6 * HOUR
MIN_REFRESH_INTERVAL = HOUR
MAX_RETRY_DELAY = 12 * HOUR
AGING_THRESHOLD = 24 * HOUR


def retry_delay(failures):
    if failures <= 0:
        return 0

    return min(
        HOUR * (2 ** min(failures - 1, 4)),
        MAX_RETRY_DELAY
    )


def due_at(state, now):
    success = state.get("last_success")
    attempt = state.get("last_attempt")
    coverage = state.get("coverage_until")
    failures = state.get("failures", 0)

    if success is None:
        due = state.get("first_seen", now)
    else:
        due = success + REFRESH_INTERVAL

        if coverage is not None:
            due = min(
                due,
                coverage - FRESHNESS_MARGIN
            )

        due = max(
            due,
            success + MIN_REFRESH_INTERVAL
        )

    if failures > 0 and attempt is not None:
        due = max(
            due,
            attempt + retry_delay(failures)
        )

    return due


def priority(unit, state, now):
    due = due_at(state, now)
    coverage = state.get("coverage_until")
    relevant = state.get("playlist_matches", 0)

    missing = coverage is None
    expired = missing or coverage <= now

    aged = due <= now - AGING_THRESHOLD

    if aged:
        tier = 0
    elif expired and relevant > 0:
        tier = 1
    elif expired:
        tier = 2
    elif relevant > 0:
        tier = 3
    else:
        tier = 4

    return (
        tier,
        due,
        -relevant,
        unit
    )


def _select_units_by_freshness(units, states, now, limit=300):
    if limit < 0:
        raise ValueError("Negative batch limit")

    pending = []

    for unit in set(units):
        state = states.get(unit, {})

        if due_at(state, now) <= now:
            pending.append(unit)

    pending.sort(
        key=lambda unit: priority(
            unit,
            states.get(unit, {}),
            now
        )
    )

    return pending[:limit]


def select_units(units, states, now, limit=300):
    """Reserve bounded slots for due priority units."""

    if limit <= 0 or not isinstance(units, dict):
        return _select_units_by_freshness(
            units, states, now, limit
        )

    if not any(
        "priority_rank" in metadata
        for metadata in units.values()
    ):
        return _select_units_by_freshness(
            units, states, now, limit
        )

    due = _select_units_by_freshness(
        units, states, now, len(units)
    )

    priority = sorted(
        (
            unit for unit in due
            if "priority_rank" in units[unit]
        ),
        key=lambda unit: units[unit]["priority_rank"]
    )

    reserved = priority[:min(2, limit)]
    reserved_set = set(reserved)

    remaining = [
        unit for unit in due
        if unit not in reserved_set
    ]

    return (reserved + remaining)[:limit]
