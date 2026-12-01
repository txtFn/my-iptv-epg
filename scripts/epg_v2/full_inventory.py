"""Complete playlist-filtered EPG inventory."""

import json

from collections import Counter
from pathlib import Path

from scripts.epg_v2.inventory import (
    build_inventory, read_channels
)

from scripts.epg_v2.aliases import (
    PRIORITY_CHANNEL_ALIASES
)

from scripts.epg_v2.chunk_pilot import (
    CHUNK_SIZE,
    ambiguous_targets,
    select_entries
)


def filter_site(site, catalog, units, ids, rules):
    expected = {
        cid
        for metadata in units.values()
        for cid in metadata["matched_ids"]
    }

    excluded = ambiguous_targets(
        catalog, site, ids, expected, rules
    )

    selected = {}

    for unit, original in sorted(units.items()):
        metadata = dict(original)

        targets = (
            set(metadata["matched_ids"]) - excluded
        )

        if not targets:
            continue

        start = metadata["chunk"] * CHUNK_SIZE

        entries = catalog[
            start:start + CHUNK_SIZE
        ]

        filtered = select_entries(
            entries, site, ids, targets, rules
        )

        metadata["matched_ids"] = sorted(targets)
        metadata["playlist_matches"] = len(targets)
        metadata["download_channels"] = len(filtered)

        selected[unit] = metadata

    return selected, excluded


def plan_full_inventory(repo, ids, sites, rules):
    inventory = build_inventory(
        repo / "sites",
        sites,
        ids,
        chunk_size=CHUNK_SIZE,
        aliases=rules
    )

    relevant = {
        unit: metadata
        for unit, metadata in inventory.items()
        if metadata["playlist_matches"] > 0
    }

    by_site = {}

    for unit, metadata in relevant.items():
        by_site.setdefault(
            metadata["site"], {}
        )[unit] = metadata

    selected = {}
    quarantined = {}

    for site, units in sorted(by_site.items()):
        catalog = read_channels(
            repo / "sites" / site
        )

        safe, excluded = filter_site(
            site, catalog, units, ids, rules
        )

        selected.update(safe)

        if excluded:
            quarantined[site] = sorted(excluded)

    original_targets = {
        cid
        for metadata in relevant.values()
        for cid in metadata["matched_ids"]
    }

    safe_targets = {
        cid
        for metadata in selected.values()
        for cid in metadata["matched_ids"]
    }

    provider_entries = Counter()

    for metadata in selected.values():
        provider_entries[metadata["site"]] += (
            metadata["download_channels"]
        )

    report = {
        "playlist_ids": len(ids),
        "provider_sites": len(sites),
        "all_catalog_units": len(inventory),
        "original_relevant_units": len(relevant),
        "safe_download_units": len(selected),
        "safe_provider_sites": len(provider_entries),
        "original_matched_ids": len(original_targets),
        "safe_matched_ids": len(safe_targets),
        "unmatched_or_excluded_ids": len(
            ids - safe_targets
        ),
        "identities_lost_to_quarantine": len(
            original_targets - safe_targets
        ),
        "quarantined_provider_identities": sum(
            len(values)
            for values in quarantined.values()
        ),
        "actual_download_entries": sum(
            provider_entries.values()
        ),
        "catalog_coverage_percent": round(
            100 * len(safe_targets) / len(ids), 2
        ),
        "priority_channels_available": {
            cid: cid in safe_targets
            for cid in sorted({
                rule.target_id for rule in rules
            })
        },
        "largest_providers": dict(
            provider_entries.most_common(15)
        ),
        "live_downloads_performed": 0
    }

    return selected, quarantined, report


def main():
    repo = Path(__file__).resolve().parents[2]

    ids = set(json.loads(
        (
            repo / "scripts/epg_v2/"
            "validation_playlist_ids.json"
        ).read_text()
    ))

    sites = sorted(
        path.name
        for path in (repo / "sites").iterdir()
        if path.is_dir()
        and list(path.glob("*.channels.xml"))
    )

    selected, quarantined, report = (
        plan_full_inventory(
            repo,
            ids,
            sites,
            PRIORITY_CHANNEL_ALIASES
        )
    )

    assert selected

    print("\n=== COMPLETE SAFE INVENTORY ===")
    print(json.dumps(report, indent=2))

    print("\n=== QUARANTINE BY PROVIDER ===")

    for site, excluded in quarantined.items():
        print(site, "| Excluded:", len(excluded))

    print("FULL INVENTORY PLANNING PASSED")


if __name__ == "__main__":
    main()
