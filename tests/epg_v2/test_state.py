import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.epg_v2.state import (
    new_state,
    load_state,
    save_state,
    register_unit,
    record_success,
    record_failure
)

from scripts.epg_v2.scheduler import (
    HOUR,
    select_units
)


class StateTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.path = Path(self.temp.name) / "state-v2.json"
        self.now = 1000 * HOUR
        self.state = new_state()

        register_unit(
            self.state, "provider@0", self.now, 5
        )

    def test_missing_state(self):
        self.assertEqual(
            load_state(self.path), new_state()
        )

    def test_round_trip(self):
        save_state(self.path, self.state)

        self.assertEqual(
            load_state(self.path), self.state
        )

    def test_corrupted_state(self):
        self.path.write_text("{invalid")

        with self.assertRaises(json.JSONDecodeError):
            load_state(self.path)

    def test_unsupported_version(self):
        self.path.write_text(
            '{"version":1,"units":{}}'
        )

        with self.assertRaises(ValueError):
            load_state(self.path)

    def test_registration_preserves_history(self):
        register_unit(
            self.state,
            "provider@0",
            self.now + HOUR,
            10
        )

        entry = self.state["units"]["provider@0"]

        self.assertEqual(entry["first_seen"], self.now)
        self.assertEqual(entry["playlist_matches"], 10)

    def test_failure_preserves_coverage(self):
        coverage = self.now + 48 * HOUR

        record_success(
            self.state, "provider@0",
            self.now, coverage
        )

        record_failure(
            self.state, "provider@0",
            self.now + HOUR, "timeout"
        )

        entry = self.state["units"]["provider@0"]

        self.assertEqual(entry["coverage_until"], coverage)
        self.assertEqual(entry["last_success"], self.now)
        self.assertEqual(entry["failures"], 1)

    def test_success_resets_failures(self):
        record_failure(
            self.state, "provider@0",
            self.now, "timeout"
        )

        record_success(
            self.state, "provider@0",
            self.now + HOUR,
            self.now + 48 * HOUR
        )

        entry = self.state["units"]["provider@0"]

        self.assertEqual(entry["failures"], 0)
        self.assertIsNone(entry["last_error"])

    def test_expired_success_rejected(self):
        with self.assertRaises(ValueError):
            record_success(
                self.state, "provider@0",
                self.now, self.now - HOUR
            )

    def test_persistent_scheduler_backoff(self):
        record_failure(
            self.state, "provider@0",
            self.now, "timeout"
        )

        save_state(self.path, self.state)

        loaded = load_state(self.path)

        self.assertEqual(
            select_units(
                loaded["units"],
                loaded["units"],
                self.now
            ),
            []
        )

        self.assertEqual(
            select_units(
                loaded["units"],
                loaded["units"],
                self.now + HOUR
            ),
            ["provider@0"]
        )

    def test_atomic_save_failure(self):
        save_state(self.path, self.state)

        original = self.path.read_bytes()

        record_failure(
            self.state, "provider@0",
            self.now, "timeout"
        )

        with patch(
            "scripts.epg_v2.state.os.replace",
            side_effect=OSError("Simulated failure")
        ):
            with self.assertRaises(OSError):
                save_state(self.path, self.state)

        self.assertEqual(
            self.path.read_bytes(), original
        )

        self.assertEqual(
            list(self.path.parent.glob("*.tmp")),
            []
        )


if __name__ == "__main__":
    unittest.main()
