"""Resume layout from literal PDF text. Classify lines, never rewrite claims."""
import re

HEADINGS = {
    "summary", "professional summary", "profile", "professional profile", "objective",
    "experience", "work experience", "professional experience", "employment history",
    "employment", "career history", "education", "academic background", "academic qualifications",
    "skills", "technical skills", "core skills", "core competencies", "technologies",
    "projects", "personal projects", "selected projects", "key projects",
    "certifications", "certifications and training", "languages", "awards", "achievements",
    "publications", "volunteering", "volunteer experience", "interests", "references",
}
ROLE_SECTIONS = {
    "experience", "work experience", "professional experience", "employment history",
    "employment", "career history", "education", "academic background",
    "academic qualifications", "projects", "personal projects", "selected projects",
    "key projects", "volunteering", "volunteer experience",
}
BULLET = re.compile(r"^(?:[•◦●○▪▫■·*]|[-–—])\s+")
DATE_TOKEN = re.compile(r"\b(?:19|20)\d{2}\b|\b(?:present|current)\b", re.IGNORECASE)
MONTH = re.compile(r"\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?\b", re.IGNORECASE)


def heading_key(line):
    return " ".join(line.rstrip(" :").casefold().replace("&", "and").replace("/", " ").split())


def date_line(line):
    if not DATE_TOKEN.search(line) or len(line) > 54:
        return False
    rest = MONTH.sub("", DATE_TOKEN.sub("", line))
    rest = re.sub(r"\bto\b", "", rest, flags=re.IGNORECASE)
    return not any(ch.isalpha() for ch in rest)


def source_layout(lines, already_shown_name=""):
    section = ""
    for i, line in enumerate(lines):
        if i == 0 and already_shown_name and line.strip() == already_shown_name.strip():
            continue
        key = heading_key(line)
        if key in HEADINGS:
            section = key
            yield "heading", line
            continue
        prefix = BULLET.match(line)
        if prefix:
            yield "bullet", line[prefix.end():]
            continue
        if date_line(line):
            yield "date", line
            continue
        next_date = i + 1 < len(lines) and date_line(lines[i + 1])
        dated_role = (DATE_TOKEN.search(line) and len(line) <= 115
                      and any(mark in line for mark in ("·", "|", "–", "—", "(")))
        if section in ROLE_SECTIONS and len(line) <= 115 and (next_date or dated_role):
            yield "entry", line
            continue
        if not section and (len(line) <= 120 and ("@" in line or "linkedin" in key or "github" in key or i <= 2)):
            yield "contact", line
            continue
        yield "text", line

def arranged_pdf_layout(blocks, name):
    source = next((lines for title, lines in blocks if title == "Source résumé"), [])
    highlights = next((lines for title, lines in blocks if title == "Relevant wording"), [])
    rows = list(source_layout(source, name))
    index = 0
    while index < len(rows) and rows[index][0] == "contact":
        yield rows[index]
        index += 1
    if highlights:
        yield "heading", "Match highlights"
        for line in highlights:
            yield "bullet", BULLET.sub("", line)
    yield from rows[index:]
