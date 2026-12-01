"""Synthetic cloud persistence validation."""

import datetime as dt
import hashlib
import json
import sys
import xml.etree.ElementTree as ET

from pathlib import Path

from scripts.epg_v2.coordinator import run_cycle
from scripts.epg_v2.state import load_state


NOW = 1796100000
UNIT = "example.com@0"
IDS = {"ValidationChannel.us@SD"}

INVENTORY = {
    UNIT: {
        "site": "example.com",
        "chunk": 0,
        "channel_count": 1,
        "playlist_matches": 1,
        "matched_ids": sorted(IDS),
        "fingerprint": "cloud-validation-fixture"
    }
}


def fmt(value):
    return dt.datetime.fromtimestamp(
        value, dt.timezone.utc
    ).strftime("%Y%m%d%H%M%S +0000")


def grab(metadata, candidate, timeout):
    cid = next(iter(IDS))

    root = ET.Element("tv")
    ET.SubElement(root, "channel", {"id": cid})

    for hour in range(-1, 48):
        start = NOW + hour * 3600

        p = ET.SubElement(
            root,
            "programme",
            {
                "channel": cid,
                "start": fmt(start),
                "stop": fmt(start + 3600)
            }
        )

        ET.SubElement(p, "title").text = (
            f"Synthetic programme {hour}"
        )

    ET.ElementTree(root).write(candidate)


def checksum(path):
    return hashlib.sha256(
        path.read_bytes()
    ).hexdigest()


def cycle(workspace, downloader):
    return run_cycle(
        INVENTORY,
        IDS,
        workspace,
        downloader,
        budget_seconds=60,
        limit=1,
        clock=lambda: NOW,
        cache_revision="cloud-fixture-v1"
    )


def seed(workspace):
    assert not workspace.exists()

    report = cycle(workspace, grab)

    assert report["status"] == "published"
    assert report["refresh"]["results"] == [
        {"unit": UNIT, "status": "success"}
    ]

    manifest = {
        str(path.relative_to(workspace)): checksum(path)
        for path in sorted(workspace.rglob("*"))
        if path.is_file()
        and path.name != "refresh.lock"
    }

    (workspace / "manifest.json").write_text(
        json.dumps(manifest, indent=2)
    )

    print(json.dumps(report, indent=2))
    print("CLOUD WORKSPACE SEED PASSED")


def resume(workspace):
    manifest = json.loads(
        (workspace / "manifest.json").read_text()
    )

    for name, expected in manifest.items():
        path = workspace / name

        assert path.is_file(), name
        assert checksum(path) == expected, name

        print("PASS: Restored", name)

    previous_state = load_state(
        workspace / "state.json"
    )

    previous_guide = checksum(
        workspace / "guide.xml.gz"
    )

    def forbidden_download(*args):
        raise AssertionError(
            "Unexpected redundant download"
        )

    report = cycle(
        workspace,
        forbidden_download
    )

    assert report["status"] == "published"
    assert not report["refresh"]["selected"]
    assert not report["refresh"]["results"]
    assert not report["matching_context_changed"]

    assert load_state(
        workspace / "state.json"
    ) == previous_state

    assert checksum(
        workspace / "guide.xml.gz"
    ) == previous_guide

    assert (
        report["publication"]["publication"]
        ["current_channels"] == 1
    )

    print(json.dumps(report, indent=2))
    print("CROSS-RUNNER STATE RECOVERY PASSED")
    print("REDUNDANT DOWNLOAD PREVENTION PASSED")
    print("DETERMINISTIC PUBLICATION PASSED")


if __name__ == "__main__":
    mode, directory = sys.argv[1:]
    workspace = Path(directory)

    if mode == "seed":
        seed(workspace)
    elif mode == "resume":
        resume(workspace)
    else:
        raise ValueError("Unknown validation mode")
