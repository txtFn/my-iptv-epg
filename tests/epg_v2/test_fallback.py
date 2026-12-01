import datetime as dt
import gzip
import tempfile
import unittest
import xml.etree.ElementTree as ET

from pathlib import Path

from scripts.epg_v2.fallback import (
    digest,
    publish_with_fallback
)
from scripts.epg_v2.pipeline import guide_path
from scripts.epg_v2.aliases import (
    AliasRule, PRIORITY_CHANNEL_ALIASES,
    APPROVED_ALIASES
)


class FallbackTests(unittest.TestCase):

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)

        self.root = Path(temp.name)
        self.live = self.root / "live"
        self.legacy = self.root / "legacy"

        self.live.mkdir()
        self.legacy.mkdir()

        self.now = 1796097600
        self.unit = "example.com@0"

        self.metadata = {
            "site": "example.com",
            "chunk": 0,
            "fingerprint": "fixture"
        }

        self.inventory = {
            self.unit: self.metadata
        }

        self.provenance = {}
        self.output = self.root / "guide.xml.gz"

    def fmt(self, offset):
        return dt.datetime.fromtimestamp(
            self.now + offset,
            dt.timezone.utc
        ).strftime("%Y%m%d%H%M%S +0000")

    def guide(self, cache, entries):
        root = ET.Element("tv")

        for cid, _, _, _ in entries:
            ET.SubElement(
                root, "channel", {"id": cid}
            )

        for cid, start, stop, title in entries:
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

        path = guide_path(
            cache, self.unit, self.metadata
        )

        ET.ElementTree(root).write(path)

        if cache == self.legacy:
            self.provenance[self.unit] = {
                "source": "example.com__0.xml",
                "sha256": digest(path),
                "identity_status": "provisional",
                "successful_v2_refresh": False
            }

        return path

    def build(self, ids=None, aliases=()):
        return publish_with_fallback(
            self.inventory,
            self.live,
            self.legacy,
            self.provenance,
            ids or {"a"},
            self.output,
            self.now,
            aliases=aliases
        )

    def titles(self):
        with gzip.open(self.output, "rb") as stream:
            root = ET.parse(stream).getroot()

        return {
            p.get("channel"): p.findtext("title")
            for p in root.findall("programme")
        }

    def test_fallback_only(self):
        self.guide(
            self.legacy,
            [("a", -60, 3600, "Legacy")]
        )

        report = self.build()

        self.assertEqual(
            report["publication"]["current_channels"],
            1
        )

        self.assertEqual(self.titles(), {"a": "Legacy"})

    def test_current_live_takes_priority(self):
        self.guide(
            self.live,
            [("a", -60, 1800, "Live")]
        )

        self.guide(
            self.legacy,
            [("a", -60, 7200, "Legacy")]
        )

        self.build()

        self.assertEqual(self.titles(), {"a": "Live"})

    def test_fallback_fills_missing_channel(self):
        self.guide(
            self.live,
            [("a", -60, 3600, "Live")]
        )

        self.guide(
            self.legacy,
            [
                ("a", -60, 3600, "Old"),
                ("b", -60, 3600, "Fallback")
            ]
        )

        report = self.build({"a", "b"})

        self.assertEqual(
            report["publication"]["current_channels"],
            2
        )

        self.assertEqual(
            self.titles(),
            {"a": "Live", "b": "Fallback"}
        )

    def test_future_only_live_allows_fallback(self):
        self.guide(
            self.live,
            [("a", 1800, 3600, "Future")]
        )

        self.guide(
            self.legacy,
            [("a", -60, 3600, "Current")]
        )

        self.build()

        self.assertEqual(
            self.titles(),
            {"a": "Current"}
        )

    def test_checksum_mismatch_rejected(self):
        path = self.guide(
            self.legacy,
            [("a", -60, 3600, "Legacy")]
        )

        path.write_bytes(path.read_bytes() + b"\n")

        with self.assertRaises(ValueError):
            self.build()

        self.assertFalse(self.output.exists())

    def test_expired_fallback_rejected(self):
        self.guide(
            self.legacy,
            [("a", -3600, -60, "Expired")]
        )

        with self.assertRaises(ValueError):
            self.build()

    def test_changed_fingerprint_rejected(self):
        self.guide(
            self.legacy,
            [("a", -60, 3600, "Legacy")]
        )

        self.metadata["fingerprint"] = "changed"

        with self.assertRaises(ValueError):
            self.build()

    def test_invalid_provenance_rejected(self):
        self.guide(
            self.legacy,
            [("a", -60, 3600, "Legacy")]
        )

        self.provenance[self.unit][
            "successful_v2_refresh"
        ] = True

        with self.assertRaises(ValueError):
            self.build()


    def test_priority_profile_is_opt_in(self):
        self.assertEqual(len(PRIORITY_CHANNEL_ALIASES), 3)
        self.assertEqual(APPROVED_ALIASES, ())

    def test_live_alias_priority(self):
        rules = (
            AliasRule(
                "example.com", "station",
                "raw-a", "a"
            ),
        )

        self.guide(
            self.live,
            [("raw-a", -60, 1800, "Live alias")]
        )

        self.guide(
            self.legacy,
            [("a", -60, 7200, "Legacy")]
        )

        self.build(aliases=rules)

        self.assertEqual(
            self.titles(), {"a": "Live alias"}
        )

    def test_legacy_alias_not_activated(self):
        rules = (
            AliasRule(
                "example.com", "station",
                "raw-a", "a"
            ),
        )

        self.guide(
            self.legacy,
            [("raw-a", -60, 3600, "Old alias")]
        )

        with self.assertRaises(ValueError):
            self.build(aliases=rules)

    def test_old_tvinsider_cache_rejected(self):
        self.unit = "tvinsider.com@0"
        self.metadata["site"] = "tvinsider.com"

        self.inventory = {
            self.unit: self.metadata
        }

        self.guide(
            self.legacy,
            [("a", -60, 3600, "Old schedule")]
        )

        self.provenance[self.unit]["source"] = (
            "tvinsider.com__0.xml"
        )

        with self.assertRaises(ValueError):
            self.build()


if __name__ == "__main__":
    unittest.main()
