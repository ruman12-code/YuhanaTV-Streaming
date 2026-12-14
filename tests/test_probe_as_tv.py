"""SS IPTV cannot send per-channel Referer or User-Agent headers.

1,544 channels whose source listed such headers were withheld as "requires
custom headers" - while being probed WITH those headers, so a pass said nothing
about the TV. They are now probed as the TV plays them, and published only when
that headerless probe plays.
"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config  # noqa: E402
from src.models import Channel  # noqa: E402
from src.generators.live import LiveGenerator  # noqa: E402
from src.validators.stream_validator import StreamValidator, ValidationResult  # noqa: E402


class TestProbeAsTheTvPlaysIt(unittest.TestCase):
    def test_headers_are_left_out_of_the_probe(self):
        v = StreamValidator(config.load(use_cache=False))
        seen = {}

        def fake(ch):
            seen["ref"], seen["ua"] = ch.http_referrer, ch.http_user_agent
            return ValidationResult(channel_id=ch.id, url=ch.stream_url)
        v._validate = fake
        r = v.validate(Channel(id="x", name="X", stream_url="https://a/x.m3u8",
                               http_referrer="https://site/", http_user_agent="Browser/1"))
        self.assertEqual((seen["ref"], seen["ua"]), ("", ""))
        self.assertTrue(r.headerless)

    def test_channel_without_headers_is_probed_unchanged(self):
        v = StreamValidator(config.load(use_cache=False))
        v._validate = lambda ch: ValidationResult(channel_id=ch.id, url=ch.stream_url)
        self.assertFalse(v.validate(Channel(id="x", name="X", stream_url="https://a/x.m3u8")).headerless)


class TestPublishOnlyWhatPlaysWithoutHeaders(unittest.TestCase):
    def setUp(self):
        self.gen = LiveGenerator(config.load(use_cache=False), Path(tempfile.mkdtemp()))

    def _ch(self, ok):
        return Channel(id="h", name="Header Channel", category="news", status="ACTIVE",
                       stream_url="https://a/x.m3u8", http_user_agent="Browser/1",
                       checks_total=40, checks_ok=40, headerless_ok=ok)

    def test_untested_or_failing_without_headers_is_held(self):
        pub, held = self.gen._partition([self._ch(False)], allow_unverified=False)
        self.assertEqual(pub, [])
        self.assertIn("requires_custom_http_headers", held)

    def test_playing_without_headers_is_published(self):
        pub, _ = self.gen._partition([self._ch(True)], allow_unverified=False)
        self.assertEqual(len(pub), 1)


if __name__ == "__main__":
    unittest.main()
