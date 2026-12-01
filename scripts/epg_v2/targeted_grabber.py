"""Targeted downloads using the existing filtered grabber."""

import tempfile
import xml.etree.ElementTree as ET

from pathlib import Path

from scripts.epg_v2.chunk_pilot import (
    FilteredGrabber,
    CHUNK_SIZE,
    select_entries
)

from scripts.epg_v2.runner import build_chunk


class TargetedGrabber(FilteredGrabber):

    def grab_targets(
        self, metadata, candidate, timeout, targets
    ):
        narrowed = self.narrow_metadata(
            metadata, targets
        )

        return self(narrowed, candidate, timeout)

    def narrow_metadata(self, metadata, targets):
        expected = set(metadata["matched_ids"])
        targets = set(targets)

        if not targets:
            raise ValueError("Empty retry selection")

        if not targets <= expected:
            raise ValueError("Unexpected retry identity")

        if targets == expected:
            return dict(metadata)

        with tempfile.TemporaryDirectory() as temporary:
            chunk = Path(temporary) / "channels.xml"

            build_chunk(
                self.repo / "sites",
                metadata,
                chunk,
                chunk_size=CHUNK_SIZE
            )

            entries = list(ET.parse(chunk).getroot())

            full = select_entries(
                entries,
                metadata["site"],
                self.ids,
                expected,
                self.rules
            )

            if len(full) != metadata["download_channels"]:
                raise ValueError("Download inventory changed")

            selected = select_entries(
                full,
                metadata["site"],
                self.ids,
                targets,
                self.rules
            )

        narrowed = dict(metadata)

        narrowed["matched_ids"] = sorted(targets)
        narrowed["playlist_matches"] = len(targets)
        narrowed["download_channels"] = len(selected)

        # The original catalog fingerprint is unchanged.
        # Only the requested channel subset is narrowed.
        return narrowed
