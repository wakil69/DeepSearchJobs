from io import BytesIO
import json
import unittest
from unittest.mock import patch

try:
    from matcher_runtime import llm
except ImportError:
    llm = None


class Response(BytesIO):
    status = 200


@unittest.skipUnless(llm, "pydantic is required for the upstream model overlay")
class LocalInferenceTest(unittest.IsolatedAsyncioTestCase):
    async def test_json_goes_to_only_the_internal_model_without_redirects(self):
        with patch.dict("os.environ", {"MATCHER_LOCAL_MODEL": "fixture:1b"}), \
             patch.object(llm, "HTTPConnection") as ctor:
            connection = ctor.return_value
            connection.getresponse.return_value = Response(
                b'{"message":{"content":"{\\"skills\\":[\\"Python\\"]}"},"done_reason":"stop"}')
            result = await llm.complete_json("Synthetic applicant")
            self.assertEqual(result, {"skills": ["Python"]})
            self.assertEqual(ctor.call_args.args, ("matcher-model", 11434))
            method, route, body, headers = connection.request.call_args.args
            self.assertEqual((method, route), ("POST", "/api/chat"))
            self.assertEqual(json.loads(body)["format"], "json")
            self.assertNotIn("Authorization", headers)
            with self.assertRaises(ValueError):
                await llm.complete("Fixture", config=llm.LLMConfig(model="fixture:1b", api_base="https://example.com"))
            self.assertEqual(ctor.call_count, 1)

    async def test_rejects_truncated_responses_without_returning_model_text(self):
        with patch.dict("os.environ", {"MATCHER_LOCAL_MODEL": "fixture:1b"}), \
             patch.object(llm, "HTTPConnection") as ctor:
            ctor.return_value.getresponse.return_value = Response(
                b'{"message":{"content":"private output"},"done_reason":"length"}')
            with self.assertRaisesRegex(ValueError, "^Private inference"):
                await llm.complete("Fixture")
