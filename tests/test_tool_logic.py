"""Unit tests for the self-service tool logic. Run: python3 -m unittest discover tests"""
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# check_facebook imports Playwright at module level; stub it for unit tests.
playwright = types.ModuleType("playwright")
sync_api = types.ModuleType("playwright.sync_api")
sync_api.sync_playwright = object
playwright.sync_api = sync_api
sys.modules.setdefault("playwright", playwright)
sys.modules.setdefault("playwright.sync_api", sync_api)
try:
    import bs4  # noqa: F401
except ImportError:
    bs4 = types.ModuleType("bs4")
    bs4.BeautifulSoup = object
    sys.modules["bs4"] = bs4

import check_facebook
import manage_sources
import rss_monitor


class SourceKeyTest(unittest.TestCase):
    def test_facebook_profile(self):
        self.assertEqual(
            manage_sources.source_key("facebook", "https://www.facebook.com/BorisAkunin/"),
            "https://www.facebook.com/borisakunin")

    def test_facebook_post_link_identifies_profile(self):
        self.assertEqual(
            manage_sources.source_key(
                "facebook", "https://m.facebook.com/george.zotov.5/posts/123?ref=share"),
            "https://www.facebook.com/george.zotov.5")

    def test_facebook_profile_php(self):
        self.assertEqual(
            manage_sources.source_key(
                "facebook", "https://www.facebook.com/profile.php?id=100012345"),
            "https://www.facebook.com/profile.php?id=100012345")

    def test_facebook_group_rejected(self):
        with self.assertRaises(ValueError):
            manage_sources.source_key("facebook", "https://www.facebook.com/groups/123")

    def test_telegram_variants(self):
        for value in ("@prykhodkopolska", "t.me/prykhodkopolska",
                      "https://t.me/s/prykhodkopolska", "https://t.me/prykhodkopolska/635"):
            self.assertEqual(manage_sources.source_key("telegram", value), "prykhodkopolska")


class CandidateUrlsTest(unittest.TestCase):
    def test_vanity_gets_posts_fallback(self):
        self.assertEqual(
            check_facebook.candidate_urls("https://www.facebook.com/borisakunin"),
            ["https://www.facebook.com/borisakunin",
             "https://www.facebook.com/borisakunin/posts"])

    def test_profile_php_has_no_fallback(self):
        url = "https://www.facebook.com/profile.php?id=100012345"
        self.assertEqual(check_facebook.candidate_urls(url), [url])


class SourceHealthTest(unittest.TestCase):
    def config(self, failures=0):
        return {"pages": [{"name": "Dead", "url": "https://www.facebook.com/dead",
                           "enabled": True, "login_failures": failures}]}

    def test_third_login_wall_auto_disables(self):
        config = self.config(failures=2)
        changed, disabled = rss_monitor.update_source_health(
            config, [{"name": "Dead", "error": "FACEBOOK_LOGIN_REQUIRED"}], "2026-12-23T00:00:00+00:00")
        self.assertTrue(changed)
        self.assertEqual(disabled, ["Dead"])
        self.assertFalse(config["pages"][0]["enabled"])
        self.assertTrue(config["pages"][0]["auto_disabled"])

    def test_first_login_wall_only_counts(self):
        config = self.config()
        changed, disabled = rss_monitor.update_source_health(
            config, [{"name": "Dead", "error": "FACEBOOK_LOGIN_REQUIRED"}], "2026-12-23T00:00:00+00:00")
        self.assertTrue(changed)
        self.assertEqual(disabled, [])
        self.assertTrue(config["pages"][0]["enabled"])
        self.assertEqual(config["pages"][0]["login_failures"], 1)

    def test_productive_source_is_never_auto_disabled(self):
        config = self.config(failures=5)
        changed, disabled = rss_monitor.update_source_health(
            config, [{"name": "Dead", "error": "FACEBOOK_LOGIN_REQUIRED"}],
            "2026-12-23T00:00:00+00:00", productive_names={"Dead"})
        self.assertEqual(disabled, [])
        self.assertTrue(config["pages"][0]["enabled"])

    def test_success_resets_counter(self):
        config = self.config(failures=2)
        changed, disabled = rss_monitor.update_source_health(
            config, [{"name": "Dead", "error": None}], "2026-12-23T00:00:00+00:00")
        self.assertTrue(changed)
        self.assertEqual(config["pages"][0]["login_failures"], 0)


class CleanTextTest(unittest.TestCase):
    def test_signed_out_metadata_only_post_becomes_empty(self):
        raw = "2h, 2 hours ago, view post\nWednesday, December 23, 2026 at 2:11 PM\n2h\n\n·"
        self.assertEqual(rss_monitor.clean_text(raw, "Саша Кац"), "")

    def test_real_text_survives_header_cleaning(self):
        raw = "Peter Chernyshov\n2h\nНастоящий текст поста про Toyota и Lexus."
        self.assertEqual(
            rss_monitor.clean_text(raw, "Peter Chernyshov"),
            "Настоящий текст поста про Toyota и Lexus.")


class DeduplicateTest(unittest.TestCase):
    def test_rediscovery_keeps_earliest_url_and_date(self):
        text = "Я продолжаю ходить с работой в Лувр. Не поверите, кого я встретил в Египетском зале."
        old = {"url": "https://www.facebook.com/borisakunin/posts/pfbidOLD",
               "source": "Акунин", "text": text, "first_seen": "2026-12-23T17:11:44+00:00"}
        new = {"url": "https://www.facebook.com/borisakunin/posts/pfbidNEW",
               "source": "Акунин", "text": text, "first_seen": "2026-12-24T08:58:28+00:00"}
        kept, removed = rss_monitor.deduplicate_facebook_posts([new, old])
        self.assertEqual(removed, 1)
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0]["url"], old["url"])
        self.assertEqual(kept[0]["first_seen"], old["first_seen"])

    def test_series_posts_with_same_opening_phrase_stay_separate(self):
        a = {"url": "https://www.facebook.com/x/posts/1", "source": "Z",
             "text": "Однажды Георгий беседовал на Кубе со сторонниками Соединённых Штатов Америки. Дальше текст.",
             "first_seen": "2026-12-24T00:00:00+00:00"}
        b = {"url": "https://www.facebook.com/x/posts/2", "source": "Z",
             "text": "Однажды Георгий подтвердил на 100%, что повар из него никакой. Дальше другой текст.",
             "first_seen": "2026-12-24T01:00:00+00:00"}
        kept, removed = rss_monitor.deduplicate_facebook_posts([a, b])
        self.assertEqual((len(kept), removed), (2, 0))


class SourceFeedTest(unittest.TestCase):
    def test_slug_and_icon(self):
        self.assertEqual(
            rss_monitor.source_slug("facebook", "https://www.facebook.com/george.zotov.5"),
            "george-zotov-5")
        self.assertEqual(rss_monitor.source_slug("telegram", "prykhodkopolska"),
                         "prykhodkopolska")
        icon = rss_monitor.source_icon_svg("Акунин Чхартишвили", "borisakunin")
        self.assertIn("АЧ", icon)


if __name__ == "__main__":
    unittest.main()


class ImagesTest(unittest.TestCase):
    def test_post_html_includes_images(self):
        html = rss_monitor.post_html({"text": "Текст", "url": "https://example.com/p",
                                      "images": ["https://scontent.xx.fbcdn.net/a.jpg"]})
        self.assertIn('<img src="https://scontent.xx.fbcdn.net/a.jpg"', html)

    def test_feed_has_enclosure(self):
        item = {"text": "Текст поста", "url": "https://example.com/p", "source": "Автор",
                "first_seen": "2026-12-24T10:00:00+00:00",
                "images": ["https://cdn.example.com/a.jpg"]}
        xml = rss_monitor.build_feed([item], title="Facebook", site_url="https://facebook.com/",
                                     feed_url="https://example.com/feed.xml",
                                     description="d", icon_url="https://example.com/i.svg")
        self.assertIn(b'enclosure', xml)
        self.assertIn(b'https://cdn.example.com/a.jpg', xml)


class JunkPostTest(unittest.TestCase):
    def test_profile_picture_update_is_not_a_post(self):
        raw = ("Alex Grigoryev\nAccounts with a verified badge have been authenticated "
               "and can be Meta Verified subscribers or notable persons or brands.\n"
               "updated his profile picture.")
        self.assertEqual(rss_monitor.clean_text(raw, "Alex Grygoriev"), "")

    def test_real_text_survives_badge_line(self):
        raw = "Автор\nAccounts with a verified badge have been authenticated.\nНастоящий текст поста."
        self.assertIn("Настоящий текст", rss_monitor.clean_text(raw, "Автор"))


class TelegramReplyAndVideoTest(unittest.TestCase):
    def test_post_html_video_player(self):
        html = rss_monitor.post_html({
            "text": "Видео", "url": "https://t.me/x/1", "source_type": "telegram",
            "videos": ["https://cdn.example.com/v.mp4"],
            "images": ["https://cdn.example.com/p.jpg"]})
        self.assertIn('<video controls', html)
        self.assertIn('src="https://cdn.example.com/v.mp4"', html)
        self.assertIn('poster="https://cdn.example.com/p.jpg"', html)
