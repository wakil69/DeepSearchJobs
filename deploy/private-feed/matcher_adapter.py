"""Private adapter for a future per-account Resume Matcher deployment.

Do not wire this module to public routes until trusted Google identity
routing, separate data volumes, no egress and CSRF are verified. No direct
browser access to upstream APIs is intended.
"""
import base64
import hashlib
import hmac
from http.client import HTTPConnection
import json
import re
from secrets import token_hex
from urllib.parse import urlencode

SLOTS = frozenset({"matcher-one", "matcher-two"})
MAX_RESUME_BYTES = 4 * 1024 * 1024
MAX_RESPONSE_BYTES = 8 * 1024 * 1024
MAX_DESCRIPTION_CHARS = 16000
UUID = re.compile(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}\Z")
EMAIL = re.compile(r"[a-z0-9.+_-]{1,80}@[a-z0-9.-]{1,130}\Z")


class MatcherUnavailable(ValueError):
    """A safe error that may be shown without upstream private data."""


class DocumentUnreadable(MatcherUnavailable):
    """Upload could not be converted safely to text."""


def resolve_slot(verified_google_emails, mapping):
    """Resolve one authenticated principal from a trusted proxy hop.

    This function does not itself establish that the proxy or the header is
    trusted. Validate both there, not from an arbitrary incoming HTTP request.
    """
    if not isinstance(verified_google_emails, list) or len(verified_google_emails) != 1:
        raise PermissionError("Resume access denied")
    raw = verified_google_emails[0]
    if not isinstance(raw, str) or not EMAIL.fullmatch(raw.casefold()):
        raise PermissionError("Resume access denied")
    values = list(mapping.values())
    if not set(values) <= SLOTS or len(set(values)) != len(values):
        raise PermissionError("Resume access denied")
    slot = mapping.get(raw.casefold())
    if slot not in SLOTS:
        raise PermissionError("Resume access denied")
    return slot


def csrf_token(secret, verified_email, operation, session_binding):
    """Bind a form token to the account, operation and non-public session nonce."""
    values = [verified_email, operation, session_binding]
    if len(secret) < 32 or not all(isinstance(x, str) and x for x in values):
        raise ValueError("Invalid form configuration")
    message = json.dumps(values, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(hmac.digest(secret, message, hashlib.sha256)).decode()


def verify_csrf(token, secret, verified_email, operation, session_binding):
    expected = csrf_token(secret, verified_email, operation, session_binding)
    return isinstance(token, str) and token.isascii() and hmac.compare_digest(token, expected)


def require_id(value):
    if not isinstance(value, str) or not UUID.fullmatch(value):
        raise MatcherUnavailable("Invalid resume or listing reference")
    return value


class ResumeMatcher:
    """Current upstream API subset with no generic forwarding or public URLs."""

    def __init__(self, slot, *, connect=HTTPConnection):
        if slot not in SLOTS:
            raise PermissionError("Resume access denied")
        self._slot = slot
        self._connect = connect

    def _request(self, method, path, body=None, mime="application/json", expected="application/json", timeout=12):
        conn = self._connect(self._slot, port=8000, timeout=timeout)
        try:
            conn.request(method, "/api/v1" + path, body=body,
                         headers={"Content-Type": mime, "Accept": expected})
            res = conn.getresponse()
            if res.status == 422 and path == "/resumes/upload":
                raise DocumentUnreadable("Could not extract text from this document.")
            if res.status not in {200, 201}:
                raise MatcherUnavailable("Matcher could not complete this request")
            if res.getheader("Content-Type", "").split(";", 1)[0] != expected:
                raise MatcherUnavailable("Matcher returned an unexpected response")
            raw = res.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                raise MatcherUnavailable("Matcher response exceeded its limit")
            if expected == "application/pdf":
                if not raw.startswith(b"%PDF-"):
                    raise MatcherUnavailable("Matcher returned an invalid PDF")
                return raw
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise MatcherUnavailable("Matcher returned an unexpected response")
            return data
        except (OSError, ValueError) as exc:
            if isinstance(exc, MatcherUnavailable):
                raise
            raise MatcherUnavailable("Matcher is temporarily unavailable") from exc
        finally:
            conn.close()

    def upload(self, document, kind):
        types = {"pdf": ("%PDF-", "application/pdf"),
                 "docx": ("PK", "application/vnd.openxmlformats-officedocument.wordprocessingml.document")}
        if (kind not in types or not isinstance(document, bytes)
                or not 0 < len(document) <= MAX_RESUME_BYTES):
            raise MatcherUnavailable("Upload a PDF or DOCX up to 4 MB")
        prefix, mime = types[kind]
        if not document.startswith(prefix.encode()):
            raise MatcherUnavailable("Document does not match its file type")
        boundary = "rm" + token_hex(16)
        body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
                f"filename=\"resume.{kind}\"\r\nContent-Type: {mime}\r\n\r\n").encode()
        body += document + f"\r\n--{boundary}--\r\n".encode()
        return self._request("POST", "/resumes/upload", body,
                             f"multipart/form-data; boundary={boundary}", timeout=245)

    def preview(self, resume_id, job_description):
        require_id(resume_id)
        if not isinstance(job_description, str) or not 0 < len(job_description.strip()) <= MAX_DESCRIPTION_CHARS:
            raise MatcherUnavailable("Missing or invalid job description")
        saved = self._request("POST", "/jobs/upload", json.dumps({
            "job_descriptions": [job_description.strip()], "resume_id": resume_id,
        }).encode())
        job_ids = saved.get("job_id")
        if not isinstance(job_ids, list) or len(job_ids) != 1:
            raise MatcherUnavailable("Matcher returned an unexpected listing reference")
        job_id = require_id(job_ids[0])
        response = self._request("POST", "/resumes/improve/preview", json.dumps({
            "resume_id": resume_id, "job_id": job_id,
        }).encode(), timeout=245)
        return job_id, response

    def confirm(self, resume_id, job_id, reviewed, *, improvements=None):
        require_id(resume_id)
        require_id(job_id)
        if not isinstance(reviewed, dict):
            raise MatcherUnavailable("No reviewed draft provided")
        if improvements is None:
            improvements = []
        if not isinstance(improvements, list) or len(improvements) > 100:
            raise MatcherUnavailable("Invalid reviewed suggestions")
        payload = json.dumps({"resume_id": resume_id, "job_id": job_id, "improved_data": reviewed,
                              "improvements": improvements}).encode()
        if len(payload) > 256000:
            raise MatcherUnavailable("Reviewed draft is too large")
        return self._request("POST", "/resumes/improve/confirm", payload, timeout=245)

    def download(self, resume_id):
        return self._request("GET", "/resumes/" + require_id(resume_id) + "/pdf",
                             expected="application/pdf", timeout=90)

    def download_reviewed(self, resume_id, parent_id):
        from matcher_export import resume_pdf

        require_id(resume_id)
        require_id(parent_id)
        entry = self.original(resume_id).get("data")
        if (not isinstance(entry, dict) or entry.get("resume_id") != resume_id
                or entry.get("parent_id") != parent_id or resume_id == parent_id):
            raise MatcherUnavailable("No approved tailored resume found")
        try:
            return resume_pdf(entry.get("processed_resume"))
        except ValueError as exc:
            raise MatcherUnavailable(str(exc)) from None

    def original(self, resume_id):
        return self._request("GET", "/resumes?" + urlencode({"resume_id": require_id(resume_id)}))

    def clear_workspace(self):
        if self._request("DELETE", "/workspace", timeout=10).get("cleared") is not True:
            raise MatcherUnavailable("Could not clear the private workspace")

    def delete(self, resume_id):
        return self._request("DELETE", "/resumes/" + require_id(resume_id))
