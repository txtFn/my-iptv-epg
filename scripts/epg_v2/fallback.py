"""Isolated legacy fallback publication."""

import hashlib
import tempfile
import xml.etree.ElementTree as ET

from collections import Counter
from pathlib import Path

from scripts.epg_v2.freshness import analyze
from scripts.epg_v2.inventory import make_matcher
from scripts.epg_v2.aliases import AliasMatcher
from scripts.epg_v2.pipeline import guide_path
from scripts.epg_v2.protection import read_guide
from scripts.epg_v2.publisher import publish, GuideTooLarge


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(
            stream, "sha256"
        ).hexdigest()


def publish_with_fallback(
    inventory,
    live_cache,
    fallback_cache,
    provenance,
    ids,
    output,
    now,
    horizons=(48, 24, 12, 6),
    aliases=()
):
    ids = set(ids)
    match = make_matcher(ids)
    alias_matcher = AliasMatcher(ids, aliases)

    stats = Counter()
    live_current = set()

    with tempfile.TemporaryDirectory(
        prefix="epg-v2-combined-"
    ) as temp:

        staging = Path(temp)
        combined = {}

        for unit, metadata in sorted(
            inventory.items()
        ):
            source = guide_path(
                live_cache, unit, metadata
            )

            if not source.is_file():
                continue

            with source.open("rb") as stream:
                report = analyze(stream, now)

            for cid, info in report["channels"].items():
                target = (
                    match(cid)
                    or alias_matcher.match_emitted(
                        metadata["site"], cid
                    )
                )

                if (
                    target
                    and info["declared"]
                    and info["has_current_schedule"]
                ):
                    live_current.add(target)

            key = "0-live:" + unit

            destination = guide_path(
                staging, key, metadata
            )

            destination.symlink_to(source.resolve())
            combined[key] = metadata

            stats["live_files"] += 1

        for unit, record in sorted(
            provenance.items()
        ):
            metadata = inventory.get(unit)

            if metadata is None:
                stats["obsolete_units"] += 1
                continue

            if metadata["site"] == "tvinsider.com":
                stats["legacy_timezone_unverified"] += 1
                continue

            expected_name = (
                f'{metadata["site"]}'
                f'__{metadata["chunk"]}.xml'
            )

            if (
                record.get("identity_status")
                    != "provisional"
                or record.get("successful_v2_refresh")
                    is not False
                or record.get("source")
                    != expected_name
            ):
                stats["invalid_provenance"] += 1
                continue

            source = guide_path(
                fallback_cache, unit, metadata
            )

            if not source.is_file():
                stats["missing_fallback"] += 1
                continue

            try:
                if digest(source) != record.get("sha256"):
                    stats["checksum_mismatch"] += 1
                    continue

                with source.open("rb") as stream:
                    channels, programmes = read_guide(
                        stream, now
                    )

            except (OSError, ET.ParseError, ValueError):
                stats["invalid_fallback"] += 1
                continue

            root = ET.Element("tv")
            retained = []

            for cid, entries in sorted(
                programmes.items()
            ):
                target = match(cid)

                if not target or not entries:
                    continue

                if target in live_current:
                    stats["live_priority_channels"] += 1
                    continue

                root.append(channels[cid])

                retained.extend(
                    elem
                    for _, _, elem in sorted(
                        entries.values(),
                        key=lambda p: p[0]
                    )
                )

            if not retained:
                stats["unused_fallback"] += 1
                continue

            root.extend(retained)

            key = "1-legacy:" + unit

            destination = guide_path(
                staging, key, metadata
            )

            ET.ElementTree(root).write(
                destination,
                encoding="utf-8",
                xml_declaration=True
            )

            combined[key] = metadata
            stats["fallback_files"] += 1

        for hours in horizons:
            try:
                report = publish(
                    combined,
                    staging,
                    ids,
                    output,
                    now,
                    hours=hours,
                    aliases=aliases
                )

                return {
                    "publication": report,
                    "fallback": dict(stats),
                    "live_current_channels":
                        len(live_current)
                }

            except GuideTooLarge:
                continue

        raise GuideTooLarge(
            "All publication horizons exceeded size limit"
        )
