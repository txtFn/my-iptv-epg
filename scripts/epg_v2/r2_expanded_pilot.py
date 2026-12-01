"""Bounded live expansion using global playlist identities."""

import gzip
import json
import os
import subprocess
import sys
import tempfile
import time

from pathlib import Path

from scripts.epg_v2.r2_live_pilot import (
    IDS as PRIORITY_IDS,
    RULES, SITES, inventory_for_pilot
)

from scripts.epg_v2.inventory import (
    build_inventory, read_channels
)

from scripts.epg_v2.coordinator import parser_revision
from scripts.epg_v2.chunk_pilot import (
    chunk_plan, FilteredGrabber
)
from scripts.epg_v2.freshness import analyze
from scripts.epg_v2.r2_storage import R2Storage
from scripts.epg_v2.r2_manager import R2Manager
from scripts.epg_v2.r2_coordinator import run_persistent_cycle


LIMIT = int(os.environ.get("EPG_PILOT_LIMIT", "10"))
MAX_WORKSPACE = 128 * 1024**2

SITES = sorted(
    set(SITES) | {"plex.tv", "pluto.tv"}
)

if not 3 <= LIMIT <= 100:
    raise ValueError("Invalid pilot unit limit")


def plan_single(repo, ids):
    inventory = build_inventory(
        repo / "sites",
        SITES,
        ids,
        chunk_size=1,
        aliases=RULES
    )

    priority = inventory_for_pilot(repo)

    selected = {
        unit: inventory[unit]
        for unit in priority
    }

    used = set(PRIORITY_IDS)

    for unit, metadata in selected.items():
        assert set(metadata["matched_ids"]) == set(
            priority[unit]["matched_ids"]
        ), "Global identity conflict"

    candidates = {}

    for site in SITES:
        candidates[site] = []

        channels = read_channels(repo / "sites" / site)

        for index, channel in enumerate(channels):
            unit = f"{site}@{index}"
            metadata = inventory[unit]

            if channel.get("lang") != "en":
                continue

            matches = metadata["matched_ids"]

            if len(matches) != 1:
                continue

            if unit in selected:
                continue

            candidates[site].append(
                (unit, metadata, matches[0])
            )

    while len(selected) < LIMIT:
        added = False

        for site in SITES:
            while candidates[site]:
                unit, metadata, target = (
                    candidates[site].pop(0)
                )

                if target in used:
                    continue

                selected[unit] = metadata
                used.add(target)
                added = True
                break

            if len(selected) >= LIMIT:
                break

        if not added:
            break

    if len(selected) != LIMIT:
        raise ValueError(
            f"Only {len(selected)} of {LIMIT} "
            "distinct download units available"
        )

    print("\n=== EXPANSION INVENTORY ===")
    print("Global playlist IDs:", len(ids))
    print("Selected units:", len(selected))
    print("Distinct target channels:", len(used))

    for unit, metadata in sorted(selected.items()):
        print(unit, "->", metadata["matched_ids"])

    return selected


def plan(repo, ids):
    anchors = plan_single(repo, ids)

    return chunk_plan(
        repo, ids, anchors, RULES
    )


def validate(workspace, ids, targets, unit_count):
    size = sum(
        p.stat().st_size
        for p in workspace.rglob("*")
        if p.is_file()
    )

    assert size <= MAX_WORKSPACE

    with gzip.open(
        workspace / "guide.xml.gz", "rb"
    ) as stream:
        report = analyze(stream, int(time.time()))

    assert set(report["channels"]).issubset(ids)
    assert set(report["channels"]).issubset(targets)
    assert report["invalid_programmes"] == 0
    assert report["orphan_programmes"] == 0
    assert report["duplicate_programmes"] == 0

    current = {
        cid for cid, info in report["channels"].items()
        if info["has_current_schedule"]
    }

    required = (3 * len(targets) + 3) // 4
    missing = sorted(targets - current)

    print("Expected target channels:", len(targets))
    print("Minimum current channels:", required)
    print("Missing current schedules:", missing)

    summary = os.environ.get("GITHUB_STEP_SUMMARY")

    if summary:
        with open(summary, "a", encoding="utf-8") as stream:
            stream.write(
                "## EPG coverage validation\n\n"
                f"- Selected catalog chunks: {unit_count}\n"
                f"- Expected channels: {len(targets)}\n"
                f"- Current channels: {len(current)}\n"
                f"- Required current channels: {required}\n"
                f"- Programmes: {report['total_programmes']}\n"
                f"- Workspace bytes: {size}\n"
            )

            stream.write(
                "\nMissing current schedules: "
                + (", ".join(missing) or "None")
                + "\n"
            )

    refresh_report = json.loads(
        (workspace / "refresh-report.json").read_text()
    )

    assert not refresh_report["refresh"]["deferred"], (
        "Refresh budget exhausted before completion"
    )

    assert PRIORITY_IDS.issubset(current)
    assert len(current) >= required, (
        "Current schedule coverage below 75%"
    )

    print("Published channels:", len(report["channels"]))
    print("Current channels:", len(current))
    print("Programmes:", report["total_programmes"])
    print("Workspace bytes:", size)

    print("EXPANDED PUBLICATION VALIDATION PASSED")


def main(mode):
    repo = Path(__file__).resolve().parents[2]

    ids = set(json.loads(
        (repo / "scripts/epg_v2/validation_playlist_ids.json")
        .read_text()
    ))

    inventory = plan(repo, ids)

    targets = {
        cid
        for metadata in inventory.values()
        for cid in metadata["matched_ids"]
    }

    if mode == "plan":
        return

    assert mode in ("seed", "resume")

    run = os.environ["GITHUB_RUN_ID"]
    attempt = os.environ["GITHUB_RUN_ATTEMPT"]

    assert run.isdecimal()
    assert attempt.isdecimal()

    storage = R2Storage()

    for name in (
        "R2_ACCESS_KEY_ID",
        "R2_SECRET_ACCESS_KEY",
        "R2_ENDPOINT_URL",
        "R2_BUCKET_NAME",
        "CURR_DATE"
    ):
        os.environ.pop(name, None)

    manager = R2Manager(
        storage,
        f"validation/chunk-pilot-{run}-{attempt}/"
    )

    if mode == "seed":
        assert not manager.keys()

        help_result = subprocess.run(
            ["npm", "run", "grab", "--", "--help"],
            cwd=repo,
            capture_output=True,
            text=True,
            check=True,
            timeout=60
        )

        grabber = FilteredGrabber(
            repo,
            help_result.stdout + help_result.stderr,
            ids,
            RULES
        )

        def download(metadata, candidate, timeout):
            time.sleep(1)
            grabber(
                metadata,
                candidate,
                max(1, timeout - 1)
            )

    else:
        assert manager.read_index()[0]

        def download(*args):
            raise AssertionError(
                "Unexpected redundant download"
            )

    with tempfile.TemporaryDirectory() as temporary:
        workspace = Path(temporary) / "workspace"

        result = run_persistent_cycle(
            manager,
            inventory,
            ids,
            workspace,
            download,
            aliases=RULES,
            budget_seconds=1200,
            limit=len(inventory),
            cache_revision=parser_revision(repo, SITES),
            validate_publication=lambda p: validate(
                p, ids, targets, len(inventory)
            ),
            skip_unchanged=True
        )

        print(json.dumps(result, indent=2))

        assert result["remote_saved"]

        if mode == "seed":
            assert result["restored_snapshot"] is None
            print("EXPANDED CLOUD REFRESH PASSED")

        else:
            assert result["restored_snapshot"] is not None
            assert not result["refresh"]["refresh"]["selected"]

            print("EXPANDED CLOUD RECOVERY PASSED")

            for key in sorted(manager.keys()):
                storage.delete_validation_object(key)

            assert not manager.keys()

            print("VALIDATION STORAGE CLEANUP PASSED")


if __name__ == "__main__":
    main(sys.argv[1])
