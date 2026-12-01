import hashlib
import tempfile
import unittest
import datetime as dt
import xml.etree.ElementTree as ET

from pathlib import Path

from scripts.epg_v2.channel_retry import (
    bootstrap_observations,
    select_targets
)

from scripts.epg_v2.pipeline import (
    reconcile, apply_candidate, guide_path
)

from scripts.epg_v2.state import (
    new_state, load_state
)


NOW = 1796112000
A = "A.us@SD"
B = "B.us@SD"
UNIT = "example.com@0"

META = {
    "site": "example.com",
    "matched_ids": [A, B],
    "playlist_matches": 2,
    "fingerprint": "retry-integration-v1"
}


def xmltime(value):
    return dt.datetime.fromtimestamp(
        value, dt.timezone.utc
    ).strftime("%Y%m%d%H%M%S +0000")


def write_guide(path, ids):
    root = ET.Element("tv")

    for cid in ids:
        channel = ET.SubElement(
            root, "channel", id=cid
        )

        ET.SubElement(
            channel, "display-name"
        ).text = cid

        programme = ET.SubElement(
            root, "programme",
            channel=cid,
            start=xmltime(NOW - 3600),
            stop=xmltime(NOW + 86400)
        )

        ET.SubElement(
            programme, "title"
        ).text = "Test programme"

    ET.ElementTree(root).write(
        path, encoding="utf-8",
        xml_declaration=True
    )


class RetryIntegrationTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)
        self.cache = self.root / "guides"
        self.cache.mkdir()

        self.state_path = self.root / "state.json"
        self.candidate = self.root / "candidate.xml"
        self.state = new_state()
        self.inventory = {UNIT: META}

        reconcile(
            self.state, self.inventory,
            self.cache, NOW
        )

        self.entry = self.state["units"][UNIT]

    def apply(self, ids, targets=None):
        write_guide(self.candidate, ids)

        return apply_candidate(
            self.state,
            self.inventory,
            UNIT,
            self.cache,
            self.candidate,
            NOW,
            self.state_path,
            playlist_ids={A, B},
            attempted_ids=targets
        )

    def checksum(self):
        path = guide_path(
            self.cache, UNIT, META
        )

        return hashlib.sha256(
            path.read_bytes()
        ).hexdigest()

    def test_bootstrap_does_not_invent_downloads(self):
        report = {
            "channels": {
                A: {
                    "declared": True,
                    "has_current_schedule": True,
                    "coverage_until": NOW + 86400
                }
            }
        }

        bootstrap_observations(
            self.entry, META, report, NOW
        )

        a = self.entry["channel_refresh"][A]

        self.assertIsNone(a["last_attempt"])
        self.assertIsNone(a["last_current_observed"])
        self.assertEqual(a["misses"], 0)

        self.assertEqual(
            select_targets(self.entry, META, NOW),
            [B]
        )

    def test_targeted_recovery_preserves_healthy_history(self):
        first = self.apply([A])
        self.assertEqual(first["status"], "partial")

        before = dict(
            self.entry["channel_refresh"][A]
        )

        second = self.apply([B], {B})

        self.assertEqual(second["status"], "success")
        self.assertEqual(second["missing_ids"], [])

        self.assertEqual(
            self.entry["channel_refresh"][A],
            before
        )

        self.assertEqual(
            self.entry["channel_refresh"][B]["misses"],
            0
        )

        self.assertIsNone(self.entry["last_success"])

        restored = load_state(self.state_path)
        self.assertEqual(restored, self.state)

    def test_empty_targeted_download_preserves_cache(self):
        self.apply([A])

        checksum = self.checksum()
        old_a = dict(
            self.entry["channel_refresh"][A]
        )

        result = self.apply([], {B})

        self.assertEqual(result["status"], "rejected")
        self.assertEqual(self.checksum(), checksum)

        self.assertEqual(
            self.entry["channel_refresh"][A],
            old_a
        )

        self.assertEqual(
            self.entry["channel_refresh"][B]["misses"],
            2
        )

    def test_unrequested_candidate_is_rejected(self):
        self.apply([A])
        checksum = self.checksum()

        result = self.apply([A, B], {B})

        self.assertEqual(result["status"], "rejected")
        self.assertEqual(self.checksum(), checksum)

    def test_invalid_target_selection_cannot_modify_cache(self):
        self.apply([A])
        checksum = self.checksum()

        with self.assertRaises(ValueError):
            self.apply([B], {"Unknown"})

        self.assertEqual(self.checksum(), checksum)


if __name__ == "__main__":
    unittest.main()
