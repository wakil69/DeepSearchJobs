import unittest
from unittest.mock import Mock, patch
from urllib.parse import urlsplit
from app import DISCOVERY_RESOURCES, Handler, discovery_body, shell, HOSTS

class DiscoveryTests(unittest.TestCase):
    def test_resource_links_are_public_https_and_distinct(self):
        links = [url for _, rows in DISCOVERY_RESOURCES for _, url, _ in rows]
        self.assertEqual(len(links), len(set(links)))
        self.assertTrue(all(urlsplit(url).scheme == "https" for url in links))
        for link in links:
            self.assertIn(link, discovery_body())
        self.assertIn("not verified jobs", discovery_body())

    def test_view_uses_existing_shell_and_navigation(self):
        self.assertIn('/jobs?view=discover', shell('', ''))
        rendered = shell('', discovery_body(), discovery_page=True)
        self.assertIn('<h1>Company discovery</h1>', rendered)
        self.assertIn('noindex,nofollow', rendered)
        self.assertIn('<div hidden>', rendered)
        self.assertIn('rel="noopener noreferrer"', rendered)

    def test_discovery_does_not_bypass_private_host_gate(self):
        handler = Handler.__new__(Handler)
        handler.headers = {"Host": "untrusted.example.test"}
        handler.path = "/jobs?view=discover"
        handler.server = Mock(snapshots=None)
        handler.send_body = Mock()
        with patch("app.search", side_effect=AssertionError("unexpected upstream request")):
            handler.do_GET()
        self.assertEqual(handler.send_body.call_args.args[0], 403)

    def test_route_never_queries_the_jobs_api(self):
        handler = Handler.__new__(Handler)
        handler.headers = {"Host": next(iter(HOSTS))}
        handler.path = "/jobs?view=discover"
        handler.server = Mock(snapshots=None)
        handler.send_body = Mock()
        with patch("app.search", side_effect=AssertionError("unexpected upstream request")):
            handler.do_GET()
        self.assertEqual(handler.send_body.call_args.args[0], 200)
        self.assertIn(b"Company discovery", handler.send_body.call_args.args[1])

if __name__ == "__main__":
    unittest.main()
