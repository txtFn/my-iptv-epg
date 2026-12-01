"""Independent channel refresh observations."""

import xml.etree.ElementTree as ET

from pathlib import Path

from scripts.epg_v2.aliases import AliasMatcher
from scripts.epg_v2.inventory import make_matcher
from scripts.epg_v2.freshness import analyze


def current_coverage(
    report, metadata, now, aliases=(),
    playlist_ids=None
):
    expected = set(metadata["matched_ids"])

    ids = (
        expected if playlist_ids is None
        else set(playlist_ids)
    )

    match = make_matcher(ids)
    alias_matcher = AliasMatcher(ids, aliases)

    result = {}

    for source, item in report["channels"].items():

        if not item["declared"]:
            continue

        if not item["has_current_schedule"]:
            continue

        target = match(source)

        if target is None:
            target = alias_matcher.match_emitted(
                metadata["site"], source
            )

        if target not in expected:
            continue

        until = item["coverage_until"]

        if until > now:
            result[target] = max(
                result.get(target, now),
                until
            )

    return result


def inspect_candidate(candidate, now):
    with Path(candidate).open("rb") as stream:
        return analyze(stream, now)


def validate_observations(observations):

    if not isinstance(observations, dict):
        raise ValueError("Invalid channel observations")

    for cid, item in observations.items():

        if not isinstance(cid, str) or not cid:
            raise ValueError("Invalid channel ID")

        if not isinstance(item, dict):
            raise ValueError("Invalid channel observation")

        for key in ("misses",):
            value = item.get(key)

            if type(value) is not int or value < 0:
                raise ValueError(f"Invalid {key}: {cid}")

        for key in (
            "last_attempt",
            "last_current_observed",
            "coverage_until",
            "bootstrap_due_at"
        ):
            value = item.get(key)

            if value is not None and (
                type(value) is not int or value < 0
            ):
                raise ValueError(f"Invalid {key}: {cid}")

    return observations


def record_observations(
    entry, metadata, candidate_report,
    stored_report, now, aliases=(),
    playlist_ids=None, attempted_ids=None
):
    expected = set(metadata["matched_ids"])

    if not expected:
        return

    candidate = current_coverage(
        candidate_report, metadata, now,
        aliases, playlist_ids
    )

    stored = current_coverage(
        stored_report, metadata, now,
        aliases, playlist_ids
    )

    previous = validate_observations(
        entry.get("channel_refresh", {})
    )

    attempted = (
        expected if attempted_ids is None
        else set(attempted_ids)
    )

    if not attempted <= expected:
        raise ValueError("Unexpected attempted channel")

    observations = {}

    for cid in sorted(expected):

        old = previous.get(cid, {})

        if cid not in attempted:
            if old:
                observations[cid] = dict(old)
                observations[cid]["coverage_until"] = (
                    stored.get(cid)
                )
            continue

        observed = cid in candidate

        observations[cid] = {
            "last_attempt": now,
            "last_current_observed": (
                now if observed else
                old.get("last_current_observed")
            ),
            "coverage_until": stored.get(cid),
            "misses": (
                0 if observed else
                old.get("misses", 0) + 1
            )
        }

    entry["channel_refresh"] = (
        validate_observations(observations)
    )


def channel_due_at(item):
    from scripts.epg_v2.scheduler import (
        REFRESH_INTERVAL,
        FRESHNESS_MARGIN,
        MIN_REFRESH_INTERVAL,
        retry_delay
    )

    attempt = item.get("last_attempt")
    observed = item.get("last_current_observed")
    coverage = item.get("coverage_until")
    misses = item["misses"]

    if attempt is None:
        return item.get("bootstrap_due_at") or 0

    if misses:
        return attempt + retry_delay(misses)

    if observed is None or coverage is None:
        return attempt + MIN_REFRESH_INTERVAL

    due = min(
        observed + REFRESH_INTERVAL,
        coverage - FRESHNESS_MARGIN
    )

    return max(
        due,
        attempt + MIN_REFRESH_INTERVAL
    )


def select_targets(entry, metadata, now):
    expected = set(metadata["matched_ids"])

    observations = validate_observations(
        entry.get("channel_refresh", {})
    )

    return sorted(
        cid for cid in expected
        if cid not in observations
        or channel_due_at(observations[cid]) <= now
    )


def cached_report(path, now):
    try:
        return inspect_candidate(path, now)
    except (FileNotFoundError, ValueError, ET.ParseError):
        return {"channels": {}}


def bootstrap_observations(
    entry, metadata, stored_report, now,
    aliases=(), playlist_ids=None
):
    from scripts.epg_v2.scheduler import (
        REFRESH_INTERVAL,
        FRESHNESS_MARGIN,
        MIN_REFRESH_INTERVAL,
        retry_delay
    )

    coverage = current_coverage(
        stored_report, metadata, now,
        aliases, playlist_ids
    )

    previous = validate_observations(
        entry.get("channel_refresh", {})
    )

    observations = {}
    attempt = entry.get("last_attempt")
    failures = entry.get("failures", 0)

    for cid in sorted(set(metadata["matched_ids"])):

        if cid in previous:
            observations[cid] = dict(previous[cid])
            observations[cid]["coverage_until"] = (
                coverage.get(cid)
            )
            continue

        until = coverage.get(cid)

        if until is not None:
            anchor = attempt if attempt is not None else now

            due = min(
                anchor + REFRESH_INTERVAL,
                until - FRESHNESS_MARGIN
            )

            due = max(
                anchor + MIN_REFRESH_INTERVAL,
                due
            )

        elif attempt is not None and failures:
            due = attempt + retry_delay(failures)

        else:
            due = now

        observations[cid] = {
            "last_attempt": None,
            "last_current_observed": None,
            "coverage_until": until,
            "misses": 0,
            "bootstrap_due_at": max(0, due)
        }

    entry["channel_refresh"] = (
        validate_observations(observations)
    )


def validate_targeted_candidate(
    report, metadata, targets,
    aliases=(), playlist_ids=None
):
    expected = set(metadata["matched_ids"])

    ids = (
        expected if playlist_ids is None
        else set(playlist_ids)
    )

    match = make_matcher(ids)
    alias_matcher = AliasMatcher(ids, aliases)

    for source, item in report["channels"].items():

        if not item["declared"]:
            continue

        target = match(source)

        if target is None:
            target = alias_matcher.match_emitted(
                metadata["site"], source
            )

        if target not in targets:
            raise ValueError(
                f"Unexpected targeted candidate: {source}"
            )
