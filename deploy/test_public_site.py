"""The marketing page must remain independent of the private Jobs service."""
import re
import unittest
from html.parser import HTMLParser
from pathlib import Path


ROOT = Path(__file__).parent / "public-site"


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags = []

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))


class PublicLandingTest(unittest.TestCase):
    def setUp(self):
        self.page = Page()
        self.html = (ROOT / "index.html").read_text()
        self.page.feed(self.html)
        self.styles = (ROOT / "landing.css").read_text()

    def test_no_private_or_external_resources(self):
        allowed_links = {"#main", "#tour", "https://signalworklabs.dev/",
                         "https://jobs.signalworklabs.dev/"}
        for tag, attrs in self.page.tags:
            self.assertNotIn(tag, {"script", "iframe", "form", "input", "object", "embed", "base"})
            self.assertFalse(any(k.startswith("on") for k in attrs))
            self.assertFalse(any(k in attrs for k in ("src", "srcset", "ping", "action")))
            if "href" in attrs:
                self.assertIn(attrs["href"], allowed_links if tag == "a" else {"landing.css"})
        self.assertNotRegex(self.styles, re.compile(r"@import|url\s*\(", re.I))
        self.assertNotRegex(self.html, r"https?://[^\s\"<>]+/(api|oauth2|match|jobs)/")

    def test_unpublished_preview_is_not_indexable(self):
        metadata = [a for t, a in self.page.tags if t == "meta"]
        self.assertIn({"name": "robots", "content": "noindex, nofollow"}, metadata)
        self.assertFalse(any(t == "link" and a.get("rel") == "canonical" for t, a in self.page.tags))
        self.assertTrue(any(a.get("http-equiv") == "Content-Security-Policy" and
                            "default-src 'none'" in a.get("content", "") and
                            "form-action 'none'" in a.get("content", "") for a in metadata))

    def test_examples_and_motion_fallback(self):
        self.assertEqual(sum(t == "h1" for t, _ in self.page.tags), 1)
        self.assertIn("Fictional example", self.html)
        self.assertEqual(self.html.count("Illustrative preview"), 4)
        self.assertIn("prefers-reduced-motion:reduce", self.styles)
        self.assertIn("animation:none!important", self.styles)
        self.assertIn("@supports(animation-timeline:view())", self.styles)


if __name__ == "__main__":
    unittest.main()
