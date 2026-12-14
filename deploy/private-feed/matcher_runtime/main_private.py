"""Only the fixed worker API consumed by the authenticated Jobs gateway."""
import asyncio
from uuid import uuid4
from contextlib import asynccontextmanager
from contextvars import ContextVar

from fastapi import APIRouter, FastAPI, HTTPException
from starlette.responses import JSONResponse
from app.database import db
from app.routers.jobs import router as jobs
from app.routers import resumes as resume_routes
from app.services.private_pdf import PDFRejected, extract_in_subprocess
from app.services.private_grounded import pdf_text_snapshot
from app.schemas.models import ResumeData, ImproveResumeData, ImproveResumeResponse

resumes = resume_routes.router
original_parse_document = resume_routes.parse_document
original_structure_document = resume_routes.parse_resume_to_json
original_auxiliary = resume_routes._generate_auxiliary_messages
pdf_request = ContextVar("private_pdf_request", default=False)


async def structure_private_document(text):
    if pdf_request.get():
        return ResumeData.model_validate(pdf_text_snapshot(text)).model_dump()
    return await original_structure_document(text)


async def private_auxiliary(improved_data, *args, **kwargs):
    if "pdf_source" in improved_data.get("customSections", {}):
        return None, None, None, []
    return await original_auxiliary(improved_data, *args, **kwargs)


resume_routes.parse_resume_to_json = structure_private_document
resume_routes._generate_auxiliary_messages = private_auxiliary


async def bounded_document_parse(content, filename):
    pdf_request.set(filename.casefold().endswith(".pdf"))
    if pdf_request.get():
        try:
            return await extract_in_subprocess(content)
        except (PDFRejected, OSError, TimeoutError):
            raise ValueError('Text PDF unavailable') from None
    return await original_parse_document(content, filename)


resume_routes.parse_document = bounded_document_parse


ordinary_preview = resume_routes._improve_preview_flow


async def pdf_source_only_preview(*, request, resume, job, language, prompt_id):
    if not str(resume.get("filename", "")).casefold().endswith(".pdf"):
        return await ordinary_preview(request=request, resume=resume, job=job, language=language, prompt_id=prompt_id)
    try:
        if job.get("resume_id") != request.resume_id:
            raise ValueError("Job is not linked to this resume")
        selected = pdf_text_snapshot(resume.get("original_markdown"), job["content"])
        reviewed = ResumeData.model_validate(selected)
    except (ValueError, KeyError, AttributeError):
        raise HTTPException(status_code=422, detail="Source wording could not be verified.") from None
    digest = resume_routes._hash_improved_data(reviewed.model_dump())
    if not db.update_job(request.job_id, {"preview_hash": digest, "preview_hashes": {prompt_id: digest},
                                         "preview_prompt_id": prompt_id}):
        raise HTTPException(status_code=422, detail="Preview could not be saved.")
    ident = str(uuid4())
    return ImproveResumeResponse(request_id=ident, data=ImproveResumeData(
        request_id=ident, resume_id=None, job_id=request.job_id,
        resume_preview=reviewed, improvements=[]))


resume_routes._improve_preview_flow = pdf_source_only_preview


ALLOWED = {
    ("/jobs/upload", frozenset({"POST"})),
    ("/resumes", frozenset({"GET"})),
    ("/resumes/upload", frozenset({"POST"})),
    ("/resumes/improve/preview", frozenset({"POST"})),
    ("/resumes/improve/confirm", frozenset({"POST"})),
    ("/resumes/{resume_id}", frozenset({"DELETE"})),
}


@asynccontextmanager
async def lifespan(_):
    try:
        yield
    finally:
        db.close()


app = FastAPI(docs_url=None, openapi_url=None, redoc_url=None, lifespan=lifespan)
workspace_lock = asyncio.Lock()


@app.middleware("http")
async def serialize_workspace(request, call_next):
    if request.url.path == "/health":
        return await call_next(request)
    # Upstream TinyDB is single-writer. Do not reset during a running upload
    # or preview, including if a caller has stopped waiting for it.
    if workspace_lock.locked():
        return JSONResponse({"error": "workspace busy"}, status_code=429)
    async with workspace_lock:
        return await call_next(request)


@app.delete("/api/v1/workspace")
async def clear_workspace():
    # Internal only. This worker owns one account and its data directory is
    # an ephemeral mount. Gateway authorization is required before calling.
    db.db.drop_tables()
    db.close()
    return {"cleared": True}

private = APIRouter()
for route in (*jobs.routes, *resumes.routes):
    if (route.path, frozenset(route.methods)) in ALLOWED:
        private.routes.append(route)
actual = {(route.path, frozenset(route.methods)) for route in private.routes}
if actual != ALLOWED:
    raise RuntimeError("Unexpected worker routes")
app.include_router(private, prefix="/api/v1")


@app.get("/health")
def health():
    return {"ok": True}
