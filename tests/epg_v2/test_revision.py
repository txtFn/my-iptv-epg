import ast
import shutil
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from scripts.epg_v2 import revision
from scripts.epg_v2.r2_rolling_service import SITES


class RevisionTests(unittest.TestCase):

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)

        self.repo = Path(temporary.name)
        source = Path(__file__).resolve().parents[2]

        paths = revision.revision_inputs(
            source, SITES
        )

        paths.extend([
            source / "scripts/epg_v2/runner.py",
            source / "scripts/epg_v2/scheduler.py"
        ])

        for path in paths:
            target = self.repo / path.relative_to(source)

            target.parent.mkdir(
                parents=True, exist_ok=True
            )

            shutil.copyfile(path, target)

    def signature(self):
        return revision.parser_revision(
            self.repo, SITES
        )

    def modify_function(self, name):
        path = self.repo / "scripts/epg_v2/runner.py"

        text = path.read_text()
        tree = ast.parse(text)

        function = next(
            node for node in tree.body
            if isinstance(node, ast.FunctionDef)
            and node.name == name
        )

        lines = text.splitlines(keepends=True)

        lines.insert(
            function.body[0].lineno - 1,
            "    revision_test_marker = True\n"
        )

        updated = "".join(lines)

        compile(updated, str(path), "exec")
        path.write_text(updated)

    def test_reporting_change_preserves_revision(self):
        before = self.signature()

        self.modify_function("run_batch")

        self.assertEqual(
            before, self.signature()
        )

    def test_scheduler_change_preserves_revision(self):
        before = self.signature()

        path = (
            self.repo / "scripts/epg_v2/scheduler.py"
        )

        with path.open("a") as stream:
            stream.write("\nrevision_test = True\n")

        self.assertEqual(
            before, self.signature()
        )

    def test_download_window_change_invalidates(self):
        before = self.signature()

        self.modify_function("download_window")

        self.assertNotEqual(
            before, self.signature()
        )

    def test_provider_change_invalidates(self):
        before = self.signature()

        path = (
            self.repo
            / "sites/tvinsider.com/"
            "tvinsider.com.config.js"
        )

        with path.open("a") as stream:
            stream.write("\n// revision test\n")

        self.assertNotEqual(
            before, self.signature()
        )

    def test_legacy_namespace_compatibility(self):
        with patch.object(
            revision,
            "download_revision",
            return_value=revision.BASELINE_DOWNLOAD_REVISION
        ):
            self.assertEqual(
                self.signature(),
                revision.LEGACY_CACHE_REVISION
            )


    def test_real_cloud_baseline(self):
        self.assertEqual(
            self.signature(),
            revision.LEGACY_CACHE_REVISION
        )

    def test_crlf_checkout_preserves_revision(self):
        before = self.signature()

        paths = revision.revision_inputs(
            self.repo, SITES
        )

        paths.append(
            self.repo / "scripts/epg_v2/runner.py"
        )

        for path in paths:
            raw = path.read_bytes()
            raw = raw.replace(b"\r\n", b"\n")

            path.write_bytes(
                raw.replace(b"\n", b"\r\n")
            )

        self.assertEqual(
            before, self.signature()
        )


if __name__ == "__main__":
    unittest.main()
