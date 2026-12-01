import copy
import subprocess
import tempfile
import unittest

from pathlib import Path

from test_retry_integration import (
    A, B, UNIT, META, NOW, write_guide
)

from scripts.epg_v2.pipeline import (
    reconcile, apply_candidate, guide_path
)

from scripts.epg_v2.state import (
    new_state, load_state
)

from scripts.epg_v2.scheduler import (
    select_units, retry_delay
)

from scripts.epg_v2.runner import (
    run_batch, DownloadError
)


class ChannelSchedulerTests(unittest.TestCase):

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)

        self.root = Path(temporary.name)
        self.cache = self.root / "guides"
        self.cache.mkdir()

        self.state_path = self.root / "state.json"
        self.state = new_state()

        self.metadata = dict(
            META,
            channel_retry_enabled=True,
            report_details=True
        )

        self.inventory = {UNIT: self.metadata}

        reconcile(
            self.state,
            self.inventory,
            self.cache,
            NOW
        )

        candidate = self.root / "initial.xml"
        write_guide(candidate, [A])

        apply_candidate(
            self.state,
            self.inventory,
            UNIT,
            self.cache,
            candidate,
            NOW,
            self.state_path,
            playlist_ids={A, B}
        )

        self.entry = self.state["units"][UNIT]
        self.due = NOW + retry_delay(1)

    def batch(self, grab, now=None, **kwargs):
        options = {
            "budget_seconds": 600,
            "first_timeout": 120,
            "retry_timeout": 240,
            "minimum_timeout": 10,
            "reserve_seconds": 15,
            "limit": 1,
            "clock": lambda: (
                self.due if now is None else now
            ),
            "monotonic": lambda: 0,
            "playlist_ids": {A, B}
        }

        options.update(kwargs)

        return run_batch(
            self.state,
            self.inventory,
            self.cache,
            self.state_path,
            grab,
            **options
        )

    def cached_bytes(self):
        return guide_path(
            self.cache, UNIT, self.metadata
        ).read_bytes()

    def test_only_missing_channel_downloaded(self):
        before = copy.deepcopy(
            self.entry["channel_refresh"][A]
        )

        def grab(metadata, candidate, timeout, targets):
            self.assertEqual(targets, [B])
            write_guide(candidate, [B])

        result = self.batch(grab)

        item = result["results"][0]

        self.assertEqual(item["status"], "success")
        self.assertEqual(item["attempted_target_count"], 1)
        self.assertEqual(item["observed_target_count"], 1)

        self.assertEqual(
            item["download_outcome"],
            "all_requested_current"
        )

        self.assertEqual(
            self.entry["channel_refresh"][A],
            before
        )

        self.assertEqual(
            load_state(self.state_path),
            self.state
        )

    def test_unit_failure_does_not_block_due_channel(self):
        self.entry["failures"] = 4

        self.assertEqual(
            select_units(
                self.inventory,
                self.state["units"],
                self.due
            ),
            [UNIT]
        )

    def test_opt_out_preserves_unit_backoff(self):
        self.entry["failures"] = 4
        self.metadata.pop("channel_retry_enabled")

        self.assertEqual(
            select_units(
                self.inventory,
                self.state["units"],
                self.due
            ),
            []
        )

    def test_transport_failure_only_counts_attempted_target(self):
        original = self.cached_bytes()

        before = copy.deepcopy(
            self.entry["channel_refresh"][A]
        )

        def grab(metadata, candidate, timeout, targets):
            self.assertEqual(targets, [B])
            raise DownloadError("Simulated outage")

        result = self.batch(grab)

        self.assertEqual(
            result["results"][0]["status"], "failed"
        )

        self.assertEqual(
            self.entry["channel_refresh"][B]["misses"], 2
        )

        self.assertEqual(
            self.entry["channel_refresh"][A], before
        )

        self.assertEqual(self.cached_bytes(), original)
        self.assertEqual(load_state(self.state_path), self.state)

    def test_full_timeout_records_target_failure(self):
        def grab(metadata, candidate, timeout, targets):
            raise subprocess.TimeoutExpired("fixture", timeout)

        result = self.batch(grab)

        self.assertEqual(
            result["results"][0]["status"], "timeout"
        )

        self.assertEqual(
            self.entry["channel_refresh"][B]["misses"], 2
        )

        self.assertEqual(
            self.entry["channel_refresh"][A]["misses"], 0
        )

    def test_budget_capped_timeout_does_not_penalize(self):
        original = copy.deepcopy(self.entry)

        def grab(metadata, candidate, timeout, targets):
            raise subprocess.TimeoutExpired("fixture", timeout)

        result = self.batch(
            grab,
            budget_seconds=60
        )

        self.assertEqual(result["deferred"], [UNIT])
        self.assertEqual(result["results"], [])
        self.assertEqual(self.entry, original)

    def test_historical_cache_bootstrap(self):
        self.entry.pop("channel_refresh")

        def grab(metadata, candidate, timeout, targets):
            self.assertEqual(targets, [B])
            write_guide(candidate, [B])

        result = self.batch(grab)

        self.assertEqual(
            result["results"][0]["status"], "success"
        )

        healthy = self.entry["channel_refresh"][A]

        self.assertIsNone(healthy["last_attempt"])
        self.assertIsNone(healthy["last_current_observed"])

    def test_no_redundant_download_after_recovery(self):
        def grab(metadata, candidate, timeout, targets):
            write_guide(candidate, [B])

        self.batch(grab)

        def forbidden(*args, **kwargs):
            raise AssertionError("Unexpected download")

        result = self.batch(
            forbidden,
            now=self.due + 1
        )

        self.assertEqual(result["selected"], [])
        self.assertEqual(result["results"], [])


if __name__ == "__main__":
    unittest.main()
