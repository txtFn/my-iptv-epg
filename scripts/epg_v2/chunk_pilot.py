"""Playlist-filtered production-sized catalog chunks."""

import datetime as dt
import os
import tempfile
import xml.etree.ElementTree as ET

from pathlib import Path

from scripts.epg_v2.aliases import AliasMatcher
from scripts.epg_v2.inventory import (
    build_inventory, read_channels, make_matcher
)
from scripts.epg_v2.runner import (
    build_chunk, grab_command, execute,
    download_window, DownloadError
)


CHUNK_SIZE = 200
MAX_ENTRIES = 300


def select_entries(entries, site, ids, expected, rules):
    match = make_matcher(ids)
    aliases = AliasMatcher(ids, rules)

    expected = set(expected)
    selected = {}

    for entry in entries:
        source = entry.get("xmltv_id") or ""
        site_id = entry.get("site_id") or ""

        target = match(source)

        if target is None:
            target = aliases.match_catalog(
                site, site_id, source
            )

        if target not in expected:
            continue

        emitted = source or site_id

        actual = match(emitted)

        if actual is None:
            actual = aliases.match_emitted(
                site, emitted
            )

        if actual != target:
            raise ValueError(
                f"Emitted identity conflict: {emitted}"
            )

        previous = selected.get(emitted)

        if previous is not None:
            old_entry, old_target = previous

            if (
                old_target != target
                or old_entry.get("site_id") != site_id
            ):
                raise ValueError(
                    f"Ambiguous catalog entry: {emitted}"
                )

            if old_entry.get("lang") == "en":
                continue

            if entry.get("lang") != "en":
                continue

        selected[emitted] = (entry, target)

    matched = {
        target for _, target in selected.values()
    }

    if matched != expected:
        raise ValueError(
            "Chunk filtering lost expected identities: "
            + str(sorted(expected - matched))
        )

    return [
        entry for entry, _ in selected.values()
    ]


def catalog_target(entry, site, match, aliases):
    source = entry.get("xmltv_id") or ""
    site_id = entry.get("site_id") or ""

    target = match(source)

    if target is None:
        target = aliases.match_catalog(
            site, site_id, source
        )

    return target


def ambiguous_targets(entries, site, ids, expected, rules):
    match = make_matcher(ids)
    aliases = AliasMatcher(ids, rules)

    expected = set(expected)
    seen = {}
    excluded = set()

    for entry in entries:
        source = entry.get("xmltv_id") or ""
        site_id = entry.get("site_id") or ""
        emitted = source or site_id

        target = catalog_target(
            entry, site, match, aliases
        )

        if target not in expected:
            continue

        actual = match(emitted)

        if actual is None:
            actual = aliases.match_emitted(
                site, emitted
            )

        if actual != target:
            excluded.add(target)
            continue

        previous = seen.get(emitted)

        if previous is not None:
            old_id, old_target = previous

            if old_id != site_id or old_target != target:
                excluded.update({target, old_target})

        seen[emitted] = (site_id, target)

    return excluded


def choose_groups(groups, priority, anchors, limit):
    ordered = sorted(
        groups,
        key=lambda row: (
            row[1] not in priority,
            row[1] not in anchors.get(row[0], set()),
            row[0],
            row[1]
        )
    )

    chosen = []
    remaining = limit

    for unit, target, entries in ordered:
        if len(entries) <= remaining:
            chosen.append((unit, target, entries))
            remaining -= len(entries)

    return chosen


def chunk_plan(repo, ids, anchors, rules):
    sites = sorted({
        metadata["site"]
        for metadata in anchors.values()
    })

    inventory = build_inventory(
        repo / "sites",
        sites,
        ids,
        chunk_size=CHUNK_SIZE,
        aliases=rules
    )

    requested = {}

    for metadata in anchors.values():
        unit = (
            f'{metadata["site"]}@'
            f'{metadata["chunk"] // CHUNK_SIZE}'
        )

        requested.setdefault(unit, set()).update(
            metadata["matched_ids"]
        )

    catalogs = {
        site: read_channels(repo / "sites" / site)
        for site in sites
    }

    excluded = {}

    print("\n=== PROVIDER IDENTITY AUDIT ===")

    for site in sites:
        expected = {
            cid
            for unit in requested
            if inventory[unit]["site"] == site
            for cid in inventory[unit]["matched_ids"]
        }

        excluded[site] = ambiguous_targets(
            catalogs[site],
            site,
            ids,
            expected,
            rules
        )

        for cid in sorted(excluded[site]):
            print("QUARANTINED:", site, cid)

    match = make_matcher(ids)
    aliases = AliasMatcher(ids, rules)

    groups = []
    total_entries = 0

    for unit in sorted(requested):
        metadata = inventory[unit]
        site = metadata["site"]

        start = metadata["chunk"] * CHUNK_SIZE

        entries = catalogs[site][start:start + CHUNK_SIZE]

        expected = (
            set(metadata["matched_ids"])
            - excluded[site]
        )

        filtered = select_entries(
            entries, site, ids, expected, rules
        )

        grouped = {}

        for entry in filtered:
            target = catalog_target(
                entry, site, match, aliases
            )

            grouped.setdefault(target, []).append(entry)

        for target, candidates in grouped.items():
            groups.append((unit, target, candidates))

        total_entries += len(entries)

    priority = {
        rule.target_id
        for rule in rules
    }

    chosen = choose_groups(
        groups,
        priority,
        requested,
        MAX_ENTRIES
    )

    selected = {}

    for unit, target, entries in chosen:
        if unit not in selected:
            metadata = dict(inventory[unit])
            metadata["matched_ids"] = []
            metadata["download_channels"] = 0
            selected[unit] = metadata

        metadata = selected[unit]

        metadata["matched_ids"].append(target)
        metadata["download_channels"] += len(entries)

    print("\n=== SAFE PRODUCTION CHUNK PLAN ===")

    for unit, metadata in sorted(selected.items()):
        metadata["matched_ids"].sort()

        metadata["playlist_matches"] = len(
            metadata["matched_ids"]
        )

        print(
            unit,
            "| Download entries:",
            metadata["download_channels"],
            "| Matched IDs:",
            len(metadata["matched_ids"])
        )

    targets = {
        cid
        for metadata in selected.values()
        for cid in metadata["matched_ids"]
    }

    total_downloads = sum(
        metadata["download_channels"]
        for metadata in selected.values()
    )

    assert priority.issubset(targets), (
        "Priority channel mapping unavailable"
    )

    assert 0 < total_downloads <= MAX_ENTRIES

    print("Selected production chunks:", len(selected))
    print("Original catalog entries:", total_entries)
    print("Actual download entries:", total_downloads)
    print("Distinct target channels:", len(targets))

    print("Ambiguous provider identities:", sum(
        len(values)
        for values in excluded.values()
    ))

    print("Eligible entries before budget:", sum(
        len(entries)
        for _, _, entries in groups
    ))

    print("SAFE PRODUCTION CHUNK PLAN PASSED")

    return selected


def filtered_download_options(
    site, help_text, now, environ=None
):
    days, overrides = download_window(site, now)

    if overrides and "--days" not in help_text:
        raise DownloadError(
            "Provider requires explicit download window"
        )

    env = dict(
        os.environ if environ is None else environ
    )

    # Never inherit an accidental historical date.
    env.pop("CURR_DATE", None)
    env.update(overrides)

    return days, env


class FilteredGrabber:

    def __init__(self, repo, help_text, ids, rules):
        self.repo = Path(repo)
        self.help_text = help_text
        self.ids = set(ids)
        self.rules = tuple(rules)

    def __call__(self, metadata, candidate, timeout):
        with tempfile.TemporaryDirectory() as temporary:
            chunk = Path(temporary) / "channels.xml"

            # Verify the original catalog fingerprint first.
            build_chunk(
                self.repo / "sites",
                metadata,
                chunk,
                chunk_size=CHUNK_SIZE
            )

            root = ET.parse(chunk).getroot()

            selected = select_entries(
                list(root),
                metadata["site"],
                self.ids,
                metadata["matched_ids"],
                self.rules
            )

            if len(selected) != metadata["download_channels"]:
                raise ValueError(
                    "Download inventory changed"
                )

            filtered = ET.Element("channels")
            filtered.extend(selected)

            ET.ElementTree(filtered).write(
                chunk,
                encoding="utf-8",
                xml_declaration=True
            )

            days, env = filtered_download_options(
                metadata["site"],
                self.help_text,
                dt.datetime.now(dt.timezone.utc)
            )

            command = grab_command(
                self.help_text,
                chunk,
                candidate,
                days=days,
                connections=3
            )

            execute(
                command,
                self.repo,
                timeout,
                env=env
            )
