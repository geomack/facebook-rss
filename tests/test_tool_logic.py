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

    def test_success_resets_counter(self):
        config = self.config(failures=2)
        changed, disabled = rss_monitor.update_source_health(
            config, [{"name": "Dead", "error": None}], "2026-12-23T00:00:00+00:00")
        self.assertTrue(changed)
        self.assertEqual(config["pages"][0]["login_failures"], 0)


if __name__ == "__main__":
    unittest.main()
