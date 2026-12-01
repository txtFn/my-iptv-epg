"""Persistent rolling refresh state."""

import json
import os
import tempfile
from pathlib import Path

SCHEMA_VERSION = 2


def new_state():
    return {
        "version": SCHEMA_VERSION,
        "units": {}
    }


def validate(state):
    if not isinstance(state, dict):
        raise ValueError("Invalid state document")

    if state.get("version") != SCHEMA_VERSION:
        raise ValueError("Unsupported state version")

    units = state.get("units")

    if not isinstance(units, dict):
        raise ValueError("Invalid unit collection")

    for unit, entry in units.items():
        if not isinstance(unit, str) or not unit:
            raise ValueError("Invalid unit identifier")

        if not isinstance(entry, dict):
            raise ValueError("Invalid unit state")

        for key in (
            "first_seen",
            "failures",
            "playlist_matches"
        ):
            value = entry.get(key)

            if type(value) is not int or value < 0:
                raise ValueError(
                    f"Invalid {key}: {unit}"
                )

        for key in (
            "last_attempt",
            "last_success",
            "coverage_until"
        ):
            value = entry.get(key)

            if value is not None and (
                type(value) is not int or value < 0
            ):
                raise ValueError(
                    f"Invalid {key}: {unit}"
                )

        if "channel_refresh" in entry:
            from scripts.epg_v2.channel_retry import (
                validate_observations
            )
            validate_observations(
                entry["channel_refresh"]
            )

    return state


def load_state(path):
    path = Path(path)

    try:
        with path.open(encoding="utf-8") as f:
            return validate(json.load(f))
    except FileNotFoundError:
        return new_state()


def save_state(path, state):
    validate(state)

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    tmp = None

    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=path.name + ".",
            suffix=".tmp",
            delete=False
        ) as f:
            tmp = Path(f.name)

            json.dump(
                state,
                f,
                indent=2,
                sort_keys=True
            )

            f.write("\n")
            f.flush()
            os.fsync(f.fileno())

        os.replace(tmp, path)

    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def register_unit(
    state, unit, now, playlist_matches=0
):
    entry = state["units"].setdefault(
        unit,
        {
            "first_seen": now,
            "last_attempt": None,
            "last_success": None,
            "coverage_until": None,
            "failures": 0,
            "playlist_matches": 0,
            "last_error": None
        }
    )

    entry["playlist_matches"] = playlist_matches

    return entry


def record_success(state, unit, now, coverage):
    if type(coverage) is not int or coverage <= now:
        raise ValueError("No current schedule coverage")

    entry = state["units"][unit]

    entry.update({
        "last_attempt": now,
        "last_success": now,
        "coverage_until": coverage,
        "failures": 0,
        "last_error": None
    })


def record_failure(state, unit, now, reason):
    entry = state["units"][unit]

    entry["last_attempt"] = now
    entry["failures"] += 1
    entry["last_error"] = str(reason)[:300]

    # Preserve previous successful coverage.
