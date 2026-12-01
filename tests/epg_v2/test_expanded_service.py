import unittest

from pathlib import Path
from unittest.mock import patch

from scripts.epg_v2 import r2_rolling_service as service

from scripts.epg_v2.r2_expanded_service import (
    run_configured,
    verify_attempted,
    EXPANDED_PREFIX
)


PILOT = {
    "old@0": {"fingerprint": "old"}
}

EXPANDED = {
    **PILOT,
    "new@0": {"fingerprint": "new"}
}


class ExpandedServiceTests(unittest.TestCase):

    def test_isolated_configuration(self):

        original = (
            service.SITES,
            service.PREFIX,
            service.UNIT_LIMIT,
            service.CHANNEL_RETRY
        )

        def inspect(mode):
            self.assertEqual(mode, "plan")
            self.assertEqual(
                service.PREFIX, EXPANDED_PREFIX
            )
            self.assertEqual(service.UNIT_LIMIT, 12)
            self.assertTrue(service.CHANNEL_RETRY)
            self.assertEqual(
                service.SITES, ("example.com",)
            )

        with patch.object(
            service, "main", side_effect=inspect
        ):
            run_configured(
                "plan",
                ["example.com"],
                PILOT,
                EXPANDED
            )

        self.assertEqual(
            (
                service.SITES,
                service.PREFIX,
                service.UNIT_LIMIT,
                service.CHANNEL_RETRY
            ),
            original
        )

    def test_failed_publication_cannot_be_persisted(self):

        def invoke(mode):
            service.run_persistent_cycle(
                persist_failure_state=True
            )

        with patch.object(
            service,
            "run_persistent_cycle",
            return_value={
                "refresh": {
                    "status": "previous_guide_retained"
                }
            }
        ) as cycle, patch.object(
            service, "main", side_effect=invoke
        ):

            with self.assertRaises(RuntimeError):
                run_configured(
                    "refresh",
                    ["example.com"],
                    PILOT,
                    EXPANDED
                )

            cycle.assert_called_once_with(
                persist_failure_state=False
            )

    def test_historical_state_preserved(self):

        state = {
            "units": {
                "old@0": {
                    "fingerprint": "old",
                    "last_attempt": 100
                },
                "new@0": {
                    "fingerprint": "new",
                    "last_attempt": None
                }
            }
        }

        with patch.object(
            service, "load_state",
            return_value=state
        ):
            self.assertEqual(
                verify_attempted(
                    Path("."), PILOT, EXPANDED
                ),
                {"old@0"}
            )

            state["units"]["old@0"][
                "last_attempt"
            ] = None

            with self.assertRaises(ValueError):
                verify_attempted(
                    Path("."), PILOT, EXPANDED
                )

    def test_changed_fingerprint_rejected(self):

        state = {
            "units": {
                "old@0": {
                    "fingerprint": "incorrect",
                    "last_attempt": 100
                },
                "new@0": {
                    "fingerprint": "new",
                    "last_attempt": None
                }
            }
        }

        with patch.object(
            service, "load_state",
            return_value=state
        ):
            with self.assertRaises(ValueError):
                verify_attempted(
                    Path("."), PILOT, EXPANDED
                )


if __name__ == "__main__":
    unittest.main()
