"""Coordinate rolling EPG refresh operations."""

import hashlib
import xml.etree.ElementTree as ET

from pathlib import Path

from scripts.epg_v2.aliases import AliasMatcher
from scripts.epg_v2.freshness import analyze
from scripts.epg_v2.inventory import make_matcher
from scripts.epg_v2.protection import replace_guide
from scripts.epg_v2.scheduler import select_units
from scripts.epg_v2.state import (
    register_unit,
    record_success,
    record_failure,
    save_state
)


def guide_path(cache_dir, unit, metadata):
    identity = (
        unit + ":" + metadata["fingerprint"]
    )

    digest = hashlib.sha256(
        identity.encode("utf-8")
    ).hexdigest()

    return Path(cache_dir) / (digest + ".xml")


def reconcile(state, inventory, cache_dir, now):
    reset = []

    for unit, metadata in inventory.items():
        previous = state["units"].get(unit)

        changed = previous is not None and (
            previous.get("fingerprint")
            != metadata["fingerprint"]
        )

        missing_cache = (
            previous is not None
            and previous.get("coverage_until")
            is not None
            and not guide_path(
                cache_dir, unit, metadata
            ).is_file()
        )

        if changed or missing_cache:
            del state["units"][unit]
            reset.append(unit)

        entry = register_unit(
            state,
            unit,
            now,
            metadata["playlist_matches"]
        )

        entry["fingerprint"] = metadata["fingerprint"]

    return sorted(reset)


def plan(state, inventory, cache_dir, now, limit=300):
    reset = reconcile(
        state, inventory, cache_dir, now
    )

    selected = select_units(
        inventory,
        state["units"],
        now,
        limit
    )

    return {
        "selected": selected,
        "reset_units": reset
    }


def measure_coverage(
    report, metadata, now, aliases=(),
    playlist_ids=None
):
    expected = set(metadata["matched_ids"])

    global_ids = (
        expected if playlist_ids is None
        else set(playlist_ids)
    )

    match = make_matcher(global_ids)
    alias_matcher = AliasMatcher(global_ids, aliases)

    coverage = {}

    for cid, entry in report["channels"].items():
        if not entry["declared"]:
            continue

        if not entry["has_current_schedule"]:
            continue

        target = match(cid)

        if target is None:
            target = alias_matcher.match_emitted(
                metadata["site"], cid
            )

        if target in expected:
            coverage[target] = max(
                coverage.get(target, now),
                entry["coverage_until"]
            )

    if expected:
        missing = sorted(expected - set(coverage))

        deadline = min(
            coverage.get(cid, now)
            for cid in expected
        )

    else:
        missing = []

        current = [
            entry["coverage_until"]
            for entry in report["channels"].values()
            if entry["declared"]
            and entry["has_current_schedule"]
        ]

        deadline = min(current, default=now)

    return deadline, missing


def apply_candidate(
    state,
    inventory,
    unit,
    cache_dir,
    candidate,
    now,
    state_path,
    aliases=(),
    playlist_ids=None,
    attempted_ids=None
):
    metadata = inventory[unit]
    entry = state["units"][unit]

    if entry.get("fingerprint") != metadata["fingerprint"]:
        raise ValueError("Inventory reconciliation required")

    path = guide_path(cache_dir, unit, metadata)
    path.parent.mkdir(parents=True, exist_ok=True)

    from scripts.epg_v2.channel_retry import (
        inspect_candidate, record_observations,
        bootstrap_observations, cached_report,
        validate_targeted_candidate, current_coverage
    )

    expected = set(metadata["matched_ids"])
    targeted = attempted_ids is not None

    attempted = (
        expected if not targeted
        else set(attempted_ids)
    )

    if targeted:
        if not attempted or not attempted <= expected:
            raise ValueError("Invalid targeted retry identities")

        bootstrap_observations(
            entry, metadata, cached_report(path, now),
            now, aliases, playlist_ids
        )

    try:
        candidate_freshness = inspect_candidate(
            candidate, now
        )
        if targeted:
            validate_targeted_candidate(
                candidate_freshness,
                metadata,
                attempted,
                aliases,
                playlist_ids
            )

        report = replace_guide(path, candidate, now)

    except (ValueError, ET.ParseError) as exc:
        record_observations(
            entry, metadata,
            {"channels": {}},
            cached_report(path, now),
            now, aliases, playlist_ids,
            attempted_ids=attempted
        )

        record_failure(
            state, unit, now, str(exc)
        )

        save_state(state_path, state)

        return {
            "status": "rejected",
            "reason": str(exc)
        }

    with path.open("rb") as stream:
        freshness = analyze(stream, now)

    coverage, missing = measure_coverage(
        freshness, metadata, now, aliases,
        playlist_ids=playlist_ids
    )

    record_observations(
        entry, metadata, candidate_freshness,
        freshness, now, aliases, playlist_ids,
        attempted_ids=attempted
    )

    if targeted:
        fresh_targets = current_coverage(
            candidate_freshness, metadata, now,
            aliases, playlist_ids
        )

        partial = (
            coverage <= now
            or bool(missing)
            or bool(attempted - set(fresh_targets))
        )
    else:
        partial = (
            coverage <= now
            or bool(missing)
            or report["preserved_channels"] > 0
        )

    if partial:
        record_failure(
            state,
            unit,
            now,
            "Incomplete refresh"
        )

        # Store measured coverage of the protected guide.
        entry["coverage_until"] = coverage

        status = "partial"

    else:
        previous_success = entry.get("last_success")

        record_success(
            state, unit, now, coverage
        )

        if targeted and attempted != expected:
            entry["last_success"] = previous_success

        status = "success"

    save_state(state_path, state)

    return {
        "status": status,
        "coverage_until": coverage,
        "missing_ids": missing,
        "protection": report,
        "freshness": freshness
    }
