import hashlib
import io
import json
import tempfile
import unittest

from pathlib import Path

from scripts.epg_v2.cloud_validation import seed
from scripts.epg_v2.r2_manager import R2Manager


class FakeError(Exception):

    def __init__(self, status):
        self.response = {
            "ResponseMetadata": {
                "HTTPStatusCode": status
            }
        }


class FakeStorage:

    def __init__(self):
        self.client = self
        self.bucket = "epg-v2-storage"
        self.objects = {}
        self.reject_index = False

    def put_object(self, Key, Body, Metadata, **kwargs):
        if kwargs.get("IfNoneMatch") == "*":
            if Key in self.objects:
                raise FakeError(412)

        if "IfMatch" in kwargs:
            if (
                Key not in self.objects
                or self.objects[Key][2] != kwargs["IfMatch"]
            ):
                raise FakeError(412)

        if (
            self.reject_index
            and Key.endswith("index.json")
        ):
            raise FakeError(412)

        data = Body.read() if hasattr(Body, "read") else Body

        etag = hashlib.sha256(data).hexdigest()

        self.objects[Key] = (
            data, Metadata, etag
        )

        return {"ETag": etag}

    def get_object(self, Key, **kwargs):
        if Key not in self.objects:
            raise FakeError(404)

        data, metadata, etag = self.objects[Key]

        return {
            "Body": io.BytesIO(data),
            "ContentLength": len(data),
            "Metadata": metadata,
            "ETag": etag
        }

    def list_objects_v2(self, Prefix, **kwargs):
        return {
            "Contents": [
                {"Key": key}
                for key in self.objects
                if key.startswith(Prefix)
            ],
            "IsTruncated": False
        }

    def delete_validation_object(self, key):
        assert key.startswith("validation/")
        self.objects.pop(key, None)


class ManagerTests(unittest.TestCase):

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)

        self.root = Path(temp.name)

        self.workspace = self.root / "workspace"
        seed(self.workspace)

        self.storage = FakeStorage()
        self.manager = R2Manager(self.storage)

    def generation(self, number):
        path = self.workspace / "refresh-report.json"

        report = json.loads(path.read_text())
        report["generation"] = number
        path.write_text(json.dumps(report))

    def test_rotation_retains_three(self):
        for number in range(1, 5):
            self.generation(number)
            records = self.manager.save(self.workspace)

        self.assertEqual(len(records), 3)
        self.assertEqual(len(self.storage.objects), 4)

    def test_independent_manager_restore(self):
        self.generation(1)
        self.manager.save(self.workspace)

        manager = R2Manager(self.storage)
        destination = self.root / "restored"

        manager.restore_latest(destination)

        self.assertEqual(
            (destination / "guide.xml.gz").read_bytes(),
            (self.workspace / "guide.xml.gz").read_bytes()
        )

    def test_interrupted_commit_recovery(self):
        self.generation(1)
        first = self.manager.save(self.workspace)

        self.generation(2)
        self.storage.reject_index = True

        with self.assertRaises(FakeError):
            self.manager.save(self.workspace)

        self.assertEqual(
            self.manager.read_index()[0], first
        )

        self.storage.reject_index = False

        manager = R2Manager(self.storage)

        records = manager.save(self.workspace)

        self.assertEqual(len(records), 2)
        self.assertEqual(len(self.storage.objects), 3)

    def test_corrupt_current_uses_previous(self):
        self.generation(1)
        first = self.manager.save(self.workspace)

        self.generation(2)
        records = self.manager.save(self.workspace)

        key = self.manager.slot_key(
            records[0]["slot"]
        )

        data, metadata, etag = self.storage.objects[key]

        self.storage.objects[key] = (
            b"x" + data[1:],
            metadata,
            etag
        )

        restored = self.manager.restore_latest(
            self.root / "restored"
        )

        self.assertEqual(restored, first[0])

    def test_unchanged_snapshot_not_rewritten(self):
        first = self.manager.save(self.workspace)

        objects = dict(self.storage.objects)

        second = self.manager.save(self.workspace)

        self.assertEqual(first, second)
        self.assertEqual(objects, self.storage.objects)

    def test_missing_index_fails_safely(self):
        self.manager.save(self.workspace)

        del self.storage.objects[
            self.manager.index_key
        ]

        previous = dict(self.storage.objects)

        with self.assertRaises(ValueError):
            self.manager.save(self.workspace)

        self.assertEqual(
            previous, self.storage.objects
        )


if __name__ == "__main__":
    unittest.main()
