import unittest

from scripts.epg_v2.scheduler import (
    HOUR,
    due_at,
    retry_delay,
    select_units,
)


class SchedulerTests(unittest.TestCase):

    def setUp(self):
        self.now = 1000 * HOUR

    def test_missing_unit_is_due(self):
        result = select_units(
            ["missing"], {}, self.now
        )
        self.assertEqual(result, ["missing"])

    def test_fresh_unit_is_not_due(self):
        state = {
            "last_success": self.now - HOUR,
            "coverage_until": self.now + 48 * HOUR
        }

        self.assertEqual(
            select_units(
                ["fresh"],
                {"fresh": state},
                self.now
            ),
            []
        )

    def test_expiring_unit_is_due(self):
        state = {
            "last_success": self.now - 3 * HOUR,
            "coverage_until": self.now + 2 * HOUR
        }

        self.assertLessEqual(
            due_at(state, self.now),
            self.now
        )

    def test_retry_backoff(self):
        state = {
            "first_seen": self.now - HOUR,
            "last_attempt": self.now,
            "failures": 2
        }

        self.assertEqual(
            due_at(state, self.now),
            self.now + 2 * HOUR
        )

    def test_retry_delay_cap(self):
        self.assertEqual(
            retry_delay(20),
            12 * HOUR
        )

    def test_playlist_priority(self):
        states = {
            "other": {"playlist_matches": 0},
            "favorite": {"playlist_matches": 5}
        }

        self.assertEqual(
            select_units(
                states, states, self.now
            ),
            ["favorite", "other"]
        )

    def test_aging_priority(self):
        states = {
            "older": {
                "first_seen": self.now - 30 * HOUR
            },
            "relevant": {
                "playlist_matches": 100
            }
        }

        self.assertEqual(
            select_units(
                states, states, self.now
            ),
            ["older", "relevant"]
        )

    def test_batch_limit_and_duplicates(self):
        self.assertEqual(
            select_units(
                ["c", "a", "a", "b"],
                {},
                self.now,
                limit=2
            ),
            ["a", "b"]
        )

    def test_minimum_refresh_interval(self):
        state = {
            "last_success": self.now,
            "coverage_until": self.now + HOUR
        }

        self.assertEqual(
            due_at(state, self.now),
            self.now + HOUR
        )


if __name__ == "__main__":
    unittest.main()
