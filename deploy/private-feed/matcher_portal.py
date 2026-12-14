"""Private, Google-verified HTTP portal; no test identity mode."""
from email import policy
from email.parser import BytesParser
from html import escape
from json import dumps
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import re
from urllib.parse import parse_qs, urlsplit

from matcher_adapter import csrf_token, verify_csrf
from app import EXPERIENCE
from matcher_listings import PATH, RoleSearch
from matcher_queue import QueueFull
from matcher_upload_guard import COMPRESSED

GET = {"/match", "/match/draft", "/match/pdf"}
POST = {"/match/start", "/match/approve", "/match/erase"}
DRAFT = re.compile(r"[0-9a-f]{32}\Z")
MULTIPART = re.compile(r'multipart/form-data;\s*boundary=("?[A-Za-z0-9._-]{1,70}"?)\Z', re.IGNORECASE)

STYLE = b"""*{box-sizing:border-box}body{margin:0;background:#f5f4ed;color:#202923;font:17px system-ui,sans-serif}
main{max-width:760px;margin:auto;padding:24px 20px 64px}nav{margin-bottom:40px;font-size:15px}a{color:#294934;text-underline-offset:4px}
h1{font:clamp(36px,7vw,56px) Georgia,serif;line-height:1.06;margin:0 0 20px}p,li{line-height:1.6}
label{font-weight:700;display:block;margin:24px 0 8px}button,.button{display:inline-block;margin:14px 12px 4px 0;padding:12px 17px;
border:1px solid #35543e;border-radius:5px;background:#35543e;color:white;font:inherit;text-decoration:none}form{margin-bottom:12px}
small{color:#4c5b50}section{padding:20px;background:#fffdf8;border:1px solid #dddcd2;border-radius:7px;margin:18px 0}
.subtle{background:transparent;color:#35543e}.titleline{margin-bottom:5px}input{max-width:100%}"""
LIMITED = "Upload a PDF with selectable text (up to 5 pages) or a Word .docx, up to 2 MB. The draft stays in this workspace temporarily. No application is sent."


JOBS_UPLOAD_JS = '(() => {\n  const form = document.querySelector("#jobs-pdf-upload");\n  if (!form) return;\n  const submit = form.querySelector("button[type=submit]");\n  const status = document.querySelector("#jobs-pdf-status");\n  const input = form.querySelector("input[type=file]");\n  let busy = false;\n  submit.disabled = false;\n  form.addEventListener("submit", async (event) => {\n    event.preventDefault();\n    if (busy || !form.reportValidity()) return;\n    const [file] = input.files;\n    if (!file || !/\\.pdf$/i.test(file.name) || !file.size || file.size > 2097152) {\n      status.textContent = "Choose a PDF file up to 2 MB.";\n      return;\n    }\n    busy = true;\n    submit.disabled = true;\n    status.textContent = "Starting your draft…";\n    try {\n      const response = await fetch("/match/jobs-upload-token", {\n        headers: {"Accept": "application/json"}, credentials: "same-origin",\n        cache: "no-store", redirect: "error", signal: AbortSignal.timeout(10000)\n      });\n      if (!response.ok || !response.headers.get("Content-Type")?.startsWith("application/json")) {\n        throw new Error("Upload session unavailable");\n      }\n      const {csrf} = await response.json();\n      if (typeof csrf !== "string" || !/^[A-Za-z0-9_-]{43}=$/.test(csrf)) throw new Error("Upload session unavailable");\n      form.elements.namedItem("csrf").value = csrf;\n      HTMLFormElement.prototype.submit.call(form);\n    } catch {\n      busy = false;\n      submit.disabled = false;\n      status.textContent = "Couldn’t start the upload. Try again or open Resume Matcher below.";\n    }\n  });\n})();'.encode('utf-8')

class Portal(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 8

    def __init__(self, address, boundary, workflow, secret, *, allow_uploads=True):
        if not isinstance(secret, bytes) or len(secret) < 32:
            raise ValueError("Missing portal session secret")
        self.boundary, self.workflow, self.secret = boundary, workflow, secret
        self.allow_uploads = allow_uploads
        super().__init__(address, Handler)


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(7)

    def log_message(self, *_args):
        pass

    def respond(self, status, text, mime="text/html; charset=utf-8", location=None):
        raw = text.encode() if isinstance(text, str) else text
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "private, no-store")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.send_header("X-Robots-Tag", "noindex, nofollow")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if mime == "application/pdf":
            self.send_header("Content-Disposition", 'attachment; filename="tailored-resume.pdf"')
        if location:
            self.send_header("Location", location)
        self.end_headers()
        self.wfile.write(raw)

    def page(self, title, body, status=200):
        name = escape(title)
        return self.respond(status, '<!doctype html><html lang="en"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{name} · Signalwork Jobs</title><link rel="stylesheet" href="/match/style.css">'
            f'<main><nav><a href="/jobs">← India jobs</a></nav><h1>{name}</h1>{body}</main></html>')

    def form(self, route, label, *, fields=None, inner="", multipart=False, subtle=False):
        token = csrf_token(self.server.secret, self.identity.key, route, self.identity.session)
        values = {"csrf": token, **(fields or {})}
        hidden = "".join(f'<input type="hidden" name="{escape(k)}" value="{escape(v, quote=True)}">'
                         for k, v in values.items())
        enc = ' enctype="multipart/form-data"' if multipart else ""
        klass = ' class="subtle"' if subtle else ""
        return f'<form action="{route}" method="post"{enc}>{hidden}{inner}<button{klass}>{escape(label)}</button></form>'

    def read_form(self, route):
        sizes = self.headers.get_all("Content-Length") or []
        types = self.headers.get_all("Content-Type") or []
        if (self.headers.get_all("Transfer-Encoding") or len(types) != 1 or len(sizes) != 1
                or not re.fullmatch(r"[0-9]{1,8}", sizes[0])):
            raise ValueError("Invalid form.")
        size, ctype = int(sizes[0]), types[0]
        upload = route == "/match/start"
        if not 0 < size <= (COMPRESSED + 8192 if upload else 2048):
            raise ValueError("The upload is too large.")
        if upload:
            if not MULTIPART.fullmatch(ctype):
                raise ValueError("A PDF or DOCX file is required.")
        elif ctype != "application/x-www-form-urlencoded":
            raise ValueError("Invalid form.")
        data = self.rfile.read(size)
        if len(data) != size:
            raise ValueError("The upload was incomplete.")
        if upload:
            msg = BytesParser(policy=policy.default).parsebytes(
                f"Content-Type: {ctype}\r\nMIME-Version: 1.0\r\n\r\n".encode("ascii") + data)
            if not msg.is_multipart() or msg.defects:
                raise ValueError("Invalid upload.")
            fields = {}
            for part in msg.iter_parts():
                key = part.get_param("name", header="Content-Disposition")
                if (part.is_multipart() or part.defects or key not in {"csrf", "listing", "role", "experience", "document"}
                        or key in fields or part.get_content_disposition() != "form-data"
                        or part.get_all("Content-Transfer-Encoding")):
                    raise ValueError("Invalid upload field.")
                value = part.get_payload(decode=True)
                if not isinstance(value, bytes):
                    raise ValueError("Invalid upload field.")
                if key == "document":
                    filename = part.get_filename() or ""
                    kind = filename.rsplit(".", 1)[-1].casefold() if "." in filename else ""
                    if kind not in {"docx", "pdf"}:
                        raise ValueError("A PDF or DOCX file is required.")
                    fields[key] = value
                    fields["kind"] = kind
                else:
                    if len(value) > 300:
                        raise ValueError("Invalid upload field.")
                    fields[key] = value.decode("utf-8")
        else:
            pairs = parse_qs(data.decode("ascii"), strict_parsing=True, max_num_fields=2)
            if any(len(v) != 1 for v in pairs.values()):
                raise ValueError("Invalid form.")
            fields = {k: v[0] for k, v in pairs.items()}
        allowed = ({"csrf", "listing", "document", "kind"}, {"csrf", "role", "experience", "document", "kind"}) if upload else ({"csrf", "draft"},)
        if set(fields) not in allowed:
            raise ValueError("Invalid form fields.")
        if not verify_csrf(fields["csrf"], self.server.secret, self.identity.key, route, self.identity.session):
            raise PermissionError("This form expired. Reopen the page and try again.")
        return fields

    def only_query(self, query, name):
        args = parse_qs(query, strict_parsing=True, max_num_fields=1)
        if set(args) != {name} or len(args[name]) != 1:
            raise ValueError("Invalid request.")
        return args[name][0]

    def draft_ui(self, ident, draft):
        link = "/match/draft?draft=" + ident
        erase = self.form("/match/erase", "Delete draft and résumé", fields={"draft": ident}, subtle=True)
        state = draft["state"]
        if state in {"queued", "matching", "approving"}:
            return self.page("Working on your draft",
                '<p>This usually takes a few minutes. You can come back to this page.</p>'
                f'<p><a href="{link}">Refresh status</a></p>' + erase)
        if state == "unreadable":
            return self.page("Couldn’t read the résumé",
                "<p>For PDF, use an unlocked file with selectable text, not a scan. "
                "Delete this attempt, then upload a text-based PDF or a Word file.</p>" + erase)
        if state == "failed":
            return self.page("Couldn’t finish this draft",
                "<p>Delete this attempt and try another PDF or Word file. Nothing was sent to an employer.</p>" + erase)
        listing = draft["listing"]
        summary = f"<p>{escape(listing.title)} · {escape(listing.company)}<br><small>Listing from Himalayas</small></p>"
        if state == "approved":
            return self.page("Your draft is approved", summary +
                f'<p><a class="button" href="/match/pdf?draft={ident}">Download PDF</a></p>' + erase)
        review = draft["review"]
        info = review.get("personalInfo", {})
        sections = [f'<section><h2>{escape(info.get("name", ""))}</h2>']
        for info_keys in (("title","location"), ("email","phone"), ("website","linkedin","github")):
            line = " · ".join(escape(info[k]) for k in info_keys if isinstance(info.get(k), str) and info[k])
            if line:
                sections.append(f"<p>{line}</p>")
        if review.get("summary"):
            sections.append(f'<p>{escape(review["summary"])}</p>')
        for name, key, labels in (("Experience","workExperience",("title","company","years","location")),
                                  ("Education","education",("degree","institution","years")),
                                  ("Projects","personalProjects",("name","role","years"))):
            entries = review.get(key) or []
            if entries:
                sections.append(f"<h3>{name}</h3>")
                for entry in entries:
                    heading = " · ".join(escape(entry[k]) for k in labels if isinstance(entry.get(k), str) and entry[k])
                    desc = entry.get("description") or []
                    if isinstance(desc, str):
                        desc = [desc]
                    sections.append(f"<p><strong>{heading}</strong></p>" +
                        "<ul>" + "".join(f"<li>{escape(d)}</li>" for d in desc if isinstance(d,str)) + "</ul>")
        for label, key in (("Skills","technicalSkills"),("Languages","languages"),("Certifications","certificationsTraining"),("Awards","awards")):
            values = review.get("additional", {}).get(key) or []
            if values:
                sections.append(f"<h3>{label}</h3><p>" + ", ".join(escape(x) for x in values if isinstance(x,str)) + "</p>")
        sections.append("</section>")
        # Unsupported sections cannot be approved until the review/export
        # can present them and is proven not to drop content.
        if review.get("customSections"):
            return self.page("This draft needs manual review",summary + "".join(sections) +
                "<p>This version cannot export custom sections.</p>" + erase)
        return self.page("Review your tailored draft", summary +
            "<p>Check dates, skills, and achievements against your original résumé before approving.</p>" +
            "".join(sections) + self.form("/match/approve","Approve draft",fields={"draft": ident}) + erase)

    def handle_portal(self):
        try:
            if len(self.path) > 640:
                raise ValueError("Invalid request.")
            url = urlsplit(self.path)
            if url.scheme or url.netloc or url.fragment:
                raise LookupError("Not found.")
            route = url.path
            if route == "/match/style.css" and self.command == "GET" and not url.query:
                return self.respond(200, STYLE, "text/css; charset=utf-8")
            self.identity = self.server.boundary.authenticate(self.headers)
            if not self.server.allow_uploads:
                if route != "/match" or self.command != "GET" or url.query:
                    raise LookupError("Not found.")
                return self.page("Google access confirmed",
                    "<p>Your account can reach Resume Matcher. Uploads are not enabled.</p>")
            flow = self.server.workflow
            if self.command == "GET" and not url.query:
                if route == "/match/jobs-upload.js":
                    return self.respond(200, JOBS_UPLOAD_JS, "text/javascript; charset=utf-8")
                if route == "/match/jobs-upload-token":
                    token = csrf_token(self.server.secret, self.identity.key, "/match/start", self.identity.session)
                    return self.respond(200, dumps({"csrf": token}), "application/json")
            if self.command == "GET":
                if route not in GET:
                    raise LookupError("Not found.")
                if route == "/match":
                    current = flow.current(self.identity)
                    if current:
                        return self.respond(303, b"", location=f"/match/draft?draft={current}")
                    selections = parse_qs(url.query, keep_blank_values=True, strict_parsing=True, max_num_fields=2)
                    if not selections or set(selections) == {"role", "experience"}:
                        if any(len(x) != 1 for x in selections.values()):
                            raise ValueError("Invalid selection.")
                        saved_role = selections.get("role", [""])[0]
                        saved_level = selections.get("experience", [""])[0]
                        if selections:
                            RoleSearch(saved_role, saved_level)
                        items = '<option value="">Any experience</option>' + "".join(
                            f'<option value="{escape(k)}"{" selected" if k == saved_level else ""}>{escape(v[0])}</option>' for k,v in EXPERIENCE.items())
                        controls = (
                            f'<label for="role">Target role</label><input id="role" name="role" maxlength="100" required value="{escape(saved_role,quote=True)}" placeholder="AI Infrastructure Engineer">'
                            '<label for="experience">Experience level</label><select id="experience" name="experience">' + items + '</select>'
                            '<label for="resume">Your base résumé</label><input id="resume" type="file" name="document" accept=".pdf,.docx,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document" required>'
                        )
                        return self.page("Find a job and prepare a draft",
                            '<p>Choose a role and upload your base résumé. I’ll prepare one draft for an open India-eligible result without you opening a listing.</p>'
                            f"<p>{LIMITED}</p>" + self.form("/match/start","Find a job and draft",inner=controls,multipart=True) +
                            '<p><a href="/jobs">Browse listings instead</a></p>')
                    ref = self.only_query(url.query, "listing")
                    if not PATH.fullmatch(ref):
                        raise ValueError("Choose an India-eligible Jobs listing.")
                    controls = '<label for="resume">Your résumé</label><input id="resume" type="file" name="document" accept=".pdf,.docx,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document" required>'
                    return self.page("Tailor your résumé", f"<p>{LIMITED}</p>" +
                        self.form("/match/start", "Create a draft", fields={"listing":ref}, inner=controls, multipart=True))
                ident = self.only_query(url.query, "draft")
                if not DRAFT.fullmatch(ident):
                    raise LookupError("Draft not found.")
                if route == "/match/pdf":
                    return self.respond(200, flow.export(self.identity, ident), "application/pdf")
                return self.draft_ui(ident, flow.inspect(self.identity, ident))
            if route not in POST or url.query:
                raise LookupError("Not found.")
            fields = self.read_form(route)
            if route == "/match/start":
                if "listing" in fields:
                    selection = fields["listing"]
                    if not PATH.fullmatch(selection):
                        raise ValueError("Choose an India-eligible Jobs listing.")
                else:
                    selection = RoleSearch(fields["role"], fields["experience"])
                ident = flow.submit(self.identity, fields["document"], selection, kind=fields["kind"])
                return self.respond(303,b"",location=f"/match/draft?draft={ident}")
            ident = fields["draft"]
            if not DRAFT.fullmatch(ident):
                raise LookupError("Draft not found.")
            if route == "/match/approve":
                flow.approve(self.identity, ident)
                return self.respond(303,b"",location=f"/match/draft?draft={ident}")
            flow.erase(self.identity, ident)
            return self.page("Deletion requested", "<p>Your draft is no longer visible. The temporary worker clears it once any current work stops.</p>")
        except PermissionError:
            return self.page("Private access only", "<p>Sign in with an allowed Google account.</p>", 403)
        except LookupError:
            return self.page("Not found", "<p>This draft is not available.</p>", 404)
        except QueueFull:
            return self.page("Matcher is busy", '<p><a href="/match">Return to your draft</a> and try again shortly.</p>', 409)
        except (ValueError, OSError, KeyError, TypeError):
            return self.page("Couldn’t complete the request",
                f'<p>{LIMITED} <a href="/match">Return to Matcher</a>.</p>', 400)

    do_GET = handle_portal
    do_POST = handle_portal
