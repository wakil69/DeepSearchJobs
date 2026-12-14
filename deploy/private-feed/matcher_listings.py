"""Bounded, read-only opener for active India listings from Himalayas."""
from dataclasses import dataclass
from html.parser import HTMLParser
import json
import re
from time import time
from urllib.error import HTTPError
from urllib.request import Request, build_opener

from app import EXPERIENCE, NoRedirect, explicitly_india, safe_link, search

PATH = re.compile(r"/companies/[a-z0-9](?:[a-z0-9-]{0,99})/jobs/[a-z0-9](?:[a-z0-9-]{0,159})\Z")
ORIGIN = "https://himalayas.app"
MAX_BODY = 384_000
MAX_DESCRIPTION = 10_000
IGNORED = {"script", "style", "template", "noscript"}
BREAK = {"p", "br", "li", "h1", "h2", "h3", "h4", "div", "tr"}


@dataclass(frozen=True)
class Listing:
    title: str
    company: str
    description: str
    apply_url: str


class PlainDescription(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hidden = []
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in IGNORED:
            self.hidden.append(tag)
        elif tag in BREAK and not self.hidden:
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if self.hidden:
            if self.hidden[-1] == tag:
                self.hidden.pop()
        elif tag in BREAK:
            self.parts.append(" ")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def listing_ref(guid):
    if not isinstance(guid, str) or not guid.startswith(ORIGIN):
        return None
    path = guid[len(ORIGIN):]
    return path if PATH.fullmatch(path) else None


def load_listing(path, *, transport=None, clock=time):
    if not isinstance(path, str) or not PATH.fullmatch(path):
        raise ValueError("Choose a listing from the Jobs feed.")
    open_url = transport or build_opener(NoRedirect()).open
    request = Request(ORIGIN + "/jobs/api" + path, headers={
        "Accept": "application/json", "User-Agent": "Signalwork-Private-JobSearch/1.0"
    })
    try:
        with open_url(request, timeout=7) as response:
            if response.status != 200 or response.headers.get_content_type() != "application/json":
                raise ValueError("The job description is unavailable.")
            raw = response.read(MAX_BODY + 1)
    except HTTPError as exc:
        if exc.code in (404, 410):
            raise ValueError("This listing is no longer open.") from None
        raise ValueError("The job source is temporarily unavailable.") from None
    except OSError:
        raise ValueError("The job source is temporarily unavailable.") from None
    if len(raw) > MAX_BODY:
        raise ValueError("The job description is unavailable.")
    try:
        payload = json.loads(raw)
    except (ValueError, RecursionError):
        raise ValueError("The job description is unavailable.") from None
    job = payload.get("job") if isinstance(payload, dict) else None
    if not isinstance(job, dict) or listing_ref(job.get("guid")) != path or not explicitly_india(job):
        raise ValueError("Cannot verify that this listing is open to India.")
    expiry = job.get("expiryDate")
    if type(expiry) is not int or expiry <= clock():
        raise ValueError("This listing is no longer open.")
    text = job.get("description")
    if not isinstance(text, str) or not 0 < len(text) <= 96_000:
        raise ValueError("The job description is unavailable.")
    parser = PlainDescription()
    parser.feed(text)
    parser.close()
    plain = " ".join("".join(parser.parts).split())
    if not 0 < len(plain) <= MAX_DESCRIPTION:
        raise ValueError("The job description is empty or too long to match.")
    title = job.get("title")
    company = job.get("companyName")
    apply_url = safe_link(job.get("applicationLink"))
    if not isinstance(title, str) or not 0 < len(title) <= 300 or not isinstance(company, str) or not 0 < len(company) <= 300 or not apply_url:
        raise ValueError("The job description is unavailable.")
    return Listing(title, company, plain, apply_url)


@dataclass(frozen=True)
class RoleSearch:
    role: str
    experience: str

    def __post_init__(self):
        if (not isinstance(self.role, str) or not 2 <= len(self.role.strip()) <= 100
                or any(not c.isprintable() for c in self.role)
                or self.experience not in ("", *EXPERIENCE)):
            raise ValueError("Choose a role and experience level.")


def resolve_listing(selection, *, searcher=search, opener=load_listing):
    if isinstance(selection, str):
        return opener(selection)
    if not isinstance(selection, RoleSearch):
        raise ValueError("Choose a role or an open listing.")
    results = searcher(selection.role.strip(), 1, selection.experience)
    candidates = results.get("jobs") if isinstance(results, dict) else None
    if not isinstance(candidates, list):
        raise ValueError("Job search is unavailable.")
    checked = 0
    for candidate in candidates:
        if not explicitly_india(candidate):
            continue
        ref = listing_ref(candidate.get("guid"))
        if not ref:
            continue
        checked += 1
        try:
            return opener(ref)
        except ValueError:
            if checked >= 3:
                break
    raise ValueError("No open India-eligible listing matched this role.")
