"""Only the fixed worker API consumed by the authenticated Jobs gateway."""
import asyncio
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI
from starlette.responses import JSONResponse
from app.database import db
from app.routers.jobs import router as jobs
from app.routers import resumes as resume_routes
from app.services.private_pdf import PDFRejected, extract_in_subprocess

resumes = resume_routes.router
original_parse_document = resume_routes.parse_document


async def bounded_document_parse(content, filename):
    if filename.casefold().endswith('.pdf'):
        try:
            return await extract_in_subprocess(content)
        except (PDFRejected, OSError, TimeoutError):
            raise ValueError('Text PDF unavailable') from None
    return await original_parse_document(content, filename)


resume_routes.parse_document = bounded_document_parse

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
