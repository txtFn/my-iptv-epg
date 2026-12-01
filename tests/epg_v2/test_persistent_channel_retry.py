import contextlib
import io
import tempfile
import unittest

from pathlib import Path

from test_r2_manager import FakeStorage

from test_retry_integration import (
    A, B, UNIT, META, NOW, write_guide
)

from scripts.epg_v2.r2_manager import R2Manager
from scripts.epg_v2.r2_coordinator import run_persistent_cycle
from scripts.epg_v2.scheduler import retry_delay
from scripts.epg_v2.state import load_state


class PersistentChannelRetryTests(unittest.TestCase):

    def test_targeted_retry_survives_remote_restore(self):
        storage = FakeStorage()

        inventory = {
            UNIT: dict(
                META,
                channel_retry_enabled=True,
                report_details=True
            )
        }

        requests = []

        def first_grab(
            metadata, candidate, timeout, targets
        ):
            requests.append(list(targets))
            write_guide(candidate, [A])

        def second_grab(
            metadata, candidate, timeout, targets
        ):
            requests.append(list(targets))
            write_guide(candidate, [B])

        def forbidden(*args, **kwargs):
            raise AssertionError("Redundant download")

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)

            def cycle(name, grab, now):
                with contextlib.redirect_stdout(
                    io.StringIO()
                ):
                    return run_persistent_cycle(
                        R2Manager(storage),
                        inventory,
                        {A, B},
                        root / name,
                        grab,
                        budget_seconds=60,
                        clock=lambda: now,
                        cache_revision="channel-retry-test-v1",
                        skip_unchanged=True,
                        persist_failure_state=True
                    )

            first = cycle("first", first_grab, NOW)

            self.assertTrue(first["remote_saved"])

            due = NOW + retry_delay(1)

            second = cycle(
                "second", second_grab, due
            )

            self.assertTrue(second["remote_saved"])

            self.assertIsNotNone(
                second["restored_snapshot"]
            )

            self.assertEqual(
                requests,
                [[A, B], [B]]
            )

            restored = root / "independent"

            R2Manager(storage).restore_latest(
                restored
            )

            state = load_state(
                restored / "state.json"
            )

            channels = state["units"][UNIT][
                "channel_refresh"
            ]

            self.assertEqual(
                channels[A]["last_attempt"], NOW
            )

            self.assertEqual(
                channels[B]["last_attempt"], due
            )

            self.assertEqual(
                channels[B]["misses"], 0
            )

            third = cycle(
                "third", forbidden, due + 1
            )

            self.assertEqual(
                third["refresh"]["refresh"]["selected"],
                []
            )


if __name__ == "__main__":
    unittest.main()
