import json
import tempfile
import unittest

from pathlib import Path

from scripts.epg_v2.cloud_validation import seed, cycle
from scripts.epg_v2.snapshot import pack, restore
from scripts.epg_v2.storage_budget import (
    MAX_HISTORY_BYTES,
    StorageBudgetExceeded
)


class SnapshotTests(unittest.TestCase):

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)

        self.root = Path(temp.name)
        self.workspace = self.root / "original"
        self.snapshot = self.root / "snapshot"
        self.restored = self.root / "restored"

        seed(self.workspace)

    def test_roundtrip_and_resume(self):
        budget = pack(
            self.workspace,
            self.snapshot,
            history_bytes=100
        )

        restored_budget = restore(
            self.snapshot, self.restored
        )

        self.assertEqual(budget, restored_budget)

        def forbidden(*args):
            raise AssertionError("Redundant download")

        result = cycle(self.restored, forbidden)

        self.assertEqual(result["status"], "published")
        self.assertFalse(result["refresh"]["selected"])

        self.assertEqual(
            (self.workspace / "guide.xml.gz").read_bytes(),
            (self.restored / "guide.xml.gz").read_bytes()
        )

    def test_corrupted_payload_rejected(self):
        pack(self.workspace, self.snapshot)

        payload = (
            self.snapshot / "data/state.json.gz"
        )

        raw = payload.read_bytes()

        payload.write_bytes(
            b"\x00" + raw[1:]
        )

        with self.assertRaises((OSError, ValueError)):
            restore(self.snapshot, self.restored)

        self.assertFalse(self.restored.exists())

    def test_history_limit_rejected(self):
        with self.assertRaises(StorageBudgetExceeded):
            pack(
                self.workspace,
                self.snapshot,
                history_bytes=MAX_HISTORY_BYTES
            )

        self.assertFalse(self.snapshot.exists())

    def test_obsolete_cache_excluded(self):
        obsolete = (
            self.workspace / "cache-revisions"
            / ("a" * 64)
        )

        obsolete.mkdir(parents=True)

        (obsolete / ("b" * 64 + ".xml")).write_text(
            "Obsolete cache"
        )

        pack(self.workspace, self.snapshot)

        manifest = json.loads(
            (self.snapshot / "manifest.json").read_text()
        )

        self.assertFalse(
            any(
                "a" * 64 in name
                for name in manifest["files"]
            )
        )

    def test_existing_destination_preserved(self):
        self.snapshot.mkdir()

        marker = self.snapshot / "marker"
        marker.write_text("Keep")

        with self.assertRaises(ValueError):
            pack(self.workspace, self.snapshot)

        self.assertEqual(marker.read_text(), "Keep")


if __name__ == "__main__":
    unittest.main()
