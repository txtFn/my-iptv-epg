"""Isolated, checksum-verified EPG inventory expansion."""

import copy
import gzip
import hashlib
import json
import shutil
import tempfile
import time

from pathlib import Path

from scripts.epg_v2.coordinator import (
    matching_context, atomic_json
)

from scripts.epg_v2.pipeline import (
    reconcile, guide_path
)

from scripts.epg_v2.state import (
    load_state, save_state
)

from scripts.epg_v2.freshness import analyze
from scripts.epg_v2.fallback import publish_with_fallback

from scripts.epg_v2.full_inventory import (
    plan_full_inventory
)

from scripts.epg_v2.revision import (
    parser_revision, LEGACY_CACHE_REVISION
)


def checksum(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(
            stream, "sha256"
        ).hexdigest()


def context_value(ids, aliases, revision):
    context = matching_context(ids, aliases)

    return hashlib.sha256(
        f"{context}:{revision}".encode()
    ).hexdigest()


def cache_path(workspace, revision):
    return (
        Path(workspace)
        / "cache-revisions"
        / hashlib.sha256(revision.encode()).hexdigest()
    )


def current_ids(path, now):
    with gzip.open(path, "rb") as stream:
        report = analyze(stream, now)

    return {
        cid
        for cid, item in report["channels"].items()
        if item["declared"]
        and item["has_current_schedule"]
    }


def check_compatibility(pilot, expanded):

    for unit, old in pilot.items():

        if unit not in expanded:
            raise ValueError(f"Missing old unit: {unit}")

        new = expanded[unit]

        if (
            old["fingerprint"] != new["fingerprint"]
            or set(old["matched_ids"])
                != set(new["matched_ids"])
            or old["download_channels"]
                != new["download_channels"]
            or old["playlist_matches"]
                != new["playlist_matches"]
        ):
            raise ValueError(
                f"Incompatible existing unit: {unit}"
            )


def migrate(
    source, destination,
    pilot, expanded, ids, aliases,
    old_revision, new_revision, now
):
    source = Path(source)
    destination = Path(destination)

    if destination.exists():
        raise ValueError("Destination must be new")

    if old_revision == new_revision:
        raise ValueError("Expected a new cache namespace")

    check_compatibility(pilot, expanded)

    old_context = json.loads(
        (source / "context.json").read_text()
    )["matching_context"]

    if old_context != context_value(
        ids, aliases, old_revision
    ):
        raise ValueError("Source context mismatch")

    original = load_state(source / "state.json")

    if set(original["units"]) != set(pilot):
        raise ValueError("Unexpected historical unit inventory")

    old_cache = cache_path(source, old_revision)
    new_cache = cache_path(destination, new_revision)

    baseline = current_ids(
        source / "guide.xml.gz", now
    )

    if not baseline:
        raise ValueError("No current baseline schedules")

    destination.mkdir(parents=True)
    new_cache.mkdir(parents=True)

    hashes = {}

    for unit, metadata in sorted(pilot.items()):

        entry = original["units"][unit]

        if entry.get("fingerprint") != metadata["fingerprint"]:
            raise ValueError(
                f"Historical fingerprint mismatch: {unit}"
            )

        old = guide_path(old_cache, unit, metadata)

        if not old.is_file():

            if entry.get("coverage_until") is not None:
                raise ValueError(
                    f"Expected cached guide missing: {unit}"
                )

            continue

        with old.open("rb") as stream:
            analyze(stream, now)

        new = guide_path(
            new_cache, unit, expanded[unit]
        )

        shutil.copyfile(old, new)

        expected = checksum(old)

        if checksum(new) != expected:
            raise ValueError(f"Cache copy mismatch: {unit}")

        hashes[unit] = expected

    state = copy.deepcopy(original)

    reset = reconcile(
        state, expanded, new_cache, now
    )

    for unit in pilot:

        if state["units"][unit] != original["units"][unit]:
            raise ValueError(
                f"Historical state changed: {unit}"
            )

    additional = set(expanded) - set(pilot)

    for unit in additional:

        entry = state["units"][unit]

        if (
            entry["last_attempt"] is not None
            or entry["last_success"] is not None
        ):
            raise ValueError(
                f"Unexpected new-unit history: {unit}"
            )

    save_state(
        destination / "state.json", state
    )

    atomic_json(
        destination / "context.json",
        {
            "matching_context": context_value(
                ids, aliases, new_revision
            )
        }
    )

    publication = publish_with_fallback(
        expanded,
        new_cache,
        destination / "legacy-fallback",
        {},
        ids,
        destination / "guide.xml.gz",
        now,
        aliases=aliases
    )

    current = current_ids(
        destination / "guide.xml.gz", now
    )

    lost = baseline - current

    if lost:
        raise ValueError(
            f"Migration lost {len(lost)} current channels"
        )

    report = {
        "status": "published",
        "playlist_ids": len(ids),
        "relevant_units": len(expanded),
        "matching_context_changed": False,
        "refresh": {
            "selected": [],
            "reset_units": reset,
            "results": [],
            "deferred": []
        },
        "publication": publication,
        "publication_error": None,
        "quarantined_units": [],
        "cache_revision": new_revision
    }

    atomic_json(
        destination / "refresh-report.json",
        report
    )

    return {
        "preserved_units": len(pilot),
        "new_units": len(additional),
        "verified_cache_files": len(hashes),
        "baseline_current_channels": len(baseline),
        "migrated_current_channels": len(current),
        "lost_current_channels": len(lost),
        "cache_hashes": hashes
    }


EXPANDED_PREFIX = "validation/rolling-full-v1/"


def require_empty_namespace(manager):
    records, etag = manager.read_index()

    if records or etag is not None or manager.keys():
        raise ValueError(
            "Expanded namespace already contains data"
        )


def seed_expanded(manager, workspace):
    require_empty_namespace(manager)

    records = manager.save(workspace)

    if len(records) != 1:
        raise ValueError("Unexpected seed snapshot count")

    return records[0]


def main(commit=False):
    from scripts.epg_v2.r2_storage import R2Storage

    from scripts.epg_v2.r2_manager import (
        R2Manager, pack, make_archive, restore_archive
    )

    from scripts.epg_v2.r2_rolling_service import (
        SITES, RULES, PREFIX
    )

    repo = Path.cwd()

    document = json.loads(
        (
            repo
            / "scripts/epg_v2/validation_playlist_ids.json"
        ).read_text()
    )

    if isinstance(document, dict):

        candidates = [
            value for value in document.values()
            if isinstance(value, list)
            and len(value) == 11590
            and all(isinstance(item, str) for item in value)
        ]

        assert len(candidates) == 1
        document = candidates[0]

    ids = set(document)
    assert len(ids) == 11590

    all_sites = sorted({
        path.parent.name
        for path in (repo / "sites").glob("*/*.config.js")
        if path.name == path.parent.name + ".config.js"
    })

    pilot, _, _ = plan_full_inventory(
        repo, ids, SITES, RULES
    )

    expanded, _, inventory_report = plan_full_inventory(
        repo, ids, all_sites, RULES
    )

    assert len(pilot) == 56
    assert len(expanded) == 376

    old_revision = parser_revision(repo, SITES)
    new_revision = parser_revision(repo, all_sites)

    assert old_revision == LEGACY_CACHE_REVISION

    storage = R2Storage()
    manager = R2Manager(storage, PREFIX)

    expanded_manager = R2Manager(
        storage, EXPANDED_PREFIX
    )

    if commit:
        assert PREFIX != EXPANDED_PREFIX
        require_empty_namespace(expanded_manager)

    before, etag = manager.read_index()
    keys_before = manager.keys()

    assert before, "No committed pilot snapshot"

    with tempfile.TemporaryDirectory() as temporary:

        root = Path(temporary)
        source = root / "source"
        destination = root / "expanded"

        restored = manager.restore_latest(source)

        assert restored == before[0], (
            "Latest snapshot could not be restored"
        )

        now = int(time.time())

        result = migrate(
            source,
            destination,
            pilot,
            expanded,
            ids,
            RULES,
            old_revision,
            new_revision,
            now
        )

        print("=== LOCAL MIGRATION VERIFIED ===")

        snapshot = root / "snapshot"
        archive = root / "expanded.zip"

        pack(
            destination,
            snapshot,
            history_bytes=0
        )

        make_archive(snapshot, archive)

        independent = root / "independent-restore"

        restore_archive(
            archive, independent
        )

        for name in (
            "state.json",
            "context.json",
            "guide.xml.gz"
        ):
            assert checksum(
                destination / name
            ) == checksum(
                independent / name
            ), name

        restored_cache = cache_path(
            independent, new_revision
        )

        hashes = result.pop("cache_hashes")

        for unit, expected in hashes.items():

            path = guide_path(
                restored_cache,
                unit,
                expanded[unit]
            )

            assert checksum(path) == expected, unit

        after, after_etag = manager.read_index()

        assert before == after
        assert etag == after_etag
        assert keys_before == manager.keys()

        result.update({
            "expanded_units": len(expanded),
            "potential_channels":
                inventory_report["safe_matched_ids"],
            "historically_attempted_units": sum(
                entry["last_attempt"] is not None
                for entry in load_state(
                    independent / "state.json"
                )["units"].values()
            ),
            "independently_verified_cache_files": len(hashes),
            "local_snapshot_bytes": archive.stat().st_size,
            "original_remote_index_unchanged": True,
            "provider_downloads": 0,
            "remote_writes": 0
        })

        if commit:
            print("=== COMMITTING EXPANDED SNAPSHOT ===")

            seed = seed_expanded(
                expanded_manager,
                destination
            )

            remote_restore = root / "remote-restore"

            restored_seed = (
                expanded_manager.restore_latest(
                    remote_restore
                )
            )

            assert restored_seed == seed

            for name in (
                "state.json",
                "context.json",
                "guide.xml.gz"
            ):
                assert checksum(
                    destination / name
                ) == checksum(
                    remote_restore / name
                ), name

            remote_cache = cache_path(
                remote_restore, new_revision
            )

            for unit, expected in hashes.items():
                path = guide_path(
                    remote_cache,
                    unit,
                    expanded[unit]
                )

                assert checksum(path) == expected, unit

            remote_state = load_state(
                remote_restore / "state.json"
            )

            assert len(remote_state["units"]) == 376

            assert sum(
                entry["last_attempt"] is not None
                for entry in remote_state["units"].values()
            ) == 56

            assert current_ids(
                destination / "guide.xml.gz", now
            ) == current_ids(
                remote_restore / "guide.xml.gz", now
            )

            final_index, final_etag = manager.read_index()

            assert final_index == before
            assert final_etag == etag
            assert manager.keys() == keys_before

            records, _ = expanded_manager.read_index()

            assert records == [seed]

            result.pop("remote_writes", None)

            result.update({
                "expanded_namespace": EXPANDED_PREFIX,
                "expanded_snapshot_committed": True,
                "independent_remote_restore": True,
                "remote_cache_files_verified": len(hashes),
                "expanded_retained_snapshots": len(records),
                "expanded_remote_objects":
                    len(expanded_manager.keys()),
                "expanded_archive_bytes": seed["bytes"],
                "original_namespace_preserved": True
            })

        print(json.dumps(result, indent=2))

        import os

        summary = os.environ.get("GITHUB_STEP_SUMMARY")

        if summary:
            with open(summary, "a") as stream:
                stream.write(
                    "## Expanded inventory seed\n\n"
                    if commit else
                    "## Expanded inventory migration trial\n\n"
                )
                stream.write("| Metric | Result |\n")
                stream.write("|---|---:|\n")

                for key, value in result.items():
                    stream.write(
                        f"| {key} | {value} |\n"
                    )

    print(
        "EXPANDED SNAPSHOT SEED PASSED"
        if commit else
        "READ-ONLY EXPANSION MIGRATION PASSED"
    )


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--commit", action="store_true"
    )

    main(commit=parser.parse_args().commit)
