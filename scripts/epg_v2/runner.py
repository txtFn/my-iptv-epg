"""Budget-controlled rolling EPG download runner."""

import datetime as dt
import os
import signal
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET

from pathlib import Path

from scripts.epg_v2.inventory import (
    read_channels,
    fingerprint
)

from scripts.epg_v2.pipeline import (
    plan,
    apply_candidate
)

from scripts.epg_v2.state import (
    record_failure,
    save_state
)


def download_window(site, now):
    """Return provider-specific days and environment overrides."""
    if site != "i.mjh.nz":
        return 3, {}

    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("Timezone-aware timestamp required")

    anchor = (
        now.astimezone(dt.timezone.utc)
        .replace(hour=0, minute=0, second=0, microsecond=0)
        - dt.timedelta(days=1)
    )

    return 4, {"CURR_DATE": anchor.isoformat()}


class DownloadError(RuntimeError):
    pass


def build_chunk(sites_dir, metadata, path,
                chunk_size=200):

    channels = read_channels(
        Path(sites_dir) / metadata["site"]
    )

    start = metadata["chunk"] * chunk_size
    chunk = channels[start:start + chunk_size]

    if fingerprint(chunk) != metadata["fingerprint"]:
        raise ValueError("Provider inventory changed")

    if not chunk:
        raise DownloadError("Empty provider chunk")

    root = ET.Element("channels")
    root.extend(chunk)

    ET.ElementTree(root).write(
        path,
        encoding="utf-8",
        xml_declaration=True
    )


def grab_command(help_text, chunk, output,
                 days=3, connections=3):

    if "--channels" not in help_text:
        raise ValueError(
            "Grabber does not advertise chunk support"
        )

    command = [
        "npm", "run", "grab", "--",
        f"--channels={Path(chunk).resolve()}",
        f"--output={Path(output).resolve()}"
    ]

    if "--days" in help_text:
        command.append(f"--days={days}")

    if "--maxConnections" in help_text:
        command.append(
            f"--maxConnections={connections}"
        )

    return command


def execute(command, cwd, timeout, env=None):
    process = subprocess.Popen(
        command,
        cwd=cwd,
        start_new_session=True,
        env=env
    )

    try:
        code = process.wait(timeout=timeout)

    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

        process.wait()
        raise

    if code != 0:
        raise DownloadError(
            f"Grabber exit code {code}"
        )


class Grabber:

    def __init__(self, repo, help_text,
                 chunk_size=200):

        self.repo = Path(repo).resolve()
        self.help_text = help_text
        self.chunk_size = chunk_size

    def __call__(self, metadata, candidate, timeout):

        chunk = candidate.with_suffix(
            ".channels.xml"
        )

        build_chunk(
            self.repo / "sites",
            metadata,
            chunk,
            self.chunk_size
        )

        days, overrides = download_window(
            metadata["site"],
            dt.datetime.now(dt.timezone.utc)
        )

        if overrides and "--days" not in self.help_text:
            raise DownloadError("Required day selection unavailable")

        env = os.environ.copy()
        env.update(overrides)

        command = grab_command(
            self.help_text,
            chunk,
            candidate,
            days=days
        )

        execute(command, self.repo, timeout, env=env)

        if (
            not candidate.is_file()
            or candidate.stat().st_size == 0
        ):
            raise DownloadError(
                "Grabber produced no XMLTV file"
            )


def run_batch(
    state,
    inventory,
    cache_dir,
    state_path,
    grab,
    budget_seconds=6000,
    first_timeout=1200,
    retry_timeout=2400,
    minimum_timeout=300,
    reserve_seconds=60,
    limit=300,
    aliases=(),
    clock=time.time,
    monotonic=time.monotonic,
    playlist_ids=None
):
    if playlist_ids is not None:
        playlist_ids = set(playlist_ids)

    deadline = monotonic() + budget_seconds

    from scripts.epg_v2.channel_retry import (
        bootstrap_observations,
        cached_report,
        record_observations,
        select_targets
    )

    from scripts.epg_v2.pipeline import (
        reconcile, guide_path
    )

    from scripts.epg_v2.scheduler import select_units

    channel_aware = any(
        item.get("channel_retry_enabled")
        for item in inventory.values()
    )

    if channel_aware:
        now = int(clock())

        reset = reconcile(
            state, inventory, cache_dir, now
        )

        for unit, metadata in inventory.items():
            if not metadata.get("channel_retry_enabled"):
                continue

            path = guide_path(
                cache_dir, unit, metadata
            )

            bootstrap_observations(
                state["units"][unit],
                metadata,
                cached_report(path, now),
                now,
                aliases,
                playlist_ids
            )

        selection = {
            "selected": select_units(
                inventory, state["units"], now, limit
            ),
            "reset_units": reset
        }

    else:
        selection = plan(
            state,
            inventory,
            cache_dir,
            int(clock()),
            limit
        )

    def note_failure(unit, reason, targets):
        now = int(clock())
        metadata = inventory[unit]

        if targets is not None:
            path = guide_path(
                cache_dir, unit, metadata
            )

            record_observations(
                state["units"][unit],
                metadata,
                {"channels": {}},
                cached_report(path, now),
                now,
                aliases,
                playlist_ids,
                attempted_ids=targets
            )

        record_failure(state, unit, now, reason)

    save_state(state_path, state)

    results = []
    deferred = []

    for index, unit in enumerate(
        selection["selected"]
    ):
        remaining = (
            int(deadline - monotonic())
            - reserve_seconds
        )

        entry = state["units"][unit]

        requested = (
            retry_timeout
            if entry["failures"]
            else first_timeout
        )

        timeout = min(requested, remaining)

        if timeout < minimum_timeout:
            deferred.extend(
                selection["selected"][index:]
            )
            break

        capped = timeout < requested

        metadata = inventory[unit]
        targets = None

        if metadata.get("channel_retry_enabled"):
            targets = select_targets(
                entry, metadata, int(clock())
            )

            if not targets:
                continue

        with tempfile.TemporaryDirectory() as temp:
            candidate = Path(temp) / "candidate.xml"

            try:
                grab(
                    metadata,
                    candidate,
                    timeout,
                    **(
                        {"targets": targets}
                        if targets is not None
                        else {}
                    )
                )

                if (
                    not candidate.is_file()
                    or candidate.stat().st_size == 0
                ):
                    raise DownloadError(
                        "Missing candidate"
                    )

            except subprocess.TimeoutExpired:
                if capped:
                    deferred.extend(
                        selection["selected"][index:]
                    )
                    break

                note_failure(
                    unit, "Download timeout", targets
                )

                save_state(state_path, state)

                results.append({
                    "unit": unit,
                    "status": "timeout"
                })

                continue

            except DownloadError as exc:
                note_failure(
                    unit, str(exc), targets
                )

                save_state(state_path, state)

                results.append({
                    "unit": unit,
                    "status": "failed"
                })

                continue

            result = apply_candidate(
                state,
                inventory,
                unit,
                cache_dir,
                candidate,
                int(clock()),
                state_path,
                aliases,
                playlist_ids=playlist_ids,
                **(
                    {"attempted_ids": targets}
                    if targets is not None
                    else {}
                )
            )

            item = {
                "unit": unit,
                "status": result["status"]
            }

            if targets is not None:
                observations = entry["channel_refresh"]

                observed = sum(
                    observations[cid]["misses"] == 0
                    for cid in targets
                )

                item["attempted_target_count"] = len(targets)
                item["observed_target_count"] = observed

                if result["status"] == "rejected":
                    outcome = "rejected"
                elif observed == len(targets):
                    outcome = "all_requested_current"
                elif observed:
                    outcome = "productive_partial"
                else:
                    outcome = "no_current_targets"

                item["download_outcome"] = outcome

            if (
                inventory[unit].get("report_details")
                and "missing_ids" in result
            ):
                expected = set(
                    inventory[unit]["matched_ids"]
                )

                missing = set(result["missing_ids"])

                item["expected_channels"] = len(expected)

                item["current_matched_channels"] = len(
                    expected - missing
                )

                item["missing_ids"] = sorted(missing)

                item["preserved_channels"] = (
                    result["protection"]["preserved_channels"]
                )

            results.append(item)

    return {
        "selected": selection["selected"],
        "reset_units": selection["reset_units"],
        "results": results,
        "deferred": deferred
    }
