from io import BytesIO
import json
import unittest
from matcher_adapter import ResumeMatcher, MatcherUnavailable, csrf_token, resolve_slot, verify_csrf

FIRST = "11111111-1111-1111-1111-111111111111"
SECOND = "22222222-2222-2222-2222-222222222222"
JD = "70000000-0000-0000-0000-000000000000"
MAPPING = {"first@example.test": "matcher-one", "second@example.test": "matcher-two"}


class Response(BytesIO):
    def __init__(self, status, payload, mime="application/json"):
        super().__init__(payload)
        self.status = status
        self.mime = mime

    def getheader(self, name, default=""):
        return self.mime if name == "Content-Type" else default


class EngineHarness:
    def __init__(self):
        self.calls = []
        self.records = {"matcher-one": {FIRST: "sample-one"}, "matcher-two": {SECOND: "sample-two"}}

    def connect(self, slot, *, port, timeout):
        assert port == 8000 and timeout > 0
        harness = self
        class Connection:
            def request(self, method, route, body, headers):
                harness.calls.append((slot, method, route, body, headers))
                self.method, self.route, self.body = method, route, body
            def getresponse(self):
                records = harness.records[slot]
                requested = [ident for ident in (FIRST, SECOND) if ident in self.route]
                if requested and requested[0] not in records:
                    return Response(404, b'{}')
                if self.route.endswith("/pdf"):
                    return Response(200, b"%PDF-1.4 synthetic", "application/pdf")
                if self.route.endswith("/jobs/upload"):
                    assert json.loads(self.body)["resume_id"] in records
                    return Response(200, json.dumps({"job_id": [JD]}).encode())
                if self.route.endswith("/improve/preview"):
                    assert json.loads(self.body)["resume_id"] in records
                    return Response(200, b'{"data":{"resume_preview":{}}}')
                if self.route.endswith("/improve/confirm"):
                    sent = json.loads(self.body)
                    assert sent["resume_id"] in records
                    assert isinstance(sent["improvements"], list)
                    return Response(200, json.dumps({"data": {"resume_id": FIRST}}).encode())
                if self.route.endswith("/resumes/upload"):
                    assert b'filename="resume.pdf"' in self.body and b"%PDF-1.4" in self.body
                    return Response(200, b'{"processing_status":"ready"}')
                if requested:
                    value = records[requested[0]]
                    if self.method == "DELETE":
                        del records[requested[0]]
                    return Response(200, json.dumps({"data": value}).encode())
                return Response(403, b'{}')
            def close(self):
                pass
        return Connection()


class AdapterTests(unittest.TestCase):
    def test_unknown_or_ambiguous_identity_denied(self):
        for identity in ([], ["unknown@example.test"], ["FIRST@example.test,second@example.test"],
                         ["first@example.test", "second@example.test"]):
            with self.assertRaises(PermissionError):
                resolve_slot(identity, MAPPING)
        with self.assertRaises(PermissionError):
            resolve_slot(["first@example.test"], {**MAPPING, "collision@example.test": "matcher-one"})
        with self.assertRaises(PermissionError):
            ResumeMatcher("https://external.invalid")
        self.assertEqual(resolve_slot(["FIRST@example.test"], MAPPING), "matcher-one")

    def test_synthetic_resume_read_download_delete_never_switches_accounts(self):
        harness = EngineHarness()
        one = ResumeMatcher(resolve_slot(["first@example.test"], MAPPING), connect=harness.connect)
        two = ResumeMatcher(resolve_slot(["second@example.test"], MAPPING), connect=harness.connect)
        for client, own, other, value in [(one, FIRST, SECOND, "sample-one"), (two, SECOND, FIRST, "sample-two")]:
            self.assertEqual(client.original(own), {"data": value})
            for method in (client.original, client.download, client.delete):
                with self.assertRaises(MatcherUnavailable):
                    method(other)
            self.assertTrue(client.download(own).startswith(b"%PDF-"))
        self.assertEqual(one.delete(FIRST), {"data": "sample-one"})
        self.assertEqual(two.original(SECOND), {"data": "sample-two"})

    def test_input_limits_and_preview_calls_fixed_endpoints(self):
        harness = EngineHarness()
        one = ResumeMatcher("matcher-one", connect=harness.connect)
        for content, kind in [(b"wrong prefix", "pdf"), (b"%PDF-" + b"x" * (4 * 1024 * 1024), "pdf"), (b"test", "html")]:
            with self.assertRaises(MatcherUnavailable):
                one.upload(content, kind)
        with self.assertRaises(MatcherUnavailable):
            one.download("../config")
        self.assertEqual(harness.calls, [])
        self.assertEqual(one.upload(b"%PDF-1.4 mock", "pdf")["processing_status"], "ready")
        self.assertEqual(one.preview(FIRST, "Draft evidence from a synthetic listing.")[0], JD)
        self.assertEqual([(slot, method, route) for slot, method, route, *_ in harness.calls],
                         [("matcher-one", "POST", "/api/v1/resumes/upload"),
                          ("matcher-one", "POST", "/api/v1/jobs/upload"),
                          ("matcher-one", "POST", "/api/v1/resumes/improve/preview")])

    def test_confirm_includes_the_required_upstream_suggestions_field(self):
        engine = EngineHarness()
        one = ResumeMatcher("matcher-one", connect=engine.connect)
        self.assertEqual(one.confirm(FIRST, JD, {"summary": "Reviewed"})["data"]["resume_id"], FIRST)
        sent = json.loads(engine.calls[-1][3])
        self.assertEqual(sent["improvements"], [])

    def test_form_token_is_bound_to_account_operation_and_session(self):
        secret = b"x" * 32
        token = csrf_token(secret, "first@example.test", "delete", "session-one")
        self.assertTrue(verify_csrf(token, secret, "first@example.test", "delete", "session-one"))
        for email, operation, session in [
            ("first@example.test", "upload", "session-one"),
            ("first@example.test", "delete", "session-two"),
            ("second@example.test", "delete", "session-one"),
        ]:
            self.assertFalse(verify_csrf(token, secret, email, operation, session))
