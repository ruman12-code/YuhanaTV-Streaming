"""A segment's file name is not what it contains.

jagobd and ncare serve their MPEG-TS segments as "*.png". The runner's ffmpeg
gained an HLS segment-name check, refused every one of them, and the validator
recorded about twenty Bangladeshi channels as "no video stream" for six weeks
while the segments were valid video. These tests serve exactly that shape of
stream from a local server.
"""
import http.server
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from functools import partial
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.validators import decode as dec  # noqa: E402

HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


class _Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def guess_type(self, path):
        # What jagobd sends: a ".png" name with an MPEG-TS content type.
        if str(path).endswith(".png"):
            return "video/MP2T"
        if str(path).endswith(".m3u8"):
            return "application/vnd.apple.mpegurl"
        return super().guess_type(path)


@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg not installed")
class TestSegmentsNamedLikeImages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = Path(tempfile.mkdtemp())
        subprocess.run(
            ["ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i",
             "testsrc=size=320x240:rate=25", "-t", "6", "-c:v", "libx264",
             "-g", "25", "-f", "hls", "-hls_time", "2", "-hls_list_size", "0",
             "-hls_segment_filename", str(cls.dir / "seg%03d.png"),
             str(cls.dir / "index.m3u8")],
            check=True, timeout=120)
        handler = partial(_Quiet, directory=str(cls.dir))
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def test_png_named_ts_segments_decode(self):
        r = dec.decode(f"http://127.0.0.1:{self.port}/index.m3u8", seconds=2, timeout=40)
        self.assertTrue(r.opened, r.error)
        self.assertTrue(r.has_video, r.error)
        self.assertGreater(r.frames, 10, r.error)
        self.assertEqual(dec.verdict(r), "")

    def test_the_relaxation_never_reaches_the_filesystem(self):
        """The name check was relaxed only because the protocol whitelist
        already keeps segments off the local disk. Prove that it still does."""
        secret = self.dir / "secret.png"
        secret.write_bytes((self.dir / "seg000.png").read_bytes())
        evil = self.dir / "evil.m3u8"
        evil.write_text("#EXTM3U\n#EXT-X-TARGETDURATION:2\n#EXTINF:2,\n"
                        f"file://{secret}\n#EXT-X-ENDLIST\n")
        r = dec.decode(f"http://127.0.0.1:{self.port}/evil.m3u8", seconds=2, timeout=30)
        self.assertEqual(r.frames, 0, "a playlist must not be able to read local files")


@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg not installed")
class TestACouldNotOpenIsNotNoVideo(unittest.TestCase):
    def test_unreachable_stream_is_inconclusive(self):
        r = dec.decode("http://127.0.0.1:9/none.m3u8", seconds=1, timeout=10)
        self.assertTrue(r.measured)
        self.assertFalse(r.opened)
        v = dec.verdict(r)
        self.assertNotIn("no video stream", v)
        self.assertTrue(v.startswith("no frame could be decoded"), v)

    def test_the_wording_is_classed_as_transient(self):
        from src.generators.live import _definitive_failure
        r = dec.DecodeResult(measured=True, opened=False, error="Invalid data found")
        self.assertFalse(_definitive_failure(dec.verdict(r)))
        r = dec.DecodeResult(measured=True, opened=True, has_video=False)
        self.assertTrue(_definitive_failure(dec.verdict(r)))


if __name__ == "__main__":
    unittest.main()
