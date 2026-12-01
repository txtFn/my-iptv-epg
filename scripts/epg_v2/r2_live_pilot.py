"""Private live-provider EPG refresh validation."""

import gzip
import json
import os
import subprocess
import sys
import tempfile
import time

from pathlib import Path

from scripts.epg_v2.aliases import PRIORITY_CHANNEL_ALIASES
from scripts.epg_v2.inventory import (
    build_inventory, read_channels
)
from scripts.epg_v2.coordinator import parser_revision
from scripts.epg_v2.runner import Grabber
from scripts.epg_v2.r2_storage import R2Storage
from scripts.epg_v2.r2_manager import R2Manager
from scripts.epg_v2.r2_coordinator import run_persistent_cycle
from scripts.epg_v2.freshness import analyze
from scripts.epg_v2.state import load_state


IDS = {
    "CartoonNetworkAsia.sg@HD",
    "MeTVToons.us@SD"
}

RULES = PRIORITY_CHANNEL_ALIASES
SITES = sorted({rule.site for rule in RULES})


def inventory_for_pilot(repo):
    inventory = build_inventory(
        repo / "sites",
        SITES,
        IDS,
        chunk_size=1,
        aliases=RULES
    )

    selected = {}

    for rule in RULES:
        channels = read_channels(
            repo / "sites" / rule.site
        )

        matches = [
            i for i, channel in enumerate(channels)
            if channel.get("site_id") == rule.site_id
            and channel.get("lang") == "en"
            and (
                channel.get("xmltv_id") or rule.site_id
            ) == rule.source_id
        ]

        assert matches, rule.site

        unit = f"{rule.site}@{matches[0]}"
        metadata = inventory[unit]

        assert rule.target_id in metadata["matched_ids"]

        selected[unit] = metadata

        print(
            "Selected:",
            unit,
            "->",
            rule.target_id
        )

    assert len(selected) == 3

    return selected


def verify_guide(workspace):
    with gzip.open(
        workspace / "guide.xml.gz", "rb"
    ) as stream:
        report = analyze(stream, int(time.time()))

    assert set(report["channels"]) == IDS
    assert report["invalid_programmes"] == 0
    assert report["orphan_programmes"] == 0
    assert report["duplicate_programmes"] == 0

    for cid in sorted(IDS):
        info = report["channels"][cid]

        print("\nChannel:", cid)
        print("Usable programmes:", info["usable_programmes"])
        print("Current schedule:", info["has_current_schedule"])

        assert info["has_current_schedule"], cid


def main(mode):
    repo = Path(__file__).resolve().parents[2]

    inventory = inventory_for_pilot(repo)

    if mode == "plan":
        print("LIVE PILOT INVENTORY VALIDATION PASSED")
        return

    assert mode in ("seed", "resume")

    revision = parser_revision(repo, SITES)

    run = os.environ["GITHUB_RUN_ID"]
    attempt = os.environ["GITHUB_RUN_ATTEMPT"]

    assert run.isdecimal()
    assert attempt.isdecimal()

    storage = R2Storage()

    # Prevent storage credentials from being inherited
    # by the external EPG downloader.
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
        f"validation/live-pilot-{run}-{attempt}/"
    )

    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)

        workspace = root / "workspace"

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

            downloader = Grabber(
                repo,
                help_result.stdout + help_result.stderr,
                chunk_size=1
            )

        else:
            original = root / "original"

            assert manager.restore_latest(original)

            verify_guide(original)

            previous_state = load_state(
                original / "state.json"
            )

            def downloader(*args):
                raise AssertionError(
                    "Unexpected redundant provider download"
                )

        result = run_persistent_cycle(
            manager,
            inventory,
            IDS,
            workspace,
            downloader,
            aliases=RULES,
            budget_seconds=600,
            limit=3,
            cache_revision=revision
        )

        print(json.dumps(result, indent=2))

        assert result["remote_saved"]
        assert result["refresh"]["status"] == "published"

        verify_guide(workspace)

        if mode == "seed":
            assert result["restored_snapshot"] is None

            results = result["refresh"]["refresh"]["results"]

            successful = {
                inventory[item["unit"]]["site"]
                for item in results
                if item["status"] == "success"
            }

            assert "tvinsider.com" in successful

            assert successful.intersection({
                "singtel.com", "starhubtvplus.com"
            })

            print("LIVE PROVIDER REFRESH PASSED")
            print("PRIVATE R2 SNAPSHOT SAVED")

            return

        assert result["restored_snapshot"] is not None

        assert not result["refresh"]["refresh"]["selected"]

        assert load_state(
            workspace / "state.json"
        ) == previous_state

        print("LIVE EPG STATE RECOVERY PASSED")
        print("REDUNDANT DOWNLOAD PREVENTION PASSED")

        for key in sorted(manager.keys()):
            storage.delete_validation_object(key)

        assert not manager.keys()

        print("TEMPORARY STORAGE CLEANUP PASSED")
        print("LIVE CLOUD EPG PILOT PASSED")


if __name__ == "__main__":
    main(sys.argv[1])
