import unittest

from scripts.epg_v2.r2_rolling_service import (
    check_continuity
)


class RollingContinuityTests(unittest.TestCase):

    def test_accumulated_progress_preserved(self):
        check_continuity(
            {"unit1", "unit2"},
            {"unit1", "unit2", "unit3"},
            {"channel1", "channel2"},
            {"channel1", "channel2", "channel3"}
        )

    def test_historical_state_regression_rejected(self):
        with self.assertRaises(ValueError):
            check_continuity(
                {"unit1", "unit2"},
                {"unit1"},
                {"channel1"},
                {"channel1"}
            )

    def test_channel_coverage_regression_rejected(self):
        with self.assertRaises(ValueError):
            check_continuity(
                {"unit1"},
                {"unit1", "unit2"},
                {"channel1", "channel2"},
                {"channel1"}
            )


if __name__ == "__main__":
    unittest.main()
