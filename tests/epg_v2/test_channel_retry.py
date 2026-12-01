import unittest

from scripts.epg_v2.aliases import AliasRule
from scripts.epg_v2.channel_retry import (
    current_coverage,
    record_observations,
    validate_observations
)


NOW = 100000


def report(*ids):
    return {
        "channels": {
            cid: {
                "declared": True,
                "has_current_schedule": True,
                "coverage_until": NOW + 86400
            }
            for cid in ids
        }
    }


class ChannelRetryTests(unittest.TestCase):

    def setUp(self):
        self.metadata = {
            "site": "example.com",
            "matched_ids": ["A.us@SD", "B.us@SD"]
        }

    def test_independent_channel_misses(self):
        entry = {}

        record_observations(
            entry, self.metadata,
            report("A.us@SD"),
            report("A.us@SD"),
            NOW
        )

        channels = entry["channel_refresh"]

        self.assertEqual(channels["A.us@SD"]["misses"], 0)
        self.assertEqual(channels["B.us@SD"]["misses"], 1)

        self.assertIsNone(
            channels["B.us@SD"]["coverage_until"]
        )

    def test_preserved_schedule_is_not_fresh_download(self):
        entry = {}

        record_observations(
            entry, self.metadata,
            report("A.us@SD"),
            report("A.us@SD", "B.us@SD"),
            NOW
        )

        b = entry["channel_refresh"]["B.us@SD"]

        self.assertEqual(b["misses"], 1)
        self.assertGreater(b["coverage_until"], NOW)
        self.assertIsNone(b["last_current_observed"])

    def test_recovered_channel_resets_misses(self):
        entry = {}

        for offset in range(2):
            record_observations(
                entry, self.metadata,
                report("A.us@SD"),
                report("A.us@SD"),
                NOW + offset
            )

        self.assertEqual(
            entry["channel_refresh"]["B.us@SD"]["misses"],
            2
        )

        record_observations(
            entry, self.metadata,
            report("A.us@SD", "B.us@SD"),
            report("A.us@SD", "B.us@SD"),
            NOW + 2
        )

        self.assertEqual(
            entry["channel_refresh"]["B.us@SD"]["misses"],
            0
        )

    def test_global_alias_conflict(self):
        rules = (
            AliasRule(
                "example.com", "source",
                "A.us@HD", "A.us@SD"
            ),
        )

        coverage = current_coverage(
            report("A.us@HD"),
            self.metadata, NOW, rules,
            {"A.us@HD", "A.us@SD", "B.us@SD"}
        )

        self.assertEqual(coverage, {})

    def test_ambiguous_base_identity(self):
        coverage = current_coverage(
            report("A.us"),
            self.metadata, NOW,
            playlist_ids={
                "A.us@HD", "A.us@SD", "B.us@SD"
            }
        )

        self.assertEqual(coverage, {})

    def test_invalid_state_rejected(self):
        with self.assertRaises(ValueError):
            validate_observations({
                "A.us@SD": {
                    "last_attempt": NOW,
                    "misses": -1
                }
            })


if __name__ == "__main__":
    unittest.main()
