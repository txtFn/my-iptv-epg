import tempfile
import unittest

from pathlib import Path

from test_retry_integration import (
    A, B, UNIT, META, NOW, write_guide
)

from scripts.epg_v2.expansion_migration import (
    migrate,
    cache_path,
    context_value,
    checksum
)

from scripts.epg_v2.pipeline import (
    reconcile, apply_candidate, guide_path
)

from scripts.epg_v2.coordinator import atomic_json
from scripts.epg_v2.publisher import publish
from scripts.epg_v2.state import new_state, load_state


class ExpansionMigrationTests(unittest.TestCase):

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)

        self.root = Path(temporary.name)
        self.source = self.root / "source"
        self.source.mkdir()

        self.destination = self.root / "destination"

        self.pilot = {
            UNIT: dict(META, download_channels=2)
        }

        self.expanded = dict(self.pilot)

        self.expanded["another.example@0"] = dict(
            self.pilot[UNIT],
            site="another.example",
            fingerprint="new-inventory-unit"
        )

        self.ids = {A, B}

        self.cache = cache_path(
            self.source, "old"
        )

        self.cache.mkdir(parents=True)

        state = new_state()

        reconcile(
            state, self.pilot, self.cache, NOW
        )

        candidate = self.root / "candidate.xml"

        write_guide(candidate, [A, B])

        apply_candidate(
            state,
            self.pilot,
            UNIT,
            self.cache,
            candidate,
            NOW,
            self.source / "state.json",
            playlist_ids=self.ids
        )

        atomic_json(
            self.source / "context.json",
            {
                "matching_context": context_value(
                    self.ids, (), "old"
                )
            }
        )

        publish(
            self.pilot,
            self.cache,
            self.ids,
            self.source / "guide.xml.gz",
            NOW
        )

    def run_migration(self):
        return migrate(
            self.source,
            self.destination,
            self.pilot,
            self.expanded,
            self.ids,
            (),
            "old",
            "new",
            NOW
        )

    def test_compatible_expansion(self):
        result = self.run_migration()

        self.assertEqual(result["preserved_units"], 1)
        self.assertEqual(result["new_units"], 1)
        self.assertEqual(result["lost_current_channels"], 0)
        self.assertEqual(result["migrated_current_channels"], 2)

        original = load_state(
            self.source / "state.json"
        )

        migrated = load_state(
            self.destination / "state.json"
        )

        self.assertEqual(
            original["units"][UNIT],
            migrated["units"][UNIT]
        )

        old = guide_path(
            self.cache, UNIT, self.pilot[UNIT]
        )

        new = guide_path(
            cache_path(self.destination, "new"),
            UNIT,
            self.expanded[UNIT]
        )

        self.assertEqual(checksum(old), checksum(new))

    def test_incompatible_fingerprint_rejected(self):
        self.expanded[UNIT] = dict(
            self.expanded[UNIT],
            fingerprint="changed"
        )

        with self.assertRaises(ValueError):
            self.run_migration()

        self.assertFalse(self.destination.exists())

    def test_wrong_source_context_rejected(self):
        atomic_json(
            self.source / "context.json",
            {"matching_context": "incorrect"}
        )

        with self.assertRaises(ValueError):
            self.run_migration()

        self.assertFalse(self.destination.exists())


if __name__ == "__main__":
    unittest.main()
