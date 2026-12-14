"""PDF input contract, against the exact worker overlay and a fictional résumé."""
import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, patch
import os
import unittest

from matcher_export import _pdf, resume_pdf, source_pdf_sections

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
        with TestClient(app) as client, patch("app.main.original_structure_document",
                new=AsyncMock(side_effect=AssertionError("PDF must not call the model"))) as parse:
            response=client.post("/api/v1/resumes/upload",files={"file":("resume.pdf",resume_pdf(SAMPLE),"application/pdf")})
            self.assertEqual(response.status_code,200,response.text)
            self.assertEqual(response.json()["processing_status"],"ready")
            self.assertEqual(parse.await_count,0)
            source = response.json()["resume_id"]
            job_upload = client.post("/api/v1/jobs/upload",json={"resume_id":source,
                   "job_descriptions":["Must have Python and pytest. Kubernetes is desirable."]})
            job_id = job_upload.json()["job_id"][0]
            with patch("app.main.ordinary_preview",new=AsyncMock(side_effect=AssertionError("No model rewrite for PDF"))):
                preview = client.post("/api/v1/resumes/improve/preview",json={"resume_id":source,"job_id":job_id})
            self.assertEqual(preview.status_code,200,preview.text)
            reviewed = preview.json()["data"]["resume_preview"]
            self.assertNotIn("Kubernetes",str(reviewed))
            with patch.object(resumes,"_generate_auxiliary_messages",AsyncMock(return_value=(None,None,None,[]))):
                confirmation = client.post("/api/v1/resumes/improve/confirm",json={"resume_id":source,"job_id":job_id,
                                      "improved_data":reviewed,"improvements":[]})
            self.assertEqual(confirmation.status_code,200,confirmation.text)
            self.assertTrue(confirmation.json()["data"]["resume_id"])
            other=client.post("/api/v1/resumes/upload",files={"file":("resume.pdf",resume_pdf({"personalInfo":{"name":"A"}}),"application/pdf")})
            self.assertEqual(other.status_code,422)
            self.assertEqual(parse.await_count,0)


    def test_unattested_claims_are_rejected_not_spliced_into_pdf_draft(self):
        from copy import deepcopy
        from app.services.private_grounded import grounded_order
        from app.services.private_pdf import extract_visible_text
        text = extract_visible_text(resume_pdf(SAMPLE))
        bad=deepcopy(SAMPLE)
        bad["additional"]={"technicalSkills":["Kubernetes"]}
        with self.assertRaises(ValueError):
            grounded_order(bad,text,"Kubernetes")
        self.assertEqual(grounded_order(SAMPLE,text,"Kubernetes"),SAMPLE)


    def test_long_pdf_reaches_approval_without_a_model(self):
        from app.main import app
        from app.services.private_pdf import extract_visible_text
        from fastapi.testclient import TestClient
        upload_pdf = _pdf([("name","Pat Example"),("heading","Professional experience")] +
                          [("text",f"Project {i:02d}: maintained Python APIs and automated integration tests for release schedules.")
                           for i in range(50)])
        self.assertGreater(len(extract_visible_text(upload_pdf)),4100)
        with TestClient(app) as client, patch("app.main.original_structure_document",
                new=AsyncMock(side_effect=AssertionError("PDF upload must not call the model"))), patch(
                "app.main.original_auxiliary", new=AsyncMock(side_effect=AssertionError("PDF approval must not call the model"))):
            response=client.post("/api/v1/resumes/upload",files={"file":("resume.pdf",upload_pdf,"application/pdf")})
            self.assertEqual(response.json()["processing_status"],"ready",response.text)
            source = response.json()["resume_id"]
            job_id = client.post("/api/v1/jobs/upload",json={"resume_id":source,
                     "job_descriptions":["Python APIs, Kubernetes, Terraform and release schedules."]}).json()["job_id"][0]
            preview = client.post("/api/v1/resumes/improve/preview",json={"resume_id":source,"job_id":job_id})
            self.assertEqual(preview.status_code,200,preview.text)
            reviewed=preview.json()["data"]["resume_preview"]
            sections=source_pdf_sections(reviewed)
            self.assertEqual(sections[-1][1],extract_visible_text(upload_pdf).splitlines())
            self.assertNotIn("Kubernetes",str(reviewed))
            self.assertTrue(resume_pdf(reviewed).startswith(b"%PDF"))
            approved=client.post("/api/v1/resumes/improve/confirm",json={"resume_id":source,"job_id":job_id,
                                 "improved_data":reviewed,"improvements":[]})
            self.assertEqual(approved.status_code,200,approved.text)
