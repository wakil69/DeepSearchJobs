"""Fixed, TLS-verified Google certificate transport for google-auth."""
from dataclasses import dataclass
from threading import Lock
from time import monotonic
from urllib.request import Request, build_opener
import json
import re

from app import NoRedirect

GOOGLE_CERTS = "https://www.googleapis.com/oauth2/v1/certs"


@dataclass(frozen=True)
class CertResponse:
    status: int
    data: bytes
    headers: dict


class GoogleCertificates:
    def __init__(self, *, transport=None, clock=monotonic):
        self.transport = transport or build_opener(NoRedirect()).open
        self.clock = clock
        self.cache = None
        self.expires = 0
        self.lock = Lock()

    def __call__(self, url, method="GET", body=None, headers=None, timeout=None, **kwargs):
        if url != GOOGLE_CERTS or method != "GET" or body is not None:
            raise ValueError("Unknown Google certificate endpoint")
        with self.lock:
            now = self.clock()
            if self.cache is not None and now < self.expires:
                return self.cache
            req = Request(GOOGLE_CERTS, headers={"Accept":"application/json"})
            with self.transport(req, timeout=5) as response:
                if response.status != 200 or response.headers.get_content_type() != "application/json":
                    raise ValueError("Google certificates unavailable")
                raw = response.read(65_537)
                control = response.headers.get("Cache-Control", "")
            if not 0 < len(raw) <= 65_536:
                raise ValueError("Invalid Google certificate data")
            certs = json.loads(raw)
            if (not isinstance(certs, dict) or not 1 <= len(certs) <= 16
                    or any(not isinstance(value, str) or not value.startswith("-----BEGIN CERTIFICATE-----")
                           for value in certs.values())):
                raise ValueError("Invalid Google certificate data")
            ttl = re.search(r"(?:^|,\s*)max-age=(\d{1,8})(?:,|$)",control)
            self.expires = now + (min(300,int(ttl[1])) if ttl else 0)
            self.cache = CertResponse(200, raw, {"content-type":"application/json"})
            return self.cache
