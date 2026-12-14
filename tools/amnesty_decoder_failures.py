#!/usr/bin/env python3
"""Take failures that were the validator's own fault out of channels' records.

Run once, on 14 December 2026, after the decoder fix (17e68126).

What happened
-------------
From about 2-4 November the runner's ffmpeg refused HLS segments named *.png
(jagobd and ncare serve MPEG-TS under that name) and the validator recorded the
refusal as "no video stream in the container". Every probe of those feeds
failed for six weeks - 116 or 117 in a row - while the streams were fine. Once
the decoder was fixed they passed at once.

Those failures stay in checks_total, so the reliability gate (checks_ok /
checks_total) kept holding channels that now play: Gazi TV on ncare stood at 17
of 134 against Bangladesh's 25% floor, and it is that channel's only working
feed.

What this does
--------------
For every record that has RECOVERED (consecutive_failures is now 0) and whose
streak, at the revision given, ended with the misread reason, it removes that
streak from checks_total. Nothing else is touched, and a channel that is still
failing keeps its full record. The streak's last reason is the only one
recorded, so a genuine outage inside the same streak would be forgiven too;
the reliability gate will re-learn it from new probes.

    python3 tools/amnesty_decoder_failures.py --before 703fe7904 [--write]
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
CHANNELS = REPO / "data" / "channels"
MISREAD = "no video stream in the container"
# The fault lasted six weeks; the streaks it caused are 100+ probes long. A
# short streak with the same wording may be a real outage, so it is left alone.
MIN_STREAK = 24


def _at(rev: str, rel: str) -> dict:
    try:
        out = subprocess.run(["git", "show", f"{rev}:{rel}"], cwd=REPO, check=True,
                             capture_output=True, text=True).stdout
    except subprocess.CalledProcessError:
        return {}
    return {c["id"]: c for c in json.loads(out).get("channels", [])}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--before", required=True,
                    help="revision taken before the fixed decoder re-probed them")
    ap.add_argument("--write", action="store_true", help="apply (default: dry run)")
    args = ap.parse_args()

    total = 0
    for path in sorted(CHANNELS.glob("*.json")):
        rel = str(path.relative_to(REPO))
        before = _at(args.before, rel)
        if not before:
            continue
        data = json.loads(path.read_text())
        changed = 0
        for ch in data.get("channels", []):
            old = before.get(ch["id"])
            if not old or ch.get("consecutive_failures", 0) != 0:
                continue
            streak = int(old.get("consecutive_failures") or 0)
            if streak < MIN_STREAK or MISREAD not in (old.get("status_reason") or ""):
                continue
            new_total = max(int(ch.get("checks_ok", 0)), int(ch["checks_total"]) - streak)
            print(f"  {path.stem:12} {ch['name'][:28]:28} "
                  f"{ch['checks_ok']}/{ch['checks_total']} -> {ch['checks_ok']}/{new_total}")
            ch["checks_total"] = new_total
            changed += 1
        if changed and args.write:
            path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
        total += changed
    print(f"{total} record(s) {'corrected' if args.write else 'would be corrected (dry run)'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
