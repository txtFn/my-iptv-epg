"""Validate durable compressed cloud snapshots."""

import json
import sys
import tempfile

from pathlib import Path

from scripts.epg_v2.cloud_validation import seed, cycle
from scripts.epg_v2.snapshot import pack, restore
from scripts.epg_v2.state import load_state


def prepare(destination, previous=None):
    destination = Path(destination)

    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        workspace = root / "workspace"

        history = 0

        if previous is None:
            seed(workspace)

        else:
            restored = restore(previous, workspace)

            history = restored["projected_write_bytes"]

            old_state = load_state(
                workspace / "state.json"
            )

            old_guide = (
                workspace / "guide.xml.gz"
            ).read_bytes()

            def forbidden_download(*args):
                raise AssertionError(
                    "Unexpected redundant download"
                )

            result = cycle(
                workspace, forbidden_download
            )

            assert result["status"] == "published"
            assert not result["refresh"]["selected"]

            assert load_state(
                workspace / "state.json"
            ) == old_state

            assert (
                workspace / "guide.xml.gz"
            ).read_bytes() == old_guide

            print("PREVIOUS SNAPSHOT RECOVERY PASSED")
            print("REDUNDANT DOWNLOAD PREVENTION PASSED")

        budget = pack(
            workspace,
            destination,
            history_bytes=history
        )

        verified = root / "verified"

        assert restore(
            destination, verified
        ) == budget

        assert (
            workspace / "guide.xml.gz"
        ).read_bytes() == (
            verified / "guide.xml.gz"
        ).read_bytes()

        assert budget["previous_write_bytes"] == history

        assert (
            budget["projected_write_bytes"]
            == history + budget["snapshot_bytes"]
        )

        print(json.dumps(budget, indent=2))

        print("SNAPSHOT INTEGRITY PASSED")
        print("CUMULATIVE STORAGE ACCOUNTING PASSED")

        return budget


if __name__ == "__main__":
    args = sys.argv[1:]

    if len(args) == 1:
        prepare(Path(args[0]))

    elif len(args) == 2:
        prepare(Path(args[0]), Path(args[1]))

    else:
        raise ValueError(
            "Expected destination and optional previous snapshot"
        )
