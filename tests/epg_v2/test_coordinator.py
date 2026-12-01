import datetime as dt
import fcntl
import tempfile
import unittest
import xml.etree.ElementTree as ET

from pathlib import Path

from scripts.epg_v2.coordinator import run_cycle
from scripts.epg_v2.pipeline import guide_path
from scripts.epg_v2.runner import DownloadError


class CoordinatorTests(unittest.TestCase):

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)

        self.root = Path(temp.name)
        self.now = 1796100000
        self.calls = 0
        self.unit = "example.com@0"

        self.metadata = {
            "site": "example.com",
            "chunk": 0,
            "channel_count": 1,
            "playlist_matches": 1,
            "matched_ids": ["a"],
            "fingerprint": "coordinator-fixture"
        }

        self.inventory = {
            self.unit: self.metadata
        }

    def fmt(self, value):
        return dt.datetime.fromtimestamp(
            value, dt.timezone.utc
        ).strftime("%Y%m%d%H%M%S +0000")

    def grab(self, metadata, candidate, timeout):
        self.calls += 1

        root = ET.Element("tv")

        ET.SubElement(
            root, "channel", {"id": "a"}
        )

        p = ET.SubElement(
            root,
            "programme",
            {
                "channel": "a",
                "start": self.fmt(self.now - 60),
                "stop": self.fmt(self.now + 86400)
            }
        )

        ET.SubElement(p, "title").text = "Fixture"

        ET.ElementTree(root).write(candidate)

    def cycle(self, ids=None, grab=None, cache_revision=None):
        return run_cycle(
            self.inventory,
            ids if ids is not None else {"a"},
            self.root,
            grab or self.grab,
            budget_seconds=60,
            clock=lambda: self.now,
            cache_revision=cache_revision
        )

    def test_complete_cycle(self):
        result = self.cycle()

        self.assertEqual(
            result["status"], "published"
        )

        self.assertEqual(
            result["publication"]["publication"]
            ["current_channels"], 1
        )

        self.assertEqual(self.calls, 1)

    def test_restart_avoids_redundant_download(self):
        self.cycle()
        result = self.cycle()

        self.assertEqual(self.calls, 1)
        self.assertFalse(result["refresh"]["selected"])

    def test_playlist_change_reconsiders_schedule(self):
        self.cycle()

        result = self.cycle({"a", "b"})

        self.assertTrue(
            result["matching_context_changed"]
        )

        self.assertEqual(self.calls, 2)

    def test_overlapping_refresh_rejected(self):
        with (self.root / "refresh.lock").open("a+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)

            with self.assertRaises(RuntimeError):
                self.cycle()

    def test_failed_download_preserves_guide(self):
        self.cycle()

        output = self.root / "guide.xml.gz"
        previous = output.read_bytes()

        def fail(metadata, candidate, timeout):
            raise DownloadError("Simulated failure")

        result = self.cycle({"a", "b"}, grab=fail)

        self.assertEqual(
            result["refresh"]["results"][0]["status"],
            "failed"
        )

        self.assertEqual(output.read_bytes(), previous)

    def test_corrupt_cache_preserves_publication(self):
        self.cycle()

        output = self.root / "guide.xml.gz"
        previous = output.read_bytes()

        path = guide_path(
            self.root / "guides",
            self.unit,
            self.metadata
        )

        path.write_text("<tv><broken>")

        result = self.cycle()

        self.assertEqual(
            result["status"],
            "previous_guide_retained"
        )

        self.assertEqual(output.read_bytes(), previous)

    def test_corrupted_cache_automatically_recovers(self):
        self.cycle()

        path = guide_path(
            self.root / "guides",
            self.unit,
            self.metadata
        )

        path.write_text("<tv><broken>")

        result = self.cycle()

        self.assertEqual(
            result["quarantined_units"],
            [self.unit]
        )
        self.assertFalse(path.exists())

        result = self.cycle()

        self.assertEqual(result["status"], "published")
        self.assertTrue(path.is_file())
        self.assertEqual(self.calls, 2)

    def test_parser_revision_invalidates_old_cache(self):
        self.cycle(cache_revision="revision-one")

        previous = (
            self.root / "guide.xml.gz"
        ).read_bytes()

        def fail(metadata, candidate, timeout):
            raise DownloadError("Simulated failure")

        result = self.cycle(
            grab=fail,
            cache_revision="revision-two"
        )

        self.assertTrue(
            result["matching_context_changed"]
        )

        self.assertEqual(
            result["status"],
            "previous_guide_retained"
        )

        self.assertIsNone(result["publication"])

        self.assertEqual(
            (self.root / "guide.xml.gz").read_bytes(),
            previous
        )

    def test_unchanged_parser_revision_reuses_cache(self):
        self.cycle(cache_revision="revision-one")
        result = self.cycle(cache_revision="revision-one")

        self.assertFalse(
            result["matching_context_changed"]
        )

        self.assertFalse(result["refresh"]["selected"])
        self.assertEqual(self.calls, 1)

    def test_empty_inventory_rejected(self):
        with self.assertRaises(ValueError):
            run_cycle(
                {},
                {"a"},
                self.root,
                self.grab
            )


if __name__ == "__main__":
    unittest.main()
