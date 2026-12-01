import datetime as dt
import os
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from scripts.epg_v2.runner import (
    Grabber,
    download_window
)


class WindowTests(unittest.TestCase):

    def setUp(self):
        self.now = dt.datetime(
            2026, 12, 1, 4, 15,
            tzinfo=dt.timezone.utc
        )

    def test_previous_midnight_anchor(self):
        days, env = download_window(
            "i.mjh.nz", self.now
        )

        self.assertEqual(days, 4)
        self.assertEqual(
            env["CURR_DATE"],
            "2026-11-30T00:00:00+00:00"
        )

    def test_timezone_independence(self):
        ph = self.now.astimezone(
            dt.timezone(dt.timedelta(hours=8))
        )

        self.assertEqual(
            download_window("i.mjh.nz", ph),
            download_window("i.mjh.nz", self.now)
        )

    def test_future_coverage_window(self):
        now = self.now.replace(
            hour=23, minute=59
        )

        days, env = download_window(
            "i.mjh.nz", now
        )

        end = (
            dt.datetime.fromisoformat(env["CURR_DATE"])
            + dt.timedelta(days=days)
        )

        self.assertGreaterEqual(
            end - now, dt.timedelta(hours=48)
        )

    def test_other_provider_unchanged(self):
        self.assertEqual(
            download_window("example.com", self.now),
            (3, {})
        )

    def test_grabber_environment_isolated(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            candidate = root / "candidate.xml"
            candidate.write_text("<tv/>")

            grabber = Grabber(
                root,
                "--channels --days --maxConnections",
                chunk_size=1
            )

            with patch.dict(
                os.environ,
                {"CURR_DATE": "original"}
            ):
                with patch(
                    "scripts.epg_v2.runner.build_chunk"
                ), patch(
                    "scripts.epg_v2.runner.execute"
                ) as execute:

                    grabber(
                        {"site": "i.mjh.nz"},
                        candidate,
                        60
                    )

                    command = execute.call_args.args[0]
                    env = execute.call_args.kwargs["env"]

                    self.assertIn("--days=4", command)
                    self.assertNotEqual(
                        env["CURR_DATE"], "original"
                    )
                    self.assertEqual(
                        os.environ["CURR_DATE"], "original"
                    )


if __name__ == "__main__":
    unittest.main()
