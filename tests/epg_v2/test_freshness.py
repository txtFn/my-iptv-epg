import datetime as dt
import io
import unittest
import xml.etree.ElementTree as ET

from scripts.epg_v2.freshness import (
    analyze,
    continuous_coverage,
    timestamp,
)


class FreshnessTests(unittest.TestCase):

    def setUp(self):
        self.now = timestamp(
            "20261201040000 +0000"
        )

    def fmt(self, offset):
        return dt.datetime.fromtimestamp(
            self.now + offset,
            dt.timezone.utc
        ).strftime("%Y%m%d%H%M%S +0000")

    def programme(self, start, stop, cid="test"):
        return (
            f'<programme channel="{cid}" '
            f'start="{self.fmt(start)}" '
            f'stop="{self.fmt(stop)}">'
            '<title>Example</title></programme>'
        )

    def inspect(self, programmes="", expected=()):
        xml = (
            '<tv><channel id="test">'
            '<display-name>Test</display-name>'
            '</channel>' + programmes + '</tv>'
        )

        return analyze(
            io.BytesIO(xml.encode()),
            self.now,
            expected
        )

    def test_timezone_conversion(self):
        self.assertEqual(
            timestamp("20261201120000 +0800"),
            self.now
        )

    def test_invalid_timestamp(self):
        self.assertIsNone(timestamp("invalid"))
        self.assertIsNone(timestamp("20261301000000"))
        self.assertIsNone(timestamp(None))

    def test_expired_programme(self):
        result = self.inspect(
            self.programme(-7200, -3600)
        )

        self.assertEqual(
            result["expired_programmes"], 1
        )

        self.assertFalse(
            result["channels"]["test"]
            ["has_current_schedule"]
        )

    def test_continuous_schedule(self):
        result = self.inspect(
            self.programme(-1800, 1800)
            + self.programme(1800, 3600)
        )

        self.assertEqual(
            result["channels"]["test"]
            ["coverage_until"],
            self.now + 3600
        )

    def test_schedule_gap(self):
        result = self.inspect(
            self.programme(-1800, 1800)
            + self.programme(3600, 7200)
        )

        self.assertEqual(
            result["channels"]["test"]
            ["coverage_until"],
            self.now + 1800
        )

    def test_future_only(self):
        result = self.inspect(
            self.programme(3600, 7200)
        )

        self.assertFalse(
            result["channels"]["test"]
            ["has_current_schedule"]
        )

    def test_missing_channel(self):
        result = self.inspect(
            expected=["missing"]
        )

        self.assertFalse(
            result["channels"]["missing"]["declared"]
        )

    def test_duplicate_programmes(self):
        p = self.programme(-1800, 1800)
        result = self.inspect(p + p)

        self.assertEqual(
            result["duplicate_programmes"], 1
        )

        self.assertEqual(
            result["channels"]["test"]
            ["usable_programmes"], 1
        )

    def test_invalid_duration(self):
        result = self.inspect(
            self.programme(3600, 1800)
        )

        self.assertEqual(
            result["invalid_programmes"], 1
        )

    def test_orphan_programme(self):
        result = self.inspect(
            self.programme(-1800, 1800, "unknown")
        )

        self.assertEqual(
            result["orphan_programmes"], 1
        )

    def test_invalid_xml_root(self):
        with self.assertRaises(ValueError):
            analyze(
                io.BytesIO(b"<invalid/>"),
                self.now
            )

    def test_malformed_xml(self):
        with self.assertRaises(ET.ParseError):
            analyze(
                io.BytesIO(b"<tv><channel>"),
                self.now
            )

    def test_overlapping_intervals(self):
        self.assertEqual(
            continuous_coverage(
                [(0, 20), (15, 30), (30, 40)],
                10
            ),
            40
        )


if __name__ == "__main__":
    unittest.main()
