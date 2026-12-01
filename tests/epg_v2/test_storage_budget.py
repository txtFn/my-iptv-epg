import tempfile
import unittest

from pathlib import Path

from scripts.epg_v2.storage_budget import (
    check_snapshot,
    StorageBudgetExceeded
)


class StorageBudgetTests(unittest.TestCase):

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def file(self, name, size):
        (self.root / name).write_bytes(b"x" * size)

    def test_valid_snapshot(self):
        self.file("state.json", 10)
        self.file("guide.xml.gz", 20)

        result = check_snapshot(
            self.root,
            history_bytes=100,
            max_history=200
        )

        self.assertEqual(result["files"], 2)
        self.assertEqual(result["snapshot_bytes"], 30)
        self.assertEqual(result["projected_write_bytes"], 130)

    def test_individual_file_limit(self):
        self.file("large.xml.gz", 11)

        with self.assertRaises(StorageBudgetExceeded):
            check_snapshot(self.root, max_file=10)

    def test_total_snapshot_limit(self):
        self.file("one", 8)
        self.file("two", 8)

        with self.assertRaises(StorageBudgetExceeded):
            check_snapshot(self.root, max_snapshot=15)

    def test_cumulative_history_limit(self):
        self.file("guide", 10)

        with self.assertRaises(StorageBudgetExceeded):
            check_snapshot(
                self.root,
                history_bytes=95,
                max_history=100
            )

    def test_symlink_rejected(self):
        self.file("guide", 10)

        (self.root / "link").symlink_to(
            self.root / "guide"
        )

        with self.assertRaises(ValueError):
            check_snapshot(self.root)

    def test_empty_snapshot_rejected(self):
        with self.assertRaises(ValueError):
            check_snapshot(self.root)


if __name__ == "__main__":
    unittest.main()
