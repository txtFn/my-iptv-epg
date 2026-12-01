import contextlib
import io
import json
import tempfile
import unittest

from pathlib import Path

from test_r2_manager import FakeStorage

from scripts.epg_v2.cloud_validation import (
    NOW, INVENTORY, IDS, grab
)

from scripts.epg_v2.r2_manager import R2Manager
from scripts.epg_v2.r2_coordinator import run_persistent_cycle
from scripts.epg_v2.runner import DownloadError
from scripts.epg_v2.snapshot import pack
from scripts.epg_v2.state import load_state


class FailurePersistenceTests(unittest.TestCase):

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)

        self.root = Path(temporary.name)

        self.storage = FakeStorage()
        self.manager = R2Manager(self.storage)

        output = contextlib.redirect_stdout(io.StringIO())
        output.__enter__()
        self.addCleanup(output.__exit__, None, None, None)

        result = self.cycle(
            "initial", grab, "first"
        )

        self.assertTrue(result["remote_saved"])

        self.original_guide = (
            self.root / "initial/guide.xml.gz"
        ).read_bytes()

    def cycle(self, name, downloader, revision, **options):
        return run_persistent_cycle(
            self.manager,
            INVENTORY,
            IDS,
            self.root / name,
            downloader,
            budget_seconds=60,
            clock=lambda: NOW,
            cache_revision=revision,
            **options
        )

    @staticmethod
    def fail(*args):
        raise DownloadError("Simulated provider outage")

    def test_failure_state_survives_remote_restore(self):
        result = self.cycle(
            "failed",
            self.fail,
            "second",
            persist_failure_state=True,
            skip_unchanged=True
        )

        self.assertEqual(
            result["refresh"]["status"],
            "previous_guide_retained"
        )

        self.assertTrue(
            result["remote_failure_state_saved"]
        )

        destination = self.root / "recovered"

        manager = R2Manager(self.storage)

        self.assertIsNotNone(
            manager.restore_latest(destination)
        )

        state = load_state(
            destination / "state.json"
        )

        entry = state["units"]["example.com@0"]

        self.assertGreater(entry["failures"], 0)

        self.assertEqual(
            entry["last_attempt"], NOW
        )

        self.assertEqual(
            (destination / "guide.xml.gz").read_bytes(),
            self.original_guide
        )

    def test_failure_state_opt_in_required(self):
        previous = dict(self.storage.objects)

        result = self.cycle(
            "failed",
            self.fail,
            "second"
        )

        self.assertFalse(
            result["remote_failure_state_saved"]
        )

        self.assertEqual(
            self.storage.objects,
            previous
        )

    def test_retained_snapshot_requires_permission(self):
        workspace = self.root / "initial"

        report_path = workspace / "refresh-report.json"

        report = json.loads(report_path.read_text())

        report["status"] = "previous_guide_retained"

        report_path.write_text(json.dumps(report))

        destination = self.root / "snapshot"

        with self.assertRaises(ValueError):
            pack(workspace, destination)

        self.assertFalse(destination.exists())

        pack(
            workspace,
            destination,
            allow_retained=True
        )

        self.assertTrue(destination.is_dir())


if __name__ == "__main__":
    unittest.main()
