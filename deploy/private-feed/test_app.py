import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen
from datetime import datetime, timezone
from unittest.mock import patch
import app

class FeedTests(unittest.TestCase):
    def test_rejects_unsafe_application_links(self):
        for url in ('javascript:alert(1)', 'http://example.com/jobs',
                    'https://user@example.com/jobs', 'https://example.com/\n',
                    'https://bad.example\\@example.com'):
            self.assertEqual(app.safe_link(url), '')
    def test_escapes_feed_and_query(self):
        result = app.row({'applicationLink':'https://example.com/jobs',
                          'locationRestrictions':['India'], 'title':'<script>alert(1)</script>'})
        self.assertIn('&lt;script&gt;', result)
        self.assertNotIn('<script>', result)
        self.assertIn('noopener noreferrer', result)
        self.assertIn('&quot; autofocus', app.shell('" autofocus', ''))
    def test_ignores_expired_listing(self):
        now = datetime.now(timezone.utc).timestamp()
        self.assertEqual(app.row({'expiryDate': now - 120, 'locationRestrictions':['India'],
                                  'applicationLink':'https://example.com/jobs'}), '')
    def test_requires_explicit_india_eligibility(self):
        listing = {"applicationLink": "https://example.com/jobs", "title": "Eligible listing"}
        for tags in (None, [], ["Worldwide"], ["India", "Worldwide"], ["Asia"], ["Indonesia"], "India"):
            self.assertEqual(app.row({**listing, "locationRestrictions": tags}), "")
        for tags in (["India"], ["Argentina", "India"], [" in "], ["IND"]):
            self.assertIn("India eligible", app.row({**listing, "locationRestrictions": tags}))

    def test_sign_out_only_in_google_mode(self):
        with patch.object(app, 'SIGN_OUT', False):
            self.assertNotIn('/oauth2/sign_out', app.shell('', ''))
        with patch.object(app, 'SIGN_OUT', True):
            self.assertIn('/oauth2/sign_out', app.shell('', ''))


class ExperienceTests(unittest.TestCase):
    def test_provider_filter_and_scope(self):
        params = parse_qs(urlsplit(app.search_url("AI Engineer", 2, "mid-senior")).query)
        self.assertEqual(params, {
            "country": ["IN"], "exclude_worldwide": ["true"], "q": ["AI Engineer"], "page": ["2"],
            "ai_training": ["hide"], "seniority": ["Mid-level,Senior"],
        })
        for level in ("", "invalid"):
            self.assertNotIn("seniority", parse_qs(urlsplit(app.search_url("AI", 1, level)).query))

    def test_only_displays_declared_levels(self):
        listing = {"applicationLink": "https://example.com/jobs", "title": "Senior Engineer", "locationRestrictions": ["India"]}
        self.assertIn("Experience not listed", app.row(listing))
        listing["seniority"] = ["Mid-level", "Senior", "<bogus>"]
        rendered = app.row(listing)
        self.assertIn("Mid-level / Senior", rendered)
        self.assertNotIn("bogus", rendered)

    def test_request_renders_selection_and_filter_persists_on_next_page(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with patch.object(app, "search", return_value={"jobs": [], "totalCount": 25}) as search:
                base = f"http://127.0.0.1:{server.server_port}"
                def get(path):
                    with urlopen(Request(base + path, headers={"Host":"127.0.0.1:8307"}), timeout=3) as response:
                        return response.read().decode()
                html = get("/jobs?q=AI&experience=mid")
                search.assert_called_once_with("AI", 1, "mid")
                self.assertIn('value="mid" selected', html)
                self.assertIn('page=2&amp;experience=mid', html)
                self.assertIn("No matching listings", html)
                get("/jobs?q=AI&experience=unsafe")
                self.assertEqual(search.call_args.args, ("AI", 1, ""))
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


class InlinePDFTest(unittest.TestCase):
    def test_enabled_pdf_form_preserves_filters_and_posts_to_matcher(self):
        import app
        from unittest.mock import patch
        with patch.object(app,"MATCHER_LINK",True):
            html=app.shell('AI "Platform"',"<p>Jobs here</p>","mid")
        self.assertIn('id="jobs-pdf-upload"',html)
        self.assertIn('action="/match/start"',html)
        self.assertIn('name="role" value="AI &quot;Platform&quot;"',html)
        self.assertIn('name="experience" value="mid"',html)
        self.assertIn('accept=".pdf,application/pdf"',html)
        self.assertIn('/match/jobs-upload.js',html)
        with patch.object(app,"MATCHER_LINK",False):
            self.assertNotIn('id="jobs-pdf-upload"',app.shell("Engineer","",""))
