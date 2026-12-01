"""Protect usable XMLTV schedules from incomplete refreshes."""

import os
import tempfile
import xml.etree.ElementTree as ET

from collections import defaultdict
from pathlib import Path

from scripts.epg_v2.freshness import timestamp


def read_guide(stream, now):
    root = ET.parse(stream).getroot()

    if root.tag != "tv":
        raise ValueError("Invalid XMLTV root")

    channels = {}
    programmes = defaultdict(dict)

    for elem in root.findall("channel"):
        cid = elem.get("id", "").strip()

        if cid:
            channels.setdefault(cid, elem)

    for elem in root.findall("programme"):
        cid = elem.get("channel", "").strip()
        start = timestamp(elem.get("start"))
        stop = timestamp(elem.get("stop"))
        title = elem.findtext("title", "").strip()

        if (
            cid not in channels
            or start is None
            or stop is None
            or stop <= start
            or stop <= now
            or not title
        ):
            continue

        programmes[cid].setdefault(
            start, (start, stop, elem)
        )

    return channels, programmes


def intervals(entries, now):
    merged = []

    for start, stop, _ in sorted(
        entries.values(), key=lambda p: p[0]
    ):
        start = max(start, now)

        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(
                merged[-1][1], stop
            )
        else:
            merged.append([start, stop])

    return merged


def preserves_coverage(old, new, now):
    previous = intervals(old, now)
    candidate = intervals(new, now)

    return all(
        any(
            ns <= start and ne >= stop
            for ns, ne in candidate
        )
        for start, stop in previous
    )


def protect(old_stream, new_stream, now):
    new_channels, new_programmes = read_guide(
        new_stream, now
    )

    if not any(new_programmes.values()):
        raise ValueError(
            "Candidate contains no usable programmes"
        )

    if old_stream is None:
        old_channels, old_programmes = {}, {}
    else:
        old_channels, old_programmes = read_guide(
            old_stream, now
        )

    output = ET.Element("tv")
    selected = {}

    report = {
        "updated_channels": 0,
        "preserved_channels": 0,
        "new_channels": 0,
        "programmes": 0
    }

    ids = set(old_programmes) | set(new_programmes)

    for cid in sorted(ids):
        old = old_programmes.get(cid, {})
        new = new_programmes.get(cid, {})

        if new and (
            not old
            or preserves_coverage(old, new, now)
        ):
            selected[cid] = new
            output.append(new_channels[cid])

            key = (
                "updated_channels"
                if old else "new_channels"
            )

            report[key] += 1

        elif old:
            selected[cid] = old
            output.append(old_channels[cid])
            report["preserved_channels"] += 1

    for cid in sorted(selected):
        entries = selected[cid]

        for start in sorted(entries):
            output.append(entries[start][2])
            report["programmes"] += 1

    data = ET.tostring(
        output,
        encoding="utf-8",
        xml_declaration=True
    )

    return data, report


def replace_guide(path, candidate, now):
    path = Path(path)
    candidate = Path(candidate)

    with candidate.open("rb") as new:
        if path.exists():
            with path.open("rb") as old:
                data, report = protect(old, new, now)
        else:
            data, report = protect(None, new, now)

    tmp = None

    try:
        with tempfile.NamedTemporaryFile(
            dir=path.parent,
            prefix=path.name + ".",
            suffix=".tmp",
            delete=False
        ) as f:
            tmp = Path(f.name)
            f.write(data)
            f.flush()
            os.fsync(f.fileno())

        os.replace(tmp, path)

    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)

    return report
