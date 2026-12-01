"""Persistent rolling EPG refresh using R2."""

from pathlib import Path

from scripts.epg_v2.coordinator import run_cycle


def run_persistent_cycle(
    manager,
    inventory,
    ids,
    workspace,
    grab,
    **options
):
    workspace = Path(workspace)

    if workspace.exists() or workspace.is_symlink():
        raise ValueError("Workspace must be new")

    restored = manager.restore_latest(workspace)

    refresh = run_cycle(
        inventory,
        ids,
        workspace,
        grab,
        **options
    )

    records = None

    if refresh["status"] == "published":
        records = manager.save(workspace)

    return {
        "restored_snapshot": restored,
        "refresh": refresh,
        "remote_saved": records is not None,
        "retained_snapshots": records
    }
