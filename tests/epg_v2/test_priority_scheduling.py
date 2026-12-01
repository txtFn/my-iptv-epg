import copy
import tempfile
import unittest

from pathlib import Path

from scripts.epg_v2.scheduler import select_units
from scripts.epg_v2.state import (
    new_state, register_unit, record_failure
)

from scripts.epg_v2.cloud_validation import (
    NOW, INVENTORY, IDS, grab
)

from scripts.epg_v2.coordinator import run_cycle


class PrioritySchedulingTests(unittest.TestCase):

    def inventory(self):
        units = {
            f"example.com@{i}": {
                "playlist_matches": 10 - i
            }
            for i in range(8)
        }

        state = new_state()

        for unit, metadata in units.items():
            register_unit(
                state,
                unit,
                NOW,
                metadata["playlist_matches"]
            )

        return units, state

    def test_reserved_priority_slots(self):
        units, state = self.inventory()

        ordinary = select_units(
            units, state["units"], NOW, 8
        )

        units["example.com@7"]["priority_rank"] = 0
        units["example.com@6"]["priority_rank"] = 1

        result = select_units(
            units, state["units"], NOW, 6
        )

        self.assertEqual(
            result[:2],
            ["example.com@7", "example.com@6"]
        )

        expected = [
            unit for unit in ordinary
            if unit not in result[:2]
        ][:4]

        self.assertEqual(result[2:], expected)

    def test_priority_respects_retry_backoff(self):
        units, state = self.inventory()

        priority = "example.com@7"
        units[priority]["priority_rank"] = 0

        record_failure(
            state,
            priority,
            NOW,
            "Temporary failure"
        )

        result = select_units(
            units, state["units"], NOW, 8
        )

        self.assertNotIn(priority, result)

    def test_existing_context_preserved(self):
        with tempfile.TemporaryDirectory() as temp:
            workspace = Path(temp) / "workspace"

            options = {
                "budget_seconds": 60,
                "clock": lambda: NOW,
                "cache_revision": "stable-priority-test"
            }

            first = run_cycle(
                INVENTORY, IDS,
                workspace, grab,
                **options
            )

            self.assertEqual(
                first["status"], "published"
            )

            changed = copy.deepcopy(INVENTORY)

            for metadata in changed.values():
                metadata["priority_rank"] = 0
                metadata["report_details"] = True

            def forbidden(*args):
                raise AssertionError(
                    "Unexpected repeat download"
                )

            second = run_cycle(
                changed, IDS,
                workspace, forbidden,
                **options
            )

            self.assertFalse(
                second["matching_context_changed"]
            )

            self.assertFalse(
                second["refresh"]["selected"]
            )

    def test_per_unit_coverage_details(self):
        with tempfile.TemporaryDirectory() as temp:
            inventory = copy.deepcopy(INVENTORY)

            for metadata in inventory.values():
                metadata["report_details"] = True

            result = run_cycle(
                inventory, IDS,
                Path(temp) / "workspace",
                grab,
                budget_seconds=60,
                clock=lambda: NOW,
                cache_revision="diagnostics-test"
            )

            item = result["refresh"]["results"][0]

            self.assertEqual(item["expected_channels"], 1)

            self.assertEqual(
                item["current_matched_channels"], 1
            )

            self.assertEqual(item["missing_ids"], [])


if __name__ == "__main__":
    unittest.main()
