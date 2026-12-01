"""Bounded, checksummed EPG workspace snapshots."""

import argparse
import gzip
import hashlib
import json
import os
import re
import shutil
import tempfile

from pathlib import Path

from scripts.epg_v2.storage_budget import (
    check_snapshot,
    MAX_HISTORY_BYTES
)


MAX_RAW_FILE = 128 * 1024**2
MAX_RAW_TOTAL = 4 * 1024**3

REQUIRED = {
    "state.json",
    "context.json",
    "refresh-report.json",
    "guide.xml.gz"
}


def allowed(name):
    return (
        name in REQUIRED
        or re.fullmatch(
            r"(guides|cache-revisions/[0-9a-f]{64})/"
            r"[0-9a-f]{64}\.xml",
            name
        ) is not None
    )


def transfer(source, target, limit):
    digest = hashlib.sha256()
    total = 0

    while True:
        block = source.read(1024 * 1024)

        if not block:
            break

        total += len(block)

        if total > limit:
            raise ValueError("Uncompressed size limit exceeded")

        digest.update(block)
        target.write(block)

    return {
        "bytes": total,
        "sha256": digest.hexdigest()
    }


def write_manifest(path, manifest):
    path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True),
        encoding="utf-8"
    )


def pack(
    workspace,
    destination,
    history_bytes=0,
    allow_retained=False
):
    workspace = Path(workspace)
    destination = Path(destination)

    if destination.exists():
        raise ValueError("Snapshot destination already exists")

    if not 0 <= history_bytes <= MAX_HISTORY_BYTES:
        raise ValueError("Invalid write history")

    report = json.loads(
        (workspace / "refresh-report.json").read_text()
    )

    accepted = {"published"}

    if allow_retained:
        accepted.add("previous_guide_retained")

    if report["status"] not in accepted:
        raise ValueError("Workspace publication unavailable")

    revision = report.get("cache_revision")

    if revision is None:
        active = workspace / "guides"
    else:
        key = hashlib.sha256(
            revision.encode()
        ).hexdigest()

        active = workspace / "cache-revisions" / key

    sources = [
        workspace / name for name in sorted(REQUIRED)
    ]

    sources.extend(sorted(active.glob("*.xml")))

    manifest = {
        "version": 1,
        "history_before": f"{history_bytes:020d}",
        "history_after": "0" * 20,
        "files": {}
    }

    destination.parent.mkdir(
        parents=True, exist_ok=True
    )

    raw_total = 0

    with tempfile.TemporaryDirectory(
        dir=destination.parent
    ) as temporary:

        stage = Path(temporary) / "snapshot"
        stage.mkdir()

        for source in sources:
            name = source.relative_to(
                workspace
            ).as_posix()

            if (
                not allowed(name)
                or not source.is_file()
                or source.is_symlink()
                or source.resolve() !=
                   workspace.resolve() / name
            ):
                raise ValueError(
                    f"Invalid source: {name}"
                )

            target = stage / "data" / (name + ".gz")
            target.parent.mkdir(
                parents=True, exist_ok=True
            )

            with source.open("rb") as src:
                with target.open("wb") as raw:
                    with gzip.GzipFile(
                        filename="",
                        fileobj=raw,
                        mode="wb",
                        compresslevel=6,
                        mtime=0
                    ) as dst:

                        info = transfer(
                            src,
                            dst,
                            min(
                                MAX_RAW_FILE,
                                MAX_RAW_TOTAL - raw_total
                            )
                        )

            raw_total += info["bytes"]
            manifest["files"][name] = info

        path = stage / "manifest.json"

        write_manifest(path, manifest)

        budget = check_snapshot(
            stage,
            history_bytes=history_bytes
        )

        manifest["history_after"] = (
            f'{budget["projected_write_bytes"]:020d}'
        )

        write_manifest(path, manifest)

        assert check_snapshot(
            stage,
            history_bytes=history_bytes
        ) == budget

        os.rename(stage, destination)

    return budget


def restore(snapshot, destination):
    snapshot = Path(snapshot)
    destination = Path(destination)

    if destination.exists():
        raise ValueError("Restore destination already exists")

    check_snapshot(snapshot)

    manifest = json.loads(
        (snapshot / "manifest.json").read_text()
    )

    if manifest["version"] != 1:
        raise ValueError("Unsupported snapshot version")

    budget = check_snapshot(
        snapshot,
        history_bytes=int(manifest["history_before"])
    )

    if int(manifest["history_after"]) != (
        budget["projected_write_bytes"]
    ):
        raise ValueError("Storage ledger mismatch")

    files = manifest["files"]

    if not REQUIRED.issubset(files):
        raise ValueError("Missing required workspace files")

    if not all(allowed(name) for name in files):
        raise ValueError("Invalid snapshot path")

    expected = {"manifest.json"}

    expected.update(
        f"data/{name}.gz" for name in files
    )

    actual = {
        path.relative_to(snapshot).as_posix()
        for path in snapshot.rglob("*")
        if path.is_file()
    }

    if expected != actual:
        raise ValueError("Unexpected snapshot contents")

    destination.parent.mkdir(
        parents=True, exist_ok=True
    )

    raw_total = 0

    with tempfile.TemporaryDirectory(
        dir=destination.parent
    ) as temporary:

        stage = Path(temporary) / "workspace"
        stage.mkdir()

        for name, expected_info in sorted(files.items()):
            source = snapshot / "data" / (name + ".gz")
            target = stage / name

            target.parent.mkdir(
                parents=True, exist_ok=True
            )

            with gzip.open(source, "rb") as src:
                with target.open("wb") as dst:
                    info = transfer(
                        src,
                        dst,
                        min(
                            MAX_RAW_FILE,
                            MAX_RAW_TOTAL - raw_total
                        )
                    )

            if info != expected_info:
                raise ValueError(
                    f"Checksum mismatch: {name}"
                )

            raw_total += info["bytes"]

        os.rename(stage, destination)

    return budget


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "mode", choices=["pack", "restore"]
    )

    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)

    parser.add_argument(
        "--history-bytes", type=int, default=0
    )

    args = parser.parse_args()

    if args.mode == "pack":
        result = pack(
            args.source,
            args.destination,
            args.history_bytes
        )
    else:
        result = restore(
            args.source,
            args.destination
        )

    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
