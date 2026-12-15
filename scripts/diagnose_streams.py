#!/usr/bin/env python3
"""Show what a stream's servers actually return, step by step. Read-only.

    MATCH='jagobd|ncare' CATEGORY=bangladesh LIMIT=12 python3 scripts/diagnose_streams.py

For each matching channel: the master playlist, the first variant, the first
media segment (status, type, size, leading bytes) and ffprobe's own account,
once as the validator sends it and once with a browser user agent, so a
header-dependent refusal shows up as a difference between the two.
"""
from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urljoin, urlsplit

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from src.util.urls import check_url  # noqa: E402
from src.validators import decode as dec  # noqa: E402

BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")


def fetch(url: str, ua: str = "", referer: str = "", limit: int = 4096):
    verdict = check_url(url)
    if not verdict.ok:
        return {"error": f"refused by url policy: {verdict.reason}"}
    req = urllib.request.Request(url, headers={"User-Agent": ua or "YuhanaTV-diagnose/1"})
    if referer:
        req.add_header("Referer", referer)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            body = resp.read(limit)
            return {"status": resp.status, "final": resp.geturl(),
                    "type": resp.headers.get("Content-Type", ""),
                    "length": resp.headers.get("Content-Length", ""), "body": body}
    except urllib.error.HTTPError as e:
        return {"status": e.code, "error": str(e), "body": e.read(400) if e.fp else b""}
    except Exception as e:  # diagnostic output only
        return {"error": f"{type(e).__name__}: {e}"}


def sniff(b: bytes) -> str:
    if not b:
        return "empty"
    if b[:1] == b"\x47":
        return "mpeg-ts (0x47 sync)"
    if b[:3] == b"ID3":
        return "ID3-tagged (packed audio or ts)"
    if b[4:8] in (b"ftyp", b"styp", b"moof", b"sidx"):
        return "fragmented mp4"
    if b.lstrip()[:7] == b"#EXTM3U":
        return "another playlist"
    if b.lstrip()[:1] in (b"<", b"{"):
        return "html/json (not media)"
    return "unknown: " + b[:16].hex()


def first_uri(text: str) -> str:
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            return line
    return ""


def ffprobe(url: str, ua: str = "", referer: str = "") -> str:
    cmd = ["ffprobe", "-v", "warning", "-hide_banner", "-protocol_whitelist",
           "http,https,tcp,tls,crypto,httpproxy", "-rw_timeout", "20000000"]
    if ua:
        cmd += ["-user_agent", ua]
    if referer:
        cmd += ["-headers", f"Referer: {referer}\r\n"]
    cmd += ["-print_format", "json", "-show_streams", "-show_programs",
            "-show_format", url]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=40,
                           stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return "ffprobe TIMED OUT after 40s"
    try:
        info = json.loads(p.stdout or "{}")
    except ValueError:
        info = {}
    streams = info.get("streams", [])
    # What the stream says it is. An MPEG-TS service name or an HLS title is
    # often the only way to tell which channel an anonymous relay is carrying.
    names = sorted({f"{k}={v}" for src in ([info.get("format", {})] + info.get("programs", [])
                                          + streams)
                    for k, v in (src.get("tags") or {}).items()
                    if k.lower() in ("service_name", "service_provider", "title",
                                     "comment", "variant_bitrate") and v} )
    kinds = [f"{s.get('codec_type')}:{s.get('codec_name')}:{s.get('width', '')}x{s.get('height', '')}"
             for s in streams]
    tail = " | ".join((p.stderr or "").strip().splitlines()[-6:])
    return (f"rc={p.returncode} streams={len(streams)} {kinds} names={names[:8]} "
            f"stderr: {tail[:600]}")


def dns(url: str) -> str:
    """Which address families the host resolves to: an IPv6-only host is
    unreachable from a runner without IPv6 ("Network is unreachable")."""
    host = urlsplit(url).hostname or ""
    out = []
    for fam, label in ((socket.AF_INET, "A"), (socket.AF_INET6, "AAAA")):
        try:
            addrs = sorted({i[4][0] for i in socket.getaddrinfo(host, None, fam)})
            out.append(f"{label}={','.join(addrs[:4])}")
        except OSError as e:
            out.append(f"{label}=none ({e.strerror or e})")
    return f"{host}: " + " ".join(out)


def variants(text: str) -> str:
    """Every rendition a master playlist offers, tallest first."""
    out = []
    for line in text.splitlines():
        if line.startswith("#EXT-X-STREAM-INF"):
            res = re.search(r"RESOLUTION=(\d+)x(\d+)", line)
            bw = re.search(r"[^-]BANDWIDTH=(\d+)", line)
            out.append((int(res.group(2)) if res else 0,
                        f"{res.group(1)}x{res.group(2)}" if res else "?",
                        int(bw.group(1)) // 1000 if bw else 0))
    out.sort(reverse=True)
    return ", ".join(f"{r}@{k}k" for _, r, k in out) or "(single rendition)"


def main() -> int:
    urls = os.environ.get("URLS", "").split()
    if urls:
        chans = []
        for i, item in enumerate(urls, 1):
            name, _, url = item.rpartition("|")
            chans.append({"name": name or f"url{i}", "stream_url": url, "status": "-"})
        print(f"{len(chans)} URLs given\n")
    else:
        pattern = re.compile(os.environ.get("MATCH", "jagobd"), re.IGNORECASE)
        cat = os.environ.get("CATEGORY", "bangladesh")
        limit = int(os.environ.get("LIMIT", "12"))
        data = json.loads((REPO / "data" / "channels" / f"{cat}.json").read_text())
        chans = [c for c in data["channels"]
                 if pattern.search(c["name"]) or pattern.search(c["stream_url"])][:limit]
        print(f"{len(chans)} channels matched {pattern.pattern!r} in {cat}\n")
    summary = []
    for c in chans:
        url = c["stream_url"]
        ref = c.get("http_referrer") or ""
        ua = c.get("http_user_agent") or ""
        print("=" * 100)
        print(f"{c['name']}  [{c['status']}] reason={c.get('status_reason')!r}")
        print(f"  url      {url}")
        print(f"  dns      {dns(url)}")
        m = fetch(url, ua, ref)
        print(f"  master   status={m.get('status')} type={m.get('type')} final={m.get('final', '')[:120]} err={m.get('error', '')}")
        text = (m.get("body") or b"").decode("utf-8", "replace")
        print(f"  variants {variants(text)}")
        print("  master body (first lines):")
        for line in text.splitlines()[:12]:
            print("     ", line[:160])
        base = m.get("final") or url
        uri = first_uri(text)
        seg_text = text
        if uri and ".m3u8" in uri.split("?")[0]:
            vurl = urljoin(base, uri)
            v = fetch(vurl, ua, ref)
            print(f"  variant  status={v.get('status')} type={v.get('type')} err={v.get('error', '')} url={vurl[:140]}")
            seg_text = (v.get("body") or b"").decode("utf-8", "replace")
            for line in seg_text.splitlines()[:10]:
                print("     ", line[:160])
            base = v.get("final") or vurl
        seg = first_uri(seg_text)
        if seg:
            surl = urljoin(base, seg)
            s = fetch(surl, ua, ref, limit=2048)
            print(f"  segment  status={s.get('status')} type={s.get('type')} len={s.get('length')} "
                  f"sniff={sniff(s.get('body') or b'')} err={s.get('error', '')} url={surl[:140]}")
        print(f"  ffprobe (as validator) {ffprobe(url, ua, ref)}")
        print(f"  ffprobe (browser UA)   {ffprobe(url, BROWSER_UA, ref)}")
        d = dec.decode(url, seconds=4, timeout=45, referrer=ref, agent=ua)
        print(f"  validator decode       opened={d.opened} video={d.has_video} "
              f"{d.width}x{d.height} frames={d.frames} black={d.black_fraction:.0%} "
              f"verdict={dec.verdict(d)!r} hls_args={dec._hls_args()}")
        print()
        summary.append(f"SUMMARY {c['name'][:28]:28} | master={m.get('status')} "
                       f"| video={d.has_video} {d.width}x{d.height} frames={d.frames} "
                       f"| variants: {variants(text)} | {dec.verdict(d)[:70]} | {url}")
    print("\n".join(summary))
    return 0


if __name__ == "__main__":
    sys.exit(main())
