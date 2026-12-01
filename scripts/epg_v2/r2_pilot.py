"""Integrated synthetic refresh and R2 persistence pilot."""

import json
import os
import sys
import tempfile

from pathlib import Path

from scripts.epg_v2.cloud_validation import (
    NOW, INVENTORY, IDS, grab
)

from scripts.epg_v2.r2_storage import R2Storage
from scripts.epg_v2.r2_manager import R2Manager
from scripts.epg_v2.r2_coordinator import run_persistent_cycle
from scripts.epg_v2.state import load_state


def exercise(storage, prefix, mode):
    manager = R2Manager(storage, prefix)

    def cycle(workspace, downloader, now):
        return run_persistent_cycle(
            manager,
            INVENTORY,
            IDS,
            workspace,
            downloader,
            budget_seconds=60,
            limit=1,
            clock=lambda: now,
            cache_revision="integrated-pilot-v1"
        )

    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)

        if mode == "seed":

            assert not manager.keys()

            result = cycle(
                root / "initial",
                grab,
                NOW
            )

            assert result["remote_saved"]
            assert result["restored_snapshot"] is None

            assert result["refresh"]["refresh"]["results"] == [
                {
                    "unit": "example.com@0",
                    "status": "success"
                }
            ]

            print(json.dumps(result, indent=2))
            print("INITIAL R2 REFRESH PASSED")

            return

        if mode != "resume":
            raise ValueError("Invalid pilot mode")

        assert len(manager.read_index()[0]) == 1

        def forbidden(*args):
            raise AssertionError("Unexpected download")

        result = cycle(
            root / "recovered",
            forbidden,
            NOW
        )

        assert result["restored_snapshot"] is not None
        assert result["remote_saved"]

        assert not (
            result["refresh"]["refresh"]["selected"]
        )

        print("INDEPENDENT R2 WORKSPACE RECOVERY PASSED")
        print("REDUNDANT DOWNLOAD PREVENTION PASSED")

        calls = []

        def tracked_grab(metadata, candidate, timeout):
            calls.append(metadata["site"])
            grab(metadata, candidate, timeout)

        later = NOW + 13 * 3600

        result = cycle(
            root / "refreshed",
            tracked_grab,
            later
        )

        assert calls == ["example.com"]
        assert result["remote_saved"]

        state = load_state(
            root / "refreshed/state.json"
        )

        assert (
            state["units"]["example.com@0"]
            ["last_success"] == later
        )

        print("SCHEDULED REFRESH PASSED")

        verified = root / "verified"

        assert manager.restore_latest(verified)

        restored_state = load_state(
            verified / "state.json"
        )

        assert restored_state == state

        assert (
            verified / "guide.xml.gz"
        ).read_bytes() == (
            root / "refreshed/guide.xml.gz"
        ).read_bytes()

        records, _ = manager.read_index()

        assert 1 <= len(records) <= 3

        print("UPDATED STATE PERSISTENCE PASSED")
        print("RESTORED GUIDE INTEGRITY PASSED")

        for key in sorted(manager.keys()):
            storage.delete_validation_object(key)

        assert not manager.keys()

        print("VALIDATION CLEANUP PASSED")
        print("INTEGRATED R2 REFRESH PILOT PASSED")


if __name__ == "__main__":
    run = os.environ["GITHUB_RUN_ID"]
    attempt = os.environ["GITHUB_RUN_ATTEMPT"]

    assert run.isdecimal()
    assert attempt.isdecimal()

    exercise(
        R2Storage(),
        f"validation/pilot-{run}-{attempt}/",
        sys.argv[1]
    )
