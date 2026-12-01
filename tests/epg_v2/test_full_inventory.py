import unittest
import xml.etree.ElementTree as ET

from scripts.epg_v2.full_inventory import filter_site


def channel(source, site_id, lang="en"):
    return ET.Element("channel", {
        "xmltv_id": source,
        "site_id": site_id,
        "lang": lang
    })


class FullInventoryTests(unittest.TestCase):

    def test_provider_wide_conflict(self):
        catalog = [
            channel("a@SD", "1"),
            channel("b@SD", "2")
        ]

        catalog.extend(
            channel("unmatched", str(i))
            for i in range(198)
        )

        catalog.append(channel("a@SD", "3"))

        units = {
            "example.com@0": {
                "chunk": 0,
                "matched_ids": ["a@SD", "b@SD"]
            },
            "example.com@1": {
                "chunk": 1,
                "matched_ids": ["a@SD"]
            }
        }

        selected, excluded = filter_site(
            "example.com",
            catalog,
            units,
            {"a@SD", "b@SD"},
            ()
        )

        self.assertEqual(excluded, {"a@SD"})

        self.assertEqual(
            set(selected), {"example.com@0"}
        )

        self.assertEqual(
            selected["example.com@0"]["matched_ids"],
            ["b@SD"]
        )

    def test_duplicate_language_count(self):
        catalog = [
            channel("a@SD", "1", "en"),
            channel("a@SD", "1", "zh")
        ]

        selected, excluded = filter_site(
            "example.com",
            catalog,
            {
                "example.com@0": {
                    "chunk": 0,
                    "matched_ids": ["a@SD"]
                }
            },
            {"a@SD"},
            ()
        )

        self.assertFalse(excluded)

        self.assertEqual(
            selected["example.com@0"]
            ["download_channels"],
            1
        )


if __name__ == "__main__":
    unittest.main()
