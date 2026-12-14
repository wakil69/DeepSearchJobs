import email.message
from http.client import HTTPConnection
from io import BytesIO
from pathlib import Path
import re
from secrets import token_hex
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from urllib.parse import urlencode
from zipfile import ZipFile

from pypdf import PdfReader
from matcher_google import GoogleBoundary
from matcher_listings import Listing
from matcher_portal import Portal
from matcher_queue import MatchQueue
from matcher_upload_guard import DOC_MIME, DOC_NS, OPC_REL
from matcher_workflow import MatcherWorkflow

REF = "/companies/fixture/jobs/example"
CLIENT = "fixture.apps.googleusercontent.com"
TOKENS = {"aaa.bbb.ccc": "one", "ddd.eee.fff": "two"}


class FixtureWorker:
    def __init__(self, label):
        self.label = label
        self.clear_workspace()

    def clear_workspace(self):
        self.records = {}

    def upload(self, document, kind):
        assert document.startswith(b"PK") and kind == "docx"
        ident = f"1{self.label}111111-1111-1111-1111-111111111111"
        return {"processing_status":"ready","resume_id":ident}

    def preview(self, source, description):
        assert source.startswith("1" + self.label) and description == "Python APIs"
        return f"2{self.label}111111-1111-1111-1111-111111111111", {"data": {"resume_preview": {
            "personalInfo": {"name":"Fictional Applicant " + self.label}, "summary":"Python engineer"}}}

    def confirm(self, source, job, review):
        assert source.startswith("1" + self.label) and job.startswith("2" + self.label)
        assert review["personalInfo"]["name"] == "Fictional Applicant " + self.label
        draft = f"3{self.label}111111-1111-1111-1111-111111111111"
        self.records[draft] = {"parent_id": source, "processed_resume": review}
        return {"data":{"resume_id":draft}}

    def original(self, approved):
        return {"data":self.records[approved]}


def make_docx():
    raw = BytesIO()
    with ZipFile(raw, "w") as z:
        z.writestr("[Content_Types].xml", f'<Types><Override PartName="/word/document.xml" ContentType="{DOC_MIME}"/></Types>')
        z.writestr("_rels/.rels", f'<Relationships xmlns="{OPC_REL}"><Relationship Target="word/document.xml"/></Relationships>')
        z.writestr("word/document.xml", f'<w:document xmlns:w="{DOC_NS}"><w:body><w:p/></w:body></w:document>')
    return raw.getvalue()


class TestPortal(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.now = 1000
        def verify(token, audience):
            ident = TOKENS[token]
            return {"iss": "https://accounts.google.com", "sub": ident, "aud": audience,
                    "email": f"{ident}@example.test", "email_verified": True, "iat": 1000, "exp": 2800}
        self.tenant = {"matcher-one": FixtureWorker("1"), "matcher-two": FixtureWorker("2")}
        root = Path(tmp.name)
        self.boundary = GoogleBoundary(audience=CLIENT, allowed={"one@example.test":"matcher-one",
                "two@example.test":"matcher-two"}, pins=root/"pins", session_secret=b"s"*32,
                verify=verify, clock=lambda:self.now)
        self.boundary.init_pins()
        queue = MatchQueue(root/"queue", clock=lambda:self.now)
        queue.initialize()
        self.workflow = MatcherWorkflow(queue, self.tenant.__getitem__,
            lambda path: Listing("Backend developer", "Fixture Co.", "Python APIs", "https://example.test"),
            clock=lambda:self.now, ttl=360)
        self.portal = Portal(("127.0.0.1",0), self.boundary, self.workflow,b"t"*32)
        thread = Thread(target=self.portal.serve_forever,daemon=True)
        thread.start()
        self.addCleanup(thread.join,3)
        self.addCleanup(self.portal.server_close)
        self.addCleanup(self.portal.shutdown)

    def req(self, route, user=None, *, method="GET", data=None, mime=None):
        headers = {"Content-Type":mime} if mime else {}
        if user:
            headers["Authorization"] = "Bearer " + tuple(TOKENS)[user-1]
        conn = HTTPConnection(*self.portal.server_address,timeout=5)
        try:
            conn.request(method,route,body=data,headers=headers)
            got = conn.getresponse()
            self.assertEqual(got.getheader("Cache-Control"),"private, no-store")
            return got.status, got.getheader("Location"), got.read()
        finally:
            conn.close()

    def tokens(self, html):
        return re.findall(b'name="csrf" value="([^"]+)"',html)

    def submit(self, user):
        status, _, html = self.req("/match?" + urlencode({"listing":REF}),user)
        self.assertEqual(status,200)
        csrf, = self.tokens(html)
        boundary = token_hex(15)
        delimiter = "--" + boundary + "\r\n"
        data = b"".join((delimiter.encode(), b'Content-Disposition: form-data; name="csrf"\r\n\r\n',
                         csrf,b"\r\n",delimiter.encode(),b'Content-Disposition: form-data; name="listing"\r\n\r\n',
                         REF.encode(),b"\r\n",delimiter.encode(),b'Content-Disposition: form-data; name="document"; filename="sample.docx"\r\nContent-Type: application/vnd.openxmlformats-officedocument.wordprocessingml.document\r\n\r\n',
                         make_docx(),f"\r\n--{boundary}--\r\n".encode()))
        status, location, _ = self.req("/match/start",user,method="POST",data=data,mime="multipart/form-data; boundary=" + boundary)
        self.assertEqual(status,303)
        return location

    def post(self, route, user, token, draft):
        return self.req(route,user,method="POST",data=urlencode({"csrf":token.decode(),"draft":draft}),mime="application/x-www-form-urlencoded")

    def test_real_http_upload_review_approval_pdf_and_isolation(self):
        self.assertEqual(self.req("/match")[0],403)
        one,two = self.submit(1),self.submit(2)
        self.workflow.tick()
        self.workflow.tick()
        for user,own,other in ((1,one,two),(2,two,one)):
            self.assertEqual(self.req(other,user)[0],404)
            self.assertEqual(self.req(other.replace("/draft","/pdf"),user)[0],404)
            _,_,html=self.req(own,user)
            self.assertIn(f"Fictional Applicant {user}".encode(),html)
            approve,erase=self.tokens(html)
            self.assertEqual(self.post("/match/approve",user,approve,other.split("=")[1])[0],404)
            self.assertEqual(self.post("/match/approve",3-user,approve,own.split("=")[1])[0],403)
            self.assertEqual(self.post("/match/approve",user,approve,own.split("=")[1])[0],303)
            self.workflow.tick()
            status,_,pdf=self.req(own.replace("/draft","/pdf"),user)
            self.assertEqual(status,200)
            self.assertIn(f"Fictional Applicant {user}",PdfReader(BytesIO(pdf)).pages[0].extract_text())
            self.assertEqual(self.post("/match/erase",user,erase,other.split("=")[1])[0],404)
            self.assertEqual(self.post("/match/erase",user,erase,own.split("=")[1])[0],200)
            self.workflow.tick()
            self.assertEqual(self.req(own,user)[0],404)
        self.assertTrue(all(not w.records for w in self.tenant.values()))

    def test_expired_draft_hidden_and_erased(self):
        loc = self.submit(1)
        self.workflow.tick()
        self.assertEqual(self.req(loc,1)[0],200)
        self.now += 361
        self.assertEqual(self.req(loc,1)[0],404)
        self.workflow.tick()
        self.assertNotIn("matcher-one", self.workflow.drafts)
