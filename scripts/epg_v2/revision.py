"""Cache revision independent of scheduler diagnostics."""

import ast
import hashlib

from pathlib import Path


LEGACY_CACHE_REVISION = "258fb3dd5080e840996f5e0a364e1ec6bd5dadf90453f711344ede0983041bfd"

BASELINE_DOWNLOAD_REVISION = "68daed347d111e6f8c140298c5dc5c378d592fdf47d993bc21454e5b6c2154dc"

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

    source = path.read_text()
    tree = ast.parse(source)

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
        ast.get_source_segment(
            source, definitions[name]
        )
        for name in sorted(definitions)
    ).encode()


def download_revision(repo, sites):
    repo = Path(repo)

    digest = hashlib.sha256()

    digest.update(b"epg-download-revision-v3")
    digest.update(runner_signature(repo))

    for path in revision_inputs(repo, sites):
        digest.update(
            str(path.relative_to(repo)).encode()
        )

        digest.update(b"\0")

        digest.update(
            hashlib.sha256(
                path.read_bytes().replace(b"\r\n", b"\n")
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
