import tempfile
import unittest

from pathlib import Path

from scripts.epg_v2.inventory import (
    parse_m3u,
    make_matcher,
    build_inventory
)


class InventoryTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)
        self.site = self.root / "example.com"
        self.site.mkdir()

    def write_channels(self, name, ids):
        content = "<channels>" + "".join(
            f'<channel xmltv_id="{cid}" '
            f'site_id="{i}">Example</channel>'
            for i, cid in enumerate(ids)
        ) + "</channels>"

        (self.site / name).write_text(content)

    def test_exact_match(self):
        match = make_matcher({"Test.us@HD"})
        self.assertEqual(
            match("Test.us@HD"), "Test.us@HD"
        )

    def test_unique_base_match(self):
        match = make_matcher({"Test.us@HD"})
        self.assertEqual(
            match("Test.us"), "Test.us@HD"
        )

    def test_ambiguous_base_rejected(self):
        match = make_matcher({
            "Test.us@HD", "Test.us@SD"
        })

        self.assertIsNone(match("Test.us"))

    def test_explicit_suffix_mismatch(self):
        match = make_matcher({"Test.us@HD"})
        self.assertIsNone(match("Test.us@SD"))

    def test_missing_id(self):
        match = make_matcher({"Test.us@HD"})
        self.assertIsNone(match(""))

    def test_chunk_order_and_deduplication(self):
        self.write_channels(
            "b.channels.xml", ["Other.us"]
        )

        self.write_channels(
            "a.channels.xml", ["Test.us", "Test.us"]
        )

        result = build_inventory(
            self.root,
            ["example.com"],
            {"Test.us", "Other.us"},
            chunk_size=2
        )

        self.assertEqual(len(result), 2)

        self.assertEqual(
            result["example.com@0"]["playlist_matches"],
            1
        )

        self.assertEqual(
            result["example.com@1"]["matched_ids"],
            ["Other.us"]
        )

    def test_fingerprint_changes(self):
        path = "a.channels.xml"

        self.write_channels(path, ["Test.us"])

        old = build_inventory(
            self.root, ["example.com"], {"Test.us"}
        )

        self.write_channels(path, ["Other.us"])

        new = build_inventory(
            self.root, ["example.com"], {"Other.us"}
        )

        self.assertNotEqual(
            old["example.com@0"]["fingerprint"],
            new["example.com@0"]["fingerprint"]
        )

    def test_m3u_ids(self):
        text = (
            '#EXTM3U\n'
            '#EXTINF:-1 tvg-id="Test.us",Test\n'
            '#EXTINF:-1 tvg-id="Test.us",Duplicate\n'
            '#EXTINF:-1 tvg-id="Other.us",Other\n'
        )

        self.assertEqual(
            parse_m3u(text),
            {"Test.us", "Other.us"}
        )

    def test_empty_provider(self):
        result = build_inventory(
            self.root,
            ["example.com"],
            {"Test.us"}
        )

        self.assertEqual(
            result["example.com@0"]["playlist_matches"],
            0
        )


if __name__ == "__main__":
    unittest.main()
