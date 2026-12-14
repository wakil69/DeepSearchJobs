"""Render an approved structured Resume Matcher document without a web UI."""
from html import escape
from io import BytesIO
import json
import unicodedata


def resume_pdf(doc):
    from reportlab.lib.colors import HexColor
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

    if not isinstance(doc, dict) or len(json.dumps(doc)) > 128000:
        raise ValueError("Resume export is too large or malformed")
    if doc.get("customSections"):
        raise ValueError("This layout does not export custom section types yet")

    story = []
    styles = {
        "name": ParagraphStyle("name", fontName="Helvetica-Bold", fontSize=24,
                               leading=28, textColor=HexColor("#16261d"), spaceAfter=5),
        "heading": ParagraphStyle("heading", fontName="Helvetica-Bold", fontSize=12,
                                  leading=16, spaceBefore=12, spaceAfter=5, keepWithNext=True),
        "entry": ParagraphStyle("entry", fontName="Helvetica-Bold", fontSize=10,
                                leading=14, spaceBefore=5, keepWithNext=True),
        "text": ParagraphStyle("text", fontName="Helvetica", fontSize=10,
                               leading=14, spaceAfter=4),
        "bullet": ParagraphStyle("bullet", fontName="Helvetica", fontSize=10,
                                 leading=14, leftIndent=12, spaceAfter=3),
    }

    def clean(value):
        if not isinstance(value, str):
            return ""
        return " ".join("".join(c for c in value if c.isspace() or
                               not unicodedata.category(c).startswith("C")).split())

    def add(value, kind="text"):
        value = clean(value)
        if value:
            if len(value) > 8192:
                raise ValueError("Resume export contains an oversized field")
            # No HTML, links, images or browser execution from resume content.
            # Built-in fonts are Latin-focused; fail instead of dropping glyphs.
            try:
                value.encode("cp1252")
            except UnicodeEncodeError:
                raise ValueError("This layout currently requires Latin-script text") from None
            story.append(Paragraph(escape(value, quote=False), styles[kind]))

    def join(values):
        return " · ".join(v for v in (clean(x) for x in values) if v)

    def array(value, cap=40):
        if isinstance(value, list) and len(value) > cap:
            raise ValueError("Resume export contains too many entries")
        return value if isinstance(value, list) else []

    info = doc.get("personalInfo") if isinstance(doc.get("personalInfo"), dict) else {}
    if not clean(info.get("name")):
        raise ValueError("A reviewed name is required for PDF export")
    add(info.get("name"), "name")
    add(info.get("title"))
    add(join(info.get(key) for key in ("location", "email", "phone")))
    add(join(info.get(key) for key in ("website", "linkedin", "github")))
    if clean(doc.get("summary")):
        add("Summary", "heading")
        add(doc["summary"])

    for label, field, main_keys, meta_keys in (
        ("Experience", "workExperience", ("title", "company"), ("years", "location")),
        ("Projects", "personalProjects", ("name", "role"), ("years", "website", "github")),
        ("Education", "education", ("degree", "institution"), ("years",)),
    ):
        entries = [r for r in array(doc.get(field)) if isinstance(r, dict)
                   and any(clean(r.get(k)) for k in main_keys)]
        if not entries:
            continue
        add(label, "heading")
        for entry in entries:
            add(join(entry.get(k) for k in main_keys), "entry")
            add(join(entry.get(k) for k in meta_keys))
            desc = entry.get("description")
            if isinstance(desc, str):
                add(desc)
            else:
                for bullet in array(desc):
                    if clean(bullet):
                        add("• " + clean(bullet), "bullet")

    extras = doc.get("additional")
    if isinstance(extras, dict):
        for key, title in (("technicalSkills", "Skills"), ("certificationsTraining", "Certifications"),
                           ("languages", "Languages"), ("awards", "Awards")):
            values = join(array(extras.get(key), 100))
            if values:
                add(title, "heading")
                add(values)
    story.append(Spacer(1, 8))
    buffer = BytesIO()
    SimpleDocTemplate(buffer, pagesize=A4, leftMargin=48, rightMargin=48, topMargin=44,
                      bottomMargin=42, title="Reviewed resume", author="").build(story)
    return buffer.getvalue()
