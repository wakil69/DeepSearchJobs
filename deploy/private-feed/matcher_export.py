"""Render an approved structured Resume Matcher document without a web UI."""
import json
import unicodedata
from matcher_pdf_sections import source_pdf_sections
from matcher_pdf_layout import arranged_pdf_layout


def resume_pdf(doc):
    if not isinstance(doc, dict) or len(json.dumps(doc)) > 128000:
        raise ValueError("Resume export is too large or malformed")
    pdf_sections = source_pdf_sections(doc)
    if doc.get("customSections") and not pdf_sections:
        raise ValueError("This layout does not export custom section types yet")

    story = []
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
            story.append((kind, value))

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
    if pdf_sections:
        for kind, line in arranged_pdf_layout(pdf_sections, info.get("name", "")):
            add("• " + line if kind == "bullet" else line, kind)
    return _pdf(story)


def _pdf(story):
    # Only fixed PDF operators and encoded text. No images, markup, links,
    # file loads, compressed objects, or third-party renderer are required.
    styles = {
        "name": ("F2", 23, 28, 10, 0),
        "heading": ("F2", 13, 17, 13, 0),
        "entry": ("F2", 11, 15, 8, 0),
        "date": ("F1", 9, 13, 1, 0),
        "contact": ("F1", 10, 14, 0, 0),
        "text": ("F1", 10, 14, 4, 0),
        "bullet": ("F1", 10, 14, 1, 10),
    }
    page_background = "q 1 1 1 rg 0 0 595 842 re f Q"
    pages = [[page_background]]
    y = 790
    for kind, value in story:
        font, size, leading, gap, inset = styles[kind]
        lines = _wrap_to_width(value, 496 - inset, size, bold=font=="F2")
        if y - gap - leading * min(len(lines), 2) < 60:
            pages.append([page_background])
            y = 790
        y -= gap
        for line in lines:
            if y < 56:
                pages.append([page_background])
                y = 790
            if len(pages) > 12:
                raise ValueError("Export exceeds the 12-page layout limit")
            raw = line.encode("cp1252").hex()
            ink = "0.25 0.31 0.28" if kind in {"date","contact"} else "0.11 0.17 0.13"
            pages[-1].append(f"BT /{font} {size} Tf {ink} rg 1 0 0 1 {48+inset} {y} Tm <{raw}> Tj ET")
            if kind == "heading":
                pages[-1].append(f"q 0.82 0.86 0.83 RG 0.5 w 48 {y-5} m 547 {y-5} l S Q")
            y -= leading
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        ("<< /Type /Pages /Count " + str(len(pages)) + " /Kids [" +
         " ".join(f"{5 + i*2} 0 R" for i in range(len(pages))) + "] >>").encode("ascii"),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>",
    ]
    for i, commands in enumerate(pages):
        objects.append((f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
                        f"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> "
                        f"/Contents {6 + i*2} 0 R >>").encode("ascii"))
        stream = ("\n".join(commands) + "\n").encode("ascii")
        objects.append(f"<< /Length {len(stream)} >>\nstream\n".encode("ascii") +
                       stream + b"endstream")
    out = bytearray(b"%PDF-1.4\n")
    index = [0]
    for n, obj in enumerate(objects, 1):
        index.append(len(out))
        out += f"{n} 0 obj\n".encode("ascii") + obj + b"\nendobj\n"
    pointer = len(out)
    out += f"xref\n0 {len(index)}\n0000000000 65535 f \n".encode("ascii")
    out += b"".join(f"{offset:010d} 00000 n \n".encode("ascii") for offset in index[1:])
    out += (f"trailer\n<< /Size {len(index)} /Root 1 0 R >>\nstartxref\n{pointer}\n%%EOF\n").encode("ascii")
    return bytes(out)

def _wrap_to_width(text, width, size, *, bold):
    def units(char):
        if char in " ilI.,:;'!|":
            return .35
        if char in "mMwW@%&":
            return .91
        if char.isupper() or char.isdecimal():
            return .70
        return .62
    limit=width/(size*(1.05 if bold else 1.0))
    lines=[]
    line=""
    used=0
    for word in text.split():
        word_width=sum(units(char) for char in word)
        if line and used+word_width+.35>limit:
            lines.append(line)
            line=""
            used=0
        if word_width>limit:
            for char in word:
                if line and used+units(char)>limit:
                    lines.append(line)
                    line=""
                    used=0
                line+=char
                used+=units(char)
        else:
            if line:
                line+=" "
                used+=.35
            line+=word
            used+=word_width
    if line:
        lines.append(line)
    return lines
