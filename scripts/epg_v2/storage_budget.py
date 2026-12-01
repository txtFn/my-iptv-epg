"""Conservative storage limits for staged EPG snapshots."""

import argparse
import json
import stat

from pathlib import Path


MIB = 1024 * 1024

MAX_FILE_BYTES = 50 * MIB
MAX_SNAPSHOT_BYTES = 256 * MIB
MAX_HISTORY_BYTES = 1024 * MIB


class StorageBudgetExceeded(ValueError):
    pass


def check_snapshot(
    root,
    history_bytes=0,
    max_file=MAX_FILE_BYTES,
    max_snapshot=MAX_SNAPSHOT_BYTES,
    max_history=MAX_HISTORY_BYTES
):
    root = Path(root)

    if root.is_symlink() or not root.is_dir():
        raise ValueError("Invalid snapshot directory")

    if history_bytes < 0:
        raise ValueError("Invalid history budget")

    if min(max_file, max_snapshot, max_history) <= 0:
        raise ValueError("Invalid storage limits")

    total = 0
    largest = 0
    count = 0

    for path in sorted(root.rglob("*")):
        info = path.lstat()

        if stat.S_ISDIR(info.st_mode):
            continue

        if not stat.S_ISREG(info.st_mode):
            raise ValueError(
                f"Unsupported snapshot entry: {path.name}"
            )

        size = info.st_size

        if size > max_file:
            raise StorageBudgetExceeded(
                f"Individual file exceeds limit: {path.name}"
            )

        total += size
        count += 1
        largest = max(largest, size)

        if total > max_snapshot:
            raise StorageBudgetExceeded(
                "Snapshot exceeds storage limit"
            )

        if history_bytes + total > max_history:
            raise StorageBudgetExceeded(
                "Cumulative write budget exhausted"
            )

    if count == 0:
        raise ValueError("Empty snapshot")

    return {
        "files": count,
        "snapshot_bytes": total,
        "largest_file_bytes": largest,
        "previous_write_bytes": history_bytes,
        "projected_write_bytes": history_bytes + total,
        "remaining_write_budget": (
            max_history - history_bytes - total
        ),
        "storage_budget_passed": True
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("snapshot", type=Path)

    parser.add_argument(
        "--history-bytes",
        type=int,
        required=True
    )

    args = parser.parse_args()

    report = check_snapshot(
        args.snapshot,
        history_bytes=args.history_bytes
    )

    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
