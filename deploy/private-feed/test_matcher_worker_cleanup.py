"""Run against a worker context with the exact audited upstream backend."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest


class TestWorkerCleanup(unittest.TestCase):
    def test_private_workspace_reset_clears_resume_job_and_improvement(self):
        from unittest.mock import patch
        with TemporaryDirectory() as tmp, patch.dict(os.environ, {"DATA_DIR": tmp}):
            from app.database import db
            from app.main import app
            from fastapi.testclient import TestClient
            self.assertTrue(Path(db.db_path).is_relative_to(tmp), "Use an ephemeral fixture")
            with TestClient(app) as client:
                original = db.create_resume("fictional DOCX", is_master=True)["resume_id"]
                job = db.create_job("fictional Job", original)["job_id"]
                db.create_improvement(original_resume_id=original, tailored_resume_id=original,
                                      job_id=job, improvements=[])
                self.assertEqual(client.get("/health").status_code, 200)
                self.assertEqual(client.get("/api/v1/workspace").status_code, 405)
                self.assertEqual(client.delete("/api/v1/workspace").json(), {"cleared": True})
                self.assertFalse(db.db.tables())
                self.assertNotIn("fictional", Path(db.db_path).read_text())
                self.assertEqual(client.get("/api/v1/resumes",params={"resume_id":original}).status_code, 404)
