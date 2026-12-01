"""Playlist-aware EPG provider inventory."""

import hashlib
import json
import re
import xml.etree.ElementTree as ET

from collections import defaultdict
from pathlib import Path
from scripts.epg_v2.aliases import AliasMatcher, APPROVED_ALIASES


def parse_m3u(text):
    text = text.lstrip("\ufeff")

    if not text.startswith("#EXTM3U"):
        raise ValueError("Invalid M3U playlist")

    ids = {
        m.group(1).strip()
        for line in text.splitlines()
        if line.startswith("#EXTINF:")
        for m in re.finditer(
            r'\btvg-id="([^"]+)"', line
        )
        if m.group(1).strip()
    }

    if not ids:
        raise ValueError("No playlist IDs found")

    return ids


def make_matcher(ids):
    ids = set(ids)
    bases = defaultdict(set)

    for cid in ids:
        bases[cid.split("@", 1)[0]].add(cid)

    def match(cid):
        if not cid:
            return None

        if cid in ids:
            return cid

        if "@" not in cid and len(bases[cid]) == 1:
            return next(iter(bases[cid]))

        return None

    return match


def read_channels(site_dir):
    channels = []

    for path in sorted(
        Path(site_dir).glob("*.channels.xml")
    ):
        root = ET.parse(path).getroot()

        if root.tag != "channels":
            raise ValueError(
                f"Invalid channel document: {path}"
            )

        channels.extend(root.findall("channel"))

    return channels


def fingerprint(channels):
    payload = [
        {
            "attributes": dict(sorted(el.attrib.items())),
            "name": (el.text or "").strip()
        }
        for el in channels
    ]

    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":")
    ).encode("utf-8")

    return hashlib.sha256(encoded).hexdigest()


def build_inventory(sites_dir, sites, ids, chunk_size=200, aliases=APPROVED_ALIASES):
    if chunk_size <= 0:
        raise ValueError("Invalid chunk size")

    ids = set(ids)
    match = make_matcher(ids)
    alias_matcher = AliasMatcher(ids, aliases)
    inventory = {}

    for site in sorted(set(sites)):
        if not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9.-]*", site
        ):
            raise ValueError("Invalid site identifier")

        channels = read_channels(Path(sites_dir) / site)

        chunks = [
            channels[i:i + chunk_size]
            for i in range(0, len(channels), chunk_size)
        ] or [[]]

        for k, chunk in enumerate(chunks):
            matched = set()

            for el in chunk:
                cid = el.get("xmltv_id", "").strip()
                target = match(cid)

                if target is None:
                    target = alias_matcher.match_catalog(
                        site,
                        el.get('site_id', '').strip(),
                        cid
                    )

                if target:
                    matched.add(target)

            inventory[f"{site}@{k}"] = {
                "site": site,
                "chunk": k,
                "channel_count": len(chunk),
                "playlist_matches": len(matched),
                "matched_ids": sorted(matched),
                "fingerprint": fingerprint(chunk)
            }

    return inventory
