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

    def test_render_approved_tailored_data_from_its_private_worker(self):
        from matcher_adapter import ResumeMatcher, MatcherUnavailable
        from unittest.mock import patch
        draft, parent = "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"
        matcher = ResumeMatcher("matcher-one")
        result = {"data": {"resume_id": draft, "parent_id": parent,
                           "processed_resume": {"personalInfo": {"name": "Reviewed Test"}}}}
        with patch.object(matcher, "original", return_value=result):
            self.assertIn("Reviewed Test", PdfReader(BytesIO(matcher.download_reviewed(draft, parent))).pages[0].extract_text())
            with self.assertRaises(MatcherUnavailable):
                matcher.download_reviewed(draft, draft)

    def test_unsupported_content_is_not_silently_removed(self):
        with self.assertRaises(ValueError):
            resume_pdf({"personalInfo": {"name": "Synthetic Applicant"},
                        "customSections": {"other": {"description": "real content"}}})
        with self.assertRaises(ValueError):
            resume_pdf({"personalInfo": {"name": "परीक्षण"}})
