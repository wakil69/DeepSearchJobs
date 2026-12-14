"""Loopback-only Matcher acceptance harness. Mock identities and data only.

Never expose this server publicly. Real Google verification and upstream
containers are deliberately outside this synthetic staging harness.
"""
from dataclasses import dataclass
import hashlib
import hmac
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
from secrets import token_hex
from time import time
from urllib.parse import parse_qs, urlsplit

from matcher_adapter import MatcherUnavailable, csrf_token, verify_csrf, require_id, SLOTS

ISSUER = "https://accounts.google.com"
REQUIRED = ("x-verified-issuer", "x-verified-subject", "x-private-session", "x-private-issued", "x-private-signature")
IDENT = re.compile(r"[A-Za-z0-9._-]{1,255}")
SESSION = re.compile(r"[a-f0-9]{32}")
DRAFT = re.compile(r"[a-f0-9]{32}")
FIXTURE_PDF = b"%PDF-1.4\nSynthetic test document.\n%%EOF"
FIXTURE_JOB = "Synthetic India-only role. Required skills: Python testing and API design."


@dataclass(frozen=True)
class Account:
    issuer: str
    subject: str
    session: str

    @property
    def stable_key(self):
        return self.issuer + "|" + self.subject


def _mac(secret, values):
    return hmac.new(secret, json.dumps(values, separators=(",", ":")).encode(), hashlib.sha256).hexdigest()


def mock_proxy_headers(account, key, method, path, now=None):
    """Only the simulated trusted ingress calls this. It ignores browser identity headers."""
    issued = str(int(time() if now is None else now))
    values = (account.issuer, account.subject, account.session, issued)
    return dict(zip(REQUIRED, (*values, _mac(key, (*values, method, path)))))


def verified_account(headers, key, method, path, now=None):
    values = [headers.get_all(h) for h in REQUIRED]
    if not all(v is not None and len(v) == 1 for v in values):
        raise PermissionError("Login required")
    issuer, subject, session, issued, sig = (v[0] for v in values)
    if issuer != ISSUER or not IDENT.fullmatch(subject) or not SESSION.fullmatch(session):
        raise PermissionError("Login required")
    if (not re.fullmatch(r"[0-9]{1,12}", issued)
            or abs(int(time() if now is None else now) - int(issued)) > 30
            or not re.fullmatch(r"[a-f0-9]{64}", sig)):
        raise PermissionError("Login required")
    if not hmac.compare_digest(sig, _mac(key, (issuer, subject, session, issued, method, path))):
        raise PermissionError("Login required")
    return Account(issuer, subject, session)


class StagingHTTP(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, secret, slots, engine, *, port=0):
        if not isinstance(secret, bytes) or len(secret) < 32:
            raise ValueError("Use a random signing key")
        if not set(slots.values()) <= SLOTS or len(set(slots.values())) != len(slots):
            raise ValueError("Each account requires its own matcher")
        self.secret, self.slots, self.engine = secret, dict(slots), engine
        self.workspaces = {k: {} for k in slots}
        from threading import Lock
        self.operation_lock = Lock()
        super().__init__(("127.0.0.1", port), StagingHandler)


class StagingHandler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(5)

    def log_message(self, *_):
        pass

    def send_private(self, status, text, mime="text/html; charset=utf-8"):
        body = text.encode() if isinstance(text, str) else text
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "private, no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'none'; form-action 'self'; frame-ancestors 'none'")
        self.send_header("X-Robots-Tag", "noindex, nofollow")
        self.send_header("Referrer-Policy", "no-referrer")
        if mime == "application/pdf":
            self.send_header("Content-Disposition", 'attachment; filename="synthetic-resume.pdf"')
        self.end_headers()
        self.wfile.write(body)

    def form(self, path, fields, label):
        token = csrf_token(self.server.secret, self.account.stable_key, path, self.account.session)
        fields = {"csrf": token, **fields}
        hidden = "".join(
            f'<input type="hidden" name="{escape(k, quote=True)}" value="{escape(v, quote=True)}">'
            for k, v in fields.items()
        )
        return f'<form method="post" action="{path}">{hidden}<button>{escape(label)}</button></form>'

    def form_values(self, path):
        if self.headers.get_all("Transfer-Encoding") or self.headers.get_content_type() != "application/x-www-form-urlencoded":
            raise ValueError("Invalid form")
        sizes = self.headers.get_all("Content-Length") or []
        if len(sizes) != 1 or not re.fullmatch(r"[0-9]{1,4}", sizes[0]) or int(sizes[0]) > 2048:
            raise ValueError("Invalid form")
        args = parse_qs(self.rfile.read(int(sizes[0])).decode(), strict_parsing=True, max_num_fields=5)
        if any(len(v) != 1 for v in args.values()):
            raise ValueError("Invalid form")
        data = {k: v[0] for k, v in args.items()}
        if not verify_csrf(data.get("csrf"), self.server.secret, self.account.stable_key, path, self.account.session):
            raise PermissionError("Invalid form session")
        return data

    def get_draft(self, ident):
        if not isinstance(ident, str) or not DRAFT.fullmatch(ident) or ident not in self.workspace:
            raise LookupError("Draft not found")
        return self.workspace[ident]

    def show_draft(self, draft_id, draft):
        if draft.get("confirmed"):
            return self.page("Draft approved", f'<a href="/match/pdf?draft={draft_id}">Download PDF</a>' +
                             self.form("/match/delete", {"draft": draft_id}, "Delete draft"))
        return self.page("Review fictional draft",
                         f'<pre>{escape(json.dumps(draft["review"], ensure_ascii=False))}</pre>' +
                         self.form("/match/confirm", {"draft": draft_id}, "Approve this draft") +
                         self.form("/match/delete", {"draft": draft_id}, "Delete draft"))

    def handle_stage(self):
        try:
            if len(self.path) > 512:
                raise ValueError("Invalid path")
            self.account = verified_account(self.headers, self.server.secret, self.command, self.path)
            slot = self.server.slots.get(self.account.stable_key)
            if slot is None:
                raise PermissionError("Login required")
            self.workspace = self.server.workspaces[self.account.stable_key]
            self.matcher = self.server.engine(slot)
            url = urlsplit(self.path)
            route = url.path
            if self.command == "GET":
                if route == "/match" and not url.query:
                    return self.page("Hosted Matcher (synthetic staging)",
                                     "<p>No real resumes or services are used here.</p>" +
                                     self.form("/match/preview", {}, "Preview a fictional resume") +
                                     "".join(f'<p><a href="/match/draft?draft={i}">Open draft</a></p>'
                                             for i in list(self.workspace)))
                if route == "/match/draft":
                    query = parse_qs(url.query, strict_parsing=True, max_num_fields=1)
                    draft_id = query.get("draft", [""])[0]
                    return self.show_draft(draft_id, self.get_draft(draft_id))
                if route == "/match/pdf":
                    query = parse_qs(url.query, strict_parsing=True, max_num_fields=1)
                    draft = self.get_draft(query.get("draft", [""])[0])
                    if not draft.get("confirmed"):
                        raise LookupError("Draft not found")
                    return self.send_private(200, self.matcher.download(draft["confirmed"]), "application/pdf")
                raise LookupError("Not found")
            if url.query or route not in {"/match/preview", "/match/confirm", "/match/delete"}:
                raise LookupError("Not found")
            inputs = self.form_values(route)
            if not self.server.operation_lock.acquire(blocking=False):
                return self.send_private(429, "Matcher busy. Try again shortly.")
            try:
                if route == "/match/preview":
                    if len(self.workspace) >= 4:
                        return self.send_private(409, "Delete an older draft first.")
                    upload = self.matcher.upload(FIXTURE_PDF, "pdf")
                    if upload.get("processing_status") != "ready":
                        raise MatcherUnavailable("Fictional resume is not ready")
                    source_id = require_id(upload.get("resume_id"))
                    job, result = self.matcher.preview(source_id, FIXTURE_JOB)
                    review = result.get("data", {}).get("resume_preview")
                    if not isinstance(review, dict):
                        raise MatcherUnavailable("Invalid resume preview")
                    draft_id = token_hex(16)
                    self.workspace[draft_id] = {"source": source_id, "job": job, "review": review}
                    return self.show_draft(draft_id, self.workspace[draft_id])
                draft_id = inputs.get("draft")
                draft = self.get_draft(draft_id)
                if route == "/match/confirm":
                    if not draft.get("confirmed"):
                        confirmed = self.matcher.confirm(draft["source"], draft["job"], draft["review"])
                        draft["confirmed"] = require_id(confirmed.get("data", {}).get("resume_id"))
                    return self.show_draft(draft_id, draft)
                if confirmed := draft.get("confirmed"):
                    self.matcher.delete(confirmed)
                self.matcher.delete(draft["source"])
                del self.workspace[draft_id]
                return self.page("Draft deleted", '<a href="/match">Back to Matcher</a>')
            finally:
                self.server.operation_lock.release()
        except PermissionError:
            self.send_private(403, "Private access only.")
        except LookupError:
            self.send_private(404, "Not found.")
        except MatcherUnavailable:
            self.send_private(502, "Matcher unavailable.")
        except (OSError, ValueError):
            self.send_private(400, "Invalid request.")

    def page(self, title, body):
        title = escape(title)
        return self.send_private(200, f'<!doctype html><html lang="en"><meta charset="utf-8">'
                                      f'<title>{title}</title><main><h1>{title}</h1>{body}</main></html>')

    do_GET = handle_stage
    do_POST = handle_stage
