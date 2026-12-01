import datetime as dt
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET

from pathlib import Path

from scripts.epg_v2.inventory import (
    read_channels,
    fingerprint
)

from scripts.epg_v2.runner import (
    DownloadError,
    build_chunk,
    grab_command,
    run_batch
)

from scripts.epg_v2.state import (
    new_state,
    load_state
)


class RunnerTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)
        self.cache = self.root / "guides"
        self.path = self.root / "state-v2.json"

        self.now = 1796097600
        self.state = new_state()
        self.unit = "example.com@0"

        self.inventory = {
            self.unit: {
                "site": "example.com",
                "chunk": 0,
                "fingerprint": "fixture",
                "playlist_matches": 1,
                "matched_ids": ["a"]
            }
        }

    def fmt(self, offset):
        return dt.datetime.fromtimestamp(
            self.now + offset,
            dt.timezone.utc
        ).strftime("%Y%m%d%H%M%S +0000")

    def successful_grab(self, metadata,
                        candidate, timeout):

        root = ET.Element("tv")

        ET.SubElement(
            root, "channel", {"id": "a"}
        )

        programme = ET.SubElement(
            root,
            "programme",
            {
                "channel": "a",
                "start": self.fmt(-3600),
                "stop": self.fmt(172800)
            }
        )

        ET.SubElement(programme, "title").text = (
            "Synthetic test programme"
        )

        ET.ElementTree(root).write(candidate)

    def timeout_grab(self, *args):
        raise subprocess.TimeoutExpired(
            "synthetic-grabber", 1
        )

    def failed_grab(self, *args):
        raise DownloadError("Synthetic failure")

    def run_fixture(self, grab, **kwargs):

        settings = {
            "budget_seconds": 6000,
            "clock": lambda: self.now,
            "monotonic": lambda: 0
        }

        settings.update(kwargs)

        return run_batch(
            self.state,
            self.inventory,
            self.cache,
            self.path,
            grab,
            **settings
        )

    def test_successful_download(self):
        result = self.run_fixture(
            self.successful_grab
        )

        self.assertEqual(
            result["results"][0]["status"],
            "success"
        )

        self.assertEqual(
            load_state(self.path),
            self.state
        )

    def test_download_failure(self):
        result = self.run_fixture(
            self.failed_grab
        )

        self.assertEqual(
            result["results"][0]["status"],
            "failed"
        )

        self.assertEqual(
            self.state["units"][self.unit]
            ["failures"], 1
        )

    def test_full_timeout_counts_failure(self):
        result = self.run_fixture(
            self.timeout_grab
        )

        self.assertEqual(
            result["results"][0]["status"],
            "timeout"
        )

        self.assertEqual(
            self.state["units"][self.unit]
            ["failures"], 1
        )

    def test_capped_timeout_not_penalized(self):
        result = self.run_fixture(
            self.timeout_grab,
            budget_seconds=600
        )

        self.assertEqual(
            result["deferred"], [self.unit]
        )

        self.assertEqual(
            self.state["units"][self.unit]
            ["failures"], 0
        )

    def test_insufficient_budget(self):
        result = self.run_fixture(
            self.failed_grab,
            budget_seconds=100
        )

        self.assertEqual(
            result["results"], []
        )

        self.assertEqual(
            result["deferred"], [self.unit]
        )

    def test_missing_candidate(self):
        result = self.run_fixture(
            lambda *args: None
        )

        self.assertEqual(
            result["results"][0]["status"],
            "failed"
        )

    def test_fresh_unit_not_downloaded(self):
        self.run_fixture(
            self.successful_grab
        )

        result = self.run_fixture(
            self.failed_grab
        )

        self.assertEqual(
            result["selected"], []
        )

    def test_retry_uses_retry_timeout(self):
        self.run_fixture(
            self.failed_grab
        )

        self.now += 3600
        observed = []

        def grab(metadata, candidate, timeout):
            observed.append(timeout)

            self.successful_grab(
                metadata, candidate, timeout
            )

        self.run_fixture(grab)

        self.assertEqual(observed, [2400])

    def test_grabber_arguments(self):
        command = grab_command(
            "--channels --days --maxConnections",
            self.root / "chunk.xml",
            self.root / "output.xml"
        )

        self.assertIn("--days=3", command)
        self.assertIn(
            "--maxConnections=3", command
        )

    def test_missing_chunk_support_rejected(self):
        with self.assertRaises(ValueError):
            grab_command(
                "--site",
                self.root / "chunk.xml",
                self.root / "output.xml"
            )

    def test_chunk_fingerprint_validation(self):
        site = self.root / "example.com"
        site.mkdir()

        source = site / "test.channels.xml"

        source.write_text(
            '<channels>'
            '<channel xmltv_id="a">Test</channel>'
            '</channels>'
        )

        metadata = dict(
            self.inventory[self.unit]
        )

        metadata["fingerprint"] = fingerprint(
            read_channels(site)
        )

        output = self.root / "chunk.xml"

        build_chunk(self.root, metadata, output)

        self.assertTrue(output.is_file())

        source.write_text(
            '<channels>'
            '<channel xmltv_id="b">Changed</channel>'
            '</channels>'
        )

        with self.assertRaises(ValueError):
            build_chunk(
                self.root, metadata, output
            )


if __name__ == "__main__":
    unittest.main()
