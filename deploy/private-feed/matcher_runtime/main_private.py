"""Only the fixed worker API consumed by the authenticated Jobs gateway."""
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI
from app.database import db
from app.routers.jobs import router as jobs
from app.routers.resumes import router as resumes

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
