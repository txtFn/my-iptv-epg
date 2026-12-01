"""Bounded expanded inventory service.

Reuse the validated rolling engine with process-local
configuration and stricter migration continuity checks.
"""

import json
import sys

from pathlib import Path

from scripts.epg_v2 import r2_rolling_service as service

from scripts.epg_v2.expansion_migration import (
    EXPANDED_PREFIX,
    check_compatibility
)

from scripts.epg_v2.full_inventory import (
    plan_full_inventory
)

from scripts.epg_v2.revision import parser_revision


EXPECTED_REVISION = (
    "09f423375d96db9ae9dd58b3a7f530a1"
    "cc4cfca305751b411cd372597644ff21"
)

UNIT_LIMIT = 12


def verify_attempted(workspace, pilot, expanded):

    state = service.load_state(
        Path(workspace) / "state.json"
    )

    units = state["units"]

    if set(units) != set(expanded):
        raise ValueError(
            "Expanded historical inventory mismatch"
        )

    for unit, metadata in expanded.items():

        if units[unit].get("fingerprint") != (
            metadata["fingerprint"]
        ):
            raise ValueError(
                f"Historical fingerprint mismatch: {unit}"
            )

    attempted = {
        unit
        for unit, entry in units.items()
        if entry["last_attempt"] is not None
    }

    if not set(pilot) <= attempted:
        raise ValueError(
            "Migrated historical units are missing"
        )

    return attempted


def run_configured(mode, sites, pilot, expanded):

    if mode not in ("plan", "refresh"):
        raise ValueError("Invalid expanded service mode")

    original_cycle = service.run_persistent_cycle

    def strict_cycle(*args, **kwargs):

        # Expanded validation must not persist a
        # failed publication outside the normal guard.
        kwargs["persist_failure_state"] = False

        result = original_cycle(*args, **kwargs)

        if result["refresh"]["status"] != "published":
            raise RuntimeError(
                "Expanded publication was not committed"
            )

        return result

    def checked_attempted(workspace):
        return verify_attempted(
            workspace, pilot, expanded
        )

    settings = {
        "SITES": tuple(sites),
        "PREFIX": EXPANDED_PREFIX,
        "UNIT_LIMIT": UNIT_LIMIT,
        "CHANNEL_RETRY": True,
        "attempted_ids": checked_attempted,
        "run_persistent_cycle": strict_cycle
    }

    previous = {
        key: getattr(service, key)
        for key in settings
    }

    if previous["PREFIX"] == EXPANDED_PREFIX:
        raise ValueError("Namespace isolation violation")

    try:
        for key, value in settings.items():
            setattr(service, key, value)

        return service.main(mode)

    finally:
        for key, value in previous.items():
            setattr(service, key, value)


def main(mode):

    repo = Path(__file__).resolve().parents[2]

    ids = set(json.loads(
        (
            repo
            / "scripts/epg_v2/"
            "validation_playlist_ids.json"
        ).read_text()
    ))

    sites = sorted({
        path.parent.name
        for path in (repo / "sites").glob(
            "*/*.config.js"
        )
        if path.name == path.parent.name + ".config.js"
    })

    assert len(ids) == 11590
    assert len(sites) == 253

    pilot, _, _ = plan_full_inventory(
        repo, ids, service.SITES, service.RULES
    )

    expanded, _, report = plan_full_inventory(
        repo, ids, sites, service.RULES
    )

    check_compatibility(pilot, expanded)

    assert len(pilot) == 56
    assert len(expanded) == 376

    assert report["safe_matched_ids"] == 4242
    assert report["actual_download_entries"] == 10875

    revision = parser_revision(repo, sites)

    if revision != EXPECTED_REVISION:
        raise ValueError(
            "Expanded download revision changed"
        )

    print("=== EXPANDED SERVICE CONFIGURATION ===")
    print("Namespace:", EXPANDED_PREFIX)
    print("Revision:", revision)
    print("Unit limit:", UNIT_LIMIT)
    print("Entry limit:", UNIT_LIMIT * 200)
    print("Historical units required:", len(pilot))
    print("Channel-aware scheduling: True")
    print("Failed publication persistence: False")

    return run_configured(
        mode, sites, pilot, expanded
    )


if __name__ == "__main__":
    main(sys.argv[1])
