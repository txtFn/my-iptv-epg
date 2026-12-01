import datetime as dt
import tempfile
import unittest
import xml.etree.ElementTree as ET

from pathlib import Path

from scripts.epg_v2.pipeline import (
    apply_candidate,
    guide_path,
    plan
)

from scripts.epg_v2.state import (
    new_state,
    load_state
)

from scripts.epg_v2.scheduler import HOUR


class PipelineTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)
        self.cache = self.root / "guides"
        self.state_path = self.root / "state-v2.json"
        self.now = 1796097600

        self.unit = "example.com@0"

        self.inventory = {
            self.unit: {
                "site": "example.com",
                "chunk": 0,
                "fingerprint": "original",
                "playlist_matches": 2,
                "matched_ids": ["a", "b"]
            }
        }

        self.state = new_state()

        plan(
            self.state,
            self.inventory,
            self.cache,
            self.now
        )

    def fmt(self, seconds):
        return dt.datetime.fromtimestamp(
            self.now + seconds,
            dt.timezone.utc
        ).strftime("%Y%m%d%H%M%S +0000")

    def candidate(self, ids, duration=48 * HOUR):
        root = ET.Element("tv")

        for cid in ids:
            ET.SubElement(
                root, "channel", {"id": cid}
            )

        for cid in ids:
            programme = ET.SubElement(
                root,
                "programme",
                {
                    "channel": cid,
                    "start": self.fmt(-HOUR),
                    "stop": self.fmt(duration)
                }
            )

            ET.SubElement(
                programme, "title"
            ).text = "Test"

        path = self.root / "candidate.xml"

        ET.ElementTree(root).write(
            path, encoding="utf-8"
        )

        return path

    def apply(self, candidate, now=None):
        return apply_candidate(
            self.state,
            self.inventory,
            self.unit,
            self.cache,
            candidate,
            self.now if now is None else now,
            self.state_path
        )

    def test_complete_refresh(self):
        result = self.apply(
            self.candidate(["a", "b"])
        )

        self.assertEqual(
            result["status"], "success"
        )

        self.assertEqual(
            result["coverage_until"],
            self.now + 48 * HOUR
        )

        self.assertEqual(
            load_state(self.state_path), self.state
        )

    def test_missing_channel_is_partial(self):
        result = self.apply(
            self.candidate(["a"])
        )

        self.assertEqual(
            result["status"], "partial"
        )

        self.assertEqual(
            result["missing_ids"], ["b"]
        )

    def test_partial_refresh_preserves_old_channel(self):
        self.apply(
            self.candidate(["a", "b"])
        )

        result = self.apply(
            self.candidate(["a"], 72 * HOUR),
            self.now + HOUR
        )

        self.assertEqual(
            result["status"], "partial"
        )

        self.assertEqual(
            result["protection"]["preserved_channels"],
            1
        )

        self.assertEqual(result["missing_ids"], [])

    def test_empty_refresh_preserves_cache(self):
        self.apply(
            self.candidate(["a", "b"])
        )

        path = guide_path(
            self.cache,
            self.unit,
            self.inventory[self.unit]
        )

        previous = path.read_bytes()

        result = self.apply(
            self.candidate([])
        )

        self.assertEqual(
            result["status"], "rejected"
        )

        self.assertEqual(path.read_bytes(), previous)

    def test_malformed_refresh(self):
        candidate = self.root / "broken.xml"
        candidate.write_text("<tv><channel>")

        result = self.apply(candidate)

        self.assertEqual(
            result["status"], "rejected"
        )

        self.assertEqual(
            self.state["units"][self.unit]["failures"],
            1
        )

    def test_fingerprint_change_resets_history(self):
        self.apply(
            self.candidate(["a", "b"])
        )

        old_path = guide_path(
            self.cache,
            self.unit,
            self.inventory[self.unit]
        )

        self.inventory[self.unit]["fingerprint"] = (
            "changed"
        )

        result = plan(
            self.state,
            self.inventory,
            self.cache,
            self.now + HOUR
        )

        self.assertEqual(
            result["reset_units"], [self.unit]
        )

        self.assertEqual(
            result["selected"], [self.unit]
        )

        self.assertTrue(old_path.exists())

        self.assertIsNone(
            self.state["units"][self.unit]["last_success"]
        )

    def test_missing_cache_resets_history(self):
        self.apply(
            self.candidate(["a", "b"])
        )

        guide_path(
            self.cache,
            self.unit,
            self.inventory[self.unit]
        ).unlink()

        result = plan(
            self.state,
            self.inventory,
            self.cache,
            self.now + HOUR
        )

        self.assertEqual(
            result["reset_units"], [self.unit]
        )

    def test_successful_unit_not_immediately_due(self):
        self.apply(
            self.candidate(["a", "b"])
        )

        result = plan(
            self.state,
            self.inventory,
            self.cache,
            self.now + HOUR
        )

        self.assertEqual(result["selected"], [])

    def test_partial_refresh_retry_backoff(self):
        self.apply(
            self.candidate(["a"])
        )

        immediate = plan(
            self.state,
            self.inventory,
            self.cache,
            self.now
        )

        later = plan(
            self.state,
            self.inventory,
            self.cache,
            self.now + HOUR
        )

        self.assertEqual(immediate["selected"], [])
        self.assertEqual(later["selected"], [self.unit])


if __name__ == "__main__":
    unittest.main()
