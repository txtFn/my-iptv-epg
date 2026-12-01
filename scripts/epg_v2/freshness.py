"""Streaming XMLTV programme freshness analysis."""

import datetime as dt
import re
import xml.etree.ElementTree as ET
from collections import defaultdict


def timestamp(value):
    if not value:
        return None

    match = re.fullmatch(
        r"(\d{14})(?:\s+([+-]\d{4}|Z|UTC|GMT))?",
        value.strip()
    )

    if not match:
        return None

    zone = match.group(2) or "+0000"

    if zone in ("Z", "UTC", "GMT"):
        zone = "+0000"

    try:
        return int(dt.datetime.strptime(
            match.group(1) + zone,
            "%Y%m%d%H%M%S%z"
        ).timestamp())
    except ValueError:
        return None


def continuous_coverage(intervals, now):
    """Find uninterrupted schedule coverage from now."""

    end = now

    for start, stop in sorted(intervals):
        if stop <= end:
            continue

        if start > end:
            break

        end = stop

    return end


def analyze(stream, now, expected_ids=()):
    channels = set()
    expected = set(expected_ids)
    intervals = defaultdict(set)

    total = 0
    invalid = 0
    expired = 0
    duplicates = 0

    context = ET.iterparse(
        stream, events=("start", "end")
    )

    _, root = next(context)

    if root.tag != "tv":
        raise ValueError("Not an XMLTV document")

    depth = 1

    for event, elem in context:
        if event == "start":
            depth += 1
            continue

        if depth == 2:
            if elem.tag == "channel":
                cid = elem.get("id", "").strip()

                if cid:
                    channels.add(cid)

            elif elem.tag == "programme":
                total += 1

                cid = elem.get("channel", "").strip()
                start = timestamp(elem.get("start"))
                stop = timestamp(elem.get("stop"))
                title = elem.findtext("title", "").strip()

                if (
                    not cid
                    or start is None
                    or stop is None
                    or stop <= start
                    or not title
                ):
                    invalid += 1

                elif stop <= now:
                    expired += 1

                elif (start, stop) in intervals[cid]:
                    duplicates += 1

                else:
                    intervals[cid].add((start, stop))

            root.remove(elem)

        depth -= 1

    result = {}

    for cid in sorted(channels | expected):
        entries = intervals.get(cid, set())

        coverage = continuous_coverage(
            entries, now
        )

        result[cid] = {
            "declared": cid in channels,
            "usable_programmes": len(entries),
            "currently_airing": sum(
                start <= now < stop
                for start, stop in entries
            ),
            "coverage_until": coverage,
            "latest_stop": max(
                (stop for _, stop in entries),
                default=None
            ),
            "has_current_schedule": coverage > now
        }

    return {
        "total_programmes": total,
        "invalid_programmes": invalid,
        "expired_programmes": expired,
        "duplicate_programmes": duplicates,
        "orphan_programmes": sum(
            len(entries)
            for cid, entries in intervals.items()
            if cid not in channels
        ),
        "declared_channels": len(channels),
        "channels": result
    }
