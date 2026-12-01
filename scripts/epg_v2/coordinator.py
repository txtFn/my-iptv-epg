"""Single-writer rolling EPG refresh coordinator."""

import argparse
import fcntl
import hashlib
import json
import os
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET

from pathlib import Path

from scripts.epg_v2.aliases import PRIORITY_CHANNEL_ALIASES
from scripts.epg_v2.inventory import build_inventory, parse_m3u
from scripts.epg_v2.runner import Grabber, run_batch
from scripts.epg_v2.state import new_state, load_state, save_state
from scripts.epg_v2.fallback import publish_with_fallback
from scripts.epg_v2.publisher import GuideTooLarge
from scripts.epg_v2.freshness import analyze
from scripts.epg_v2.pipeline import guide_path


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    temp = None

    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            delete=False
        ) as stream:
            temp = Path(stream.name)

            json.dump(value, stream, indent=2, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())

        os.replace(temp, path)

    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def matching_context(ids, aliases):
    payload = {
        "playlist_ids": sorted(ids),
        "aliases": sorted(
            (r.site, r.site_id, r.source_id, r.target_id)
            for r in aliases
        )
    }

    return hashlib.sha256(
        json.dumps(payload, sort_keys=True).encode()
    ).hexdigest()



def parser_revision(repo, sites):
    """Identify changes to provider parsing inputs."""
    digest = hashlib.sha256()

    paths = [
        repo / "package-lock.json",
        repo / "scripts/epg_v2/runner.py"
    ]

    for site in sorted(set(sites)):
        paths.append(
            repo / "sites" / site / f"{site}.config.js"
        )

    for path in paths:
        digest.update(
            str(path.relative_to(repo)).encode()
        )
        digest.update(b"\\0")
        digest.update(
            hashlib.sha256(path.read_bytes()).digest()
        )

    return digest.hexdigest()


def quarantine_invalid_caches(
    inventory, cache, workspace, now, state, state_path
):
    """Isolate malformed guides and make them due again."""
    quarantined = []

    for unit, metadata in sorted(inventory.items()):
        source = guide_path(cache, unit, metadata)

        if not source.is_file():
            continue

        try:
            with source.open("rb") as stream:
                analyze(stream, now)

        except (ValueError, ET.ParseError):
            destination_root = workspace / "quarantine"
            destination_root.mkdir(exist_ok=True)

            folder = Path(tempfile.mkdtemp(
                prefix="invalid-guide-",
                dir=destination_root
            ))

            os.replace(source, folder / source.name)

            state["units"].pop(unit, None)
            quarantined.append(unit)

    if quarantined:
        save_state(state_path, state)

    return quarantined


def run_cycle(
    inventory,
    ids,
    workspace,
    grab,
    aliases=(),
    fallback_trial=None,
    budget_seconds=600,
    limit=300,
    clock=time.time,
    cache_revision=None
):
    ids = set(ids)
    aliases = tuple(aliases)
    workspace = Path(workspace).resolve()

    inventory = {
        unit: metadata
        for unit, metadata in inventory.items()
        if metadata["playlist_matches"] > 0
    }

    if not ids or not inventory:
        raise ValueError("No relevant playlist inventory")

    if budget_seconds < 30 or limit < 1:
        raise ValueError("Invalid refresh limits")

    workspace.mkdir(parents=True, exist_ok=True)

    with (workspace / "refresh.lock").open("a+") as lock:

        try:
            fcntl.flock(
                lock,
                fcntl.LOCK_EX | fcntl.LOCK_NB
            )
        except BlockingIOError as exc:
            raise RuntimeError(
                "Another refresh is already running"
            ) from exc

        cache = workspace / "guides"
        if cache_revision is not None:
            revision_key = hashlib.sha256(
                cache_revision.encode()
            ).hexdigest()
            cache = (
                workspace / "cache-revisions"
                / revision_key
            )
        state_path = workspace / "state.json"
        context_path = workspace / "context.json"
        output = workspace / "guide.xml.gz"

        cache.mkdir(parents=True, exist_ok=True)

        context = matching_context(ids, aliases)
        if cache_revision is not None:
            context = hashlib.sha256(
                f"{context}:{cache_revision}".encode()
            ).hexdigest()

        previous = None

        if context_path.exists():
            previous = json.loads(
                context_path.read_text()
            )["matching_context"]

        state = load_state(state_path)
        context_changed = previous != context

        if context_changed:
            # Reconsider all scheduling decisions.
            # Existing raw guides remain available.
            state = new_state()
            save_state(state_path, state)

            atomic_json(
                context_path,
                {"matching_context": context}
            )

        provenance = {}
        fallback_cache = workspace / "legacy-fallback"

        if fallback_trial is not None:
            fallback_trial = Path(fallback_trial)

            fallback_cache = (
                fallback_trial / "legacy-fallback"
            )

            provenance = json.loads(
                (fallback_trial / "provenance.json")
                .read_text()
            )

        refresh = run_batch(
            state,
            inventory,
            cache,
            state_path,
            grab,
            budget_seconds=budget_seconds,
            first_timeout=120,
            retry_timeout=240,
            minimum_timeout=10,
            reserve_seconds=15,
            limit=limit,
            aliases=aliases,
            clock=clock,
            playlist_ids=ids
        )

        publication = None
        publication_error = None
        quarantined = []

        try:
            publication = publish_with_fallback(
                inventory,
                cache,
                fallback_cache,
                provenance,
                ids,
                output,
                int(clock()),
                aliases=aliases
            )

            status = "published"

        except (
            GuideTooLarge,
            ET.ParseError,
            ValueError,
            OSError
        ) as exc:

            publication_error = str(exc)

            quarantined = quarantine_invalid_caches(
                inventory, cache, workspace,
                int(clock()), state, state_path
            )

            status = (
                "previous_guide_retained"
                if output.is_file()
                else "publication_unavailable"
            )

        report = {
            "status": status,
            "playlist_ids": len(ids),
            "relevant_units": len(inventory),
            "matching_context_changed": context_changed,
            "refresh": refresh,
            "publication": publication,
            "publication_error": publication_error,
            "quarantined_units": quarantined,
            "cache_revision": cache_revision
        }

        atomic_json(
            workspace / "refresh-report.json",
            report
        )

        return report


def main():
    parser = argparse.ArgumentParser(
        description="Isolated rolling EPG refresh"
    )

    parser.add_argument(
        "--playlist", type=Path, required=True
    )

    parser.add_argument(
        "--workspace", type=Path, required=True
    )

    parser.add_argument(
        "--site", action="append", required=True
    )

    parser.add_argument(
        "--chunk-size", type=int, default=200
    )

    parser.add_argument(
        "--budget-seconds", type=int, default=600
    )

    parser.add_argument(
        "--limit", type=int, default=300
    )

    parser.add_argument(
        "--fallback-trial", type=Path
    )

    parser.add_argument(
        "--enable-priority-aliases",
        action="store_true"
    )

    args = parser.parse_args()

    if not 1 <= args.chunk_size <= 200:
        parser.error("Chunk size must be 1–200")

    repo = Path(__file__).resolve().parents[2]

    ids = parse_m3u(
        args.playlist.read_text(
            encoding="utf-8-sig"
        )
    )

    aliases = (
        PRIORITY_CHANNEL_ALIASES
        if args.enable_priority_aliases
        else ()
    )

    inventory = build_inventory(
        repo / "sites",
        sorted(set(args.site)),
        ids,
        chunk_size=args.chunk_size,
        aliases=aliases
    )

    help_result = subprocess.run(
        ["npm", "run", "grab", "--", "--help"],
        cwd=repo,
        capture_output=True,
        text=True,
        timeout=60,
        check=True
    )

    grab = Grabber(
        repo,
        help_result.stdout + help_result.stderr,
        chunk_size=args.chunk_size
    )

    report = run_cycle(
        inventory,
        ids,
        args.workspace,
        grab,
        aliases=aliases,
        fallback_trial=args.fallback_trial,
        budget_seconds=args.budget_seconds,
        limit=args.limit,
        cache_revision=parser_revision(repo, args.site)
    )

    print(json.dumps(report, indent=2))

    return 0 if report["status"] == "published" else 2


if __name__ == "__main__":
    raise SystemExit(main())
