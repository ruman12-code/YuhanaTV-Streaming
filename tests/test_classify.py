"""Channel classification.

Zee Cinema arrived tagged "Entertainment" and sat with the drama channels. A
viewer looking for a film should not need to know how an aggregator filed it.
"""
import sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.classify import (categorise, from_name, from_group, clean_display_name,
                          is_geo_blocked, is_not_24_7, display_key,
                          is_bangladeshi)
from src.ingest.m3u_import import import_file


class TestNameEvidence(unittest.TestCase):
    """The broadcaster's own name is the most reliable signal available."""

    def test_movie_channels_mis_tagged_as_entertainment(self):
        for name in ("Zee Cinema", "Star Gold HD", "Sony Max", "Jalsha Movies HD",
                     "ZB Cinema", "The Movie Club", "Cinevault Westerns"):
            self.assertEqual(categorise(name, "entertainment"), "movies", name)

    def test_kids_channels_win_over_a_general_group(self):
        for name in ("Disney Junior", "Cartoon Network", "Nick Jr", "Boomerang",
                     "Pogo", "CBeebies", "Discovery Kids"):
            self.assertEqual(categorise(name, "entertainment"), "kids", name)

    def test_sports_music_and_news_are_recognised(self):
        self.assertEqual(categorise("Star Sports 2", "entertainment"), "sports")
        self.assertEqual(categorise("MTV HD", "entertainment"), "music")
        self.assertEqual(categorise("Republic Bangla", "entertainment"), "news")

    def test_more_specific_rule_wins(self):
        """'Disney Junior' is kids, not caught by a looser rule first."""
        self.assertEqual(from_name("Disney Junior"), "kids")
        self.assertEqual(from_name("Sony Sports Ten 1"), "sports")

    def test_unknown_name_yields_nothing(self):
        self.assertEqual(from_name("Channel 47"), "")


class TestGroupEvidence(unittest.TestCase):
    """iptv-org writes compound group titles; 185 channels fell into 'other'."""

    def test_compound_groups_resolve(self):
        for group, expect in (("classic-movies", "movies"),
                              ("animation-kids", "kids"),
                              ("movies-series", "movies"),
                              ("classic-series", "series"),
                              ("news-public", "news"),
                              ("culture-documentary", "documentary"),
                              ("animation-kids-religious", "kids")):
            self.assertEqual(from_group(group), expect, group)

    def test_single_groups_still_work(self):
        self.assertEqual(from_group("sports"), "sports")
        self.assertEqual(from_group("music"), "music")

    def test_unknown_group_yields_nothing(self):
        self.assertEqual(from_group("wibble"), "")
        self.assertEqual(from_group(""), "")

    def test_name_beats_group(self):
        self.assertEqual(categorise("Zee Cinema", "news-public"), "movies")

    def test_group_used_when_the_name_says_nothing(self):
        self.assertEqual(categorise("Channel 47", "classic-movies"), "movies")

    def test_falls_back_to_the_default(self):
        self.assertEqual(categorise("Channel 47", "wibble"), "other")


class TestNameAnnotations(unittest.TestCase):
    def test_geo_blocked_is_detected(self):
        self.assertTrue(is_geo_blocked("History TV18 HD (1080p) [Geo-blocked]"))
        self.assertFalse(is_geo_blocked("History TV18 HD (1080p)"))

    def test_not_24_7_is_detected(self):
        self.assertTrue(is_not_24_7("Action 24 (1080p) [Not 24/7]"))

    def test_annotations_are_stripped_from_the_display_name(self):
        self.assertEqual(clean_display_name("History TV18 HD (1080p) [Geo-blocked]"),
                         "History TV18 HD")
        self.assertEqual(clean_display_name("Action 24 (1080p) [Not 24/7]"), "Action 24")
        self.assertEqual(clean_display_name("Zee Cinema"), "Zee Cinema")

    def test_stripping_does_not_eat_a_real_name(self):
        self.assertEqual(clean_display_name("24 Horas (Spain)"), "24 Horas (Spain)")


class TestIngestApplies(unittest.TestCase):
    def _ingest(self, body):
        p = Path(tempfile.mkdtemp()) / "s.m3u"
        p.write_text(body, encoding="utf-8")
        return import_file(p, "t")

    def test_geo_blocked_channel_is_kept_and_tagged(self):
        """[Geo-blocked] means "restricted to its home territory", not
        "restricted from Bangladesh". Rejecting these at ingest threw away
        exactly the South Asian channels the owner can watch and this
        validator, running in a US datacentre, cannot. Keep and tag."""
        ch, st = self._ingest(
            '#EXTM3U\n#EXTINF:-1 tvg-id="X.in" group-title="Documentary",'
            'History TV18 HD (1080p) [Geo-blocked]\nhttps://h/b.m3u8\n')
        self.assertEqual(len(ch), 1)
        self.assertIn("geo-blocked", ch[0].tags)
        self.assertEqual(st["rejected"], [])
        # The annotation is stripped from what reaches a tile.
        self.assertEqual(ch[0].name, "History TV18 HD")

    def test_bangladesh_is_a_country_bucket_not_a_genre(self):
        ch, _ = self._ingest(
            '#EXTM3U\n#EXTINF:-1 tvg-id="SomoyTV.bd" group-title="News",Somoy TV\n'
            'https://h/c.m3u8\n')
        self.assertEqual(ch[0].category, "bangladesh")
        self.assertEqual(ch[0].country, "bd")

    def test_movie_channel_is_refiled_on_import(self):
        ch, _ = self._ingest(
            '#EXTM3U\n#EXTINF:-1 tvg-id="ZeeCinema.in@SD" group-title="Entertainment",'
            'Zee Cinema\nhttps://h/a.m3u8\n')
        self.assertEqual(ch[0].category, "movies")
        self.assertEqual(ch[0].country, "in")

    def test_not_24_7_is_recorded_but_not_excluded(self):
        ch, _ = self._ingest(
            '#EXTM3U\n#EXTINF:-1 tvg-id="A.gr" group-title="Movies",'
            'Action 24 (1080p) [Not 24/7]\nhttps://h/d.m3u8\n')
        self.assertEqual(len(ch), 1)
        self.assertEqual(ch[0].name, "Action 24")
        self.assertIn("not 24/7", ch[0].notes)


if __name__ == "__main__":
    unittest.main()


class TestCountrySuffixDoesNotDecideGenre(unittest.TestCase):
    """A trailing "(Country)" disambiguates two feeds of one brand. It says
    nothing about genre, and taking it as evidence filed National Geographic
    and Film+ under News because "republic" was in the news pattern for
    Republic TV. Twenty-eight channels were wrong before the full index; at
    this scale it is a whole class."""

    def test_country_parenthetical_is_ignored_for_genre(self):
        self.assertEqual(categorise("History (Czech Republic)", "general"), "documentary")
        self.assertEqual(categorise("National Geographic (Czech Republic)", "general"),
                         "documentary")
        self.assertEqual(categorise("Film+ (Czech Republic)", "general"), "movies")
        self.assertEqual(categorise("Cartoon Network (Dominican Republic)", "general"),
                         "kids")

    def test_the_republic_news_brands_still_match(self):
        for name in ("Republic TV", "Republic Bharat", "Republic Bangla",
                     "Republic World"):
            self.assertEqual(categorise(name, "entertainment"), "news", name)

    def test_a_general_station_named_after_its_country_is_not_a_genre(self):
        self.assertEqual(categorise("Prima (Czech Republic)", "general"), "general")
        self.assertEqual(categorise("Global TV (Dominican Republic)", "undefined"),
                         "general")


class TestGeneralIsNotEntertainment(unittest.TestCase):
    """The narrow category feeds had no "General" or "Undefined" groups. The
    full aggregator index files four thousand channels that way - provincial
    broadcasters carrying news, drama and sport in one schedule. Calling them
    Entertainment made the word meaningless for the 900 channels that are."""

    def test_unclassifiable_groups_land_in_general(self):
        self.assertEqual(categorise("Telecentro", "undefined"), "general")
        self.assertEqual(categorise("Onda TV", "general"), "general")

    def test_a_name_that_says_what_it_is_still_wins(self):
        self.assertEqual(categorise("Star Sports 2 HD", "general"), "sports")
        self.assertEqual(categorise("Zee Cinema", "undefined"), "movies")
        self.assertEqual(categorise("BBC News Pashto", "general"), "news")

    def test_real_entertainment_groups_are_untouched(self):
        self.assertEqual(categorise("Some Channel", "entertainment"), "entertainment")
        self.assertEqual(categorise("Some Channel", "comedy"), "entertainment")

    def test_general_is_a_valid_model_category(self):
        from src.models import Channel, LIVE_CATEGORIES
        self.assertIn("general", LIVE_CATEGORIES)
        self.assertEqual(Channel(id="x", name="y", category="general").category,
                         "general")


class TestTSportsIsNotAlwaysBangladeshi(unittest.TestCase):
    """Thailand's T Sports 7 arrived declaring country "th", from a Thai origin
    at 240p, and was filed under Bangladesh because "t sports" was being treated
    as a name that can only mean one country. It cannot."""

    def test_a_thai_t_sports_stays_out_of_bangladesh(self):
        self.assertFalse(is_bangladeshi("T Sports 7", "th"))
        self.assertEqual(categorise("T Sports 7", "general"), "sports")

    def test_the_bangladeshi_one_is_unaffected(self):
        self.assertTrue(is_bangladeshi("T Sports HD", "bd"))
        self.assertTrue(is_bangladeshi("T Sports", ""))


class TestDisplayKeySeparators(unittest.TestCase):
    """"Channel S" and "Channels TV" are different broadcasters. Deleting the
    separators before stripping the trailing variant token made them one key,
    and one of the two was discarded as a duplicate of the other."""

    def test_a_trailing_letter_is_not_absorbed_into_the_previous_word(self):
        self.assertNotEqual(display_key("Channel S"), display_key("Channels TV"))
        self.assertNotEqual(display_key("Channel S"), display_key("Channels"))

    def test_real_spelling_variants_still_match(self):
        self.assertEqual(display_key("Boishakhi"), display_key("Boishakhi TV"))
        self.assertEqual(display_key("Maasranga"), display_key("Maasranga TV"))

    def test_parenthetical_feeds_stay_distinct(self):
        self.assertNotEqual(display_key("Channel S (Bangladesh)"),
                            display_key("Channel S (United Kingdom)"))


class TestAGroupTitleDoesNotOutrankTheName(unittest.TestCase):
    """The owner's list filed the jagobd feed of Ananda TV - a Dhaka channel -
    under "Indian Bangla". Ingest turned that shelf label into country "in" and
    the channel landed in Others, absent from the Bangladesh screen."""

    def _one(self, group, name, tvg_id=""):
        tmp = Path(tempfile.mkdtemp()) / "x.m3u"
        tid = f' tvg-id="{tvg_id}"' if tvg_id else ""
        tmp.write_text(f'#EXTM3U\n#EXTINF:-1{tid} group-title="{group}",{name}\n'
                       f'https://example.com/{abs(hash(name))}.m3u8\n', encoding="utf-8")
        chans, _ = import_file(tmp, "t")
        return chans[0]

    def test_ananda_tv_from_an_indian_bangla_shelf_is_bangladeshi(self):
        ch = self._one("Indian Bangla", "Ananda TV")
        self.assertEqual((ch.category, ch.country), ("bangladesh", "bd"))

    def test_abp_ananda_stays_indian(self):
        self.assertFalse(is_bangladeshi("ABP Ananda", "in"))
        self.assertNotEqual(self._one("Indian Bangla", "ABP Ananda").category, "bangladesh")

    def test_a_diaspora_feed_keeps_its_foreign_country(self):
        from src.classify import country_for_strong_bd_name
        self.assertEqual(country_for_strong_bd_name("ATN Bangla UK", "gb", guessed=True), "gb")
        self.assertEqual(country_for_strong_bd_name(
            "Channel S (United Kingdom)", "gb", guessed=True), "gb")

    def test_a_declared_country_is_never_overridden(self):
        from src.classify import country_for_strong_bd_name
        self.assertEqual(country_for_strong_bd_name("Ananda TV", "in", guessed=False), "in")


class TestSpellingsOfOneName(unittest.TestCase):
    def test_spacing_glued_tv_and_romanisation(self):
        for a, b in (("Bangla Vision", "Banglavision"), ("R TV", "RTV"),
                     ("Ekushe TV", "Ekushey TV"), ("Somoy Tv", "Somoy TV")):
            self.assertEqual(display_key(a), display_key(b), (a, b))


class TestTheOwnersPlacementIsFinal(unittest.TestCase):
    """The owner moved Makkah Live, Medina Live and Madani Channel Bangla to
    Religious. Each carries a .bd canonical id and a Bangladeshi relay host,
    so every automatic rule would put them straight back."""

    def _one(self, group, name):
        tmp = Path(tempfile.mkdtemp()) / "x.m3u"
        tmp.write_text(f'#EXTM3U\n#EXTINF:-1 tvg-id="{name.replace(" ", "")}.bd" '
                       f'group-title="{group}",{name}\nhttps://example.com/a.m3u8\n',
                       encoding="utf-8")
        return import_file(tmp, "t")[0][0]

    def test_ingest_honours_the_decision_even_with_a_bd_id(self):
        for name, country in (("Makkah Live", "sa"), ("Medina Live", "sa"),
                              ("Madani Channel Bangla", "pk")):
            ch = self._one("Bangladesh", name)
            self.assertEqual((ch.category, ch.country), ("religious", country), name)

    def test_reclassification_honours_it_too(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
        import reclassify
        from src.models import Channel
        ch = Channel(id="x", name="Makkah Live", category="bangladesh", country="bd",
                     stream_url="https://example.com/a.m3u8")
        self.assertEqual(reclassify.intended(ch), "religious")

    def test_undecided_channels_are_untouched(self):
        self.assertEqual(self._one("Bangladesh", "Ekhon").category, "bangladesh")
        self.assertEqual(self._one("Bangladesh", "Global TV").category, "bangladesh")


class TestLegallyUnclearRuleWithdrawn(unittest.TestCase):
    """The owner withdrew the "legally unclear" rule on 15 December: a playlist
    brand name, a "paid" host and a personal app host no longer hold a channel."""

    def test_former_holds_are_published(self):
        from src import config
        from src.generators.live import LiveGenerator
        from src.models import Channel
        gen = LiveGenerator(config.load(use_cache=False), Path(tempfile.mkdtemp()))
        chans = [Channel(id=f"c{i}", name=n, category="general", status="ACTIVE",
                         stream_url=u, checks_total=40, checks_ok=40)
                 for i, (n, u) in enumerate((
                     ("M3U World 4K", "https://m3uworld4k.paid4k.workers.dev/index.m3u8"),
                     ("Telefe Salta", "https://canal11.unpocodeawita.workers.dev/t.m3u8"),
                     ("Some TV", "https://x.pages.dev/s.m3u8")))]
        pub, held = gen._partition(chans, allow_unverified=False)
        self.assertEqual(len(pub), 3, held)

    def test_reseller_brand_is_imported(self):
        tmp = Path(tempfile.mkdtemp()) / "x.m3u"
        tmp.write_text('#EXTM3U\n#EXTINF:-1 tvg-id="M3UWorld4K.bd" group-title="Bangladesh",'
                       'M3U World 4K\nhttps://m3uworld4k.paid4k.workers.dev/index.m3u8\n',
                       encoding="utf-8")
        chans, _ = import_file(tmp, "t")
        self.assertEqual(len(chans), 1)


class TestUnbalancedQuotesInExtinf(unittest.TestCase):
    def test_stray_quote_does_not_turn_attributes_into_the_name(self):
        tmp = Path(tempfile.mkdtemp()) / "x.m3u"
        tmp.write_text('#EXTM3U\n#EXTINF:-1 group-title="International News" '
                       'tvg-logo="https://i.imgur.com/8MRNFb9.png"",DW English (1080p)\n'
                       'https://example.com/dw/index.m3u8\n', encoding="utf-8")
        chans, _ = import_file(tmp, "t")
        self.assertEqual(len(chans), 1)
        self.assertTrue(chans[0].name.startswith("DW English"), chans[0].name)


class TestNoRelayExclusion(unittest.TestCase):
    """The owner ordered the pay-TV relay exclusion removed on 15 December:
    no channel is withheld for who distributes it."""

    def test_relayed_pay_tv_is_published(self):
        from src import config
        from src.generators.live import LiveGenerator
        from src.models import Channel
        gen = LiveGenerator(config.load(use_cache=False), Path(tempfile.mkdtemp()))
        ch = Channel(id="s", name="Sky Nature", category="documentary", status="ACTIVE",
                     stream_url="https://tvsen6.aynaott.com/x/index.m3u8",
                     checks_total=40, checks_ok=40)
        pub, held = gen._partition([ch], allow_unverified=False)
        self.assertEqual([c.id for c in pub], ["s"], held)

    def test_relayed_pay_tv_is_imported(self):
        tmp = Path(tempfile.mkdtemp()) / "x.m3u"
        tmp.write_text('#EXTM3U\n#EXTINF:-1 group-title="Sports",Star Sports 2\n'
                       'https://tvsen7.aynaott.com/x/index.m3u8\n'
                       '#EXTINF:-1 group-title="Movies",HBO\n'
                       'https://x.y.workers.dev/hbo.m3u8\n', encoding="utf-8")
        chans, stats = import_file(tmp, "t")
        self.assertEqual(sorted(c.name for c in chans), ["HBO", "Star Sports 2"], stats["rejected"])


class TestChannelIdsAreUnique(unittest.TestCase):
    """Two feeds of one channel on one host used to share an id (the id hashes
    the name and the HOST), and one of the pair lost its history every refresh."""

    def setUp(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
        import pipeline
        from src.models import Channel, stable_id
        self.give = pipeline.give_unique_ids
        self.Channel = Channel
        self.base = stable_id("ch", "ATN Bangla", "op.example")

    def _pair(self):
        mk = lambda path: self.Channel(id=self.base, name="ATN Bangla",
                                       stream_url=f"https://op.example/{path}/index.m3u8")
        return [mk("atnbangla"), mk("P3y2URgG7LDe")]

    def test_no_two_channels_share_an_id(self):
        chans = self._pair()
        self.give(chans, [])
        self.assertEqual(len({c.id for c in chans}), 2)

    def test_the_feed_with_history_keeps_the_original_id(self):
        old = self._pair()
        old[0].checks_total, old[1].checks_total = 3, 180    # the second is proven
        fresh = self._pair()
        renamed = self.give(fresh, old)
        self.assertEqual(fresh[1].id, self.base)
        self.assertEqual(renamed[fresh[0].id], self.base)

    def test_ids_do_not_move_between_runs(self):
        first = self._pair()
        self.give(first, [])
        second = self._pair()
        self.give(second, first)
        self.assertEqual([c.id for c in first], [c.id for c in second])


class TestHomeProbeCandidates(unittest.TestCase):
    """An alternative feed that played from the owner's network is adopted, and
    a home verdict only ever speaks for the URL it measured."""

    def _gen(self):
        from src import config
        from src.generators.live import LiveGenerator
        return LiveGenerator(config.load(use_cache=False), Path(tempfile.mkdtemp()))

    def test_candidate_that_played_at_home_is_adopted_and_published(self):
        import json
        from datetime import datetime, timezone
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
        import pipeline
        from src import config
        from src.models import Channel
        status = Path(tempfile.mkdtemp())
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        new = "http://103.205.133.14/hls/atnbangla.m3u8"
        (status / "home-probe.json").write_text(json.dumps({
            "results": {"atn": {"status": "ACTIVE", "url": new, "at": now}},
            "candidates": {"atn": {"name": "ATN Bangla", "url": new, "at": now}}}))
        ch = Channel(id="atn", name="ATN Bangla", category="bangladesh", country="bd",
                     status="OFFLINE", status_reason="HTTP 404 Not Found",
                     stream_url="https://tvsen5.aynaott.com/atnbangla/index.m3u8",
                     checks_total=265, checks_ok=179, consecutive_failures=40)
        saved = pipeline.STATUS_DIR
        pipeline.STATUS_DIR = status
        try:
            swaps = pipeline._adopt_home_candidates(config.load(use_cache=False), [ch])
        finally:
            pipeline.STATUS_DIR = saved
        self.assertEqual((len(swaps), ch.stream_url), (1, new))
        gen = self._gen()
        gen.load_home_probe(status / "home-probe.json")
        pub, held = gen._partition([ch], allow_unverified=False)
        self.assertEqual([c.id for c in pub], ["atn"], held)

    def test_a_verdict_on_another_url_does_not_count(self):
        from src.models import Channel
        gen = self._gen()
        gen.home_probe = {"x": {"status": "ACTIVE", "at": "", "reason": "",
                                "url": "https://old.example/a.m3u8"}}
        ch = Channel(id="x", name="X", stream_url="https://new.example/a.m3u8")
        self.assertEqual(gen._home_says(ch), "")
        ch.stream_url = "https://old.example/a.m3u8"
        self.assertEqual(gen._home_says(ch), "publish")


class TestEveryBangladeshiChannelInTheBangladeshTile(unittest.TestCase):
    """Owner, 15 December: no Bangladeshi channel parked anywhere else."""

    def _one(self, group, name, url, tvg=""):
        tmp = Path(tempfile.mkdtemp()) / "x.m3u"
        attr = f' tvg-id="{tvg}"' if tvg else ""
        tmp.write_text(f'#EXTM3U\n#EXTINF:-1{attr} group-title="{group}",{name}\n{url}\n',
                       encoding="utf-8")
        chans, _ = import_file(tmp, "t")
        return chans[0]

    def test_countryless_channel_on_a_bd_server_goes_to_bangladesh(self):
        ch = self._one("Islamic", "Some Bangla Channel", "https://app24.jagobd.com.bd/x/i.m3u8")
        self.assertEqual((ch.category, ch.country), ("bangladesh", "bd"))

    def test_declared_foreign_country_is_not_overridden_by_the_host(self):
        ch = self._one("Religious", "Holy Quran Saudi", "https://app24.jagobd.com.bd/q/i.m3u8",
                       tvg="HolyQuran.sa")
        self.assertNotEqual(ch.category, "bangladesh")

    def test_owner_placements_still_win(self):
        ch = self._one("Islamic", "Islamic TV", "https://app24.jagobd.com.bd/i/i.m3u8")
        self.assertEqual(ch.category, "religious")

    def test_bd_tvg_id_goes_to_bangladesh_whatever_the_group(self):
        ch = self._one("News", "Somoy News", "https://example.com/s.m3u8", tvg="SomoyNewsTV.bd")
        self.assertEqual(ch.category, "bangladesh")


class TestNoValidFeedIsDroppedAsADuplicate(unittest.TestCase):
    """Owner, 15 December: avoid duplicates without removing valid channels."""

    def test_same_name_same_server_different_path_both_kept(self):
        tmp = Path(tempfile.mkdtemp()) / "x.m3u"
        tmp.write_text('#EXTM3U\n'
                       '#EXTINF:-1 group-title="Bangladesh",Rajdhani TV\nhttps://s.example/a/index.m3u8\n'
                       '#EXTINF:-1 group-title="Bangladesh",Rajdhani TV\nhttps://s.example/b/index.m3u8\n'
                       '#EXTINF:-1 group-title="Bangladesh",Rajdhani TV\nhttps://s.example/b/index.m3u8\n',
                       encoding="utf-8")
        chans, stats = import_file(tmp, "t")
        # The exact repeat is one stream and goes; the second path is a feed.
        self.assertEqual(sorted(c.stream_url for c in chans),
                         ["https://s.example/a/index.m3u8", "https://s.example/b/index.m3u8"])
        self.assertEqual([d["on"] for d in stats["duplicates"]], ["url"])
