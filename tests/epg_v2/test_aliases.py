import tempfile
import unittest

from pathlib import Path

from scripts.epg_v2.aliases import (
    AliasRule,
    AliasMatcher,
    APPROVED_ALIASES
)

from scripts.epg_v2.inventory import build_inventory


class AliasTests(unittest.TestCase):

    def setUp(self):
        self.rule = AliasRule(
            "example.com",
            "station123",
            "Example.sg@SD",
            "Example.sg@HD"
        )

        self.matcher = AliasMatcher(
            {"Example.sg@HD"},
            [self.rule]
        )

    def test_emitted_alias(self):
        self.assertEqual(
            self.matcher.match_emitted(
                "example.com", "Example.sg@SD"
            ),
            "Example.sg@HD"
        )

    def test_catalog_alias(self):
        self.assertEqual(
            self.matcher.match_catalog(
                "example.com",
                "station123",
                "Example.sg@SD"
            ),
            "Example.sg@HD"
        )

    def test_empty_catalog_id(self):
        self.assertEqual(
            self.matcher.match_catalog(
                "example.com", "station123", ""
            ),
            "Example.sg@HD"
        )

    def test_wrong_provider_rejected(self):
        self.assertIsNone(
            self.matcher.match_emitted(
                "other.com", "Example.sg@SD"
            )
        )

    def test_wrong_station_rejected(self):
        self.assertIsNone(
            self.matcher.match_catalog(
                "example.com", "unknown", ""
            )
        )

    def test_changed_identity_rejected(self):
        self.assertIsNone(
            self.matcher.match_catalog(
                "example.com",
                "station123",
                "Different.sg@SD"
            )
        )

    def test_exact_match_priority(self):
        matcher = AliasMatcher(
            {"Example.sg@SD", "Example.sg@HD"},
            [self.rule]
        )

        self.assertEqual(
            matcher.match_emitted(
                "example.com", "Example.sg@SD"
            ),
            "Example.sg@SD"
        )

    def test_missing_target_rejected(self):
        matcher = AliasMatcher(
            {"Other.sg"}, [self.rule]
        )

        self.assertIsNone(
            matcher.match_emitted(
                "example.com", "Example.sg@SD"
            )
        )

    def test_conflicting_alias_rejected(self):
        conflict = AliasRule(
            "example.com",
            "station123",
            "Example.sg@SD",
            "Different.sg@HD"
        )

        with self.assertRaises(ValueError):
            AliasMatcher(
                {"Example.sg@HD"},
                [self.rule, conflict]
            )

    def test_production_aliases_empty(self):
        self.assertEqual(APPROVED_ALIASES, ())

    def test_inventory_integration(self):
        with tempfile.TemporaryDirectory() as tmp:
            site = Path(tmp) / "example.com"
            site.mkdir()

            (site / "test.channels.xml").write_text(
                '<channels>'
                '<channel site_id="station123" '
                'xmltv_id="">Example</channel>'
                '</channels>'
            )

            result = build_inventory(
                tmp,
                ["example.com"],
                {"Example.sg@HD"},
                aliases=[self.rule]
            )

            self.assertEqual(
                result["example.com@0"]["matched_ids"],
                ["Example.sg@HD"]
            )

    def test_unapproved_inventory_remains_unmatched(self):
        with tempfile.TemporaryDirectory() as tmp:
            site = Path(tmp) / "example.com"
            site.mkdir()

            (site / "test.channels.xml").write_text(
                '<channels>'
                '<channel site_id="station123" '
                'xmltv_id="">Example</channel>'
                '</channels>'
            )

            result = build_inventory(
                tmp,
                ["example.com"],
                {"Example.sg@HD"}
            )

            self.assertEqual(
                result["example.com@0"]
                ["playlist_matches"], 0
            )


if __name__ == "__main__":
    unittest.main()
