"""Private ASGI contract smoke. Never point DATA_DIR at an existing Matcher."""
from io import BytesIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, patch

from matcher_adapter import MatcherUnavailable, ResumeMatcher


def check():
    with TemporaryDirectory(prefix="matcher-contract-fixture-") as tmp:
        os.environ["DATA_DIR"] = tmp
        os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"
        # No remote services can receive fixture input, including on import.
        with patch("socket.socket.connect", side_effect=OSError("network disabled in fixture")), \
             patch("socket.socket.connect_ex", side_effect=OSError("network disabled in fixture")):
            from docx import Document
            from fastapi.testclient import TestClient
            from app.main import app
            from app.database import Database
            from app.schemas.models import ResumeData
            from app.routers import resumes, jobs

            class Response(BytesIO):
                def __init__(self, response):
                    super().__init__(response.content)
                    self.status, self.headers = response.status_code, response.headers

                def getheader(self, name, default=""):
                    return self.headers.get(name, default)

            worker_one = Database(Path(tmp) / "one.json")
            worker_two = Database(Path(tmp) / "two.json")
            client = TestClient(app)

            def connect(slot, *, port, timeout):
                worker = {"matcher-one": worker_one, "matcher-two": worker_two}[slot]

                class Connection:
                    def request(self, method, route, body, headers):
                        with patch.object(resumes, "db", worker), patch.object(jobs, "db", worker):
                            self.response = client.request(method, route, content=body, headers=headers)

                    def getresponse(self):
                        return Response(self.response)

                    def close(self):
                        pass
                return Connection()

            from contextlib import ExitStack
            with ExitStack() as stack:
                stack.callback(worker_one.close)
                stack.callback(worker_two.close)
                stack.callback(client.close)
                slots = [ResumeMatcher(slot, connect=connect) for slot in ("matcher-one", "matcher-two")]
                approved = []
                for idx, (api, db) in enumerate(zip(slots, (worker_one, worker_two)), 1):
                    name = f"Synthetic Applicant {idx}"
                    doc = Document()
                    doc.add_heading(name, level=1)
                    doc.add_paragraph("Python developer. Built an offline testing tool.")
                    raw = BytesIO()
                    doc.save(raw)
                    processed = ResumeData(personalInfo={"name": name},
                                           summary="Python developer.").model_dump()
                    parser_model = AsyncMock(return_value=processed)
                    with patch.object(resumes, "parse_resume_to_json", parser_model):
                        upload = api.upload(raw.getvalue(), "docx")
                    assert upload["processing_status"] == "ready", upload
                    assert name in parser_model.call_args.args[0], "Real converter should produce text"
                    source = upload["resume_id"]
                    job = api._request("POST", "/jobs/upload",
                                       ('{"job_descriptions":["Synthetic developer role"],'
                                        f'"resume_id":"{source}"}}').encode())["job_id"][0]
                    # Simulate the earlier model result, then exercise real approval and storage.
                    updated = ResumeData(personalInfo={"name": name}, summary="Built an offline testing tool.").model_dump()
                    db.update_job(job, {"preview_hashes": [resumes._hash_improved_data(updated)]})
                    with patch.object(resumes, "_generate_auxiliary_messages",
                                      AsyncMock(return_value=(None, None, None, []))):
                        result = api.confirm(source, job, updated)
                    draft = result["data"]["resume_id"]
                    linked = api.original(draft)["data"]
                    assert linked["parent_id"] == source
                    assert linked["processed_resume"]["personalInfo"]["name"] == name
                    # Upstream's fetched display representation lazily adds
                    # metadata; the saved immutable JSON must exactly match.
                    assert linked["raw_resume"]["content_type"] == "json"
                    assert json.loads(linked["raw_resume"]["content"]) == updated
                    approved.append((source, draft))
                for client_idx, api in enumerate(slots):
                    other_source, other_draft = approved[1-client_idx]
                    for operation, ident in ((api.original, other_source), (api.original, other_draft),
                                             (api.delete, other_draft)):
                        try:
                            operation(ident)
                        except MatcherUnavailable:
                            pass
                        else:
                            raise AssertionError("Another account's data must be invisible")
                print("PASS actual DOCX conversion, data storage, approval and fetch; both account boundaries held")
                print("Model parsing and preview were simulated. No OIDC or real resume files were used.")


if __name__ == "__main__":
    check()
