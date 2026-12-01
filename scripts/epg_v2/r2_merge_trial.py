"""Read-only recovery of compatible EPG cache units."""

import gzip
import hashlib
import json
import shutil
import sys
import tempfile
import time

from pathlib import Path

from scripts.epg_v2.coordinator import (
    parser_revision, matching_context
)
from scripts.epg_v2.full_inventory import plan_full_inventory
from scripts.epg_v2.r2_rolling_service import (
    SITES, RULES, PREFIX
)
from scripts.epg_v2.r2_storage import R2Storage
from scripts.epg_v2.r2_manager import R2Manager, restore_archive
from scripts.epg_v2.pipeline import guide_path
from scripts.epg_v2.state import load_state, save_state
from scripts.epg_v2.freshness import analyze
from scripts.epg_v2.fallback import publish_with_fallback


OLD_REVISION = (
    "517f37f475ebe4a95234d1255bfb973a8"
    "0a9ca3a907dfa200b69cf7c73793dbc"
)


def cache_path(workspace, revision):
    return (
        workspace / "cache-revisions"
        / hashlib.sha256(revision.encode()).hexdigest()
    )


def current_channels(path, now):
    with gzip.open(path, "rb") as stream:
        report = analyze(stream, now)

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

    return current, report["total_programmes"]


def verify_context(workspace, ids, revision):
    expected = hashlib.sha256(
        f"{matching_context(ids, RULES)}:{revision}"
        .encode()
    ).hexdigest()

    actual = json.loads(
        (workspace / "context.json").read_text()
    )["matching_context"]

    if actual != expected:
        raise ValueError("Snapshot matching context mismatch")


def main(commit=False):
    repo = Path(__file__).resolve().parents[2]

    ids = set(json.loads(
        (
            repo / "scripts/epg_v2/"
            "validation_playlist_ids.json"
        ).read_text()
    ))

    inventory, _, _ = plan_full_inventory(
        repo, ids, SITES, RULES
    )

    revision = parser_revision(repo, SITES)

    manager = R2Manager(R2Storage(), PREFIX)
    records, _ = manager.read_index()

    assert records, "No retained snapshots"

    original_index = json.dumps(
        records, sort_keys=True
    )

    now = int(time.time())

    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)

        latest = root / "latest"
        older = None

        for index, record in enumerate(records):
            archive = root / f"snapshot-{index}.zip"

            manager.download(record, archive)

            destination = (
                latest if index == 0
                else root / f"older-{index}"
            )

            restore_archive(archive, destination)

            report = json.loads(
                (destination / "refresh-report.json")
                .read_text()
            )

            saved_revision = report["cache_revision"]

            if index == 0:
                assert saved_revision == revision

            elif saved_revision == OLD_REVISION:
                older = destination
                break

        assert older is not None, (
            "Compatible historical snapshot unavailable"
        )

        verify_context(latest, ids, revision)
        verify_context(older, ids, OLD_REVISION)

        latest_current, latest_programmes = current_channels(
            latest / "guide.xml.gz", now
        )

        old_current, old_programmes = current_channels(
            older / "guide.xml.gz", now
        )

        latest_state = load_state(latest / "state.json")
        old_state = load_state(older / "state.json")

        latest_cache = cache_path(latest, revision)
        old_cache = cache_path(older, OLD_REVISION)

        imported = []
        overlaps = []
        skipped = []

        for unit, previous in sorted(
            old_state["units"].items()
        ):
            if previous["last_attempt"] is None:
                continue

            if unit not in inventory:
                skipped.append(unit)
                continue

            metadata = inventory[unit]

            if (
                previous.get("fingerprint")
                != metadata["fingerprint"]
            ):
                skipped.append(unit)
                continue

            existing = latest_state["units"].get(unit)

            source = guide_path(
                old_cache, unit, metadata
            )

            destination = guide_path(
                latest_cache, unit, metadata
            )

            if destination.exists() or (
                existing is not None
                and existing["last_attempt"] is not None
            ):
                overlaps.append(unit)
                continue

            if not source.is_file():
                skipped.append(unit)
                continue

            with source.open("rb") as stream:
                freshness = analyze(stream, now)

            if any(
                freshness[field]
                for field in (
                    "invalid_programmes",
                    "duplicate_programmes",
                    "orphan_programmes"
                )
            ):
                skipped.append(unit)
                continue

            if not any(
                info["has_current_schedule"]
                for info in freshness["channels"].values()
            ):
                skipped.append(unit)
                continue

            destination.parent.mkdir(
                parents=True, exist_ok=True
            )

            shutil.copyfile(source, destination)

            latest_state["units"][unit] = previous
            imported.append(unit)

        save_state(
            latest / "state.json",
            latest_state
        )

        output = root / "combined-guide.xml.gz"

        publication = publish_with_fallback(
            inventory,
            latest_cache,
            root / "unused-fallback",
            {},
            ids,
            output,
            now,
            aliases=RULES
        )

        combined, programmes = current_channels(
            output, now
        )

        lost_latest = latest_current - combined
        lost_older = old_current - combined

        priority = {
            rule.target_id: rule.target_id in combined
            for rule in RULES
        }

        result = {
            "validation_only": True,
            "latest_current_channels": len(latest_current),
            "older_current_channels": len(old_current),
            "theoretical_union": len(
                latest_current | old_current
            ),
            "combined_current_channels": len(combined),
            "combined_programmes": programmes,
            "recovered_additional_channels": len(
                combined - latest_current
            ),
            "lost_latest_channels": sorted(lost_latest),
            "older_channels_not_recovered": sorted(lost_older),
            "imported_cache_units": imported,
            "imported_unit_count": len(imported),
            "overlapping_units_preserved": len(overlaps),
            "skipped_units": skipped,
            "historically_attempted_units": sum(
                entry["last_attempt"] is not None
                for entry in latest_state["units"].values()
            ),
            "priority_channels": priority,
            "coverage_percent": round(
                100 * len(combined)
                / len({
                    cid
                    for metadata in inventory.values()
                    for cid in metadata["matched_ids"]
                }),
                2
            ),
            "publication": publication,
            "r2_writes": 0,
            "provider_downloads": 0
        }

        print(json.dumps(result, indent=2))

        assert imported, "No historical units recovered"
        assert not lost_latest, "Latest coverage regression"
        assert all(priority.values()), "Priority coverage lost"
        assert len(combined) > len(latest_current)

        print("READ-ONLY SNAPSHOT MERGE TRIAL PASSED")
        assert not lost_older, (
            "Historical coverage regression"
        )

        if not commit:
            print("No R2 objects modified")
            return

        print("=== PREPARING RECOVERED SNAPSHOT ===")

        current_records, _ = manager.read_index()

        assert json.dumps(
            current_records, sort_keys=True
        ) == original_index, (
            "Remote snapshots changed during recovery"
        )

        shutil.copyfile(
            output,
            latest / "guide.xml.gz"
        )

        report_path = latest / "refresh-report.json"

        report = json.loads(
            report_path.read_text()
        )

        report.update({
            "status": "published",
            "publication": publication,
            "publication_error": None,
            "matching_context_changed": False,
            "quarantined_units": [],
            "cache_revision": revision,
            "refresh": {
                "selected": [],
                "reset_units": [],
                "results": [],
                "deferred": []
            },
            "recovery": {
                "imported_units": imported,
                "current_channels": len(combined),
                "provider_downloads": 0
            }
        })

        report_path.write_text(
            json.dumps(report, indent=2)
        )

        def checksum(path):
            return hashlib.sha256(
                path.read_bytes()
            ).hexdigest()

        expected_files = {}

        for name in (
            "state.json",
            "context.json",
            "refresh-report.json",
            "guide.xml.gz"
        ):
            expected_files[name] = checksum(
                latest / name
            )

        for cached in latest_cache.glob("*.xml"):
            relative = str(
                cached.relative_to(latest)
            )

            expected_files[relative] = checksum(
                cached
            )

        print("Files to verify:", len(expected_files))
        print("Current channels:", len(combined))
        print("Recovered units:", len(imported))

        print("=== COMMITTING RECOVERED SNAPSHOT ===")

        saved = manager.save(latest)

        assert saved, "Snapshot commit failed"

        print("=== INDEPENDENT REMOTE RESTORATION ===")

        restored = root / "committed-recovery"

        fresh_manager = R2Manager(
            R2Storage(), PREFIX
        )

        recovered_record = fresh_manager.restore_latest(
            restored
        )

        assert recovered_record == saved[0], (
            "Unexpected restored snapshot"
        )

        for relative, expected in expected_files.items():
            actual = checksum(
                restored / relative
            )

            assert actual == expected, (
                f"Checksum mismatch: {relative}"
            )

        restored_state = load_state(
            restored / "state.json"
        )

        restored_channels, restored_programmes = (
            current_channels(
                restored / "guide.xml.gz",
                now
            )
        )

        assert restored_channels == combined
        assert restored_programmes == programmes

        verify_context(
            restored, ids, revision
        )

        final = {
            "recovery_committed": True,
            "remote_restoration_verified": True,
            "verified_files": len(expected_files),
            "current_channels": len(restored_channels),
            "programmes": restored_programmes,
            "historically_attempted_units": sum(
                entry["last_attempt"] is not None
                for entry in restored_state["units"].values()
            ),
            "priority_channels": priority,
            "retained_snapshots": len(saved),
            "retained_archive_bytes": sum(
                record["bytes"] for record in saved
            ),
            "provider_downloads": 0
        }

        print(json.dumps(final, indent=2))

        print("RECOVERED SNAPSHOT COMMIT PASSED")
        print("REMOTE CHECKSUM VERIFICATION PASSED")
        print("PERSISTENT RECOVERY COMPLETE")


if __name__ == "__main__":
    if sys.argv[1:] not in ([], ["--commit"]):
        raise ValueError("Invalid recovery arguments")

    main(commit=sys.argv[1:] == ["--commit"])
