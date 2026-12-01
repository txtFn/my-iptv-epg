"""Bounded single-writer R2 workspace storage."""

import hashlib
import json
import re
import shutil
import tempfile
import zipfile

from pathlib import Path

from scripts.epg_v2.snapshot import (
    pack, restore, allowed, transfer
)

from scripts.epg_v2.storage_budget import (
    MAX_SNAPSHOT_BYTES
)


MAX_ARCHIVE = MAX_SNAPSHOT_BYTES + 2 * 1024**2
MAX_INDEX = 8192
SLOTS = {0, 1, 2, 3}


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(
            stream, "sha256"
        ).hexdigest()


def missing_object(exc):
    response = getattr(exc, "response", {})

    return (
        response.get("ResponseMetadata", {})
        .get("HTTPStatusCode") == 404
    )


def make_archive(snapshot, archive):
    with zipfile.ZipFile(
        archive, "w", zipfile.ZIP_STORED
    ) as bundle:

        for path in sorted(snapshot.rglob("*")):
            if path.is_file():
                name = path.relative_to(
                    snapshot
                ).as_posix()

                info = zipfile.ZipInfo(name)

                with path.open("rb") as src:
                    with bundle.open(info, "w") as dst:
                        shutil.copyfileobj(
                            src, dst, 1024**2
                        )

    if archive.stat().st_size > MAX_ARCHIVE:
        raise ValueError("Archive exceeds storage limit")


def restore_archive(archive, destination):
    with tempfile.TemporaryDirectory() as temporary:
        snapshot = Path(temporary) / "snapshot"
        snapshot.mkdir()

        with zipfile.ZipFile(archive) as bundle:
            entries = bundle.infolist()

            if len(entries) > 4096:
                raise ValueError("Too many archive entries")

            if sum(
                entry.file_size for entry in entries
            ) > MAX_SNAPSHOT_BYTES:
                raise ValueError("Archive payload too large")

            seen = set()

            for entry in entries:
                name = entry.filename

                permitted = (
                    name == "manifest.json"
                    or (
                        name.startswith("data/")
                        and name.endswith(".gz")
                        and allowed(name[5:-3])
                    )
                )

                if (
                    not permitted
                    or name in seen
                    or entry.is_dir()
                    or entry.compress_type != zipfile.ZIP_STORED
                ):
                    raise ValueError("Invalid archive entry")

                seen.add(name)

                target = snapshot / name

                target.parent.mkdir(
                    parents=True, exist_ok=True
                )

                with bundle.open(entry) as src:
                    with target.open("wb") as dst:
                        info = transfer(
                            src, dst, entry.file_size
                        )

                if info["bytes"] != entry.file_size:
                    raise ValueError("Incomplete archive entry")

        return restore(snapshot, destination)


class R2Manager:

    def __init__(
        self,
        storage,
        prefix="validation/manager-v1/"
    ):
        if not re.fullmatch(
            r"validation/[a-z0-9-]+/", prefix
        ):
            raise ValueError(
                "Only validation storage is enabled"
            )

        self.storage = storage
        self.client = storage.client
        self.bucket = storage.bucket
        self.prefix = prefix
        self.index_key = prefix + "index.json"

    def slot_key(self, slot):
        if slot not in SLOTS:
            raise ValueError("Invalid slot")

        return self.prefix + f"slot-{slot}.zip"

    def keys(self):
        result = self.client.list_objects_v2(
            Bucket=self.bucket,
            Prefix=self.prefix,
            MaxKeys=6
        )

        if result.get("IsTruncated"):
            raise ValueError("Unexpected storage growth")

        keys = {
            item["Key"]
            for item in result.get("Contents", [])
        }

        permitted = {
            self.index_key,
            *(self.slot_key(slot) for slot in SLOTS)
        }

        if not keys.issubset(permitted):
            raise ValueError("Unexpected storage objects")

        return keys

    def read_index(self):
        try:
            response = self.client.get_object(
                Bucket=self.bucket,
                Key=self.index_key
            )

        except Exception as exc:
            if missing_object(exc):
                return [], None
            raise

        stream = response["Body"]

        try:
            if response["ContentLength"] > MAX_INDEX:
                raise ValueError("Oversized index")

            data = stream.read(MAX_INDEX + 1)

        finally:
            stream.close()

        if len(data) != response["ContentLength"]:
            raise ValueError("Incomplete index")

        if hashlib.sha256(data).hexdigest() != (
            response["Metadata"].get("sha256")
        ):
            raise ValueError("Index checksum mismatch")

        index = json.loads(data)
        records = index["snapshots"]

        if (
            index["version"] != 1
            or not 1 <= len(records) <= 3
        ):
            raise ValueError("Invalid snapshot index")

        used = set()

        for record in records:
            slot = record["slot"]

            if (
                type(slot) is not int
                or slot not in SLOTS
                or slot in used
                or not re.fullmatch(
                    r"[0-9a-f]{64}", record["sha256"]
                )
                or not 0 < record["bytes"] <= MAX_ARCHIVE
            ):
                raise ValueError("Invalid snapshot record")

            used.add(slot)

        return records, response["ETag"]

    def download(self, record, destination):
        response = self.client.get_object(
            Bucket=self.bucket,
            Key=self.slot_key(record["slot"])
        )

        stream = response["Body"]

        try:
            if response["ContentLength"] != record["bytes"]:
                raise ValueError("Snapshot size mismatch")

            with destination.open("wb") as target:
                info = transfer(
                    stream, target, record["bytes"]
                )

        finally:
            stream.close()

        if (
            info["bytes"] != record["bytes"]
            or info["sha256"] != record["sha256"]
            or info["sha256"] !=
               response["Metadata"].get("sha256")
        ):
            raise ValueError("Snapshot checksum mismatch")

    def save(self, workspace, allow_retained=False):
        records, etag = self.read_index()
        keys = self.keys()

        if etag is None and keys:
            raise ValueError(
                "Index missing but stored objects exist"
            )

        active = {
            record["slot"] for record in records
        }

        referenced = {
            self.slot_key(slot) for slot in active
        }

        if etag is not None:
            referenced.add(self.index_key)

        if not referenced.issubset(keys):
            raise ValueError(
                "Committed storage objects are missing"
            )

        # Only safe under exclusive writer ownership.
        for key in sorted(keys - referenced):
            self.storage.delete_validation_object(key)

        free = min(SLOTS - active)

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            snapshot = root / "snapshot"
            archive = root / "snapshot.zip"

            # R2 uses bounded retention, not Git history.
            pack(
                workspace,
                snapshot,
                history_bytes=0,
                allow_retained=allow_retained
            )

            make_archive(snapshot, archive)

            record = {
                "slot": free,
                "sha256": digest(archive),
                "bytes": archive.stat().st_size
            }

            if records and (
                records[0]["sha256"] == record["sha256"]
            ):
                return records

            with archive.open("rb") as stream:
                self.client.put_object(
                    Bucket=self.bucket,
                    Key=self.slot_key(free),
                    Body=stream,
                    ContentLength=record["bytes"],
                    IfNoneMatch="*",
                    Metadata={
                        "sha256": record["sha256"]
                    }
                )

            verified = root / "verified.zip"

            self.download(record, verified)

            restore_archive(
                verified, root / "restored"
            )

            updated = [record, *records][:3]

            data = json.dumps(
                {
                    "version": 1,
                    "snapshots": updated
                },
                sort_keys=True
            ).encode()

            condition = (
                {"IfNoneMatch": "*"}
                if etag is None
                else {"IfMatch": etag}
            )

            self.client.put_object(
                Bucket=self.bucket,
                Key=self.index_key,
                Body=data,
                Metadata={
                    "sha256":
                        hashlib.sha256(data).hexdigest()
                },
                **condition
            )

            confirmed, _ = self.read_index()

            if confirmed != updated:
                raise ValueError(
                    "Index confirmation failed"
                )

            retained = {
                entry["slot"] for entry in updated
            }

            for obsolete in active - retained:
                self.storage.delete_validation_object(
                    self.slot_key(obsolete)
                )

            return updated

    def restore_latest(self, destination):
        destination = Path(destination)

        if destination.exists():
            raise ValueError(
                "Restore destination already exists"
            )

        records, _ = self.read_index()

        if not records:
            return None

        errors = []

        for record in records:
            try:
                with tempfile.TemporaryDirectory() as temporary:
                    archive = (
                        Path(temporary) / "snapshot.zip"
                    )

                    self.download(record, archive)

                    restore_archive(
                        archive, destination
                    )

                return record

            except (
                ValueError,
                zipfile.BadZipFile,
                EOFError
            ) as exc:

                errors.append(str(exc))

            except Exception as exc:
                if not missing_object(exc):
                    raise

                errors.append("Snapshot missing")

        raise ValueError(
            "No valid recovery snapshot: "
            + "; ".join(errors)
        )
