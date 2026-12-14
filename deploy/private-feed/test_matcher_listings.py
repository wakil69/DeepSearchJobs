import email.message
from io import BytesIO
import json
import unittest

from matcher_listings import ORIGIN, listing_ref, load_listing

REF = "/companies/fixture-company/jobs/backend-role"


class ListingTest(unittest.TestCase):
    def load(self, **fields):
        job = dict(guid=ORIGIN + REF, title="Backend Engineer", companyName="Fixture Company",
                   description="<p>Python and PostgreSQL.</p><script>hidden()</script><p>Test releases.</p>",
                   expiryDate=2000, applicationLink=ORIGIN + REF, locationRestrictions=["India"])
        job.update(fields)
        class Response(BytesIO):
            status = 200
            headers = email.message.Message()
        Response.headers["Content-Type"] = "application/json"
        def respond(request, *, timeout):
            self.assertEqual(request.full_url, ORIGIN + "/jobs/api" + REF)
            self.assertFalse(request.has_header("Authorization"))
            return Response(json.dumps({"job": job}).encode())
        return load_listing(REF, transport=respond, clock=lambda: 1000)

    def test_rechecks_source_and_uses_plain_job_text(self):
        self.assertEqual(listing_ref(ORIGIN + REF), REF)
        self.assertEqual(self.load().description, "Python and PostgreSQL. Test releases.")

    def test_refuses_missing_scope_or_closed_listing(self):
        for fields in (dict(expiryDate=999), dict(locationRestrictions=["Worldwide"]),
                       dict(locationRestrictions=[]), dict(guid=ORIGIN + REF + "-different")):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.load(**fields)

    def test_only_the_documented_listing_path_is_accepted(self):
        def dont_connect(*_args, **_kwargs):
            self.fail("Invalid refs must never contact a server")
        for denied in (ORIGIN + ".example" + REF, "//example.com/x", REF + "?x",
                       REF + "/x", REF.replace("backend-role", "%2E%2E")):
            self.assertIsNone(listing_ref(denied))
            with self.assertRaises(ValueError):
                load_listing(denied, transport=dont_connect)


    def test_automatic_draft_skips_ineligible_and_closed_listings(self):
        from matcher_listings import RoleSearch, resolve_listing
        def searcher(role, page, experience):
            self.assertEqual((role,page,experience),("AI Engineer",1,"mid"))
            return {"jobs":[{"guid":ORIGIN + REF + "-worldwide","locationRestrictions":["Worldwide"]},
                            {"guid":ORIGIN + REF + "-closed","locationRestrictions":["India"]},
                            {"guid":ORIGIN + REF,"locationRestrictions":["India"]}]}
        paths = []
        def opener(path):
            paths.append(path)
            if path.endswith("-closed"):
                raise ValueError("closed")
            return self.load()
        chosen = resolve_listing(RoleSearch("AI Engineer","mid"),searcher=searcher,opener=opener)
        self.assertEqual(chosen.title,"Backend Engineer")
        self.assertEqual(paths,[REF+"-closed",REF])
