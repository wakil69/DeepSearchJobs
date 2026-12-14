"""Offline cryptographic verification with temporary RSA certificates."""
from email.message import Message
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time
from types import SimpleNamespace
import unittest

from matcher_google import GoogleBoundary, ISSUER, google_token_verifier

try:
    from google.auth import crypt, jwt
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
except ImportError:
    crypt = jwt = None


@unittest.skipUnless(jwt, "Install google-auth[cryptography] to exercise signature verification")
class SignatureTest(unittest.TestCase):
    def test_real_verifier_accepts_matching_key_and_rejects_other_key(self):
        good, bad = [rsa.generate_private_key(public_exponent=65537, key_size=2048) for _ in range(2)]
        trusted = good.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        aud = "fixture.apps.googleusercontent.com"
        calls = []

        def request(url, **kwargs):
            calls.append(url)
            return SimpleNamespace(status=200, data=json.dumps({"fixture-kid": trusted.decode()}).encode())

        now = int(time())
        claims = dict(iss=ISSUER, aud=aud, sub="10001", email="one@example.com",
                      email_verified=True, iat=now - 10, exp=now + 600)

        def header(key):
            signer = crypt.RSASigner(key, key_id="fixture-kid")
            msg = Message()
            msg["Authorization"] = "Bearer " + jwt.encode(signer, claims).decode("ascii")
            return msg

        with TemporaryDirectory() as tmp:
            identity = GoogleBoundary(audience=aud, allowed={"one@example.com": "matcher-one"},
                                      pins=Path(tmp) / "pins.sqlite", session_secret=b"y"*32,
                                      verify=google_token_verifier(request))
            identity.init_pins()
            self.assertEqual(identity.authenticate(header(good)).slot, "matcher-one")
            with self.assertRaises(PermissionError):
                identity.authenticate(header(bad))
            claims["aud"] = "another.apps.googleusercontent.com"
            with self.assertRaises(PermissionError):
                identity.authenticate(header(good))
            self.assertEqual(calls, ["https://www.googleapis.com/oauth2/v1/certs"] * 3)
