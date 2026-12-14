from collections import OrderedDict
from datetime import datetime, timezone
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import re
import threading
from time import monotonic
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, Request

API = "https://himalayas.app/jobs/api/search"
MAX_BYTES = 2_000_000
EXPERIENCE = {
    "entry": ("Entry-level", "Entry-level"),
    "mid": ("Mid-level", "Mid-level"),
    "mid-senior": ("Mid-level or senior", "Mid-level,Senior"),
    "senior": ("Senior", "Senior"),
    "manager": ("Manager", "Manager"),
    "director": ("Director", "Director"),
    "executive": ("Executive", "Executive"),
}
PROVIDER_LEVELS = {"Entry-level", "Mid-level", "Senior", "Manager", "Director", "Executive"}
HOSTS = frozenset(os.environ.get("JOBS_ALLOWED_HOSTS", "127.0.0.1:8307,localhost:8307").split(","))
SIGN_OUT = os.environ.get("JOBS_ENABLE_SIGN_OUT") == "true"
MATCHER_LINK = os.environ.get("JOBS_ENABLE_MATCHER_LINK") == "true"
cache = OrderedDict()
lock = threading.Lock()
next_request = 0.0

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

def search_url(q, page, experience=""):
    params = {"country": "IN", "exclude_worldwide": "true", "q": q, "page": page, "ai_training": "hide"}
    if experience in EXPERIENCE:
        params["seniority"] = EXPERIENCE[experience][1]
    return API + "?" + urlencode(params)

def search(q, page, experience=""):
    global next_request
    key = q.casefold(), page, experience
    with lock:
        now = monotonic()
        hit = cache.get(key)
        if hit and now - hit[0] < 900:
            return hit[1]
        if now < next_request:
            raise ValueError("Search is temporarily throttled. Try again shortly.")
        next_request = now + 3
        req = Request(search_url(q, page, experience), headers={"Accept":"application/json", "User-Agent":"Signalwork-Private-JobSearch/1.0"})
        try:
            with build_opener(NoRedirect).open(req, timeout=8) as response:
                if response.headers.get_content_type() != "application/json":
                    raise ValueError("The jobs feed returned an unexpected response.")
                raw = response.read(MAX_BYTES + 1)
                if len(raw) > MAX_BYTES:
                    raise ValueError("The jobs feed response was too large.")
                payload = json.loads(raw)
        except HTTPError as err:
            if err.code == 429:
                wait = err.headers.get("Retry-After", "")
                next_request = monotonic() + max(60, int(wait) if wait.isdigit() else 60)
            raise ValueError("The jobs feed is temporarily unavailable. Try again later.") from err
        if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
            raise ValueError("The jobs feed returned an unexpected response.")
        cache[key] = (monotonic(), payload)
        cache.move_to_end(key)
        if len(cache) > 64:
            cache.popitem(last=False)
        return payload

def safe_link(raw):
    if not isinstance(raw, str) or len(raw) > 2048 or any(ord(c) <= 32 or c == "\\" for c in raw):
        return ""
    try:
        parts = urlsplit(raw)
        if parts.scheme == "https" and parts.hostname and not parts.username and not parts.password:
            return raw
    except ValueError:
        pass
    return ""

def explicitly_india(job):
    if not isinstance(job, dict):
        return False
    restrictions = job.get("locationRestrictions")
    if not isinstance(restrictions, list):
        return False
    countries = {tag.strip().casefold() for tag in restrictions if isinstance(tag, str)}
    return bool(countries & {"india", "ind", "in"}) and not (countries & {"worldwide", "global", "anywhere"})

def row(job):
    if not explicitly_india(job):
        return ""
    href = safe_link(job.get("applicationLink"))
    if not href:
        return ""
    expiry = job.get("expiryDate")
    if type(expiry) in (int, float) and 0 < expiry <= datetime.now(timezone.utc).timestamp():
        return ""
    title = escape(str(job.get("title") or "Untitled role")[:240])
    company = escape(str(job.get("companyName") or "Not specified")[:150])
    kind = escape(str(job.get("employmentType") or "Not specified")[:80])
    loc = "India eligible"
    seniority = job.get("seniority")
    raw_levels = seniority if isinstance(seniority, list) else [seniority]
    known_levels = list(dict.fromkeys(
        tag for tag in raw_levels[:12] if isinstance(tag, str) and tag in PROVIDER_LEVELS
    ))
    experience_text = " / ".join(known_levels) if known_levels else "Experience not listed"
    published = job.get("pubDate")
    posted = ""
    if type(published) in (int, float) and 0 < published < 4102444800:
        posted = " · " + datetime.fromtimestamp(published, timezone.utc).strftime("%d %b %Y")
    return f'<article><div><h2>{title}</h2><p>{company} · {kind}{posted}</p><p>{loc} · {experience_text}</p></div><a href="{escape(href, quote=True)}" target="_blank" rel="noopener noreferrer">View listing ↗</a></article>'

def shell(q, body, experience=""):
    options = "".join(
        f'<option value="{key}"{" selected" if experience == key else ""}>{label}</option>'
        for key, (label, _) in EXPERIENCE.items()
    )
    logout = "<p><a href=\"/oauth2/sign_out?rd=/oauth2/sign_in\">Sign out</a></p>" if SIGN_OUT else ""
    matcher_url = "/match?" + urlencode({"role": q, "experience": experience})
    matcher = ""
    matcher_script = ""
    if MATCHER_LINK:
        matcher = (
            '<section class="resume-card" aria-labelledby="resume-card-title">'
            '<h2 id="resume-card-title">Prepare a résumé for this search</h2>'
            '<p>Upload a PDF with selectable text (up to 5 pages and 2 MB). '
            'We’ll pick an open India-eligible role and prepare a draft for your review.</p>'
            '<form id="jobs-pdf-upload" class="jobs-pdf" action="/match/start" method="post" enctype="multipart/form-data">'
            '<input type="hidden" name="csrf" value="">'
            f'<input type="hidden" name="role" value="{escape(q,quote=True)}">'
            f'<input type="hidden" name="experience" value="{escape(experience,quote=True)}">'
            '<div><label for="jobs-resume-pdf">Résumé PDF</label>'
            '<input id="jobs-resume-pdf" type="file" name="document" accept=".pdf,application/pdf" required></div>'
            '<button type="submit" disabled>Prepare draft</button>'
            '</form><p id="jobs-pdf-status" role="status" aria-live="polite"></p>'
            f'<p><a href="{escape(matcher_url,quote=True)}">Open Resume Matcher</a> to upload Word or manage your draft.</p>'
            '</section>')
        matcher_script = '<script src="/jobs-upload.js" defer></script>'
    return f'''<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><meta name="robots" content="noindex,nofollow">
<title>DeepSearchJobs · Private feed mode</title>
<style>
*{{box-sizing:border-box}}body{{margin:0;background:#f7f6f1;color:#1f2923;font:16px/1.5 system-ui,sans-serif}}main{{max-width:820px;margin:auto;padding:32px 18px 60px}}header{{padding-bottom:16px;border-bottom:1px solid #cdd4cb}}h1{{font-size:clamp(30px,6vw,52px);letter-spacing:-.04em;margin:.12em 0}}header p{{margin:.2em 0}}.eyebrow{{font-size:.8rem;text-transform:uppercase;letter-spacing:.12em}}form{{display:grid;grid-template-columns:minmax(0,1fr) minmax(140px,max-content) auto;gap:10px;margin:20px 0 6px;align-items:end}}form label{{display:block;font-size:.85rem;font-weight:600;margin-bottom:4px}}input,select{{width:100%;min-width:0;background:white;border:1px solid #707d72;padding:11px;font:inherit;border-radius:6px}}button{{border:0;background:#254c38;color:white;border-radius:6px;padding:11px 16px;font:inherit}}a{{color:#254c38;text-underline-offset:3px}}article{{padding:14px 0;border-bottom:1px solid #cdd4cb;display:flex;justify-content:space-between;align-items:center;gap:16px}}article h2{{font-size:1.05rem;margin:0}}article p{{margin:.12em 0;color:#45524a;font-size:.9rem}}article a{{white-space:nowrap}}nav{{display:flex;gap:16px;margin-top:18px}}.filter-note{{margin:0 0 18px;color:#45524a;font-size:.85rem}}@media(max-width:490px){{form{{grid-template-columns:minmax(0,1fr) auto}}form>div:first-child{{grid-column:1/-1}}article{{align-items:flex-start;flex-direction:column;gap:6px}}}}
.resume-card{{margin:20px 0 24px;padding:16px 18px;border:1px solid #cdd4cb;border-radius:8px;background:#fffdf8}}
.resume-card h2{{margin:0;font-size:1.15rem}}.resume-card p{{font-size:.92rem;margin:6px 0;color:#45524a}}
form.jobs-pdf{{grid-template-columns:minmax(0,1fr) auto;margin:12px 0;gap:10px}}
form.jobs-pdf>div:first-of-type{{grid-column:auto;min-width:0}}
form.jobs-pdf button:disabled{{opacity:.55}}@media(max-width:490px){{form.jobs-pdf{{grid-template-columns:1fr}}}}
</style>{matcher_script}</head><body><main><header><p class="eyebrow">Private feed mode</p><h1>DeepSearchJobs</h1>
<p>Remote roles explicitly open to India in the <a href="https://himalayas.app/jobs">Himalayas</a> feed. Worldwide and unlabelled roles are hidden. Confirm location and time-zone requirements with the employer before applying.</p>{logout}</header>
<form action="/jobs" method="get">
<div><label for="q">Search roles</label><input id="q" name="q" value="{escape(q,quote=True)}" maxlength="80" placeholder="AI Engineer"></div>
<div><label for="experience">Experience level</label><select id="experience" name="experience" aria-describedby="experience-note"><option value="">Any level</option>{options}</select></div><button>Search</button></form>
<p class="filter-note" id="experience-note">Uses levels listed by Himalayas, not a minimum number of years. Choose Any level to include unlabelled jobs.</p>
{matcher}{body}</main></body></html>'''

JOBS_UPLOAD_JS = '(() => {\n  const form = document.querySelector("#jobs-pdf-upload");\n  if (!form) return;\n  const submit = form.querySelector("button[type=submit]");\n  const status = document.querySelector("#jobs-pdf-status");\n  const input = form.querySelector("input[type=file]");\n  let busy = false;\n  submit.disabled = false;\n  form.addEventListener("submit", async (event) => {\n    event.preventDefault();\n    if (busy || !form.reportValidity()) return;\n    const [file] = input.files;\n    if (!file || !/\\.pdf$/i.test(file.name) || !file.size || file.size > 2097152) {\n      status.textContent = "Choose a PDF file up to 2 MB.";\n      return;\n    }\n    busy = true;\n    submit.disabled = true;\n    status.textContent = "Starting your draft…";\n    try {\n      const role = form.elements.namedItem("role").value;\n      const experience = form.elements.namedItem("experience").value;\n      const params = new URLSearchParams({role, experience});\n      const response = await fetch("/match?" + params, {\n        headers: {"Accept": "text/html"}, credentials: "same-origin",\n        cache: "no-store", redirect: "manual", signal: AbortSignal.timeout(10000)\n      });\n      if (response.type === "opaqueredirect" || response.status === 303) {\n        status.textContent = "Open Resume Matcher below to continue your existing draft or sign in.";\n        busy = false;\n        submit.disabled = false;\n        return;\n      }\n      if (!response.ok || !response.headers.get("Content-Type")?.startsWith("text/html")) {\n        throw new Error("Upload session unavailable");\n      }\n      // Read only the session token from the same-origin form. Returned nodes\n      // are inert and are never inserted into the Jobs page or displayed.\n      const template = new DOMParser().parseFromString(await response.text(), "text/html");\n      const csrf = template.querySelector(\'form[action="/match/start"] input[name="csrf"]\')?.value;\n      if (typeof csrf !== "string" || !/^[A-Za-z0-9_-]{43}=$/.test(csrf)) throw new Error("Upload session unavailable");\n      form.elements.namedItem("csrf").value = csrf;\n      HTMLFormElement.prototype.submit.call(form);\n    } catch {\n      busy = false;\n      submit.disabled = false;\n      status.textContent = "Couldn’t start the upload. Try again or open Resume Matcher below.";\n    }\n  });\n})();'.encode('utf-8')


class Handler(BaseHTTPRequestHandler):
    server_version = "PrivateJobs"
    sys_version = ""
    def log_message(self, *args):
        pass
    def setup(self):
        super().setup()
        self.connection.settimeout(10)
    def send_body(self, status, body, mime="text/html; charset=utf-8"):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        script_policy = " script-src 'self'; connect-src 'self';" if MATCHER_LINK else ""
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline';" + script_policy + " form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Robots-Tag", "noindex, nofollow")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(body)
    def do_GET(self):
        if self.headers.get("Host") not in HOSTS:
            return self.send_body(403, b"Private loopback access only", "text/plain")
        if len(self.path) > 512:
            return self.send_body(414, b"Request too long", "text/plain")
        url = urlsplit(self.path)
        if url.path == "/health":
            return self.send_body(200, b"ok", "text/plain")
        if url.path == "/jobs-upload.js" and not url.query and MATCHER_LINK:
            return self.send_body(200, JOBS_UPLOAD_JS, "text/javascript; charset=utf-8")
        if url.path not in {"/", "/jobs"}:
            return self.send_body(404, b"Not found", "text/plain")
        args = parse_qs(url.query, max_num_fields=12) if url.query.count("&") < 12 else {}
        q = " ".join(args.get("q", ["AI Engineer"])[0].split())[:80] or "AI Engineer"
        experience = args.get("experience", [""])[0]
        if experience not in EXPERIENCE:
            experience = ""
        raw_page = args.get("page", ["1"])[0]
        page = min(20, max(1, int(raw_page))) if re.fullmatch(r"[0-9]{1,3}", raw_page) else 1
        try:
            data = search(q, page, experience)
        except (ValueError, OSError):
            msg = "Search is temporarily unavailable. Wait a moment and try again."
            return self.send_body(503, shell(q, f'<p role="status">{msg}</p>', experience).encode())
        results = "".join(row(j) for j in data["jobs"][:20])
        total = data.get("totalCount")
        next_exists = type(total) is int and total > page * 20 and page < 20
        def link(n, label):
            return '<a href="/jobs?' + escape(urlencode({"q":q,"page":n,**({"experience":experience} if experience else {})}), quote=True) + '">' + label + '</a>'
        nav = (link(page-1,"Previous page") if page>1 else "") + (link(page+1,"Next page") if next_exists else "")
        active = f" · {EXPERIENCE[experience][0]}" if experience else ""
        body = f'<p>Page {page} · Results from Himalayas{active}</p>' + (results or "<p>No matching listings on this page. Try a different level or keyword.</p>") + f"<nav>{nav}</nav>"
        return self.send_body(200, shell(q, body, experience).encode())

if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8307), Handler).serve_forever()
