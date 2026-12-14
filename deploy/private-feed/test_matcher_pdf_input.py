"""PDF input contract, against the exact worker overlay and a fictional résumé."""
import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, patch
import os
import unittest

from matcher_export import _pdf, resume_pdf

SAMPLE = {"personalInfo":{"name":"Pat Example","location":"Bengaluru"},
          "workExperience":[{"title":"Software Engineer","company":"Fictional Lab","years":"2023 - 2025",
                             "description":["Wrote Python APIs, PostgreSQL queries, and tests with pytest."]}]}


class PDFInputTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = TemporaryDirectory()
        cls.env = patch.dict(os.environ, {"DATA_DIR":cls.temp.name})
        cls.env.start()

    @classmethod
    def tearDownClass(cls):
        cls.env.stop()
        cls.temp.cleanup()

    def test_limited_worker_extracts_pdf_and_rejects_empty_text(self):
        from app.services.private_pdf import PDFRejected, extract_in_subprocess
        out = asyncio.run(extract_in_subprocess(resume_pdf(SAMPLE)))
        for word in ("Pat Example","Fictional Lab","Python","PostgreSQL","pytest"):
            self.assertIn(word,out)
        with self.assertRaises(PDFRejected):
            asyncio.run(extract_in_subprocess(resume_pdf({"personalInfo":{"name":"A"}})))
        with self.assertRaises(PDFRejected):
            asyncio.run(extract_in_subprocess(_pdf([("text","Fictional sixth page needs human review.")] * 220)))

    def test_actual_upload_endpoint_with_fictional_pdf(self):
        from app.main import app
        from app.routers import resumes
        from app.database import db
        from fastapi.testclient import TestClient
        self.assertTrue(Path(db.db_path).is_relative_to(self.temp.name))
        with TestClient(app) as client, patch.object(resumes,"parse_resume_to_json",AsyncMock(return_value=SAMPLE)) as parse:
            response=client.post("/api/v1/resumes/upload",files={"file":("resume.pdf",resume_pdf(SAMPLE),"application/pdf")})
            self.assertEqual(response.status_code,200,response.text)
            self.assertEqual(response.json()["processing_status"],"ready")
            self.assertIn("Pat Example",parse.call_args.args[0])
            other=client.post("/api/v1/resumes/upload",files={"file":("resume.pdf",resume_pdf({"personalInfo":{"name":"A"}}),"application/pdf")})
            self.assertEqual(other.status_code,422)
            self.assertEqual(parse.await_count,1)
