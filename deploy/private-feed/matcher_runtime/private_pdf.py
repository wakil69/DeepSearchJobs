"""Bounded, text-only PDF extraction used in the private Matcher worker."""
import asyncio
import io
import logging
import resource
import sys

MAX_INPUT = 2 * 1024 * 1024
MAX_PAGES = 5
MAX_TEXT = 9000
WALL_SECONDS = 34


class PDFRejected(ValueError):
    pass


class LimitedText(io.StringIO):
    def write(self, text):
        if self.tell() + len(text) > MAX_TEXT:
            raise PDFRejected("Document has too much text")
        return super().write(text)


def extract_visible_text(data):
    from pdfminer.converter import TextConverter
    from pdfminer.layout import LAParams
    from pdfminer.pdfdocument import PDFDocument
    from pdfminer.pdfinterp import PDFPageInterpreter, PDFResourceManager
    from pdfminer.pdfpage import PDFPage
    from pdfminer.pdfparser import PDFParser

    if not data.startswith(b"%PDF-") or not 0 < len(data) <= MAX_INPUT:
        raise PDFRejected("Only bounded PDF input is supported")
    source = io.BytesIO(data)
    doc = PDFDocument(PDFParser(source), caching=False, fallback=False)
    if doc.encryption is not None or not doc.is_extractable:
        raise PDFRejected("Protected PDF")
    if set(doc.catalog).intersection({"Names", "AA", "AcroForm", "Collection"}):
        # Some normal PDFs use /Names for internal destinations; permit
        # them only when the table is well formed and contains no attachments
        # or JavaScript. All link annotations are ignored by the text converter.
        from pdfminer.pdftypes import resolve1
        names = resolve1(doc.catalog.get("Names", {}))
        if (not isinstance(names, dict) or set(names).intersection({"EmbeddedFiles", "JavaScript"})
                or set(doc.catalog).intersection({"AA", "AcroForm", "Collection"})):
            raise PDFRejected("Interactive PDF")
    output = LimitedText()
    resources = PDFResourceManager(caching=False)
    converter = TextConverter(resources, output, laparams=LAParams())
    interpreter = PDFPageInterpreter(resources, converter)
    count = 0
    for count, page in enumerate(PDFPage.create_pages(doc), 1):
        if count > MAX_PAGES:
            raise PDFRejected("PDF exceeds the page limit")
        before = output.tell()
        interpreter.process_page(page)
        if sum(c.isalnum() for c in output.getvalue()[before:]) < 8:
            raise PDFRejected("A page has no usable text layer")
    converter.close()
    text = "\n".join(" ".join(line.split()) for line in output.getvalue().splitlines() if line.strip())
    if not count or sum(ch.isalnum() for ch in text) < 20:
        raise PDFRejected("No usable text layer")
    return text


async def extract_in_subprocess(content):
    if not isinstance(content, bytes) or not 0 < len(content) <= MAX_INPUT or not content.startswith(b"%PDF-"):
        raise PDFRejected("Invalid PDF")
    proc = await asyncio.create_subprocess_exec(
        # Run the leaf script directly. Importing the package first would load
        # the general résumé converters before the child sets its limits.
        sys.executable, __file__, stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        output, _ = await asyncio.wait_for(proc.communicate(content), WALL_SECONDS)
    finally:
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            await proc.wait()
    if proc.returncode != 0 or not 0 < len(output) <= MAX_TEXT * 4:
        raise PDFRejected("Could not read a text layer from the PDF")
    return output.decode("utf-8")


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    try:
        resource.setrlimit(resource.RLIMIT_CPU, (7, 8))
        if sys.platform.startswith("linux"):
            resource.setrlimit(resource.RLIMIT_AS, (320 * 1024 * 1024, 320 * 1024 * 1024))
        resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
        blob = sys.stdin.buffer.read(MAX_INPUT + 1)
        sys.stdout.buffer.write(extract_visible_text(blob).encode("utf-8"))
    except Exception:
        raise SystemExit(1) from None
