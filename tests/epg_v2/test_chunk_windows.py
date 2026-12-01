import datetime as dt
import unittest

from scripts.epg_v2.chunk_pilot import (
    filtered_download_options
)

from scripts.epg_v2.runner import DownloadError


class ChunkWindowTests(unittest.TestCase):

    def setUp(self):
        self.now = dt.datetime(
            2026, 12, 1, 8, 30,
            tzinfo=dt.timezone.utc
        )

    def test_standard_provider_window(self):
        days, env = filtered_download_options(
            "plex.tv",
            "--days",
            self.now,
            {
                "CURR_DATE": "2020-01-01",
                "PATH": "/test"
            }
        )

        self.assertEqual(days, 3)
        self.assertNotIn("CURR_DATE", env)
        self.assertEqual(env["PATH"], "/test")

    def test_imjh_provider_window(self):
        days, env = filtered_download_options(
            "i.mjh.nz",
            "--days",
            self.now,
            {}
        )

        self.assertEqual(days, 4)

        self.assertEqual(
            dt.datetime.fromisoformat(env["CURR_DATE"]),
            dt.datetime(
                2026, 11, 30,
                tzinfo=dt.timezone.utc
            )
        )

    def test_required_window_option_missing(self):
        with self.assertRaises(DownloadError):
            filtered_download_options(
                "i.mjh.nz",
                "--channels --output",
                self.now,
                {}
            )

    def test_environment_not_modified(self):
        original = {
            "CURR_DATE": "2020-01-01"
        }

        filtered_download_options(
            "singtel.com",
            "--days",
            self.now,
            original
        )

        self.assertEqual(
            original["CURR_DATE"],
            "2020-01-01"
        )


if __name__ == "__main__":
    unittest.main()
