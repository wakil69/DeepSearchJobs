import email.message
import json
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
from matcher_export import resume_pdf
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
        assert (kind == "docx" and document.startswith(b"PK")) or (kind == "pdf" and document.startswith(b"%PDF-"))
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
        self.records[draft] = {"resume_id":draft,"parent_id": source,
                               "raw_resume":{"content_type":"json","content":json.dumps(review)},
                               "processed_resume": {**review,"sectionMeta":[{"displayName":"Added by read view"}]}}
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
        self.selections = []
        def listing(selection):
            self.selections.append(selection)
            return Listing("Backend developer", "Fixture Co.", "Python APIs", "https://example.test")
        self.workflow = MatcherWorkflow(queue, self.tenant.__getitem__, listing,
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

    def submit(self, user, *, kind="docx", ref=REF):
        view = {"listing":ref}
        status, _, html = self.req("/match?" + urlencode(view),user)
        self.assertEqual(status,200)
        csrf, = self.tokens(html)
        boundary = token_hex(15)
        fields = [(x,v.encode()) for x,v in view.items()] + [("csrf",csrf),("document",make_docx() if kind == "docx" else resume_pdf({"personalInfo":{"name":"Fictional applicant"}}))]
        data = []
        for key,value in fields:
            filename = f'; filename="sample.{kind}"' if key == "document" else ""
            data.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"{filename}\r\n\r\n'.encode() + value + b"\r\n")
        data.append(f"--{boundary}--\r\n".encode())
        status, location, _ = self.req("/match/start",user,method="POST",data=b"".join(data),mime="multipart/form-data; boundary=" + boundary)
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


    def test_draft_is_made_for_the_chosen_listing_only(self):
        self.assertIn(b"Choose a job first",self.req("/match",1)[2])
        self.assertEqual(self.req("/match?role=Backend",1)[0],400)
        loc = self.submit(1)
        self.assertIn(b"the job you chose",self.req(loc,1)[2])
        self.workflow.tick()
        self.assertEqual(self.selections,[REF])
        self.assertEqual(self.req("/match?" + urlencode({"listing":REF}),1)[1],loc)
        status,_,html = self.req("/match?" + urlencode({"listing":REF + "-other"}),1)
        self.assertEqual(status,409)
        self.assertIn(b"draft for another job",html)
        self.assertNotIn(b'type="file"',html)
        _,_,html = self.req(loc,1)
        self.assertIn(b"Tailored for <strong>Backend developer</strong>",html)
        approve,_ = self.tokens(html)
        self.post("/match/approve",1,approve,loc.split("=")[1])
        self.workflow.tick()
        self.assertIn(b'href="https://example.test" target="_blank" rel="noopener noreferrer">Apply for this job',self.req(loc,1)[2])

    def test_pdf_queues_for_the_chosen_listing(self):
        loc = self.submit(1, kind="pdf")
        self.workflow.tick()
        self.assertEqual(self.selections,[REF])
        self.assertIn(b"Review your tailored draft",self.req(loc,1)[2])

    def test_google_access_check_cannot_take_uploads(self):
        self.portal.allow_uploads = False
        self.assertEqual(self.req("/match")[0],403)
        status,_,body=self.req("/match",1)
        self.assertEqual(status,200)
        self.assertIn(b"Google access confirmed",body)
        self.assertNotIn(b'type="file"',body)
        self.assertEqual(self.req("/match/start",1,method="POST",data=b"invalid")[0],404)


    def test_original_pdf_is_exact_and_account_private(self):
        loc = self.submit(1, kind="pdf")
        original = loc.replace("/draft","/original")
        status,_,data = self.req(original,1)
        self.assertEqual(status,200)
        self.assertEqual(data,resume_pdf({"personalInfo":{"name":"Fictional applicant"}}))
        self.assertEqual(self.req(original,2)[0],404)
        self.assertEqual(self.req(original)[0],403)
        self.workflow.tick()
        _,_,html = self.req(loc,1)
        self.assertIn(b"Download original PDF (unchanged)",html)
        _,erase=self.tokens(html)
        self.assertEqual(self.post("/match/erase",1,erase,loc.split("=")[1])[0],200)
        self.assertEqual(self.req(original,1)[0],404)
