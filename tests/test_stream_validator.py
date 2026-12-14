"""Stream-validator classification tests against a local HLS origin."""
import sys, threading, unittest, http.server, socketserver, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config
from src.models import Channel
from src.validators.stream_validator import (StreamValidator, resolution_label,
                                              ValidationResult,
                                              looks_like_media_segment,
                                              live_edge_token)

MASTER = (b'#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=800000,RESOLUTION=854x480\n480/i.m3u8\n'
          b'#EXT-X-STREAM-INF:BANDWIDTH=5200000,RESOLUTION=1920x1080,CODECS="avc1.640028"\n1080/i.m3u8\n')
MEDIA = b'#EXTM3U\n#EXT-X-TARGETDURATION:6\n#EXTINF:6.0,\nseg.ts\n'
VARIANT = b'#EXTM3U\n#EXT-X-TARGETDURATION:6\n#EXTINF:6.0,\n../seg.ts\n'
ROUTES = {
    "/master.m3u8": MASTER, "/1080/i.m3u8": VARIANT, "/480/i.m3u8": VARIANT,
    "/media.m3u8": MEDIA, "/seg.ts": b"\x47" * 2048,
    "/empty.m3u8": b"#EXTM3U\n", "/html.m3u8": b"<html>no</html>",
    "/badseg.m3u8": b"#EXTM3U\n#EXTINF:6.0,\nmissing.ts\n",
    "/deadmaster.m3u8": b'#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1,RESOLUTION=1280x720\ngone.m3u8\n',
}


class _H(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    def log_message(self, *a): pass
    def do_GET(self):
        p = self.path.split("?")[0]
        if p == "/boom.m3u8":
            self.send_response(503); self.send_header("Content-Length", "0"); self.end_headers(); return
        if p in ROUTES:
            body = ROUTES[p]
            self.send_response(200)
            self.send_header("Content-Type", "application/vnd.apple.mpegurl")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers(); self.wfile.write(body); return
        self.send_response(404); self.send_header("Content-Length", "0"); self.end_headers()


class TestValidator(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        socketserver.TCPServer.allow_reuse_address = True
        cls.srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _H)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        time.sleep(0.2)

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown(); cls.srv.server_close()

    def setUp(self):
        cfg = config.load(use_cache=False)
        cfg["security"]["block_private_ip_targets"] = False
        cfg["validation"].update({"retries": 0, "per_host_delay_seconds": 0})
        self.v = StreamValidator(cfg)

    def _check(self, path):
        return self.v.validate(Channel(id="t", name="t",
                                       stream_url=f"http://127.0.0.1:{self.port}{path}"))

    def test_master_followed_to_segment_is_active(self):
        r = self._check("/master.m3u8")
        self.assertEqual(r.status, "ACTIVE")
        self.assertEqual(r.manifest_kind, "master")
        self.assertEqual(r.resolution, "1920x1080")
        self.assertEqual(r.resolution_label, "1080p")
        self.assertTrue(r.segment_ok)
        self.assertIn("segment", [s["name"] for s in r.stages])

    def test_media_playlist_with_segment_is_active(self):
        r = self._check("/media.m3u8")
        self.assertEqual(r.status, "ACTIVE")
        self.assertTrue(r.segment_ok)

    def test_master_with_dead_variant_is_not_active(self):
        r = self._check("/deadmaster.m3u8")
        self.assertEqual(r.status, "DEGRADED")

    def test_unfetchable_segment_is_degraded(self):
        r = self._check("/badseg.m3u8")
        self.assertEqual(r.status, "DEGRADED")
        self.assertFalse(r.segment_ok)

    def test_http_error_is_offline(self):
        self.assertEqual(self._check("/boom.m3u8").status, "OFFLINE")

    def test_non_manifest_body_is_invalid(self):
        self.assertEqual(self._check("/html.m3u8").status, "INVALID")

    def test_manifest_without_variants_or_segments_is_invalid(self):
        self.assertEqual(self._check("/empty.m3u8").status, "INVALID")

    def test_dns_failure_is_offline(self):
        r = self.v.validate(Channel(id="t", name="t",
                                    stream_url="https://no-such-host.invalid/a.m3u8"))
        self.assertEqual(r.status, "OFFLINE")

    def test_unsafe_url_is_invalid(self):
        r = self.v.validate(Channel(id="t", name="t", stream_url="javascript:alert(1)"))
        self.assertEqual(r.status, "INVALID")

    def test_resolution_labels_come_from_pixels_only(self):
        self.assertEqual(resolution_label(3840, 2160), "4K")
        self.assertEqual(resolution_label(1920, 1080), "1080p")
        self.assertEqual(resolution_label(1280, 720), "720p")
        self.assertEqual(resolution_label(854, 480), "480p")
        self.assertEqual(resolution_label(0, 0), "")


if __name__ == "__main__":
    unittest.main()


class _SlidingH(http.server.BaseHTTPRequestHandler):
    """A live origin whose oldest segment has already expired.

    Reproduces the real failure seen on the first CI run: a healthy live channel
    reported DEGRADED because the validator probed the oldest segment in the
    sliding window, which the origin had already dropped.
    """
    protocol_version = "HTTP/1.0"
    def log_message(self, *a): pass
    def do_GET(self):
        p = self.path.split("?")[0]
        if p == "/live.m3u8":
            body = (b"#EXTM3U\n#EXT-X-TARGETDURATION:6\n#EXT-X-MEDIA-SEQUENCE:900\n"
                    b"#EXTINF:6.0,\nexpired.ts\n#EXTINF:6.0,\nmiddle.ts\n#EXTINF:6.0,\nfresh.ts\n")
            return self._ok(body, "application/vnd.apple.mpegurl")
        if p == "/vod.m3u8":
            body = (b"#EXTM3U\n#EXT-X-TARGETDURATION:6\n#EXTINF:6.0,\nfirst.ts\n"
                    b"#EXTINF:6.0,\nlast.ts\n#EXT-X-ENDLIST\n")
            return self._ok(body, "application/vnd.apple.mpegurl")
        if p == "/bom.m3u8":
            return self._ok(b"\xef\xbb\xbf\n\n#EXTM3U\n#EXTINF:6.0,\nfresh.ts\n",
                            "application/vnd.apple.mpegurl")
        if p == "/fresh.ts":
            return self._ok(b"\x47" * 1024, "video/mp2t")
        if p == "/first.ts":
            return self._ok(b"\x47" * 1024, "video/mp2t")
        # expired.ts, middle.ts, last.ts -> gone
        self.send_response(404); self.send_header("Content-Length", "0"); self.end_headers()
    def _ok(self, body, ctype):
        self.send_response(200); self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body))); self.end_headers()
        self.wfile.write(body)


class TestSlidingWindow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        socketserver.TCPServer.allow_reuse_address = True
        cls.srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _SlidingH)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        time.sleep(0.2)

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown(); cls.srv.server_close()

    def setUp(self):
        cfg = config.load(use_cache=False)
        cfg["security"]["block_private_ip_targets"] = False
        cfg["validation"].update({"retries": 0, "per_host_delay_seconds": 0,
                                  "retry_backoff_seconds": [0, 0]})
        self.v = StreamValidator(cfg)

    def _check(self, path):
        return self.v.validate(Channel(id="t", name="t",
                                       stream_url=f"http://127.0.0.1:{self.port}{path}"))

    def test_live_playlist_probes_the_newest_segment(self):
        """The oldest segment is 404; the channel is still healthy."""
        r = self._check("/live.m3u8")
        self.assertEqual(r.status, "ACTIVE",
                         "probing an expired segment must not condemn a live channel")
        self.assertTrue(r.segment_ok)

    def test_vod_playlist_probes_the_first_segment(self):
        """An ENDLIST playlist does not slide, so a player starts at the front."""
        r = self._check("/vod.m3u8")
        self.assertEqual(r.status, "ACTIVE")
        self.assertTrue(r.segment_ok)

    def test_bom_and_leading_blank_lines_are_tolerated(self):
        r = self._check("/bom.m3u8")
        self.assertEqual(r.status, "ACTIVE")

    def test_segment_selection_helper(self):
        live = "#EXTM3U\n#EXTINF:6,\na.ts\n#EXTINF:6,\nb.ts\n#EXTINF:6,\nc.ts\n"
        vod = live + "#EXT-X-ENDLIST\n"
        base = "https://h/live/index.m3u8"
        self.assertEqual(self.v._probe_segment_url(live, base), "https://h/live/c.ts")
        self.assertEqual(self.v._probe_segment_url(vod, base), "https://h/live/a.ts")
        self.assertEqual(self.v._probe_segment_url("#EXTM3U\n", base), "")


class TestDirectTransportStream(unittest.TestCase):
    """Some channels are a continuous HTTP TS stream with no manifest at all.

    SS IPTV plays those. Reporting them INVALID for not being HLS was our bug:
    four channels hit it, including two the owner specifically wants.
    """

    class _H(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"
        def log_message(self, *a): pass
        def do_GET(self):
            p = self.path.split("?")[0]
            if p == "/live.ts":
                # 6000 well-formed 188-byte TS packets
                body = b"".join(b"\x47" + bytes(187) for _ in range(6000))
                ctype = "video/mp2t"
            elif p == "/untyped.ts":
                body = b"".join(b"\x47" + bytes(187) for _ in range(6000))
                ctype = "application/octet-stream"
            elif p == "/garbage":
                body = b"\x00" * (3 * 1024 * 1024)   # big, and not a TS
                ctype = "application/octet-stream"
            else:
                self.send_response(404); self.send_header("Content-Length", "0")
                self.end_headers(); return
            self.send_response(200); self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body))); self.end_headers()
            self.wfile.write(body)

    @classmethod
    def setUpClass(cls):
        socketserver.TCPServer.allow_reuse_address = True
        cls.srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), cls._H)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        time.sleep(0.2)

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown(); cls.srv.server_close()

    def setUp(self):
        cfg = config.load(use_cache=False)
        cfg["security"]["block_private_ip_targets"] = False
        cfg["validation"].update({"retries": 0, "per_host_delay_seconds": 0})
        self.v = StreamValidator(cfg)

    def _check(self, path):
        return self.v.validate(Channel(id="t", name="t",
                                       stream_url=f"http://127.0.0.1:{self.port}{path}"))

    def test_ts_stream_is_active(self):
        r = self._check("/live.ts")
        self.assertEqual(r.status, "ACTIVE")
        self.assertEqual(r.manifest_kind, "ts")

    def test_ts_detected_without_a_helpful_content_type(self):
        r = self._check("/untyped.ts")
        self.assertEqual(r.status, "ACTIVE")
        self.assertEqual(r.manifest_kind, "ts")

    def test_large_non_stream_body_is_still_invalid(self):
        r = self._check("/garbage")
        self.assertEqual(r.status, "INVALID")

    def test_sync_byte_detection(self):
        from src.validators.stream_validator import looks_like_mpegts
        self.assertTrue(looks_like_mpegts(b"".join(b"\x47" + bytes(187) for _ in range(3))))
        self.assertFalse(looks_like_mpegts(b"\x47" + b"\x00" * 600))
        self.assertFalse(looks_like_mpegts(b"#EXTM3U\n"))
        self.assertFalse(looks_like_mpegts(b""))


class TestCandidateUrlAdoption(unittest.TestCase):
    """A dead URL is not a dead channel.

    T Sports HD returned 404 on eighteen consecutive probes while its operator
    went on serving twenty other Bangladeshi channels - a rotated path, not a
    closed channel. data/candidates.json lists alternatives; the first that
    validates replaces the dead one.
    """

    def setUp(self):
        from src import config
        self.cfg = config.load(use_cache=False)

    def _run(self, channel, verdicts):
        """Drive _try_candidates with a stub validator."""
        import json as _json
        import tempfile as _tf
        from pathlib import Path as _P
        import scripts.pipeline as pipe

        class Stub:
            def __init__(self, table): self.table, self.seen = table, []
            def validate(self, ch):
                self.seen.append(ch.stream_url)
                status = self.table.get(ch.stream_url, "OFFLINE")
                r = ValidationResult(channel_id=ch.id, url=ch.stream_url)
                r.status = status
                r.error = "" if status == "ACTIVE" else "HTTP 404 Not Found"
                if status == "ACTIVE":
                    r.resolution, r.resolution_label = "1280x720", "720p"
                return r

        tmp = _P(_tf.mkdtemp())
        (tmp / "data").mkdir()
        (tmp / "data" / "candidates.json").write_text(_json.dumps({"channels": {
            channel.id: {"candidates": list(verdicts)}}}))
        original = pipe.REPO
        pipe.REPO = tmp
        try:
            stub = Stub(verdicts)
            swaps = pipe._try_candidates(self.cfg, stub, [channel])
            return swaps, stub.seen
        finally:
            pipe.REPO = original

    def _dead(self):
        return Channel(id="ch-t", name="T Sports HD", category="bangladesh",
                       status="OFFLINE", stream_url="https://old/dead.m3u8",
                       checks_total=75, checks_ok=49, consecutive_failures=18)

    def test_the_first_working_candidate_is_adopted(self):
        ch = self._dead()
        swaps, tried = self._run(ch, {"https://a/x.m3u8": "OFFLINE",
                                      "https://b/x.m3u8": "ACTIVE",
                                      "https://c/x.m3u8": "ACTIVE"})
        self.assertEqual(len(swaps), 1)
        self.assertEqual(ch.stream_url, "https://b/x.m3u8")
        self.assertEqual(ch.status, "ACTIVE")
        self.assertEqual(ch.resolution_label, "720p")
        self.assertNotIn("https://c/x.m3u8", tried, "stops at the first that works")

    def test_the_history_restarts_rather_than_being_inherited(self):
        """A new URL has no record of its own, and carrying the dead one's
        would misstate both: 49/75 says nothing about this endpoint."""
        ch = self._dead()
        self._run(ch, {"https://b/x.m3u8": "ACTIVE"})
        self.assertEqual((ch.checks_ok, ch.checks_total), (1, 1))
        self.assertEqual(ch.consecutive_failures, 0)
        self.assertIn("url replaced", ch.notes)

    def test_nothing_changes_when_no_candidate_works(self):
        ch = self._dead()
        swaps, _ = self._run(ch, {"https://a/x.m3u8": "OFFLINE"})
        self.assertEqual(swaps, [])
        self.assertEqual(ch.stream_url, "https://old/dead.m3u8")
        self.assertEqual(ch.status, "OFFLINE")

    def test_a_healthy_channel_is_left_alone(self):
        ch = self._dead()
        ch.status = "ACTIVE"
        swaps, tried = self._run(ch, {"https://b/x.m3u8": "ACTIVE"})
        self.assertEqual(swaps, [])
        self.assertEqual(tried, [], "a working channel is never re-pointed")


class TestBlackScreenDetection(unittest.TestCase):
    """Two ways a channel passed every check and still showed black."""

    def test_an_error_page_is_not_a_media_segment(self):
        for body in (b'<!DOCTYPE html><html><body>stream offline</body></html>',
                     b'{"error":"not found"}',
                     b'Service Temporarily Unavailable',
                     b''):
            self.assertFalse(looks_like_media_segment(body), body[:24])

    def test_real_containers_are_accepted(self):
        ts = bytes([0x47]) + bytes(187) + bytes([0x47]) + bytes(187) + bytes([0x47]) + bytes(187)
        self.assertTrue(looks_like_media_segment(ts), "MPEG-TS")
        self.assertTrue(looks_like_media_segment(b"\x00\x00\x00\x18styp" + bytes(40)), "fMP4")
        self.assertTrue(looks_like_media_segment(b"\x00\x00\x00\x20ftyp" + bytes(40)), "fMP4 init")
        self.assertTrue(looks_like_media_segment(b"ID3\x04\x00" + bytes(20)), "AAC with ID3")
        self.assertTrue(looks_like_media_segment(b"\xff\xf1" + bytes(20)), "bare ADTS")

    def test_a_stalled_live_window_is_detected(self):
        """A dead encoder behind a live CDN: the playlist is served, the
        segments fetch, and the window never moves, so the player buffers
        forever with nothing to show."""
        a = "#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:100\n#EXTINF:6,\nseg100.ts\n#EXTINF:6,\nseg101.ts\n"
        later_stalled = a
        later_moved = ("#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:102\n#EXTINF:6,\nseg102.ts\n"
                       "#EXTINF:6,\nseg103.ts\n")
        self.assertEqual(live_edge_token(a), live_edge_token(later_stalled))
        self.assertNotEqual(live_edge_token(a), live_edge_token(later_moved))

    def test_a_window_that_slides_without_a_sequence_tag_still_reads_as_moving(self):
        a = "#EXTM3U\n#EXTINF:6,\nseg100.ts\n#EXTINF:6,\nseg101.ts\n"
        b = "#EXTM3U\n#EXTINF:6,\nseg101.ts\n#EXTINF:6,\nseg102.ts\n"
        self.assertNotEqual(live_edge_token(a), live_edge_token(b))

    def test_only_the_owners_own_channels_pay_for_the_liveness_re_read(self):
        """It costs seconds per channel, so it is spent where the owner watches rather
        than across twelve thousand channels."""
        from src import config
        v = StreamValidator(config.load(use_cache=False))
        bd = Channel(id="a", name="x", category="bangladesh", stream_url="https://h/a")
        mine = Channel(id="b", name="x", category="news", source="src-user-m3u",
                       stream_url="https://h/b")
        other = Channel(id="c", name="x", category="news", source="src-iptv-org-index-all",
                        stream_url="https://h/c")
        self.assertTrue(v.deep_check(bd))
        self.assertTrue(v.deep_check(mine))
        self.assertFalse(v.deep_check(other))
