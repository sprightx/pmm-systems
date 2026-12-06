"""Unit tests for the deterministic layers. Run: python -m unittest discover tests"""
import tomllib
import unittest

from watch import config
from watch.crawl import Robots, Scope, normalise_url, page_type, compile_page_types, url_key
from watch.extract import extract
from watch.gate import _tier_changes
from watch.render import matrix_is_current


class RobotsTest(unittest.TestCase):
    TXT = """
User-agent: GPTBot
Allow: /

User-agent: *
Disallow: */search/*
Disallow: /en-us/
Disallow: */careers/*
Allow: */careers/$

Sitemap: https://example.com/sitemap.xml
"""

    def test_wildcards_and_longest_match(self):
        r = Robots(self.TXT, "competitor-watch/0.1")
        self.assertFalse(r.allowed("https://example.com/es/search/foo"))
        self.assertFalse(r.allowed("https://example.com/en-us/pricing"))
        self.assertFalse(r.allowed("https://example.com/careers/berlin-job"))
        self.assertTrue(r.allowed("https://example.com/careers/"))
        self.assertTrue(r.allowed("https://example.com/pricing/"))
        self.assertEqual(r.sitemaps, ["https://example.com/sitemap.xml"])

    def test_specific_group_not_applied_to_us(self):
        r = Robots("User-agent: badbot\nDisallow: /\n", "competitor-watch/0.1")
        self.assertTrue(r.allowed("https://example.com/anything"))


class ExtractTest(unittest.TestCase):
    PAGE = """<html lang="en"><head><title>Pricing | X</title>
<meta name="description" content="Plans and prices"></head><body>
<nav><a href="/a">Menu item</a></nav>
<div id="onetrust-banner">We use cookies</div>
<main><h1>Simple pricing</h1><p>{body}</p><img src="x.png"><br></main>
<script>var x = "<p>not text</p>";</script>
<footer>Footer links © 2026</footer></body></html>"""

    def test_strips_chrome_and_is_stable(self):
        html = self.PAGE.format(body="Pay per booking. " * 20)
        a, b = extract(html), extract(html)
        self.assertEqual(a["hash"], b["hash"])
        self.assertNotIn("Menu item", a["text"])
        self.assertNotIn("cookies", a["text"])
        self.assertNotIn("not text", a["text"])
        self.assertNotIn("Footer", a["text"])
        self.assertEqual(a["meta"]["h1"], "Simple pricing")
        self.assertEqual(a["meta"]["title"], "Pricing | X")
        self.assertEqual(a["flags"], [])

    def test_over_stripping_falls_back_and_flags(self):
        # the article's lesson: a site wraps all content in a class we treat as chrome
        html = '<html><body><div class="consent-wrapper"><p>' + "Real content here. " * 30 + "</p></div></body></html>"
        ex = extract(html)
        self.assertIn("fallback_extract", ex["flags"])
        self.assertIn("Real content", ex["text"])

    def test_short_page_flagged(self):
        ex = extract("<html><body><p>Hi</p></body></html>")
        self.assertIn("short_extract", ex["flags"])

    def test_void_tag_with_chrome_class_does_not_swallow_page(self):
        html = '<html><body><input class="cookie-toggle"><p>' + "Visible text. " * 30 + "</p></body></html>"
        self.assertIn("Visible text", extract(html)["text"])


class ScopeTest(unittest.TestCase):
    def test_scope_and_types(self):
        reg = config.load_registry()
        perk = reg["competitors"]["perk"]
        s = Scope(perk)
        self.assertTrue(s.in_scope("https://www.perk.com/es/precios/"))
        self.assertFalse(s.in_scope("https://www.perk.com/de/preise/"))
        self.assertFalse(s.in_scope("https://www.perk.com/en-us/pricing/"))
        self.assertFalse(s.in_scope("https://www.perk.com/guide.pdf"))
        rules = compile_page_types(perk["page_types"])
        self.assertEqual(page_type("https://www.perk.com/travelperk-vs-bizaway/", perk["home_paths"], rules), "comparison")
        self.assertEqual(page_type("https://www.perk.com/pricing/", perk["home_paths"], rules), "pricing")
        self.assertEqual(page_type("https://www.perk.com/it/", perk["home_paths"], rules), "home")

    def test_url_identity(self):
        self.assertEqual(url_key("https://X.com/a/"), url_key("https://x.com/a"))
        self.assertEqual(normalise_url("https://x.com/a?utm=1#top"), "https://x.com/a")


class GateTest(unittest.TestCase):
    def _scan(self, **ch):
        base = {"added": [], "removed": [], "resolved": [], "changed": [], "meta_changed": []}
        base.update(ch)
        return {"changes": base}

    def test_tiers(self):
        tiers = {c["url"]: c["tier"] for c in _tier_changes(self._scan(
            added=[{"url": "p", "type": "pricing"}, {"url": "b", "type": "blog"}, {"url": "c", "type": "case_study"}],
            resolved=[{"url": "w", "type": "other", "via": "watch", "was": 404}],
            changed=[
                {"url": "k", "type": "product", "similarity": 0.4, "old_chars": 1000, "new_chars": 1500},
                {"url": "n", "type": "product", "similarity": 0.995, "old_chars": 1000, "new_chars": 1003},
                {"url": "l", "type": "blog", "similarity": 0.5, "old_chars": 1000, "new_chars": 400},
            ],
            meta_changed=[{"url": "m", "type": "home", "fields": {"title": ["a", "b"]}}],
        ), {})}
        self.assertEqual(tiers, {"p": "T1", "b": "T3", "c": "T2", "w": "T1", "k": "T2", "n": "T0", "l": "T3", "m": "T2"})


class ClaimStoreTest(unittest.TestCase):
    def test_writer_round_trips(self):
        for comp, data in config.load_all_claims().items():
            text = config.dump_claims(data)
            self.assertEqual(tomllib.loads(text)["claims"], data["claims"], comp)

    def test_matrix_is_generated(self):
        self.assertTrue(matrix_is_current(), "matrix.md was edited by hand or not regenerated")


if __name__ == "__main__":
    unittest.main()
