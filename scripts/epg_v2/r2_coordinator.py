"""Persistent rolling EPG refresh using R2."""

import hashlib

from pathlib import Path

from scripts.epg_v2.coordinator import run_cycle


def run_persistent_cycle(
    manager,
    inventory,
    ids,
    workspace,
    grab,
    validate_publication=None,
    skip_unchanged=False,
    **options
):
    workspace = Path(workspace)

    if workspace.exists() or workspace.is_symlink():
        raise ValueError("Workspace must be new")

    restored = manager.restore_latest(workspace)

    def signature():
        result = []

        for name in (
            "state.json",
            "context.json",
            "guide.xml.gz"
        ):
            with (workspace / name).open("rb") as stream:
                result.append(
                    hashlib.file_digest(
                        stream, "sha256"
                    ).hexdigest()
                )

        return tuple(result)

    before = (
        signature()
        if restored and skip_unchanged
        else None
    )

    refresh = run_cycle(
        inventory,
        ids,
        workspace,
        grab,
        **options
    )

    records = None
    reused = False

    if refresh["status"] == "published":

        if validate_publication is not None:
            validate_publication(workspace)

        if (
            before is not None
            and not refresh["refresh"]["selected"]
            and not refresh["matching_context_changed"]
            and not refresh["quarantined_units"]
            and signature() == before
        ):
            current, _ = manager.read_index()

            if current and current[0] == restored:
                records = current
                reused = True

        if records is None:
            records = manager.save(workspace)

    return {
        "restored_snapshot": restored,
        "refresh": refresh,
        "remote_saved": records is not None,
        "remote_reused": reused,
        "retained_snapshots": records
    }
