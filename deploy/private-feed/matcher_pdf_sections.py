"""Recognize the two worker-owned source-preserved PDF text sections."""
_SOURCE = "pdf_source"
_MATCH = "pdf_matches"


def source_pdf_sections(doc):
    sections = doc.get("customSections")
    if not isinstance(sections, dict) or _SOURCE not in sections or set(sections) - {_SOURCE, _MATCH}:
        return None
    blocks = []
    for key, title in ((_MATCH, "Relevant wording"), (_SOURCE, "Source résumé")):
        if key not in sections:
            continue
        entry = sections[key]
        if (not isinstance(entry, dict) or entry.get("sectionType") != "text"
                or entry.get("items") or entry.get("strings")):
            return None
        raw = entry.get("text")
        if not isinstance(raw, str) or not raw.strip() or len(raw) > 9000:
            return None
        lines = [line.strip() for line in raw.splitlines() if line.strip()]
        if not lines or len(lines) > 350:
            return None
        blocks.append((title, lines))
    if _MATCH in sections:
        original = set(blocks[-1][1])
        if len(blocks[0][1]) > 4 or any(line not in original for line in blocks[0][1]):
            return None
    return blocks
