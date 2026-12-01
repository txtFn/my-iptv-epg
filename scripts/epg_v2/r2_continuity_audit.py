"""Inspect retained R2 snapshots without changing storage."""

import gzip
import hashlib
import json
import tempfile
import time

from pathlib import Path

from scripts.epg_v2.coordinator import (
    parser_revision, matching_context
)

from scripts.epg_v2.r2_rolling_service import (
    SITES, RULES, PREFIX
)

from scripts.epg_v2.r2_storage import R2Storage

from scripts.epg_v2.r2_manager import (
    R2Manager, restore_archive
)

from scripts.epg_v2.state import load_state
from scripts.epg_v2.freshness import analyze


def main():
    repo = Path(__file__).resolve().parents[2]

    ids = set(json.loads(
        (
            repo / "scripts/epg_v2/"
            "validation_playlist_ids.json"
        ).read_text()
    ))

    revision = parser_revision(repo, SITES)

    context = hashlib.sha256(
        f"{matching_context(ids, RULES)}:{revision}"
        .encode()
    ).hexdigest()

    manager = R2Manager(R2Storage(), PREFIX)

    records, _ = manager.read_index()

    assert records, "No retained snapshots"

    print("Expected cache revision:", revision)
    print("Retained snapshots:", len(records))

    latest_compatible = False

    known_revisions = ['258fb3dd5080e840996f5e0a364e1ec6bd5dadf90453f711344ede0983041bfd', '517f37f475ebe4a95234d1255bfb973a80a9ca3a907dfa200b69cf7c73793dbc']

    now = int(time.time())

    for index, record in enumerate(records, 1):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)

            archive = root / "snapshot.zip"
            workspace = root / "workspace"

            manager.download(record, archive)

            restore_archive(archive, workspace)

            report = json.loads(
                (workspace / "refresh-report.json")
                .read_text()
            )

            state = load_state(
                workspace / "state.json"
            )

            saved_context = json.loads(
                (workspace / "context.json")
                .read_text()
            )["matching_context"]

            with gzip.open(
                workspace / "guide.xml.gz", "rb"
            ) as stream:
                guide = analyze(stream, now)

            saved_revision = report["cache_revision"]

            cache = (
                workspace / "cache-revisions"
                / hashlib.sha256(
                    saved_revision.encode()
                ).hexdigest()
            )

            attempted = sum(
                entry["last_attempt"] is not None
                for entry in state["units"].values()
            )

            current = sum(
                info["has_current_schedule"]
                for info in guide["channels"].values()
            )

            compatible = (
                saved_revision == revision
                and saved_context == context
            )

            print(json.dumps({
                "snapshot": index,
                "cache_revision": saved_revision,
                "compatible_with_new_code": compatible,
                "known_download_compatible":
                    saved_revision in known_revisions,
                "stored_context_valid":
                    saved_context == hashlib.sha256(
                        f"{matching_context(ids, RULES)}:"
                        f"{saved_revision}".encode()
                    ).hexdigest(),
                "historically_attempted_units": attempted,
                "cached_guide_files": len(
                    list(cache.glob("*.xml"))
                ),
                "current_channels": current,
                "programmes": guide["total_programmes"],
                "archive_bytes": record["bytes"]
            }, indent=2))

            if index == 1:
                latest_compatible = compatible

    assert latest_compatible, (
        "Latest snapshot context mismatch"
    )

    print("LATEST SNAPSHOT COMPATIBILITY PASSED")
    print("READ-ONLY R2 RECOVERY AUDIT COMPLETE")
    print("No R2 objects uploaded or deleted")


if __name__ == "__main__":
    main()
