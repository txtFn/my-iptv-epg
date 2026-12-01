import datetime as dt
import gzip
import tempfile
import unittest
import xml.etree.ElementTree as ET

from pathlib import Path

from scripts.epg_v2.aliases import AliasRule
from scripts.epg_v2.pipeline import guide_path
from scripts.epg_v2.publisher import (
    publish,
    GuideTooLarge
)


class PublisherTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)
        self.cache = self.root / "cache"
        self.cache.mkdir()

        self.output = self.root / "guide.xml.gz"
        self.inventory = {}
        self.now = 1796097600

    def fmt(self, seconds):
        return dt.datetime.fromtimestamp(
            self.now + seconds,
            dt.timezone.utc
        ).strftime("%Y%m%d%H%M%S +0000")

    def guide(self, site, cid, entries):
        unit = site + "@0"

        metadata = {
            "site": site,
            "fingerprint": "fixture"
        }

        self.inventory[unit] = metadata

        root = ET.Element("tv")
        ET.SubElement(root, "channel", {"id": cid})

        for start, stop, title in entries:
            elem = ET.SubElement(
                root,
                "programme",
                {
                    "channel": cid,
                    "start": self.fmt(start),
                    "stop": self.fmt(stop)
                }
            )

            ET.SubElement(elem, "title").text = title
            ET.SubElement(elem, "desc").text = "Fixture"

        path = guide_path(
            self.cache, unit, metadata
        )

        ET.ElementTree(root).write(path)

        return path

    def build(self, ids, **kwargs):
        return publish(
            self.inventory,
            self.cache,
            ids,
            self.output,
            self.now,
            **kwargs
        )

    def read(self):
        with gzip.open(self.output, "rb") as stream:
            return ET.parse(stream).getroot()

    def test_valid_publication(self):
        self.guide(
            "example.com", "a",
            [(-60, 3600, "Current")]
        )

        report = self.build({"a"})

        self.assertEqual(
            report["published_channels"], 1
        )

        self.assertEqual(
            report["current_channels"], 1
        )

        self.assertEqual(report["programmes"], 1)

        self.assertIsNone(
            self.read().find("programme/desc")
        )

    def test_expired_and_far_future_removed(self):
        self.guide(
            "example.com", "a",
            [
                (-7200, -3600, "Expired"),
                (-60, 3600, "Current"),
                (200000, 204000, "Too far")
            ]
        )

        report = self.build({"a"})

        self.assertEqual(report["programmes"], 1)

        self.assertEqual(
            self.read().findtext("programme/title"),
            "Current"
        )

    def test_duplicate_channel_and_programmes(self):
        self.guide(
            "one.com", "a",
            [
                (-60, 3600, "Current"),
                (-60, 3600, "Duplicate")
            ]
        )

        self.guide(
            "two.com", "a",
            [(-60, 7200, "Longer coverage")]
        )

        self.build({"a"})

        root = self.read()

        self.assertEqual(len(root.findall("channel")), 1)
        self.assertEqual(len(root.findall("programme")), 1)

        self.assertEqual(
            root.findtext("programme/title"),
            "Longer coverage"
        )

    def test_alias_rewriting(self):
        self.guide(
            "example.com", "Test.sg@SD",
            [(-60, 3600, "Current")]
        )

        rule = AliasRule(
            "example.com", "station1",
            "Test.sg@SD", "Test.sg@HD"
        )

        self.build(
            {"Test.sg@HD"},
            aliases=[rule]
        )

        root = self.read()

        self.assertEqual(
            root.find("channel").get("id"),
            "Test.sg@HD"
        )

        self.assertEqual(
            root.find("programme").get("channel"),
            "Test.sg@HD"
        )

    def test_current_exact_match_priority(self):
        self.guide(
            "one.com", "Test.sg@HD",
            [(-60, 3600, "Exact")]
        )

        self.guide(
            "two.com", "Test.sg@SD",
            [(-60, 7200, "Alias")]
        )

        rule = AliasRule(
            "two.com", "station1",
            "Test.sg@SD", "Test.sg@HD"
        )

        self.build(
            {"Test.sg@HD"},
            aliases=[rule]
        )

        self.assertEqual(
            self.read().findtext("programme/title"),
            "Exact"
        )

    def test_current_coverage_beats_future_only(self):
        self.guide(
            "one.com", "Test.sg@HD",
            [(3600, 7200, "Future")]
        )

        self.guide(
            "two.com", "Test.sg",
            [(-60, 1800, "Current")]
        )

        self.build({"Test.sg@HD"})

        self.assertEqual(
            self.read().findtext("programme/title"),
            "Current"
        )

    def test_obsolete_cache_ignored(self):
        self.guide(
            "example.com", "a",
            [(-60, 3600, "Old")]
        )

        self.inventory["example.com@0"][
            "fingerprint"
        ] = "changed"

        with self.assertRaises(ValueError):
            self.build({"a"})

    def test_size_limit_preserves_previous_output(self):
        self.guide(
            "example.com", "a",
            [(-60, 3600, "Current")]
        )

        self.build({"a"})
        original = self.output.read_bytes()

        with self.assertRaises(GuideTooLarge):
            self.build({"a"}, max_bytes=10)

        self.assertEqual(
            self.output.read_bytes(), original
        )

        self.assertEqual(
            list(self.root.glob("*.tmp")), []
        )

    def test_malformed_cache_rejected(self):
        path = self.guide(
            "example.com", "a",
            [(-60, 3600, "Current")]
        )

        path.write_text("<tv><broken>")

        with self.assertRaises(ET.ParseError):
            self.build({"a"})

        self.assertFalse(self.output.exists())


if __name__ == "__main__":
    unittest.main()
