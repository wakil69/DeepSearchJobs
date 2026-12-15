"""Account-private preview, approval and export orchestration.

The gateway and per-account workers must use independent tmpfs mounts. Keep
one active draft per account and one running job across both accounts. Only
the worker receives document data; the listing loader receives only a public
job reference. Never expose this class without the authenticated gateway.
"""
from copy import deepcopy
import json
import logging
from dataclasses import dataclass
from secrets import token_hex
from threading import Event, RLock, Thread
from time import time

from matcher_adapter import DocumentUnreadable, MatcherUnavailable, SLOTS, require_id
from matcher_listings import Listing
from matcher_queue import QueueFull
from matcher_upload_guard import check_resume_upload

logger = logging.getLogger(__name__)


@dataclass
class Draft:
    account: str
    slot: str
    id: str
    expires: float
    state: str = "queued"
    document: bytes | None = None
    original_pdf: bytes | None = None
    kind: str = 'docx'
    listing_ref: str | None = None
    listing: Listing | None = None
    source: str | None = None
    job: str | None = None
    review: dict | None = None
    approved: str | None = None


class MatcherWorkflow:
    def __init__(self, queue, engine, listing_loader, *, ttl=1800, clock=time):
        if not 360 <= ttl <= 3600:
            raise ValueError("Invalid workspace retention")
        self.queue, self.engine, self.listing_loader = queue, engine, listing_loader
        self.ttl, self.clock = ttl, clock
        self.drafts = {}
        self.lock = RLock()
        self.wake = Event()
        self.stop = Event()
        self.runner = None

    def start(self):
        with self.lock:
            if self.runner is not None:
                raise RuntimeError("Private matcher runner already started")
            self.queue.initialize()
            # Production must restart the gateway together with both ephemeral
            # workers, or verify any earlier gateway/model job has stopped.
            for slot in sorted(SLOTS):
                self.engine(slot).clear_workspace()
            self.queue.fail_interrupted()
            self.runner = Thread(target=self._loop, name="private-matcher-runner", daemon=True)
            self.runner.start()

    def _loop(self):
        while not self.stop.is_set():
            self.wake.clear()
            self.tick()
            self.wake.wait(2)

    def _owned(self, identity, ident):
        draft = self.drafts.get(identity.slot)
        if (draft is None or draft.id != ident or draft.account != identity.key
                or draft.expires <= self.clock() or draft.state == "erasing"):
            raise LookupError("Draft not found")
        return draft

    def submit(self, identity, document, listing, *, kind="docx"):
        document = check_resume_upload(document, kind)
        if identity.slot not in SLOTS:
            raise PermissionError("Matcher access denied")
        with self.lock:
            if identity.slot in self.drafts:
                raise QueueFull("Finish or delete your current draft first.")
            draft = Draft(identity.key, identity.slot, token_hex(16), self.clock() + self.ttl,
                          document=document, original_pdf=document if kind == 'pdf' else None,
                          kind=kind, listing_ref=listing)
            self.queue.enqueue(identity.key, "preview", draft.id)
            self.drafts[draft.slot] = draft
            self.wake.set()
            return draft.id

    def current(self, identity):
        with self.lock:
            draft = self.drafts.get(identity.slot)
            if (draft is None or draft.account != identity.key or draft.expires <= self.clock()
                    or draft.state == "erasing"):
                return None
            return draft.id

    def inspect(self, identity, ident):
        with self.lock:
            draft = self._owned(identity, ident)
            return {"id": draft.id, "state": draft.state, "review": deepcopy(draft.review),
                    "listing": draft.listing, "listing_ref": draft.listing_ref, "expires": int(draft.expires),
                    "has_original_pdf": draft.original_pdf is not None}

    def approve(self, identity, ident):
        with self.lock:
            draft = self._owned(identity, ident)
            if draft.state == "approved":
                return
            if draft.state != "review":
                raise QueueFull("The draft is not ready to approve.")
            self.queue.enqueue(identity.key, "approve", draft.id)
            draft.state = "approving"
            self.wake.set()

    def export(self, identity, ident):
        from matcher_export import resume_pdf

        with self.lock:
            draft = self._owned(identity, ident)
            if draft.state != "approved" or not draft.approved:
                raise LookupError("Approved draft not found")
            # Render the exact in-memory snapshot the worker approved. No
            # worker traffic or identity header is needed during download.
            snapshot = deepcopy(draft.review)
        return resume_pdf(snapshot)

    def original_pdf(self, identity, ident):
        with self.lock:
            draft = self._owned(identity, ident)
            if draft.original_pdf is None:
                raise LookupError("Original PDF not found")
            return draft.original_pdf

    def erase(self, identity, ident):
        with self.lock:
            draft = self._owned(identity, ident)
            # Stop viewing the data immediately. A running model finishes
            # under its normal limit; the worker and UI then clear all data.
            draft.state = "erasing"
            draft.document = draft.original_pdf = None
            draft.review = None
            self.wake.set()

    def _cleanup(self, draft):
        try:
            self.engine(draft.slot).clear_workspace()
        except (MatcherUnavailable, OSError):
            return
        with self.lock:
            if self.drafts.get(draft.slot) is draft:
                del self.drafts[draft.slot]

    def tick(self):
        # Called by the one runner only. Requests never invoke it directly.
        with self.lock:
            expired = []
            for draft in list(self.drafts.values()):
                if draft.expires <= self.clock() or draft.state == "erasing":
                    draft.state = "erasing"
                    draft.document = draft.original_pdf = draft.review = None
                    expired.append(draft)
        for draft in expired:
            self._cleanup(draft)
        claim = self.queue.claim_next()
        if claim is None:
            return
        with self.lock:
            draft = next((d for d in self.drafts.values()
                          if d.id == claim.ref and d.account == claim.account), None)
            if draft is None or draft.state == "erasing" or draft.expires <= self.clock():
                self.queue.finish(claim.id, success=False)
                return
            document, review, ref = draft.document, draft.review, draft.listing_ref
            draft.document = None
            if claim.operation == "preview":
                draft.state = "matching"
        success = False
        phase = "load_worker"
        try:
            worker = self.engine(draft.slot)
            if claim.operation == "preview":
                phase = "resolve_listing"
                listing = self.listing_loader(ref)
                phase = "parse_document"
                upload = worker.upload(document, draft.kind)
                if upload.get("processing_status") != "ready":
                    raise MatcherUnavailable("Could not parse the document.")
                source = require_id(upload.get("resume_id"))
                phase = "generate_preview"
                job, result = worker.preview(source, listing.description)
                parsed = result.get("data", {}).get("resume_preview")
                if not isinstance(parsed, dict) or not parsed.get("personalInfo", {}).get("name"):
                    raise MatcherUnavailable("Invalid draft output")
                with self.lock:
                    if draft.state != "erasing":
                        draft.listing, draft.source, draft.job, draft.review = listing, source, job, parsed
                        draft.state = "review"
            elif claim.operation == "approve":
                phase = "confirm_reviewed_snapshot"
                response = worker.confirm(draft.source, draft.job, review)
                approved = require_id(response.get("data", {}).get("resume_id"))
                phase = "verify_saved_snapshot"
                linked = worker.original(approved).get("data", {})
                raw = linked.get("raw_resume", {})
                # The fetch view lazily adds display-section metadata. Compare
                # the persisted reviewed JSON rather than its UI-normalized
                # presentation; do not accept differences in reviewed fields.
                if (linked.get("resume_id") != approved or linked.get("parent_id") != draft.source
                        or raw.get("content_type") != "json" or json.loads(raw.get("content", "")) != review):
                    raise MatcherUnavailable("Saved document did not match the reviewed draft")
                with self.lock:
                    if draft.state != "erasing":
                        draft.approved, draft.state = approved, "approved"
            else:
                raise MatcherUnavailable("Unsupported operation")
            success = True
        except DocumentUnreadable:
            with self.lock:
                if draft.state != "erasing":
                    draft.state = "unreadable"
        except (OSError, ValueError, TypeError, AttributeError, KeyError):
            # Log only the fixed phase, never document text or provider errors.
            logger.warning("Matcher operation failed (%s)", phase)
            with self.lock:
                if draft.state != "erasing":
                    draft.state = "failed"
        finally:
            self.queue.finish(claim.id, success=success)
