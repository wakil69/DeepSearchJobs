from collections import OrderedDict
from datetime import datetime, timezone
from html import escape
from http.server import BaseHTTPRequestHandler
from bounded_http import BoundedHTTPServer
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

LISTING_PATH = re.compile(r"/companies/[a-z0-9](?:[a-z0-9-]{0,99})/jobs/[a-z0-9](?:[a-z0-9-]{0,159})\Z")
ORIGIN = "https://himalayas.app"

def listing_ref(guid):
    if not isinstance(guid, str) or not guid.startswith(ORIGIN):
        return None
    path = guid[len(ORIGIN):]
    return path if LISTING_PATH.fullmatch(path) else None

# Local facets describe only displayed titles and listing-level city metadata.
ROLE_GROUPS = {
    "ai": ("AI & data", r"\b(?:ai|ml|llm|data|machine learning|artificial intelligence)\b"),
    "engineering": ("Software & infrastructure", r"\b(?:engineer(?:ing)?|developer|sre|devops|platform|software|programmer)\b"),
    "product": ("Product & design", r"\b(?:product|designer?|ux|ui)\b"),
    "sales": ("Sales & customer success", r"\b(?:sales|account executive|customer (?:success|support))\b"),
    "other": ("Other or unclear", ""),
}
UNKNOWN_CITY = "_unknown"
MAX_DATE = 4102444800

def role_group(title):
    if isinstance(title, str):
        for key, (_, pattern) in ROLE_GROUPS.items():
            if pattern and re.search(pattern, title[:240], re.IGNORECASE):
                return key
    return "other"

def city_label(job):
    # No fallback to company headquarters, title text or eligibility country.
    city = job.get("city")
    if not isinstance(city, str):
        return ""
    city = " ".join(city.split())
    if len(city) > 48 or not re.fullmatch(r"[^\W\d_][^\d<>:/@()]{1,47}", city):
        return ""
    if city.casefold() in {"in", "ind", "india", "global", "anywhere", "remote", "worldwide", "not specified", "unknown", "n/a"}:
        return ""
    if not all(c.isalpha() or c in " .-’'" for c in city):
        return ""
    return city

def feed_time(raw):
    return raw if type(raw) in (int, float) and 0 < raw < MAX_DATE else None

def has_date_conflict(job, now):
    published = feed_time(job.get("pubDate"))
    expiry = feed_time(job.get("expiryDate"))
    return published is not None and (published > now or (expiry is not None and published >= expiry))

def visible_job(job, now):
    if not explicitly_india(job) or not safe_link(job.get("applicationLink")):
        return False
    expiry = feed_time(job.get("expiryDate"))
    return expiry is None or expiry > now

def row(job, now=None, *, digest=False):
    now = datetime.now(timezone.utc).timestamp() if now is None else now
    if not visible_job(job, now):
        return ""
    href = safe_link(job.get("applicationLink"))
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
    published = feed_time(job.get("pubDate"))
    expiry = feed_time(job.get("expiryDate"))
    date_conflict = has_date_conflict(job, now)
    posted = ""
    if published is not None and not date_conflict:
        posted = (" · Source dated " if digest else " · Posted ") + datetime.fromtimestamp(published, timezone.utc).strftime("%d %b %Y")
    if date_conflict:
        status = "Feed dates disagree"
    elif expiry is None:
        status = "Feed closing date not listed"
    else:
        status = "Feed closing date " + datetime.fromtimestamp(expiry, timezone.utc).strftime("%d %b %Y")
    city = city_label(job)
    city_text = f"Listed city: {escape(city)}" if city else "City not specified"
    ref = listing_ref(job.get("guid")) if MATCHER_LINK else None
    tailor = f'<a href="/match?{escape(urlencode({"listing": ref}), quote=True)}">Tailor résumé for this job</a>' if ref else ""
    assess = f'<a class="fit-action" href="/match/fit?{escape(urlencode({"listing": ref}), quote=True)}">Should I apply?</a>' if ref else ""
    listing_label = "Himalayas listing ↗" if digest else "View listing ↗"
    salary = f'<p>{escape(job["digestSalary"])}</p>' if digest else ""
    return f'<article><div><h2>{title}</h2><p>{company} · {kind}{posted}</p><p>{loc} · {city_text} · {experience_text}</p><p class="source-line"><span>Himalayas feed</span> · {status}</p>{salary}</div><div class="actions"><a href="{escape(href, quote=True)}" target="_blank" rel="noopener noreferrer">{listing_label}</a>{assess}{tailor}</div></article>'

# Public research directories, not verified live vacancies. No automated scraping or outreach.
DISCOVERY_RESOURCES = (
    ("Find remote roles", (
        ("Developer job portals", "https://ihatereading.in/jobs-portals", "Find remote, startup and regional job boards."),
        ("Curated developer jobs", "https://ihatereading.in/jobs", "Browse listings; verify they are open and India eligible."),
        ("Developer communities", "https://ihatereading.in/developer-communities", "Look for public hiring channels and referrals."),
    )),
    ("Find companies first", (
        ("Company directory", "https://ihatereading.in/company-directory", "Research products and official career pages."),
        ("YC company directory", "https://ihatereading.in/yc-companies", "Find startup portfolios and check current hiring."),
        ("First-cheque VC directory", "https://ihatereading.in/first-cheque-vcs", "Find early-stage investors and their portfolio companies."),
        ("Launch platforms", "https://ihatereading.in/launch-platforms", "Find newly launched products and founders."),
        ("Product Hunt", "https://www.producthunt.com/", "Research products, then follow official company links."),
    )),
    ("Prepare targeted applications", (
        ("Cold email tools", "https://ihatereading.in/cold-email-tools", "Research professional outreach tools; review messages before sending."),
        ("Lead generation tools", "https://ihatereading.in/lead-generation-tools", "Research public company channels; do not collect private contacts or automate outreach."),
        ("Resume resources", "https://ihatereading.in/resume-websites", "Improve your CV before applying."),
        ("Learning roadmaps", "https://ihatereading.in/roadmaps", "Close skill gaps identified during interviews."),
    )),
)

def discovery_body():
    rows = [
        '<p>Research companies before applying. These public directories are leads, not verified jobs, salary or India-eligibility claims. No contacts are collected and no messages are sent.</p>',
        '<section class="filter-section"><h2>Company-first checklist</h2><ol>'
        '<li>Find recent launches and funding news; check the official company site.</li>'
        '<li>Verify the role is full-time and open to India. Prefer remote, then hybrid, and product companies or funded startups.</li>'
        '<li>Confirm compensation against your salary target, working hours, and evidence of healthy work-life balance.</li>'
        '<li>Review fit against your skills and prepare a short, personalized application referencing relevant work. Send only after your own review.</li>'
        '<li>Track the reply, interview feedback and follow-up in your career workspace.</li>'
        '</ol></section>',
    ]
    for group, items in DISCOVERY_RESOURCES:
        rows.append(f'<section><h2 class="page-heading">{escape(group)}</h2>')
        for name, url, description in items:
            link = safe_link(url)
            if not link:
                continue
            rows.append(f'<article><div><h3>{escape(name)}</h3><p>{escape(description)}</p></div>'
                        f'<div class="actions"><a href="{escape(link, quote=True)}" target="_blank" rel="noopener noreferrer">Open resource</a></div></article>')
        rows.append('</section>')
    return "".join(rows)

def shell(q, body, experience="", facets="", *, digest_enabled=False, digest_page=False, discovery_page=False):
    options = "".join(
        f'<option value="{key}"{" selected" if experience == key else ""}>{label}</option>'
        for key, (label, _) in EXPERIENCE.items()
    )
    logout = "<p><a href=\"/oauth2/sign_out?rd=/oauth2/sign_in\">Sign out</a></p>" if SIGN_OUT else ""
    matcher = ('<a href="/match/career">Career workspace</a><a href="/match">Résumé matcher</a>'
               if MATCHER_LINK else "")
    digest_nav = ('<a href="/jobs">India jobs</a>' if digest_page else '<a href="/jobs?view=digest">Daily AI jobs digest</a>') if digest_enabled else ""
    discovery_nav = '<a href="/jobs">India jobs</a>' if discovery_page else '<a href="/jobs?view=discover">Company discovery</a>'
    show_feed_controls = not (digest_page or discovery_page)
    heading = 'Company discovery' if discovery_page else 'Daily AI jobs digest' if digest_page else 'India remote jobs'
    intro = 'Find employers and prepare targeted applications.' if discovery_page else 'Jobs listed as open to India by <a href="https://himalayas.app/jobs">Himalayas</a>. Confirm details with the employer.'
    return f'''<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><meta name="robots" content="noindex,nofollow">
<title>DeepSearchJobs · {heading}</title>
<style>
*{{box-sizing:border-box}}body{{margin:0;background:#f7f6f1;color:#1f2923;font:16px/1.5 system-ui,sans-serif}}main{{max-width:820px;margin:auto;padding:32px 18px 60px}}header{{padding-bottom:16px;border-bottom:1px solid #cdd4cb}}h1{{font-size:clamp(30px,6vw,52px);letter-spacing:-.04em;margin:.12em 0}}header p{{margin:.2em 0}}.eyebrow{{font-size:.8rem;text-transform:uppercase;letter-spacing:.12em}}form{{display:grid;grid-template-columns:minmax(0,1fr) minmax(140px,max-content) auto;gap:10px;margin:20px 0 6px;align-items:end}}form label{{display:block;font-size:.85rem;font-weight:600;margin-bottom:4px}}input,select{{width:100%;min-width:0;background:white;border:1px solid #707d72;padding:11px;font:inherit;border-radius:6px}}button{{border:0;background:#254c38;color:white;border-radius:6px;padding:11px 16px;font:inherit}}a{{color:#254c38;text-underline-offset:3px}}article{{padding:14px 0;border-bottom:1px solid #cdd4cb;display:flex;justify-content:space-between;align-items:center;gap:16px}}article h2{{font-size:1.05rem;margin:0}}article p{{margin:.12em 0;color:#45524a;font-size:.9rem}}article>div{{min-width:0}}article h2{{overflow-wrap:anywhere}}article a{{overflow-wrap:anywhere}}nav{{display:flex;gap:16px;margin-top:18px}}.filter-note{{margin:0 0 18px;color:#45524a;font-size:.85rem}}@media(max-width:490px){{form{{grid-template-columns:minmax(0,1fr) auto}}form>div:first-child{{grid-column:1/-1}}article{{align-items:flex-start;flex-direction:column;gap:6px}}}}
main{{padding-top:16px}}h1{{font-size:clamp(27px,5vw,42px);line-height:1.15}}
header{{padding-bottom:8px}}header p{{font-size:.875rem}}.top-links{{margin:0 0 8px;flex-wrap:wrap;gap:0 14px}}
.top-links a,.actions a,summary{{display:inline-flex;align-items:center;min-height:44px}}
.top-links p{{margin:0}}.actions{{display:flex;flex-wrap:wrap;gap:0 12px;justify-content:flex-end}}
.fit-action{{font-weight:700}}article .actions{{flex:0 1 auto}}.page-heading{{margin:12px 0 2px}}
.search{{display:block;margin:12px 0 4px}}.search-row{{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:8px}}
.search details,.filter-section{{margin:3px 0}}summary{{display:list-item;padding:10px 0;font-weight:650;color:#254c38;cursor:pointer}}
summary:focus-visible{{outline:2px solid #254c38;outline-offset:3px}}
@media(max-width:490px){{article .actions{{justify-content:flex-start}}}}
.facets{{grid-template-columns:minmax(0,1fr) minmax(0,1fr) auto;margin-top:8px}}.filter-section{{padding:12px 14px;border:1px solid #cdd4cb;border-radius:8px;background:#fffdf8}}.filter-section h2{{font-size:1rem;margin:0}}.filter-section .filter-note{{margin:3px 0 8px}}.source-line span{{font-weight:650}}.page-heading{{font-size:1.1rem;margin-bottom:4px}}.page-summary{{margin:0 0 4px;color:#45524a;font-size:.88rem}}button:focus-visible,a:focus-visible,input:focus-visible,select:focus-visible{{outline:2px solid #254c38;outline-offset:3px}}@media(max-width:490px){{.facets{{grid-template-columns:minmax(0,1fr) minmax(0,1fr)}}.facets>div:first-of-type{{grid-column:auto}}.facets button{{grid-column:1/-1;justify-self:start}}}}
</style></head><body><main><header>{('<nav class="top-links" aria-label="Jobs navigation">' + digest_nav + discovery_nav + matcher + logout + "</nav>")}
<h1>{heading}</h1><p>{intro}</p></header>
{"<div hidden>" if not show_feed_controls else ""}
<form class="search" action="/jobs" method="get">
<label for="q">Search all feed pages</label>
<div class="search-row"><input id="q" name="q" value="{escape(q,quote=True)}" maxlength="80" placeholder="AI Engineer"><button>Search</button></div>
<details><summary>Experience level{(" · " + EXPERIENCE[experience][0]) if experience else ""}</summary>
<div><label for="experience">Experience level</label><select id="experience" name="experience" aria-describedby="experience-note"><option value="">Any level</option>{options}</select></div>
<p class="filter-note" id="experience-note">Uses the level listed by Himalayas, not years of experience.</p><button>Apply experience filter</button></details></form>
{facets}{"</div>" if not show_feed_controls else ""}{body}</main></body></html>'''



def option(value, label, selected=""):
    return (f'<option value="{escape(value, quote=True)}"'
            f'{" selected" if value == selected else ""}>{escape(label)}</option>')

def facet_options(jobs):
    cities = {}
    groups = set()
    for job in jobs:
        if city := city_label(job):
            cities.setdefault(city.casefold(), city)
        groups.add(role_group(job.get("title")))
    return cities, groups

def facet_form(q, experience, page, role, city, cities, groups):
    role_options = option("", "All roles") + "".join(
        option(key, label, role) for key, (label, _) in ROLE_GROUPS.items()
        if key in groups or key == role
    )
    city_options = option("", "All locations") + "".join(
        option(key, cities[key], city) for key in sorted(cities)
    )
    if city and city not in cities and city != UNKNOWN_CITY:
        city_options += option(city, f"{city} (not listed here)", city)
    city_options += option(UNKNOWN_CITY, "City not specified", city)
    context = {"q": q, "experience": experience, "page": str(page)}
    hidden = "".join(
        f'<input type="hidden" name="{key}" value="{escape(value, quote=True)}">'
        for key, value in context.items()
    )
    clear = (f'<a href="/jobs?{escape(urlencode(context), quote=True)}">Clear page filters</a>'
             if role or city else "")
    return (f'<details class="filter-section">'
            f'<summary>Filter this page{(" · active" if role or city else "")}</summary>'
            f'<p class="filter-note" id="facet-note">These filters narrow the current feed page. '
            f'Role groups use job titles. A city appears only when the listing names one; '
            f'jobs without a city can still be open to India.</p>'
            f'<form class="facets" action="/jobs" method="get" aria-describedby="facet-note">{hidden}'
            f'<div><label for="role">Role group</label><select id="role" name="role">{role_options}</select></div>'
            f'<div><label for="city">Listed city</label><select id="city" name="city">{city_options}</select></div>'
            f'<button>Filter page</button></form></details>{clear}')

def digest_salary(salary):
    if not salary:
        return "Salary not listed"
    low, high = salary["min"], salary["max"]
    amount = (f"{low:,}–{high:,}" if low and high and low != high else
              f"{low:,}" if low and high else f"from {low:,}" if low else f"up to {high:,}")
    return f'Source salary: {salary["currency"]} {amount} · {salary["period"] or "pay period not verified"}'


def digest_body(snapshots, now):
    data = snapshots.read()
    if not data:
        return '<p>No digest has arrived yet. <a href="/jobs">Browse India jobs</a> in the meantime.</p>'
    checked = datetime.fromisoformat(data["checkedAt"])
    if now.timestamp() - checked.timestamp() > 172800:
        return '<p>No recent digest is available. <a href="/jobs">Browse India jobs</a> instead.</p>'
    out = []
    for job in sorted(data["jobs"], key=lambda row: row["sourceUpdatedAt"] or "", reverse=True):
        timestamp = lambda field: datetime.fromisoformat(job[field]).timestamp() if job[field] else None
        link = job["sourceLink"]
        item = {"title":job["title"], "companyName":job["company"], "guid":link, "applicationLink":link,
                "locationRestrictions":job["locationRestrictions"], "employmentType":job["employment"],
                "pubDate":timestamp("sourceUpdatedAt"), "expiryDate":timestamp("listedUntil"),
                "digestSalary":digest_salary(job["listedSalary"])}
        out.append(row(item, now.timestamp(), digest=True))
    note = f'<p>Selected from the Himalayas feed by the daily AI jobs workflow. Last checked {checked:%d %b %Y, %H:%M} UTC. This is a shortlist, not all jobs.</p>'
    return note + ("".join(out).strip() or "<p>No unexpired roles in this digest. Check the full Jobs feed.</p>")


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
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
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
        if url.path not in {"/", "/jobs"}:
            return self.send_body(404, b"Not found", "text/plain")
        # A blank keyword means all roles; initial entry keeps the existing default.
        args = parse_qs(url.query, max_num_fields=12, keep_blank_values=True) if url.query.count("&") < 12 else {}
        snapshots = getattr(self.server, "snapshots", None)
        if args.get("view") == ["discover"]:
            return self.send_body(200, shell("", discovery_body(), digest_enabled=snapshots is not None, discovery_page=True).encode())
        if args.get("view") == ["digest"]:
            if snapshots is None:
                return self.send_body(404, b"Not found", "text/plain")
            try:
                fragment = digest_body(snapshots, datetime.now(timezone.utc))
                status = 200
            except (OSError, ValueError, KeyError, TypeError):
                status, fragment = 503, "<p>The digest is temporarily unavailable.</p>"
            return self.send_body(status, shell("", fragment, digest_enabled=True, digest_page=True).encode())
        q = " ".join(args.get("q", ["AI Engineer"])[0].split())[:80]
        experience = args.get("experience", [""])[0]
        if experience not in EXPERIENCE:
            experience = ""
        raw_page = args.get("page", ["1"])[0]
        page = min(20, max(1, int(raw_page))) if re.fullmatch(r"[0-9]{1,3}", raw_page) else 1
        role = args.get("role", [""])[0]
        if role not in ROLE_GROUPS:
            role = ""
        requested_city = args.get("city", [""])[0]
        city = (UNKNOWN_CITY if requested_city == UNKNOWN_CITY else
                city_label({"city": requested_city}).casefold())
        try:
            data = search(q, page, experience)
        except (ValueError, OSError):
            msg = "Search is temporarily unavailable. Wait a moment and try again."
            facets = facet_form(q, experience, page, role, city, {}, set()) if role or city else ""
            return self.send_body(503, shell(q, f'<p role="status">{msg}</p>', experience, facets, digest_enabled=snapshots is not None).encode())
        now = datetime.now(timezone.utc).timestamp()
        jobs = [j for j in data["jobs"][:20] if visible_job(j, now)]
        cities, groups = facet_options(jobs)
        matching = [
            j for j in jobs if (not role or role_group(j.get("title")) == role)
            and (not city or (city_label(j).casefold() or UNKNOWN_CITY) == city)
        ]
        results = "".join(row(j, now) for j in matching)
        facets = facet_form(q, experience, page, role, city, cities, groups) if jobs or role or city else ""
        total = data.get("totalCount")
        next_exists = type(total) is int and total > page * 20 and page < 20
        def link(n, label):
            params = {"q": q, "page": n}
            params.update({key: value for key, value in (
                ("experience", experience), ("role", role), ("city", city)
            ) if value})
            return '<a href="/jobs?' + escape(urlencode(params), quote=True) + '">' + label + '</a>'
        nav = (link(page-1,"Previous page") if page>1 else "") + (link(page+1,"Next page") if next_exists else "")
        active = f" · {EXPERIENCE[experience][0]}" if experience else ""
        empty = ("No matching listings on this page. Clear page filters"
                 + (" or check the next page." if next_exists else ".")
                 if role or city else
                 "No matching listings on this page. Try a different level or keyword.")
        body = (f'<h2 class="page-heading">Listings</h2><p class="page-summary">Page {page} · Himalayas{active}'
                f' · {len(matching)} shown here</p>') + (results or f"<p>{empty}</p>")
        if nav:
            body += f'<nav aria-label="Results pages">{nav}</nav>'
        return self.send_body(200, shell(q, body, experience, facets, digest_enabled=snapshots is not None).encode())

if __name__ == "__main__":
    from n8n_digest import configured
    snapshots, ingest = configured(listing_ref, explicitly_india)
    with BoundedHTTPServer(("0.0.0.0", 8307), Handler) as feed:
        feed.snapshots = snapshots
        if ingest:
            threading.Thread(target=ingest.serve_forever, daemon=True).start()
        try:
            feed.serve_forever()
        finally:
            if ingest:
                ingest.shutdown()
                ingest.server_close()
