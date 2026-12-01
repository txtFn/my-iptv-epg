import unittest

from unittest.mock import patch
from pathlib import Path

from scripts.epg_v2.channel_retry import (
    channel_due_at,
    select_targets,
    record_observations
)

from scripts.epg_v2.targeted_grabber import (
    TargetedGrabber,
    FilteredGrabber
)

from scripts.epg_v2.scheduler import retry_delay


NOW = 100000
A = "A.us@SD"
B = "B.us@SD"

META = {
    "site": "example.com",
    "matched_ids": [A, B],
    "playlist_matches": 2,
    "download_channels": 2,
    "fingerprint": "original-fingerprint"
}


def observation(misses=0):
    return {
        "last_attempt": NOW,
        "last_current_observed": NOW if not misses else None,
        "coverage_until": NOW + 86400 if not misses else None,
        "misses": misses
    }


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


class TargetedRetryTests(unittest.TestCase):

    def test_initial_download_includes_every_channel(self):
        self.assertEqual(
            select_targets({}, META, NOW),
            [A, B]
        )

    def test_only_missing_channel_is_due(self):
        entry = {
            "channel_refresh": {
                A: observation(),
                B: observation(1)
            }
        }

        self.assertEqual(
            select_targets(
                entry, META, NOW + retry_delay(1)
            ),
            [B]
        )

    def test_retry_backoff_is_respected(self):
        entry = {
            "channel_refresh": {
                A: observation(),
                B: observation(3)
            }
        }

        self.assertEqual(
            select_targets(entry, META, NOW + 1),
            []
        )

        self.assertEqual(
            channel_due_at(observation(3)),
            NOW + retry_delay(3)
        )

    def test_healthy_channels_eventually_refresh(self):
        entry = {
            "channel_refresh": {
                A: observation(),
                B: observation()
            }
        }

        self.assertEqual(
            select_targets(entry, META, NOW + 86400),
            [A, B]
        )

    def test_targeted_retry_preserves_unattempted_history(self):
        entry = {
            "channel_refresh": {
                A: observation(),
                B: observation(1)
            }
        }

        before = dict(entry["channel_refresh"][A])

        record_observations(
            entry,
            META,
            report(B),
            report(A, B),
            NOW + 10,
            attempted_ids={B}
        )

        self.assertEqual(
            entry["channel_refresh"][A], before
        )

        self.assertEqual(
            entry["channel_refresh"][B]["misses"], 0
        )

    def test_adapter_narrows_download_without_mutating_inventory(self):
        grabber = TargetedGrabber(
            Path("."),
            "",
            {A, B},
            ()
        )

        def fake_chunk(sites, metadata, path, chunk_size):
            path.write_text(
                '<channels>'
                '<channel site_id="1" xmltv_id="A.us@SD"/>'
                '<channel site_id="2" xmltv_id="B.us@SD"/>'
                '</channels>'
            )

        with patch(
            "scripts.epg_v2.targeted_grabber.build_chunk",
            side_effect=fake_chunk
        ), patch.object(
            FilteredGrabber, "__call__"
        ) as download:

            grabber.grab_targets(
                META, Path("candidate.xml"), 60, {B}
            )

            narrowed = download.call_args.args[0]

            self.assertEqual(narrowed["matched_ids"], [B])
            self.assertEqual(narrowed["download_channels"], 1)
            self.assertEqual(
                narrowed["fingerprint"],
                META["fingerprint"]
            )

        self.assertEqual(META["matched_ids"], [A, B])
        self.assertEqual(META["download_channels"], 2)

    def test_adapter_rejects_unknown_identity(self):
        grabber = TargetedGrabber(
            Path("."), "", {A, B}, ()
        )

        with self.assertRaises(ValueError):
            grabber.grab_targets(
                META, Path("candidate.xml"), 60, {"Unknown"}
            )


if __name__ == "__main__":
    unittest.main()
