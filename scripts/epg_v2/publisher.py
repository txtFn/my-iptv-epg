"""Compact, deterministic XMLTV publication."""

import gzip
import os
import sqlite3
import tempfile
import xml.etree.ElementTree as ET

from contextlib import closing
from pathlib import Path

from scripts.epg_v2.aliases import AliasMatcher
from scripts.epg_v2.freshness import continuous_coverage
from scripts.epg_v2.inventory import make_matcher
from scripts.epg_v2.pipeline import guide_path
from scripts.epg_v2.protection import read_guide


MAX_BYTES = 32 * 1024**2

ALLOWED_TAGS = {
    "title", "sub-title", "category",
    "episode-num", "rating", "previously-shown",
    "new", "live"
}


class GuideTooLarge(ValueError):
    pass


def resolve_channel(cid, site, ids, match, aliases):
    if cid in ids:
        return cid, 3

    target = match(cid)

    if target:
        return target, 2

    target = aliases.match_emitted(site, cid)

    if target:
        return target, 1

    return None


def compact_programme(elem, cid):
    elem = ET.fromstring(ET.tostring(elem))
    elem.set("channel", cid)

    for child in list(elem):
        if child.tag not in ALLOWED_TAGS:
            elem.remove(child)

    return ET.tostring(elem, encoding="utf-8")


def publish(
    inventory,
    cache_dir,
    ids,
    output,
    now,
    hours=48,
    max_bytes=MAX_BYTES,
    aliases=()
):
    if hours <= 0 or max_bytes <= 0:
        raise ValueError("Invalid publication limits")

    ids = set(ids)

    if not ids:
        raise ValueError("Empty playlist inventory")

    match = make_matcher(ids)
    alias_matcher = AliasMatcher(ids, aliases)

    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)

    horizon = now + hours * 3600
    tmp = None
    cache_count = 0
    size = 0
    programme_count = 0

    with tempfile.TemporaryDirectory() as temp:
        with closing(sqlite3.connect(
            Path(temp) / "publication.sqlite"
        )) as db:

            db.execute("""
                CREATE TABLE selected (
                    cid TEXT PRIMARY KEY,
                    current INTEGER,
                    rank INTEGER,
                    coverage INTEGER,
                    latest INTEGER,
                    count INTEGER,
                    channel BLOB,
                    programmes BLOB
                )
            """)

            for unit, metadata in sorted(
                inventory.items()
            ):
                path = guide_path(
                    cache_dir, unit, metadata
                )

                if not path.is_file():
                    continue

                with path.open("rb") as stream:
                    channels, programmes = read_guide(
                        stream, now
                    )

                cache_count += 1

                for source_id, entries in sorted(
                    programmes.items()
                ):
                    resolved = resolve_channel(
                        source_id,
                        metadata["site"],
                        ids,
                        match,
                        alias_matcher
                    )

                    if not resolved:
                        continue

                    cid, rank = resolved

                    eligible = [
                        p for p in entries.values()
                        if p[0] < horizon
                    ]

                    if not eligible:
                        continue

                    coverage = continuous_coverage(
                        [(p[0], p[1]) for p in eligible],
                        now
                    )

                    latest = max(
                        p[1] for p in eligible
                    )

                    score = (
                        int(coverage > now),
                        rank,
                        coverage,
                        latest,
                        len(eligible)
                    )

                    previous = db.execute("""
                        SELECT current, rank, coverage,
                               latest, count
                        FROM selected WHERE cid=?
                    """, (cid,)).fetchone()

                    if previous and previous >= score:
                        continue

                    channel = ET.fromstring(
                        ET.tostring(channels[source_id])
                    )

                    channel.set("id", cid)

                    body = b"\n".join(
                        compact_programme(elem, cid)
                        for _, _, elem in sorted(
                            eligible,
                            key=lambda p: p[0]
                        )
                    )

                    db.execute("""
                        INSERT OR REPLACE INTO selected
                        VALUES (?,?,?,?,?,?,?,?)
                    """, (
                        cid,
                        *score,
                        ET.tostring(
                            channel, encoding="utf-8"
                        ),
                        body
                    ))

                db.commit()

            channel_count = db.execute(
                "SELECT COUNT(*) FROM selected"
            ).fetchone()[0]

            if not channel_count:
                raise ValueError(
                    "No usable matching schedules"
                )

            try:
                with tempfile.NamedTemporaryFile(
                    dir=output.parent,
                    prefix=output.name + ".",
                    suffix=".tmp",
                    delete=False
                ) as raw:

                    tmp = Path(raw.name)

                    with gzip.GzipFile(
                        filename="",
                        fileobj=raw,
                        mode="wb",
                        compresslevel=6,
                        mtime=0
                    ) as gz:

                        def emit(data):
                            nonlocal size

                            size += len(data)

                            if size > max_bytes:
                                raise GuideTooLarge(
                                    "Guide exceeds size limit"
                                )

                            gz.write(data)

                        emit(
                            b'<?xml version="1.0" '
                            b'encoding="UTF-8"?>\n<tv>\n'
                        )

                        for (xml,) in db.execute("""
                            SELECT channel FROM selected
                            ORDER BY cid
                        """):
                            emit(xml + b"\n")

                        for body, count in db.execute("""
                            SELECT programmes, count
                            FROM selected ORDER BY cid
                        """):
                            emit(body + b"\n")
                            programme_count += count

                        emit(b"</tv>\n")

                    raw.flush()
                    os.fsync(raw.fileno())

                os.replace(tmp, output)

            finally:
                if tmp is not None:
                    tmp.unlink(missing_ok=True)

            current_channels = db.execute("""
                SELECT COUNT(*) FROM selected
                WHERE current=1
            """).fetchone()[0]

    return {
        "cache_files": cache_count,
        "playlist_ids": len(ids),
        "published_channels": channel_count,
        "current_channels": current_channels,
        "programmes": programme_count,
        "guide_hours": hours,
        "xml_bytes": size,
        "gzip_bytes": output.stat().st_size
    }
