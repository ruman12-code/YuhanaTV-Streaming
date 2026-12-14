#!/usr/bin/env python3
"""Raise an alarm when the Bangladesh screen collapses or a host fails en masse.

    python3 scripts/audit_bd_health.py            # report; writes data/status/bd-health.json
    python3 scripts/audit_bd_health.py --alarm-file alarm.md

Why this exists: between 2 November and 14 December the Bangladesh screen went
from 51 tiles to 12 while every pipeline run was green. Two mass events caused
it - ffmpeg began refusing jagobd/ncare's "*.png" segments, and aynaott rotated
the keys in its stream URLs - and both looked, channel by channel, like
ordinary failures. Seen together they are unmistakable, so this looks at them
together:

  * collapse: the tile count is below `drop_ratio` of its best in the last
    `window_days` (history kept in data/status/bd-health.json);
  * mass failure: `min_group` or more Bangladeshi records on one host failing
    with the same reason - the signature of an instrument fault or a provider
    change, not of channels dying one by one.

It never fails the run (a broken alarm must not stop a deploy); when either
condition holds it writes a Markdown report to --alarm-file for the workflow to
post as a GitHub issue.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

REPO = Path(__file__).resolve().parent.parent
PLAYLIST = REPO / "playlists" / "live" / "bangladesh.m3u"
REGISTRY = REPO / "data" / "channels" / "bangladesh.json"
HISTORY = REPO / "data" / "status" / "bd-health.json"


def tile_count(path: Path = PLAYLIST) -> int:
    if not path.exists():
        return 0
    return sum(1 for line in path.read_text(encoding="utf-8").splitlines()
               if line.startswith("#EXTINF") and 'type="playlist"' not in line)


def _reason_key(reason: str) -> str:
    # Session ids, byte counts and timings vary per channel; the kind does not.
    r = re.sub(r"\d+\.\d+|\d{5,}", "#", reason or "")
    return r[:80]


def mass_failures(channels: list[dict], min_group: int) -> list[dict]:
    groups: dict[tuple, list[str]] = defaultdict(list)
    for c in channels:
        if c.get("status") == "ACTIVE" or not c.get("status_reason"):
            continue
        host = urlparse(c.get("stream_url") or "").hostname or "?"
        groups[(host, _reason_key(c["status_reason"]))].append(c.get("name", "?"))
    out = [{"host": h, "reason": r, "count": len(n), "channels": sorted(n)}
           for (h, r), n in groups.items() if len(n) >= min_group]
    return sorted(out, key=lambda g: -g["count"])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--alarm-file", default="")
    ap.add_argument("--drop-ratio", type=float, default=0.70)
    ap.add_argument("--window-days", type=int, default=14)
    ap.add_argument("--min-group", type=int, default=5)
    args = ap.parse_args()

    now = datetime.now(timezone.utc)
    count = tile_count()
    try:
        history = json.loads(HISTORY.read_text()).get("history", [])
    except (OSError, ValueError):
        history = []
    history.append({"at": now.isoformat(timespec="seconds"), "tiles": count})
    cutoff = now - timedelta(days=args.window_days)
    history = [h for h in history
               if datetime.fromisoformat(h["at"]) >= cutoff - timedelta(days=1)]
    recent = [h["tiles"] for h in history if datetime.fromisoformat(h["at"]) >= cutoff]
    best = max(recent) if recent else count

    try:
        channels = json.loads(REGISTRY.read_text())["channels"]
    except (OSError, ValueError, KeyError):
        channels = []
    groups = mass_failures(channels, args.min_group)

    collapsed = best > 0 and count < args.drop_ratio * best
    # Raise once per distinct alarm, not once per run: a standing condition
    # must not open an issue every hour. Clearing and recurring raises again.
    signature = sorted([f"collapsed<{best}"] if collapsed else []) + sorted(
        f"{g['host']}|{g['reason']}" for g in groups)
    try:
        previous = json.loads(HISTORY.read_text()).get("alarm_signature", [])
    except (OSError, ValueError):
        previous = []
    new_alarm = bool(signature) and signature != previous
    HISTORY.parent.mkdir(parents=True, exist_ok=True)
    HISTORY.write_text(json.dumps({
        "updated": now.isoformat(timespec="seconds"), "tiles": count,
        "best_in_window": best, "collapsed": collapsed,
        "mass_failures": groups, "alarm_signature": signature,
        "new_alarm": new_alarm, "history": history[-400:]}, indent=2) + "\n")

    print(f"Bangladesh tiles: {count} (best in {args.window_days} days: {best})")
    for g in groups:
        print(f"  mass failure: {g['count']} on {g['host']}: {g['reason']}")

    if new_alarm and args.alarm_file:
        lines = ["Automatic check of the Bangladesh screen.", ""]
        if collapsed:
            lines += [f"**The screen has collapsed: {count} tiles, against {best} at "
                      f"best in the last {args.window_days} days.**", ""]
        if groups:
            lines += ["**Many channels on one host failing the same way** - usually "
                      "a provider change or a fault in the checker, not channels "
                      "dying one by one:", ""]
            for g in groups:
                names = ", ".join(g["channels"][:12])
                more = f" and {g['count'] - 12} more" if g["count"] > 12 else ""
                lines.append(f"- {g['count']} on `{g['host']}` - {g['reason']} "
                             f"({names}{more})")
            lines.append("")
        lines.append(f"Checked {now:%Y-%m-%d %H:%M} UTC.")
        Path(args.alarm_file).write_text("\n".join(lines) + "\n")
        print(f"alarm written to {args.alarm_file}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
