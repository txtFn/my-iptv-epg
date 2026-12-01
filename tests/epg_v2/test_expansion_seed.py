import unittest

from unittest.mock import Mock

from scripts.epg_v2.expansion_migration import (
    seed_expanded
)


class ExpansionSeedTests(unittest.TestCase):

    def manager(self):
        manager = Mock()
        manager.read_index.return_value = ([], None)
        manager.keys.return_value = set()

        manager.save.return_value = [{
            "slot": 0,
            "sha256": "fixture",
            "bytes": 100
        }]

        return manager

    def test_empty_namespace_can_be_seeded(self):
        manager = self.manager()

        record = seed_expanded(
            manager, "workspace"
        )

        manager.save.assert_called_once_with(
            "workspace"
        )

        self.assertEqual(record["bytes"], 100)

    def test_existing_snapshot_cannot_be_overwritten(self):
        manager = self.manager()

        manager.read_index.return_value = (
            [{"slot": 0}], "existing-etag"
        )

        with self.assertRaises(ValueError):
            seed_expanded(manager, "workspace")

        manager.save.assert_not_called()

    def test_unindexed_objects_prevent_overwrite(self):
        manager = self.manager()

        manager.keys.return_value = {
            "existing-object"
        }

        with self.assertRaises(ValueError):
            seed_expanded(manager, "workspace")

        manager.save.assert_not_called()

    def test_existing_empty_index_prevents_overwrite(self):
        manager = self.manager()

        manager.read_index.return_value = (
            [], "existing-etag"
        )

        with self.assertRaises(ValueError):
            seed_expanded(manager, "workspace")

        manager.save.assert_not_called()


if __name__ == "__main__":
    unittest.main()
