"""Conservative DOCX-only admission checks for the future private upload route.

This is not a substitute for the parser sandbox. No file has been handed to
the worker when this check raises. PDFs and drawings are outside this profile.
"""
from io import BytesIO
from pathlib import PurePosixPath
import re
from xml.etree import ElementTree
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile

COMPRESSED = 2 * 1024 * 1024
EXPANDED = 6 * 1024 * 1024
PER_PART = 1024 * 1024
MAX_ENTRIES = 64
NEEDED = {"[Content_Types].xml", "_rels/.rels", "word/document.xml"}
THUMBNAIL = "docProps/thumbnail.jpeg"
THUMB_REL = "http://schemas.openxmlformats.org/package/2006/relationships/metadata/thumbnail"
VALID = re.compile(
    r"(?:\[Content_Types\]\.xml|_rels/\.rels|"
    r"docProps/(?:app|core|custom)\.xml|customXml/(?:item[1-9][0-9]*|itemProps[1-9][0-9]*)\.xml|"
    r"customXml/_rels/item[1-9][0-9]*\.xml\.rels|"
    r"word/(?:document|styles(?:WithEffects)?|settings|webSettings|fontTable|numbering|"
    r"comments|footnotes|endnotes|header[1-9][0-9]*|footer[1-9][0-9]*)\.xml|"
    r"word/theme/theme[1-9][0-9]*\.xml|word/_rels/document\.xml\.rels)\Z"
)
BLOCK_ELEMENTS = {
    "altchunk", "object", "oleobject", "control", "drawing", "pict", "subdoc",
    "attachedtemplate", "fldsimple", "instrtext", "afchunk",
}
DOC_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
DOC_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
OPC_REL = "http://schemas.openxmlformats.org/package/2006/relationships"


class UnsupportedUpload(ValueError):
    pass


def _invalid():
    return UnsupportedUpload(
        "Upload a text-only DOCX (up to 2 MB), without pictures, embedded content or external links."
    )


def check_text_docx(raw):
    if not isinstance(raw, bytes) or not 0 < len(raw) <= COMPRESSED or not raw.startswith(b"PK\x03\x04"):
        raise _invalid()
    try:
        with ZipFile(BytesIO(raw)) as archive:
            entries = archive.infolist()
            names = {entry.filename for entry in entries}
            if (len(entries) != len(names) or len(entries) > MAX_ENTRIES or not NEEDED <= names
                    or sum(entry.file_size for entry in entries) > EXPANDED):
                raise _invalid()
            parts_for_worker = {}
            thumbnail = THUMBNAIL in names
            for entry in entries:
                if ((entry.filename != THUMBNAIL and not VALID.fullmatch(entry.filename))
                        or entry.orig_filename != entry.filename
                        or entry.compress_type not in (ZIP_STORED, ZIP_DEFLATED)
                        or entry.file_size > PER_PART or entry.flag_bits & 1):
                    raise _invalid()
                with archive.open(entry) as member:
                    content = member.read(PER_PART + 1)
                if len(content) != entry.file_size or len(content) > PER_PART:
                    raise _invalid()
                if entry.filename == THUMBNAIL:
                    if len(content) > 65536:
                        raise _invalid()
                    continue
                # Check a single Unicode decoding before parsing. Reject empty
                # markup, DTDs and entities, including non-UTF-8 XML variants.
                xml = content.decode("utf-8-sig")
                if "\0" in xml or "<!" in xml:
                    raise _invalid()
                root = ElementTree.fromstring(xml)
                if any(node.tag.rsplit("}", 1)[-1].casefold() in BLOCK_ELEMENTS for node in root.iter()):
                    raise _invalid()
                if entry.filename == "word/document.xml":
                    if root.tag != f"{{{DOC_NS}}}document" or root.find(f"{{{DOC_NS}}}body") is None:
                        raise _invalid()
                if entry.filename == "[Content_Types].xml":
                    main = [node.get("ContentType") for node in root if node.get("PartName") == "/word/document.xml"]
                    if main != [DOC_MIME]:
                        raise _invalid()
                if entry.filename.endswith(".rels"):
                    if root.tag != f"{{{OPC_REL}}}Relationships":
                        raise _invalid()
                    for relation in list(root):
                        if relation.tag != f"{{{OPC_REL}}}Relationship" or relation.get("TargetMode") not in (None, "Internal"):
                            raise _invalid()
                        target = relation.get("Target", "")
                        if not target or not re.fullmatch(r"[A-Za-z0-9_./-]+", target) or target.startswith("//"):
                            raise _invalid()
                        base = PurePosixPath(entry.filename).parent.parent
                        parts = [] if target.startswith("/") else list(base.parts)
                        for segment in PurePosixPath(target.lstrip("/")).parts:
                            if segment == "..":
                                if not parts:
                                    raise _invalid()
                                parts.pop()
                            else:
                                parts.append(segment)
                        normalized = "/".join(parts)
                        if normalized not in names:
                            raise _invalid()
                        if normalized == THUMBNAIL:
                            if entry.filename != "_rels/.rels" or relation.get("Type") != THUMB_REL:
                                raise _invalid()
                            root.remove(relation)
                    if thumbnail and entry.filename == "_rels/.rels":
                        content = ElementTree.tostring(root, encoding="utf-8")
                if thumbnail:
                    parts_for_worker[entry.filename] = content
            if thumbnail:
                # Some Word templates add a document thumbnail even when the
                # actual résumé has no images. Discard it before the converter.
                rebuilt = BytesIO()
                with ZipFile(rebuilt, "w", ZIP_DEFLATED, compresslevel=6) as cleaned:
                    for name, content in parts_for_worker.items():
                        cleaned.writestr(name, content)
                converted = rebuilt.getvalue()
                if len(converted) > COMPRESSED:
                    raise _invalid()
                return converted
            return raw
    except (BadZipFile, OSError, RuntimeError, UnicodeError, ElementTree.ParseError, EOFError):
        raise _invalid() from None


def check_resume_upload(raw, kind):
    if kind == "docx":
        return check_text_docx(raw)
    if (kind != "pdf" or not isinstance(raw, bytes) or not 0 < len(raw) <= COMPRESSED
            or not raw.startswith(b"%PDF-") or not raw.rstrip().endswith(b"%%EOF")):
        raise UnsupportedUpload("Upload an unprotected text PDF or Word document up to 2 MB.")
    return raw
