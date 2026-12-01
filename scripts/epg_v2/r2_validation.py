"""Bounded synthetic R2 integration test."""

import tempfile
import uuid

from pathlib import Path

from scripts.epg_v2.cloud_validation import seed, cycle
from scripts.epg_v2.snapshot import pack, restore
from scripts.epg_v2.r2_storage import R2Storage


MAX_BYTES = 1024 * 1024
MAX_OBJECTS = 10


def main():
    storage = R2Storage()

    prefix = f"validation/{uuid.uuid4().hex}/"
    uploaded = []

    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)

        workspace = root / "workspace"
        snapshot = root / "snapshot"
        downloaded = root / "downloaded"
        restored = root / "restored"

        seed(workspace)

        budget = pack(workspace, snapshot)

        files = sorted(
            path for path in snapshot.rglob("*")
            if path.is_file()
        )

        total = sum(
            path.stat().st_size for path in files
        )

        assert 0 < total <= MAX_BYTES
        assert 0 < len(files) <= MAX_OBJECTS

        print("Test prefix:", prefix)
        print("Snapshot bytes:", total)
        print("Snapshot objects:", len(files))

        try:
            for path in files:
                name = path.relative_to(snapshot).as_posix()
                key = prefix + name

                storage.put_new(
                    key,
                    path.read_bytes(),
                    MAX_BYTES
                )

                uploaded.append(key)

                print("PASS: Uploaded", name)

            downloaded.mkdir()

            for path in files:
                name = path.relative_to(snapshot).as_posix()

                data = storage.get(
                    prefix + name,
                    path.stat().st_size
                )

                assert data == path.read_bytes()

                destination = downloaded / name

                destination.parent.mkdir(
                    parents=True, exist_ok=True
                )

                destination.write_bytes(data)

                print("PASS: Download checksum", name)

            assert restore(
                downloaded, restored
            ) == budget

            def forbidden_download(*args):
                raise AssertionError(
                    "Unexpected provider download"
                )

            result = cycle(
                restored,
                forbidden_download
            )

            assert result["status"] == "published"
            assert not result["refresh"]["selected"]

            assert (
                workspace / "guide.xml.gz"
            ).read_bytes() == (
                restored / "guide.xml.gz"
            ).read_bytes()

            print("R2 SNAPSHOT RESTORATION PASSED")
            print("R2 GUIDE INTEGRITY PASSED")
            print("R2 STATE RECOVERY PASSED")

        finally:
            failures = []

            for key in uploaded:
                try:
                    storage.delete_validation_object(key)
                    print("PASS: Removed", key)

                except Exception:
                    failures.append(key)

            if failures:
                print("Cleanup required:", failures)
                raise RuntimeError(
                    "Validation object cleanup failed"
                )

        print("R2 VALIDATION OBJECT CLEANUP PASSED")
        print("CLOUDFLARE R2 INTEGRATION PASSED")


if __name__ == "__main__":
    main()
