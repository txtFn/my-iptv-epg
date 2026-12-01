"""Bounded multi-provider rolling EPG service."""

import gzip
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time

from pathlib import Path

from scripts.epg_v2.full_inventory import plan_full_inventory
from scripts.epg_v2.aliases import PRIORITY_CHANNEL_ALIASES
from scripts.epg_v2.targeted_grabber import TargetedGrabber
from scripts.epg_v2.coordinator import (
    parser_revision, matching_context
)
from scripts.epg_v2.runner import DownloadError
from scripts.epg_v2.state import load_state
from scripts.epg_v2.channel_retry import select_targets
from scripts.epg_v2.scheduler import select_units
from scripts.epg_v2.freshness import analyze
from scripts.epg_v2.r2_storage import R2Storage
from scripts.epg_v2.r2_manager import R2Manager
from scripts.epg_v2.r2_coordinator import run_persistent_cycle


SITES = (
    "i.mjh.nz",
    "plex.tv",
    "pluto.tv",
    "singtel.com",
    "starhubtvplus.com",
    "tvinsider.com"
)

RULES = PRIORITY_CHANNEL_ALIASES
PREFIX = "validation/rolling-six-v1/"

CHANNEL_RETRY = os.environ.get(
    "EPG_CHANNEL_RETRY", "0"
) == "1"

UNIT_LIMIT = 6
MAX_CANDIDATE = 32 * 1024**2
MAX_WORKSPACE = 128 * 1024**2
BUDGET_SECONDS = 900


def inspect_guide(workspace, targets):
    path = workspace / "guide.xml.gz"

    with gzip.open(path, "rb") as stream:
        report = analyze(stream, int(time.time()))

    if not set(report["channels"]).issubset(targets):
        raise ValueError("Unexpected channel identities")

    for field in (
        "invalid_programmes",
        "duplicate_programmes",
        "orphan_programmes"
    ):
        if report[field]:
            raise ValueError(f"Invalid guide: {field}")

    current = {
        cid
        for cid, info in report["channels"].items()
        if info["has_current_schedule"]
    }

    return {
        "current_channels": len(current),
        "published_channels": len(report["channels"]),
        "programmes": report["total_programmes"],
        "priority_channels": {
            rule.target_id: rule.target_id in current
            for rule in RULES
        }
    }


def attempted_ids(workspace):
    state = load_state(workspace / "state.json")

    return {
        unit
        for unit, entry in state["units"].items()
        if entry["last_attempt"] is not None
    }


def current_channel_ids(workspace, now):
    with gzip.open(
        workspace / "guide.xml.gz", "rb"
    ) as stream:
        report = analyze(stream, now)

    return {
        cid
        for cid, entry in report["channels"].items()
        if entry["has_current_schedule"]
    }


def check_continuity(
    previous_units,
    current_units,
    previous_channels,
    current_channels
):
    lost_units = previous_units - current_units
    lost_channels = previous_channels - current_channels

    if lost_units:
        raise ValueError(
            f"Historical state regression: {sorted(lost_units)}"
        )

    if lost_channels:
        raise ValueError(
            f"Current coverage regression: {sorted(lost_channels)}"
        )


def main(mode):
    repo = Path(__file__).resolve().parents[2]

    ids = set(json.loads(
        (
            repo / "scripts/epg_v2/"
            "validation_playlist_ids.json"
        ).read_text()
    ))

    inventory, quarantined, report = plan_full_inventory(
        repo, ids, SITES, RULES
    )

    assert inventory

    priorities = (
        ("tvinsider.com", "MeTVToons.us@SD", 0),
        ("starhubtvplus.com", "CartoonNetworkAsia.sg@HD", 1),
        ("singtel.com", "CartoonNetworkAsia.sg@HD", 2)
    )

    for metadata in inventory.values():
        metadata["report_details"] = True

        if CHANNEL_RETRY:
            metadata["channel_retry_enabled"] = True

        for site, target, rank in priorities:
            if (
                metadata["site"] == site
                and target in metadata["matched_ids"]
            ):
                metadata["priority_rank"] = rank
    assert all(
        report["priority_channels_available"].values()
    )

    assert all(
        0 < item["download_channels"] <= 200
        for item in inventory.values()
    )

    targets = {
        cid
        for item in inventory.values()
        for cid in item["matched_ids"]
    }

    print("=== ROLLING INVENTORY ===")
    print(json.dumps(report, indent=2))

    if mode == "plan":
        print("Channel-aware scheduling:", CHANNEL_RETRY)
        print("ROLLING SERVICE PREFLIGHT PASSED")
        return

    if mode != "refresh":
        raise ValueError("Invalid service mode")

    storage = R2Storage()

    for name in (
        "R2_ACCESS_KEY_ID",
        "R2_SECRET_ACCESS_KEY",
        "R2_ENDPOINT_URL",
        "R2_BUCKET_NAME",
        "CURR_DATE"
    ):
        os.environ.pop(name, None)

    manager = R2Manager(storage, PREFIX)

    revision = parser_revision(repo, SITES)

    grabber = None
    attempted_units = 0
    attempted_entries = 0
    full_entry_equivalent = 0

    def download(metadata, candidate, timeout, targets=None):
        nonlocal grabber
        nonlocal attempted_units
        nonlocal attempted_entries
        nonlocal full_entry_equivalent

        full_entries = metadata["download_channels"]

        if grabber is None:
            help_result = subprocess.run(
                ["npm", "run", "grab", "--", "--help"],
                cwd=repo,
                capture_output=True,
                text=True,
                check=True,
                timeout=60
            )

            grabber = TargetedGrabber(
                repo,
                help_result.stdout + help_result.stderr,
                ids,
                RULES
            )

        if targets is not None:
            metadata = grabber.narrow_metadata(
                metadata, targets
            )

        attempted_units += 1
        attempted_entries += metadata["download_channels"]
        full_entry_equivalent += full_entries

        if (
            attempted_units > UNIT_LIMIT
            or attempted_entries > UNIT_LIMIT * 200
        ):
            raise RuntimeError("Download budget exceeded")

        print(
            "Refreshing:",
            metadata["site"],
            "| Chunk:", metadata["chunk"],
            "| Entries:", metadata["download_channels"]
        )

        time.sleep(1)

        grabber(
            metadata,
            candidate,
            max(1, timeout - 1)
        )

        if (
            candidate.is_file()
            and candidate.stat().st_size > MAX_CANDIDATE
        ):
            raise DownloadError(
                "Candidate exceeds pilot size limit"
            )

    def validate(workspace):
        size = sum(
            path.stat().st_size
            for path in workspace.rglob("*")
            if path.is_file()
        )

        if size > MAX_WORKSPACE:
            raise ValueError("Workspace size limit exceeded")

        coverage = inspect_guide(workspace, targets)

        if not coverage["current_channels"]:
            raise ValueError("No current EPG schedules")

        comparison_time = int(time.time())

        check_continuity(
            attempted_ids(baseline),
            attempted_ids(workspace),
            current_channel_ids(baseline, comparison_time),
            current_channel_ids(workspace, comparison_time)
        )

        if CHANNEL_RETRY:
            state = load_state(workspace / "state.json")

            for unit, metadata in inventory.items():
                observations = state["units"][unit].get(
                    "channel_refresh", {}
                )

                if set(observations) != set(
                    metadata["matched_ids"]
                ):
                    raise ValueError(
                        f"Incomplete channel tracking: {unit}"
                    )

            print("CHANNEL STATE VALIDATION PASSED")

        print("HISTORICAL STATE CONTINUITY PASSED")
        print("CURRENT COVERAGE CONTINUITY PASSED")
        print("PRE-COMMIT VALIDATION PASSED")

    with tempfile.TemporaryDirectory() as temporary:
        workspace = Path(temporary) / "workspace"
        baseline = Path(temporary) / "baseline"

        restored_baseline = manager.restore_latest(
            baseline
        )

        if restored_baseline is None:
            raise RuntimeError("Recovered snapshot unavailable")

        expected_context = hashlib.sha256(
            f"{matching_context(ids, RULES)}:{revision}"
            .encode()
        ).hexdigest()

        stored_context = json.loads(
            (baseline / "context.json").read_text()
        )["matching_context"]

        if stored_context != expected_context:
            raise RuntimeError(
                "Cache context mismatch before refresh"
            )

        previous_attempted = attempted_ids(baseline)

        if len(previous_attempted) < 20:
            raise RuntimeError(
                "Recovered historical state missing"
            )

        print("=== RECOVERED BASELINE ===")
        print("Previously attempted units:", len(previous_attempted))
        print(
            "Current channels:",
            len(current_channel_ids(
                baseline, int(time.time())
            ))
        )

        print("RECOVERED BASELINE VERIFIED")

        started = time.monotonic()

        result = run_persistent_cycle(
            manager,
            inventory,
            ids,
            workspace,
            download,
            aliases=RULES,
            budget_seconds=BUDGET_SECONDS,
            limit=UNIT_LIMIT,
            cache_revision=revision,
            validate_publication=validate,
            skip_unchanged=True,
            persist_failure_state=True
        )

        refresh = result["refresh"]

        if not result["remote_saved"]:
            raise RuntimeError(
                "No valid remote snapshot saved"
            )

        coverage = inspect_guide(workspace, targets)

        state = load_state(
            workspace / "state.json"
        )

        now = int(time.time())

        tracked = {
            unit: state["units"][unit]
            for unit in inventory
        }

        recent = {
            unit
            for unit, entry in tracked.items()
            if entry["last_success"] is not None
            and now - entry["last_success"] < 12 * 3600
        }

        attempted = {
            unit
            for unit, entry in tracked.items()
            if entry["last_attempt"] is not None
        }

        pending = select_units(
            inventory,
            state["units"],
            now,
            limit=len(inventory)
        )

        summary = {
            "channel_retry_enabled": CHANNEL_RETRY,
            "tracked_channel_records": sum(
                len(entry.get("channel_refresh", {}))
                for entry in tracked.values()
            ),
            "expected_channel_records": sum(
                len(item["matched_ids"])
                for item in inventory.values()
            ),
            "bootstrap_only_records": sum(
                item["last_attempt"] is None
                for entry in tracked.values()
                for item in entry.get(
                    "channel_refresh", {}
                ).values()
            ),
            "due_channel_records": sum(
                len(select_targets(
                    tracked[unit], metadata, now
                ))
                for unit, metadata in inventory.items()
            ) if CHANNEL_RETRY else None,
            "full_chunk_equivalent_entries":
                full_entry_equivalent,
            "catalog_entries_avoided":
                full_entry_equivalent - attempted_entries,
            "catalog_entry_reduction_percent": round(
                100 * (
                    full_entry_equivalent - attempted_entries
                ) / full_entry_equivalent,
                2
            ) if full_entry_equivalent else 0,
            "cycle_seconds": round(
                time.monotonic() - started, 2
            ),
            "historically_attempted_units": len(attempted),
            "never_attempted_units":
                len(inventory) - len(attempted),
            "recent_successful_units": len(recent),
            "currently_due_units": len(pending),
            "units_with_failures": sum(
                entry["failures"] > 0
                for entry in tracked.values()
            ),
            "retained_archive_bytes": sum(
                record["bytes"]
                for record in result["retained_snapshots"]
            ),
            "publication_status": refresh["status"],
            "restored_previous_snapshot":
                result["restored_snapshot"] is not None,
            "remote_reused": result["remote_reused"],
            "failure_state_saved":
                result["remote_failure_state_saved"],
            "available_units": len(inventory),
            "attempted_units": attempted_units,
            "attempted_entries": attempted_entries,
            "refresh_results": refresh["refresh"]["results"],
            "deferred_units": refresh["refresh"]["deferred"],
            "potential_channels": len(targets),
            **coverage,
            "retained_snapshots": len(
                result["retained_snapshots"]
            ),
            "remote_objects": len(manager.keys())
        }

        print(json.dumps(summary, indent=2))

        summary_path = os.environ.get("GITHUB_STEP_SUMMARY")

        if summary_path:
            with open(
                summary_path, "a", encoding="utf-8"
            ) as stream:

                stream.write("## Rolling EPG refresh\n\n")
                stream.write("| Metric | Result |\n")
                stream.write("|---|---|\n")

                for key, value in summary.items():
                    if isinstance(value, (list, dict)):
                        continue

                    label = key.replace("_", " ").title()

                    stream.write(
                        f"| {label} | {value} |\n"
                    )

                stream.write("\n### Priority channels\n\n")

                for cid, current in coverage[
                    "priority_channels"
                ].items():
                    status = "Current" if current else "Missing"

                    stream.write(
                        f"- {cid}: {status}\n"
                    )

                stream.write("\n### Refresh results\n\n")

                for item in summary["refresh_results"]:
                    stream.write(
                        f"- {item['unit']}: "
                        f"{item['status']}\n"
                    )

                    if "expected_channels" in item:
                        stream.write(
                            f"  - Current schedules: "
                            f"{item['current_matched_channels']}/"
                            f"{item['expected_channels']}\n"
                        )

                        stream.write(
                            f"  - Protected old schedules: "
                            f"{item['preserved_channels']}\n"
                        )

                        missing = item["missing_ids"]

                        stream.write(
                            "  - Missing: "
                            + (", ".join(missing) or "None")
                            + "\n"
                        )

        print("BOUNDED ROLLING REFRESH COMPLETED")


if __name__ == "__main__":
    main(sys.argv[1])
