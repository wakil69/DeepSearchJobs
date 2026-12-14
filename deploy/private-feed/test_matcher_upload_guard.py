from io import BytesIO
import unittest
from zipfile import ZipFile, ZIP_DEFLATED

from matcher_upload_guard import DOC_MIME, DOC_NS, OPC_REL, PER_PART, UnsupportedUpload, check_text_docx


def package(changes=None):
    entries = {
        "[Content_Types].xml": f'<Types><Override PartName="/word/document.xml" ContentType="{DOC_MIME}"/></Types>',
        "_rels/.rels": f'<Relationships xmlns="{OPC_REL}"><Relationship Target="word/document.xml"/></Relationships>',
        "word/document.xml": f'<w:document xmlns:w="{DOC_NS}"><w:body><w:p/></w:body></w:document>',
    }
    entries.update(changes or {})
    result = BytesIO()
    with ZipFile(result, mode="w", compression=ZIP_DEFLATED) as archive:
        for name, xml in entries.items():
            archive.writestr(name, xml)
    return result.getvalue()


class TestGuard(unittest.TestCase):
    def test_minimal_and_standard_docx(self):
        check_text_docx(package())
        try:
            from docx import Document
        except ImportError:
            return
        doc = Document()
        doc.add_paragraph("A fictional backend engineer.")
        result = BytesIO()
        doc.save(result)
        # python-docx adds docProps/thumbnail.jpeg to its default template.
        # Omit the optional thumbnail relationship and asset in a text-only file.
        clean = BytesIO()
        with ZipFile(result) as source, ZipFile(clean, "w", ZIP_DEFLATED) as dest:
            for name in source.namelist():
                if name != "docProps/thumbnail.jpeg":
                    data = source.read(name)
                    if name == "_rels/.rels":
                        from xml.etree import ElementTree as ET
                        root = ET.fromstring(data)
                        for rel in list(root):
                            if rel.get("Target") == "docProps/thumbnail.jpeg":
                                root.remove(rel)
                        data = ET.tostring(root)
                    dest.writestr(name, data)
        check_text_docx(clean.getvalue())

    def test_reject_non_docx_and_unapproved_parts(self):
        for raw in (b"%PDF-1.7", b"PK\x03\x04", package({"word/vbaProject.bin": b"example"}),
                    package({"word/../bad.xml": "<x/>"}), package({"word/media/image.png": b"example"})):
            with self.subTest(length=len(raw)), self.assertRaises(UnsupportedUpload):
                check_text_docx(raw)

    def test_reject_expansion_and_unsafe_relationships(self):
        for extras in (
            {"word/numbering.xml": " " * (PER_PART + 1)},
            {"_rels/.rels": f'<Relationships xmlns="{OPC_REL}"><Relationship Target="https://example.test" TargetMode="External"/></Relationships>'},
            {"_rels/.rels": f'<Relationships xmlns="{OPC_REL}"><Relationship Target="../word/document.xml"/></Relationships>'},
            {"word/document.xml": '<?xml version="1.0"?><!DOCTYPE x><x/>'},
        ):
            with self.subTest(names=list(extras)), self.assertRaises(UnsupportedUpload):
                check_text_docx(package(extras))
