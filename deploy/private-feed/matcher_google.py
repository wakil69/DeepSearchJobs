"""Google account boundary for the private Matcher gateway.

Only call GoogleBoundary on the private, OAuth2 Proxy-facing listener. Configure
that proxy to pass its ID token as Authorization, not the access token, and
remove that header at the public edge before forwarding to the proxy. Do not
expose the gateway directly. The verified email authorizes initial enrollment;
only its pinned Google subject and the configured slot can access stored data.
"""
from contextlib import closing
from dataclasses import dataclass
import hashlib
import hmac
import os
import re
import sqlite3
from time import time

from matcher_adapter import EMAIL, SLOTS

ISSUER = "https://accounts.google.com"
TOKEN = re.compile(r"Bearer ([A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)\Z")
SUBJECT = re.compile(r"[A-Za-z0-9._-]{1,255}\Z")


@dataclass(frozen=True)
class Identity:
    subject: str
    slot: str
    session: str

    @property
    def key(self):
        return ISSUER + "|" + self.subject


class GoogleBoundary:
    def __init__(self, *, audience, allowed, pins, session_secret, verify, clock=time):
        if not isinstance(audience, str) or not audience.endswith(".apps.googleusercontent.com"):
            raise ValueError("Expected the dedicated Google Web client ID")
        if not isinstance(session_secret, bytes) or len(session_secret) < 32:
            raise ValueError("Missing session key")
        if not allowed or any(not isinstance(k, str) or not EMAIL.fullmatch(k) for k in allowed):
            raise ValueError("Invalid account configuration")
        slots = list(allowed.values())
        if not set(slots) <= SLOTS or len(set(slots)) != len(slots):
            raise ValueError("One private slot per account")
        self.audience, self.allowed, self.pins = audience, dict(allowed), os.fspath(pins)
        self.session_secret, self.verify, self.clock = session_secret, verify, clock

    def init_pins(self):
        # The deployment owns the dedicated private parent directory. Don't
        # share this volume with the job feed or upstream model containers.
        fd = os.open(self.pins, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            if os.fstat(fd).st_mode & 0o077:
                raise ValueError("Enrollment database is not private")
        finally:
            os.close(fd)
        with closing(sqlite3.connect(self.pins, timeout=3)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS google_pins "
                       "(slot TEXT PRIMARY KEY, subject TEXT UNIQUE NOT NULL)")

    def authenticate(self, headers):
        values = headers.get_all("Authorization")
        if not values or len(values) != 1 or len(values[0]) > 12288:
            raise PermissionError("Sign in required")
        match = TOKEN.fullmatch(values[0])
        if not match:
            raise PermissionError("Sign in required")
        jwt = match[1]
        try:
            claims = self.verify(jwt, self.audience)
        except Exception:
            # Never include a library error or token in logs or the response.
            raise PermissionError("Google sign-in could not be verified") from None
        now = int(self.clock())
        if (not isinstance(claims, dict)
                or claims.get("iss") not in ("accounts.google.com", ISSUER)
                or claims.get("aud") != self.audience
                or claims.get("azp", self.audience) != self.audience
                or claims.get("email_verified") is not True
                or type(claims.get("iat")) is not int or type(claims.get("exp")) is not int
                or claims["iat"] > now + 30 or claims["exp"] <= now
                or not 0 < claims["exp"] - claims["iat"] <= 7200
                or not isinstance(claims.get("sub"), str) or not SUBJECT.fullmatch(claims["sub"])
                or not isinstance(claims.get("email"), str)):
            raise PermissionError("Resume access denied")
        email = claims["email"].casefold()
        if not EMAIL.fullmatch(email) or email not in self.allowed:
            raise PermissionError("Resume access denied")
        slot, subject = self.allowed[email], claims["sub"]
        with closing(sqlite3.connect(self.pins, timeout=3)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            pin = db.execute("SELECT subject FROM google_pins WHERE slot=?", (slot,)).fetchone()
            if pin is not None and pin[0] != subject:
                raise PermissionError("Resume access denied")
            if pin is None:
                try:
                    db.execute("INSERT INTO google_pins VALUES (?, ?)", (slot, subject))
                except sqlite3.IntegrityError:
                    raise PermissionError("Resume access denied") from None
        session = hmac.new(self.session_secret, jwt.encode("ascii"), hashlib.sha256).hexdigest()
        return Identity(subject, slot, session)


def google_token_verifier(request):
    """A google-auth transport with CA validation and caching is injected."""
    from google.oauth2.id_token import verify_oauth2_token

    def verify(token, audience):
        return verify_oauth2_token(token, request, audience=audience, clock_skew_in_seconds=0)
    return verify
