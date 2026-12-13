import unittest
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
                          'title':'<script>alert(1)</script>'})
        self.assertIn('&lt;script&gt;', result)
        self.assertNotIn('<script>', result)
        self.assertIn('noopener noreferrer', result)
        self.assertIn('&quot; autofocus', app.shell('" autofocus', ''))
    def test_ignores_expired_listing(self):
        now = datetime.now(timezone.utc).timestamp()
        self.assertEqual(app.row({'expiryDate': now - 120,
                                  'applicationLink':'https://example.com/jobs'}), '')
    def test_sign_out_only_in_google_mode(self):
        with patch.object(app, 'SIGN_OUT', False):
            self.assertNotIn('/oauth2/sign_out', app.shell('', ''))
        with patch.object(app, 'SIGN_OUT', True):
            self.assertIn('/oauth2/sign_out', app.shell('', ''))
