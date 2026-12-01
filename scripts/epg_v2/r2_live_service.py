"""Bounded persistent live EPG validation service."""

import json
import os
import subprocess
import tempfile

from pathlib import Path

from scripts.epg_v2.r2_live_pilot import (
    IDS, RULES, SITES,
    inventory_for_pilot,
    verify_guide
)

from scripts.epg_v2.coordinator import parser_revision
from scripts.epg_v2.runner import Grabber
from scripts.epg_v2.r2_storage import R2Storage
from scripts.epg_v2.r2_manager import R2Manager
from scripts.epg_v2.r2_coordinator import run_persistent_cycle


PREFIX = "validation/live-retained-v1/"
MAX_WORKSPACE_BYTES = 16 * 1024**2


def validate(workspace):
    size = sum(
        path.stat().st_size
        for path in workspace.rglob("*")
        if path.is_file()
    )

    if size > MAX_WORKSPACE_BYTES:
        raise ValueError(
            "Live pilot workspace exceeds size limit"
        )

    verify_guide(workspace)

    print("PRE-COMMIT GUIDE VALIDATION PASSED")


def main():
    repo = Path(__file__).resolve().parents[2]

    inventory = inventory_for_pilot(repo)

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

    def download(metadata, candidate, timeout):
        nonlocal grabber

        if grabber is None:
            help_result = subprocess.run(
                ["npm", "run", "grab", "--", "--help"],
                cwd=repo,
                capture_output=True,
                text=True,
                check=True,
                timeout=60
            )

            grabber = Grabber(
                repo,
                help_result.stdout + help_result.stderr,
                chunk_size=1
            )

        grabber(metadata, candidate, timeout)

    with tempfile.TemporaryDirectory() as temporary:
        workspace = Path(temporary) / "workspace"

        result = run_persistent_cycle(
            manager,
            inventory,
            IDS,
            workspace,
            download,
            aliases=RULES,
            budget_seconds=600,
            limit=3,
            cache_revision=revision,
            validate_publication=validate,
            skip_unchanged=True
        )

        print(json.dumps(result, indent=2))

        if not result["remote_saved"]:
            raise RuntimeError(
                "No validated remote publication"
            )

        if result["remote_reused"]:
            print("UNCHANGED REMOTE SNAPSHOT REUSED")

        else:
            print("VALIDATED SNAPSHOT SAVED")

        print("Retained snapshots:", len(
            result["retained_snapshots"]
        ))

        print("Remote objects:", len(manager.keys()))

        print("PERSISTENT LIVE EPG REFRESH PASSED")


if __name__ == "__main__":
    main()
