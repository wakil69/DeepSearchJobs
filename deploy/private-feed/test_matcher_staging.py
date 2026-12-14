from contextlib import closing
"""End-to-end HTTP tests with mocked Google and two distinct Matcher services."""
from contextlib import ExitStack, contextmanager
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import sqlite3
from tempfile import TemporaryDirectory
import threading
import unittest
from urllib.parse import urlencode
from uuid import uuid4

from matcher_adapter import ResumeMatcher
from matcher_staging import Account, ISSUER, StagingHTTP, mock_proxy_headers

SECRET = b"synthetic-tests-only-not-a-production-secret"
ACCOUNT_A = Account(ISSUER, "fictional-101", "1" * 32)
ACCOUNT_B = Account(ISSUER, "fictional-202", "2" * 32)
ACCOUNT_C = Account(ISSUER, "fictional-303", "3" * 32)
MAPPING = {ACCOUNT_A.stable_key: "matcher-one", ACCOUNT_B.stable_key: "matcher-two"}


class MockMatcher(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def reply(self, payload, status=200, mime="application/json"):
        raw = json.dumps(payload).encode() if mime == "application/json" else payload
        self.send_response(status)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Content-Type", mime)
        self.end_headers()
        self.wfile.write(raw)

    def db(self):
        return sqlite3.connect(self.server.db_path)

    def do_POST(self):
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        ident = str(uuid4())
        with closing(self.db()) as db, db:
            if self.path == "/api/v1/resumes/upload":
                if b"%PDF-" not in raw:
                    return self.reply({}, 422)
                db.execute("insert into resumes values (?, ?)", (ident, self.server.label))
                return self.reply({"resume_id": ident, "processing_status": "ready"})
            req = json.loads(raw)
            src = req.get("resume_id")
            if db.execute("select label from resumes where id=?", (src,)).fetchone() is None:
                return self.reply({}, 404)
            if self.path == "/api/v1/jobs/upload":
                db.execute("insert into jobs values (?, ?)", (ident, src))
                return self.reply({"job_id": [ident]})
            if db.execute("select id from jobs where id=? and source=?", (req.get("job_id"), src)).fetchone() is None:
                return self.reply({}, 404)
            if self.path == "/api/v1/resumes/improve/preview":
                return self.reply({"data": {"resume_preview": {"summary": self.server.label + " fictional draft"}}})
            if self.path == "/api/v1/resumes/improve/confirm":
                if req.get("improved_data") != {"summary": self.server.label + " fictional draft"}:
                    return self.reply({}, 422)
                db.execute("insert into resumes values (?, ?)", (ident, "Approved " + self.server.label))
                return self.reply({"data": {"resume_id": ident}})
        self.reply({}, 404)

    def do_GET(self):
        match = re.fullmatch(r"/api/v1/resumes/([a-f0-9-]+)/pdf", self.path)
        with closing(self.db()) as db, db:
            row = db.execute("select label from resumes where id=?", (match[1],)).fetchone() if match else None
            if row:
                return self.reply(("%PDF-1.4 " + row[0]).encode(), mime="application/pdf")
        self.reply({}, 404)

    def do_DELETE(self):
        match = re.fullmatch(r"/api/v1/resumes/([a-f0-9-]+)", self.path)
        with closing(self.db()) as db, db:
            if match and db.execute("delete from resumes where id=?", (match[1],)).rowcount:
                return self.reply({"deleted": True})
        self.reply({}, 404)


@contextmanager
def running(server):
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        th.join(3)


class StagingTests(unittest.TestCase):
    def setUp(self):
        self.resources = ExitStack()
        self.addCleanup(self.resources.close)
        work = Path(self.resources.enter_context(TemporaryDirectory()))
        self.mockers = {}
        for slot, label in [("matcher-one", "Fixture Alpha"), ("matcher-two", "Fixture Beta")]:
            path = work / (slot + ".sqlite")
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("create table resumes (id primary key, label)")
                db.execute("create table jobs (id primary key, source)")
            engine = ThreadingHTTPServer(("127.0.0.1", 0), MockMatcher)
            engine.db_path, engine.label = path, label
            self.mockers[slot] = self.resources.enter_context(running(engine))
        def dial(slot, port, timeout):
            self.assertEqual(port, 8000)
            return HTTPConnection("127.0.0.1", self.mockers[slot].server_port, timeout)
        self.gate = self.resources.enter_context(running(
            StagingHTTP(SECRET, MAPPING, lambda slot: ResumeMatcher(slot, connect=dial))))

    def request(self, account, method, path, form=None, extra=None, old=None, signed_method=None, signed_path=None):
        conn = HTTPConnection("127.0.0.1", self.gate.server_port, timeout=4)
        sid_lookup = {x.session: x for x in (ACCOUNT_A, ACCOUNT_B, ACCOUNT_C)}
        # The fake Google ingress uses only its server-side session record. An
        # email query value, browser identity field, or slot cannot grant access.
        verified = sid_lookup.get(account.session) if account else None
        headers = mock_proxy_headers(verified, SECRET, signed_method or method, signed_path or path, now=old) if verified else {}
        headers.update(extra or {})
        body = None
        if form is not None:
            body = urlencode(form).encode()
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        try:
            conn.request(method, path, headers=headers, body=body)
            res = conn.getresponse()
            self.assertEqual(res.getheader("Cache-Control"), "private, no-store")
            mime = res.getheader("Content-Type")
            return res.status, res.read(), mime
        finally:
            conn.close()

    def hidden(self, body, form_path, field):
        form = re.search(rb'<form method="post" action="' + form_path.encode() + rb'">(.*?)</form>', body)
        self.assertIsNotNone(form)
        value = re.search(rb'name="' + field.encode() + rb'" value="([^"]+)"', form[1])
        self.assertIsNotNone(value)
        return value[1].decode()

    def open_preview(self, user, label):
        code, home, _ = self.request(user, "GET", "/match")
        self.assertEqual(code, 200)
        token = self.hidden(home, "/match/preview", "csrf")
        code, preview, _ = self.request(user, "POST", "/match/preview", {"csrf": token})
        self.assertEqual(code, 200)
        self.assertIn(label, preview)
        draft = self.hidden(preview, "/match/confirm", "draft")
        return draft, {op: self.hidden(preview, "/match/" + op, "csrf") for op in ("confirm","delete")}

    def test_real_http_synthetic_workflow_denies_cross_account_approve_export_delete(self):
        a, forms_a = self.open_preview(ACCOUNT_A, b"Fixture Alpha")
        b, forms_b = self.open_preview(ACCOUNT_B, b"Fixture Beta")
        self.assertNotEqual(a, b)
        for me, own, others, forms, label in [
            (ACCOUNT_A, a, b, forms_a, b"Fixture Alpha"),
            (ACCOUNT_B, b, a, forms_b, b"Fixture Beta"),
        ]:
            code, own_preview, _ = self.request(me, "GET", "/match/draft?draft=" + own)
            self.assertEqual(code, 200)
            self.assertIn(label, own_preview)
            self.assertEqual(self.request(me, "GET", "/match/draft?draft=" + others)[0], 404)
            code, home, _ = self.request(me, "GET", "/match")
            self.assertIn(own.encode(), home)
            self.assertNotIn(others.encode(), home)
            for op in ("confirm", "delete"):
                path = "/match/" + op
                code, _, _ = self.request(me, "POST", path, {"draft": others, "csrf": forms[op]})
                self.assertEqual(code, 404)
            self.assertEqual(self.request(me, "GET", "/match/pdf?draft=" + others)[0], 404)
            self.assertEqual(self.request(me, "GET", "/match/pdf?draft=" + own)[0], 404)
            code, _, _ = self.request(me, "POST", "/match/confirm", {"draft": own, "csrf": forms["confirm"]})
            self.assertEqual(code, 200)
            code, pdf, mime = self.request(me, "GET", "/match/pdf?draft=" + own)
            self.assertEqual((code, mime), (200, "application/pdf"))
            self.assertEqual(pdf, b"%PDF-1.4 Approved " + label)
        for me, own, other, forms in [(ACCOUNT_A, a, b, forms_a), (ACCOUNT_B, b, a, forms_b)]:
            self.assertEqual(self.request(me, "GET", "/match/pdf?draft=" + other)[0], 404)
            self.assertEqual(self.request(me, "POST", "/match/delete", {"draft": own, "csrf": forms["delete"]})[0], 200)
            self.assertEqual(self.request(me, "GET", "/match/pdf?draft=" + own)[0], 404)
        for service in self.mockers.values():
            with closing(sqlite3.connect(service.db_path)) as db, db:
                self.assertEqual(db.execute("select count(*) from resumes").fetchone(), (0,))

    def test_duplicate_verified_identity_header_is_rejected(self):
        conn = HTTPConnection("127.0.0.1", self.gate.server_port, timeout=4)
        try:
            conn.putrequest("GET", "/match")
            for name, value in mock_proxy_headers(ACCOUNT_A, SECRET, "GET", "/match").items():
                conn.putheader(name, value)
            conn.putheader("x-verified-subject", ACCOUNT_B.subject)
            conn.endheaders()
            self.assertEqual(conn.getresponse().status, 403)
        finally:
            conn.close()

    def test_identity_is_stable_subject_not_email_and_requires_proxy_signature(self):
        for account, extra, old, signed_method, signed_path in [
            (None, {"x-verified-subject": ACCOUNT_A.subject}, None, None, None),
            (ACCOUNT_A, {"x-verified-subject": ACCOUNT_B.subject}, None, None, None),
            (ACCOUNT_A, {}, 12345, None, None),
            (ACCOUNT_A, {}, None, "POST", None),
            (ACCOUNT_A, {}, None, None, "/other"),
            (ACCOUNT_C, {"x-forwarded-email": "known@example.test"}, None, None, None),
        ]:
            self.assertEqual(self.request(account,"GET","/match",extra=extra,old=old,signed_method=signed_method,signed_path=signed_path)[0], 403)
        self.assertEqual(self.request(ACCOUNT_A, "GET", "/match", extra={"x-forwarded-email": "changed@example.test"})[0], 200)
        self.assertEqual(self.request(ACCOUNT_A,"POST","/match/preview",form={"csrf":"bad"})[0], 403)

if __name__ == "__main__":
    unittest.main()
