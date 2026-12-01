import unittest
import xml.etree.ElementTree as ET

from scripts.epg_v2.chunk_pilot import (
    select_entries,
    ambiguous_targets,
    choose_groups
)


def channel(source, site_id, lang="en"):
    return ET.Element("channel", {
        "xmltv_id": source,
        "site_id": site_id,
        "lang": lang
    })


class ChunkPilotTests(unittest.TestCase):

    def test_unrelated_entries_excluded(self):
        entries = [
            channel("a@SD", "1"),
            channel("b@HD", "2")
        ]

        self.assertEqual(
            select_entries(
                entries, "example.com",
                {"a@SD"}, {"a@SD"}, ()
            ),
            [entries[0]]
        )

    def test_english_duplicate_preferred(self):
        entries = [
            channel("a@SD", "1", "zh"),
            channel("a@SD", "1", "en")
        ]

        self.assertEqual(
            select_entries(
                entries, "example.com",
                {"a@SD"}, {"a@SD"}, ()
            ),
            [entries[1]]
        )

    def test_ambiguous_source_rejected(self):
        entries = [
            channel("a@SD", "1"),
            channel("a@SD", "2")
        ]

        with self.assertRaises(ValueError):
            select_entries(
                entries, "example.com",
                {"a@SD"}, {"a@SD"}, ()
            )

    def test_missing_identity_rejected(self):
        with self.assertRaises(ValueError):
            select_entries(
                [], "example.com",
                {"a@SD"}, {"a@SD"}, ()
            )

    def test_ambiguous_target_quarantined(self):
        entries = [
            channel("a@SD", "1"),
            channel("a@SD", "2"),
            channel("b@SD", "3")
        ]

        ids = {"a@SD", "b@SD"}

        excluded = ambiguous_targets(
            entries, "example.com",
            ids, ids, ()
        )

        self.assertEqual(excluded, {"a@SD"})

        self.assertEqual(
            select_entries(
                entries, "example.com",
                ids, ids - excluded, ()
            ),
            [entries[2]]
        )

    def test_language_duplicates_not_quarantined(self):
        entries = [
            channel("a@SD", "1", "en"),
            channel("a@SD", "1", "zh")
        ]

        self.assertEqual(
            ambiguous_targets(
                entries, "example.com",
                {"a@SD"}, {"a@SD"}, ()
            ),
            set()
        )

    def test_budget_preserves_priority(self):
        groups = [
            ("site@0", "a", [1, 2]),
            ("site@1", "priority", [3]),
            ("site@2", "anchor", [4])
        ]

        chosen = choose_groups(
            groups,
            {"priority"},
            {"site@2": {"anchor"}},
            2
        )

        self.assertEqual(
            [row[1] for row in chosen],
            ["priority", "anchor"]
        )


if __name__ == "__main__":
    unittest.main()
