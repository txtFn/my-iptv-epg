import contextlib
import io
import tempfile
import unittest

from pathlib import Path

from test_r2_manager import FakeStorage

from scripts.epg_v2.r2_pilot import exercise
from scripts.epg_v2.r2_manager import R2Manager
from scripts.epg_v2.r2_coordinator import run_persistent_cycle

from scripts.epg_v2.cloud_validation import (
    NOW, INVENTORY, IDS, grab
)

from scripts.epg_v2.runner import DownloadError


class PersistentCoordinatorTests(unittest.TestCase):

    def test_integrated_refresh_and_recovery(self):
        storage = FakeStorage()
        prefix = "validation/integrated-test/"

        with contextlib.redirect_stdout(io.StringIO()):
            exercise(storage, prefix, "seed")
            exercise(storage, prefix, "resume")

        self.assertFalse(storage.objects)

    def test_failed_publication_preserves_remote(self):
        storage = FakeStorage()
        manager = R2Manager(storage)

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)

            result = run_persistent_cycle(
                manager,
                INVENTORY,
                IDS,
                root / "initial",
                grab,
                budget_seconds=60,
                clock=lambda: NOW,
                cache_revision="first"
            )

            self.assertTrue(result["remote_saved"])

            previous = dict(storage.objects)

            def fail(*args):
                raise DownloadError("Simulated failure")

            result = run_persistent_cycle(
                manager,
                INVENTORY,
                IDS,
                root / "failed",
                fail,
                budget_seconds=60,
                clock=lambda: NOW,
                cache_revision="second"
            )

            self.assertFalse(result["remote_saved"])

            self.assertEqual(
                result["refresh"]["status"],
                "previous_guide_retained"
            )

            self.assertEqual(
                storage.objects,
                previous
            )


    def test_unchanged_remote_snapshot_reused(self):
        storage = FakeStorage()
        manager = R2Manager(storage)

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)

            options = {
                "budget_seconds": 60,
                "clock": lambda: NOW,
                "cache_revision": "stable",
                "skip_unchanged": True
            }

            run_persistent_cycle(
                manager, INVENTORY, IDS,
                root / "first", grab, **options
            )

            previous = dict(storage.objects)

            def forbidden(*args):
                raise AssertionError("Unexpected download")

            result = run_persistent_cycle(
                manager, INVENTORY, IDS,
                root / "second", forbidden, **options
            )

            self.assertTrue(result["remote_reused"])
            self.assertEqual(storage.objects, previous)

    def test_invalid_publication_not_committed(self):
        storage = FakeStorage()
        manager = R2Manager(storage)

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)

            run_persistent_cycle(
                manager, INVENTORY, IDS,
                root / "first", grab,
                budget_seconds=60,
                clock=lambda: NOW,
                cache_revision="first"
            )

            previous = dict(storage.objects)

            def reject(workspace):
                raise ValueError("Invalid guide")

            with self.assertRaises(ValueError):
                run_persistent_cycle(
                    manager, INVENTORY, IDS,
                    root / "second", grab,
                    budget_seconds=60,
                    clock=lambda: NOW,
                    cache_revision="second",
                    validate_publication=reject
                )

            self.assertEqual(storage.objects, previous)


if __name__ == "__main__":
    unittest.main()
