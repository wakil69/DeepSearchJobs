from io import BytesIO
import unittest

from matcher_export import resume_pdf
try:
    import reportlab
    from pypdf import PdfReader
except ImportError:
    PdfReader = None


@unittest.skipUnless(PdfReader, "Install ReportLab and pypdf for the PDF assertions")
class ExportTest(unittest.TestCase):
    def test_reviewed_text_exports_without_html_markup_or_url_actions(self):
        pdf = resume_pdf({"personalInfo": {"name": "Synthetic Applicant", "location": "Bengaluru"},
                          "summary": "R&D engineer. <img src=example>.",
                          "workExperience": [{"title": "Engineer", "company": "Fixture Company",
                                              "description": ["Built offline tests."]}],
                          "additional": {"technicalSkills": ["Python", "SQL"]}})
        page = PdfReader(BytesIO(pdf)).pages[0]
        dump = page.extract_text()
        for text in ("Synthetic Applicant", "Bengaluru", "R&D", "<img src=example>",
                     "Built offline tests.", "Python"):
            self.assertIn(text, dump)
        self.assertNotIn("/Annots", page)

    def test_unsupported_content_is_not_silently_removed(self):
        with self.assertRaises(ValueError):
            resume_pdf({"personalInfo": {"name": "Synthetic Applicant"},
                        "customSections": {"other": {"description": "real content"}}})
        with self.assertRaises(ValueError):
            resume_pdf({"personalInfo": {"name": "परीक्षण"}})
