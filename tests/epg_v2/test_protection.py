import datetime as dt
import io
import tempfile
import unittest
import xml.etree.ElementTree as ET

from pathlib import Path
from unittest.mock import patch

from scripts.epg_v2.protection import (
    protect,
    replace_guide
)


class ProtectionTests(unittest.TestCase):

    def setUp(self):
        self.now = 1796097600

    def fmt(self, offset):
        return dt.datetime.fromtimestamp(
            self.now + offset,
            dt.timezone.utc
        ).strftime("%Y%m%d%H%M%S +0000")

    def guide(self, schedules):
        root = ET.Element("tv")

        for cid in schedules:
            ET.SubElement(
                root, "channel", {"id": cid}
            )

        for cid, programmes in schedules.items():
            for start, stop in programmes:
                elem = ET.SubElement(
                    root,
                    "programme",
                    {
                        "channel": cid,
                        "start": self.fmt(start),
                        "stop": self.fmt(stop)
                    }
                )

                ET.SubElement(elem, "title").text = (
                    "Example"
                )

        return ET.tostring(root)

    def merge(self, old, new):
        data, report = protect(
            io.BytesIO(self.guide(old)),
            io.BytesIO(self.guide(new)),
            self.now
        )

        return ET.fromstring(data), report

    def test_missing_channel_preserved(self):
        root, report = self.merge(
            {"a": [(-60, 3600)],
             "b": [(-60, 3600)]},
            {"a": [(-60, 7200)]}
        )

        self.assertEqual(
            report["preserved_channels"], 1
        )

        self.assertEqual(
            report["programmes"], 2
        )

    def test_shorter_coverage_preserved(self):
        _, report = self.merge(
            {"a": [(-60, 7200)]},
            {"a": [(-60, 3600)]}
        )

        self.assertEqual(
            report["preserved_channels"], 1
        )

    def test_improved_coverage_accepted(self):
        _, report = self.merge(
            {"a": [(-60, 3600)]},
            {"a": [(-60, 7200)]}
        )

        self.assertEqual(
            report["updated_channels"], 1
        )

    def test_schedule_gap_rejected(self):
        _, report = self.merge(
            {"a": [(-60, 7200)]},
            {"a": [(-60, 1800), (3600, 9000)]}
        )

        self.assertEqual(
            report["preserved_channels"], 1
        )

    def test_empty_candidate_rejected(self):
        with self.assertRaises(ValueError):
            self.merge(
                {"a": [(-60, 3600)]},
                {"a": []}
            )

    def test_expired_candidate_rejected(self):
        with self.assertRaises(ValueError):
            self.merge(
                {"a": [(-60, 3600)]},
                {"a": [(-7200, -3600)]}
            )

    def test_expired_old_programmes_removed(self):
        root, report = self.merge(
            {"a": [(-7200, -3600)]},
            {"b": [(-60, 3600)]}
        )

        self.assertEqual(
            report["programmes"], 1
        )

        self.assertEqual(
            root.find("programme").get("channel"),
            "b"
        )

    def test_duplicate_starts_removed(self):
        _, report = self.merge(
            {},
            {"a": [(-60, 3600), (-60, 3600)]}
        )

        self.assertEqual(
            report["programmes"], 1
        )

    def test_atomic_replacement_failure(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "stored.xml"
            candidate = Path(temp) / "new.xml"

            original = self.guide(
                {"a": [(-60, 3600)]}
            )

            path.write_bytes(original)

            candidate.write_bytes(
                self.guide(
                    {"a": [(-60, 7200)]}
                )
            )

            with patch(
                "scripts.epg_v2.protection.os.replace",
                side_effect=OSError("Simulated failure")
            ):
                with self.assertRaises(OSError):
                    replace_guide(
                        path, candidate, self.now
                    )

            self.assertEqual(
                path.read_bytes(), original
            )

            self.assertEqual(
                list(Path(temp).glob("*.tmp")),
                []
            )


if __name__ == "__main__":
    unittest.main()
