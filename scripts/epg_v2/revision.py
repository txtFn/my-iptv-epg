"""Cache revision independent of scheduler diagnostics."""

import ast
import hashlib

from pathlib import Path


LEGACY_CACHE_REVISION = (
    "fa96f83744794e9a686bc57a860cca090"
    "babdd673a93592729fe64fda08b11ee"
)

BASELINE_DOWNLOAD_REVISION = "8a3557f6e45b046cb8fa5038902f9dce52189876c3b4a6f642385ec66641072e"

DOWNLOAD_SYMBOLS = {
    "DownloadError",
    "build_chunk",
    "grab_command",
    "execute",
    "download_window",
    "Grabber"
}


def revision_inputs(repo, sites):
    repo = Path(repo)

    paths = [
        "package.json",
        "package-lock.json",
        "scripts/commands/epg/grab.ts",
        "scripts/epg_v2/inventory.py",
        "scripts/epg_v2/aliases.py",
        "scripts/epg_v2/chunk_pilot.py"
    ]

    paths.extend(
        f"sites/{site}/{site}.config.js"
        for site in sorted(set(sites))
    )

    return [repo / name for name in paths]


def runner_signature(repo):
    path = (
        Path(repo)
        / "scripts/epg_v2/runner.py"
    )

    tree = ast.parse(path.read_text())

    definitions = {
        node.name: node
        for node in tree.body
        if isinstance(
            node,
            (ast.FunctionDef, ast.ClassDef)
        )
        and node.name in DOWNLOAD_SYMBOLS
    }

    if set(definitions) != DOWNLOAD_SYMBOLS:
        raise ValueError(
            "Download revision inputs changed"
        )

    return "\n".join(
        ast.dump(
            definitions[name],
            include_attributes=False
        )
        for name in sorted(definitions)
    ).encode()


def download_revision(repo, sites):
    repo = Path(repo)

    digest = hashlib.sha256()

    digest.update(b"epg-download-revision-v2")
    digest.update(runner_signature(repo))

    for path in revision_inputs(repo, sites):
        digest.update(
            str(path.relative_to(repo)).encode()
        )

        digest.update(b"\0")

        digest.update(
            hashlib.sha256(
                path.read_bytes()
            ).digest()
        )

    return digest.hexdigest()


def parser_revision(repo, sites):
    revision = download_revision(repo, sites)

    # Keep the existing cache namespace for the
    # verified six-provider download implementation.
    if revision == BASELINE_DOWNLOAD_REVISION:
        return LEGACY_CACHE_REVISION

    return revision
