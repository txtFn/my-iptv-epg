"""Bounded synthetic R2 snapshot rotation validation."""

import hashlib
import io
import json
import os
import tempfile
import zipfile

from pathlib import Path

from scripts.epg_v2.cloud_validation import seed, cycle
from scripts.epg_v2.snapshot import pack, restore
from scripts.epg_v2.r2_storage import R2Storage


MAX_BYTES = 1024 * 1024
SLOTS = (0, 1, 2, 3)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def archive(snapshot):
    buffer = io.BytesIO()

    with zipfile.ZipFile(
        buffer, "w", zipfile.ZIP_STORED
    ) as z:

        for path in sorted(snapshot.rglob("*")):
            if path.is_file():
                z.write(
                    path,
                    path.relative_to(snapshot).as_posix()
                )

    data = buffer.getvalue()

    assert 0 < len(data) <= MAX_BYTES

    return data


def verify(data, expected_generation):
    assert len(data) <= MAX_BYTES

    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        snapshot = root / "snapshot"

        with zipfile.ZipFile(io.BytesIO(data)) as z:
            entries = z.infolist()

            assert len(entries) <= 10
            assert sum(
                item.file_size for item in entries
            ) <= MAX_BYTES

            seen = set()

            for item in entries:
                path = Path(item.filename)

                assert not path.is_absolute()
                assert ".." not in path.parts
                assert "\\" not in item.filename
                assert not item.is_dir()
                assert item.filename not in seen

                seen.add(item.filename)

                target = snapshot / path

                target.parent.mkdir(
                    parents=True, exist_ok=True
                )

                target.write_bytes(z.read(item))

        workspace = root / "restored"

        restore(snapshot, workspace)

        report = json.loads(
            (workspace / "refresh-report.json").read_text()
        )

        assert report["validation_generation"] == (
            expected_generation
        )

        def forbidden(*args):
            raise AssertionError("Unexpected download")

        result = cycle(workspace, forbidden)

        assert result["status"] == "published"
        assert not result["refresh"]["selected"]


def main():
    storage = R2Storage()

    run = os.environ["GITHUB_RUN_ID"]
    attempt = os.environ["GITHUB_RUN_ATTEMPT"]

    assert run.isdecimal()
    assert attempt.isdecimal()

    prefix = f"validation/rotation-{run}-{attempt}/"

    index_key = prefix + "index.json"
    records = []
    etag = None

    def slot_key(slot):
        assert slot in SLOTS
        return prefix + f"slot-{slot}.zip"

    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)

        workspace = root / "workspace"

        seed(workspace)

        for generation in range(1, 5):

            print("\n=== GENERATION", generation, "===")

            report_path = workspace / "refresh-report.json"

            report = json.loads(report_path.read_text())

            report["validation_generation"] = generation

            report_path.write_text(json.dumps(report))

            snapshot = root / f"snapshot-{generation}"

            pack(workspace, snapshot)

            data = archive(snapshot)

            active = {entry["slot"] for entry in records}

            free = next(
                slot for slot in SLOTS
                if slot not in active
            )

            key = slot_key(free)

            storage.put_new(key, data, MAX_BYTES)

            downloaded = storage.get(key, MAX_BYTES)

            assert downloaded == data

            verify(downloaded, generation)

            print("PASS: Staged snapshot verified")

            next_records = [
                {
                    "slot": free,
                    "generation": generation,
                    "sha256": digest(data)
                },
                *records
            ][:3]

            index = json.dumps(
                {"version": 1, "snapshots": next_records},
                sort_keys=True
            ).encode()

            condition = (
                {"IfNoneMatch": "*"}
                if etag is None
                else {"IfMatch": etag}
            )

            response = storage.client.put_object(
                Bucket=storage.bucket,
                Key=index_key,
                Body=index,
                Metadata={"sha256": digest(index)},
                **condition
            )

            etag = response["ETag"]

            assert storage.get(
                index_key, 4096
            ) == index

            print("PASS: Snapshot index committed")

            retained = {
                entry["slot"]
                for entry in next_records
            }

            for obsolete in active - retained:
                storage.delete_validation_object(
                    slot_key(obsolete)
                )

                print("PASS: Retired slot removed", obsolete)

            records = next_records

            # Independently verify every retained snapshot.
            for entry in records:
                payload = storage.get(
                    slot_key(entry["slot"]),
                    MAX_BYTES
                )

                assert digest(payload) == entry["sha256"]

                verify(payload, entry["generation"])

            print(
                "Retained generations:",
                [entry["generation"] for entry in records]
            )

        assert [
            entry["generation"] for entry in records
        ] == [4, 3, 2]

        response = storage.client.list_objects_v2(
            Bucket=storage.bucket,
            Prefix=prefix
        )

        actual = {
            item["Key"]
            for item in response.get("Contents", [])
        }

        expected = {index_key}

        expected.update(
            slot_key(entry["slot"])
            for entry in records
        )

        assert actual == expected
        assert not response.get("IsTruncated")

        print("PASS: Exactly three retained snapshots")
        print("PASS: Current and rollback copies verified")

        # Remove only this workflow's synthetic objects.
        for key in sorted(expected):
            storage.delete_validation_object(key)

        response = storage.client.list_objects_v2(
            Bucket=storage.bucket,
            Prefix=prefix
        )

        assert response["KeyCount"] == 0

        print("PASS: Synthetic objects cleaned up")
        print("R2 SNAPSHOT ROTATION VALIDATION PASSED")


if __name__ == "__main__":
    main()
