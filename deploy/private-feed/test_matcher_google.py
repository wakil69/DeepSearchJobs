from email.message import Message
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from matcher_google import GoogleBoundary, ISSUER


class GoogleBoundaryTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.audience = "fixture.apps.googleusercontent.com"
        self.claims = dict(iss=ISSUER, aud=self.audience, sub="1001",
                           email="one@example.com", email_verified=True, iat=900, exp=1800)
        self.boundary = GoogleBoundary(
            audience=self.audience, allowed={"one@example.com": "matcher-one", "two@example.com": "matcher-two"},
            pins=Path(tmp.name) / "pins.sqlite", session_secret=b"x"*32,
            verify=lambda jwt, audience: self.claims if jwt == "a.b.c" else self.invalid(),
            clock=lambda: 1000)
        self.boundary.init_pins()

    def invalid(self):
        raise ValueError("Do not reflect private verifier errors")

    def authenticate(self, *tokens):
        headers = Message()
        for token in tokens or ("Bearer a.b.c",):
            headers["Authorization"] = token
        headers["X-Verified-Subject"] = "9999"
        return self.boundary.authenticate(headers)

    def test_trusts_verified_subject_not_raw_headers_and_pins_it(self):
        account = self.authenticate()
        self.assertEqual((account.subject, account.slot), ("1001", "matcher-one"))
        self.assertEqual(self.authenticate(), account)
        self.claims["sub"] = "9999"
        with self.assertRaises(PermissionError):
            self.authenticate()

    def test_no_cross_account_subject_reuse(self):
        self.authenticate()
        self.claims["email"] = "two@example.com"
        with self.assertRaises(PermissionError):
            self.authenticate()
        self.claims["sub"] = "2001"
        self.assertEqual(self.authenticate().slot, "matcher-two")

    def test_missing_duplicate_or_bad_tokens(self):
        for tokens in (("Bearer invalid",), ("Bearer a.b.c", "Bearer a.b.c"),
                       ("Bearer fake.b.c",), ("Bearer " + "a"*12300,)):
            with self.subTest(tokens=len(tokens)), self.assertRaises(PermissionError):
                self.authenticate(*tokens)
        with self.assertRaises(PermissionError):
            self.boundary.authenticate(Message())

    def test_bad_google_claims_fail_closed(self):
        for key, value in (("email_verified", False), ("email_verified", "true"),
                           ("iss", "https://example.com"), ("azp", "other"),
                           ("aud", "other"), ("iat", 1100), ("exp", 1000),
                           ("email", "stranger@example.com")):
            before = self.claims.copy()
            self.claims[key] = value
            with self.subTest(key=key), self.assertRaises(PermissionError):
                self.authenticate()
            self.claims = before
