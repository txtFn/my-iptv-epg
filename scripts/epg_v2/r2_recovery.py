"""Independent R2 recovery and interrupted-write validation."""

import json
import os
import tempfile

from pathlib import Path

from scripts.epg_v2.cloud_validation import seed
from scripts.epg_v2.snapshot import pack
from scripts.epg_v2.r2_storage import R2Storage
from scripts.epg_v2.r2_rotation import archive, verify, digest


PREFIX = "validation/recovery-64197f8/"
MAX_BYTES = 1024 * 1024

INDEX = PREFIX + "index.json"
FIRST = PREFIX + "generation-1.zip"
SECOND = PREFIX + "generation-2.zip"


def encode(value):
    return json.dumps(
        value, sort_keys=True
    ).encode()


def main():
    from botocore.exceptions import ClientError

    storage = R2Storage()

    run_id = os.environ["GITHUB_RUN_ID"]

    assert run_id.isdecimal()

    def list_keys():
        response = storage.client.list_objects_v2(
            Bucket=storage.bucket,
            Prefix=PREFIX
        )

        assert not response.get("IsTruncated")

        return {
            item["Key"]
            for item in response.get("Contents", [])
        }

    def commit_index(data, etag):
        response = storage.client.put_object(
            Bucket=storage.bucket,
            Key=INDEX,
            Body=data,
            IfMatch=etag,
            Metadata={"sha256": digest(data)}
        )

        return response["ETag"]

    keys = list_keys()

    if not keys:
        print("=== INITIALIZING RECOVERY TEST ===")

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)

            workspace = root / "workspace"

            seed(workspace)

            for generation, key in (
                (1, FIRST),
                (2, SECOND)
            ):
                report_path = (
                    workspace / "refresh-report.json"
                )

                report = json.loads(
                    report_path.read_text()
                )

                report["validation_generation"] = generation

                report_path.write_text(
                    json.dumps(report)
                )

                snapshot = root / f"snapshot-{generation}"

                pack(workspace, snapshot)

                data = archive(snapshot)

                storage.put_new(
                    key, data, MAX_BYTES
                )

                downloaded = storage.get(
                    key, MAX_BYTES
                )

                assert downloaded == data

                verify(downloaded, generation)

                if generation == 1:
                    index = encode({
                        "version": 1,
                        "seed_run": run_id,
                        "current": {
                            "generation": 1,
                            "sha256": digest(data)
                        }
                    })

                    storage.put_new(
                        INDEX, index, 4096
                    )

                    print("PASS: Generation 1 committed")

                else:
                    print("PASS: Generation 2 staged")

            assert storage.get(INDEX, 4096) == index

            assert list_keys() == {
                INDEX, FIRST, SECOND
            }

        print("SIMULATED INTERRUPTED WRITE COMPLETE")
        print("ORIGINAL COMMITTED SNAPSHOT PRESERVED")

        return

    print("=== INDEPENDENT WORKFLOW RECOVERY ===")

    assert keys == {INDEX, FIRST, SECOND}

    original_index = storage.get(INDEX, 4096)
    original = json.loads(original_index)

    assert original["version"] == 1
    assert original["seed_run"] != run_id
    assert original["current"]["generation"] == 1

    old_etag = storage.client.head_object(
        Bucket=storage.bucket,
        Key=INDEX
    )["ETag"]

    first = storage.get(FIRST, MAX_BYTES)

    assert digest(first) == (
        original["current"]["sha256"]
    )

    verify(first, 1)

    print("PASS: Original committed snapshot recovered")

    second = storage.get(SECOND, MAX_BYTES)

    verify(second, 2)

    print("PASS: Interrupted staging snapshot recovered")

    updated = encode({
        "version": 1,
        "seed_run": original["seed_run"],
        "recovery_run": run_id,
        "current": {
            "generation": 2,
            "sha256": digest(second)
        },
        "previous": original["current"]
    })

    new_etag = commit_index(
        updated, old_etag
    )

    assert new_etag != old_etag

    assert storage.get(
        INDEX, 4096
    ) == updated

    print("PASS: Generation 2 safely committed")

    try:
        commit_index(
            original_index, old_etag
        )

    except ClientError as exc:
        status = exc.response[
            "ResponseMetadata"
        ]["HTTPStatusCode"]

        assert status == 412, status

        print("PASS: Stale index update rejected")

    else:
        raise AssertionError(
            "Stale index update unexpectedly succeeded"
        )

    assert storage.get(
        INDEX, 4096
    ) == updated

    verify(
        storage.get(FIRST, MAX_BYTES), 1
    )

    verify(
        storage.get(SECOND, MAX_BYTES), 2
    )

    print("PASS: Current snapshot remains intact")
    print("PASS: Previous rollback snapshot remains intact")

    assert list_keys() == {
        INDEX, FIRST, SECOND
    }

    for key in (INDEX, FIRST, SECOND):
        storage.delete_validation_object(key)

    assert not list_keys()

    print("PASS: Synthetic validation objects removed")
    print("INTERRUPTED WRITE RECOVERY PASSED")
    print("INDEPENDENT R2 WORKFLOW RECOVERY PASSED")


if __name__ == "__main__":
    main()
