import datetime as dt
import tempfile
import unittest
import xml.etree.ElementTree as ET

from pathlib import Path

from scripts.epg_v2.aliases import AliasRule
from scripts.epg_v2.pipeline import measure_coverage
from scripts.epg_v2.runner import run_batch
from scripts.epg_v2.state import new_state, load_state


class GlobalAliasTests(unittest.TestCase):

    def setUp(self):
        self.now = 1796100000

        self.target = "Example.us@HD"
        self.source = "Example.us@SD"

        self.rules = (
            AliasRule(
                "example.com",
                "station",
                self.source,
                self.target
            ),
        )

        self.metadata = {
            "site": "example.com",
            "chunk": 0,
            "fingerprint": "global-alias-fixture",
            "channel_count": 1,
            "playlist_matches": 1,
            "matched_ids": [self.target]
        }

    def report(self, cid):
        return {
            "channels": {
                cid: {
                    "declared": True,
                    "has_current_schedule": True,
                    "coverage_until": self.now + 3600
                }
            }
        }

    def measure(self, cid, ids, aliases=()):
        return measure_coverage(
            self.report(cid),
            self.metadata,
            self.now,
            aliases,
            playlist_ids=ids
        )

    def test_valid_global_alias(self):
        coverage, missing = self.measure(
            self.source,
            {self.target},
            self.rules
        )

        self.assertEqual(coverage, self.now + 3600)
        self.assertEqual(missing, [])

    def test_global_exact_identity_blocks_alias(self):
        coverage, missing = self.measure(
            self.source,
            {self.source, self.target},
            self.rules
        )

        self.assertEqual(coverage, self.now)
        self.assertEqual(missing, [self.target])

    def test_global_ambiguous_base_rejected(self):
        coverage, missing = self.measure(
            "Example.us",
            {self.source, self.target}
        )

        self.assertEqual(coverage, self.now)
        self.assertEqual(missing, [self.target])

    def test_global_unique_base_accepted(self):
        coverage, missing = self.measure(
            "Example.us",
            {self.target}
        )

        self.assertEqual(coverage, self.now + 3600)
        self.assertEqual(missing, [])

    def test_global_context_reaches_runner(self):
        def fmt(value):
            return dt.datetime.fromtimestamp(
                value, dt.timezone.utc
            ).strftime("%Y%m%d%H%M%S +0000")

        def grab(metadata, candidate, timeout):
            root = ET.Element("tv")

            ET.SubElement(
                root, "channel",
                {"id": self.source}
            )

            programme = ET.SubElement(
                root,
                "programme",
                {
                    "channel": self.source,
                    "start": fmt(self.now - 60),
                    "stop": fmt(self.now + 3600)
                }
            )

            ET.SubElement(
                programme, "title"
            ).text = "Test programme"

            ET.ElementTree(root).write(candidate)

        cases = (
            ({self.target}, "success"),
            ({self.target, self.source}, "partial")
        )

        for ids, expected in cases:
            with self.subTest(ids=ids):
                with tempfile.TemporaryDirectory() as temp:

                    root = Path(temp)
                    unit = "example.com@0"
                    state_path = root / "state.json"

                    result = run_batch(
                        new_state(),
                        {unit: self.metadata},
                        root / "guides",
                        state_path,
                        grab,
                        budget_seconds=60,
                        first_timeout=20,
                        minimum_timeout=5,
                        reserve_seconds=5,
                        limit=1,
                        aliases=self.rules,
                        clock=lambda: self.now,
                        playlist_ids=ids
                    )

                    self.assertEqual(
                        result["results"][0]["status"],
                        expected
                    )

                    state = load_state(state_path)
                    entry = state["units"][unit]

                    if expected == "partial":
                        self.assertIsNone(
                            entry["last_success"]
                        )
                    else:
                        self.assertEqual(
                            entry["last_success"],
                            self.now
                        )


if __name__ == "__main__":
    unittest.main()
