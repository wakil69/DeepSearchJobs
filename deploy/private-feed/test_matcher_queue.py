from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from matcher_queue import MatchQueue, QueueFull

A = "https://accounts.google.com|ExampleOne"
B = "https://accounts.google.com|ExampleTwo"


class TestMatchQueue(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "queue.sqlite"
        self.now = 1000
        self.queue = MatchQueue(self.path, clock=lambda: self.now, ttl=60, limit=2)
        self.queue.initialize()

    def test_one_runner_and_account_private_status(self):
        one = self.queue.enqueue(A, "parse", "object-1")
        two = self.queue.enqueue(B, "preview", "object-2")
        self.assertIsNone(self.queue.status(B, one))
        self.assertIsNone(self.queue.status(A, two))
        with self.assertRaises(QueueFull):
            self.queue.enqueue(A, "approve", "object-3")
        with ThreadPoolExecutor(max_workers=6) as threads:
            claims = list(threads.map(lambda _: self.queue.claim_next(), range(6)))
        self.assertEqual([item.id for item in claims if item is not None], [one])
        self.assertEqual(self.queue.status(A, one), "running")
        self.assertEqual(self.queue.status(B, two), "queued")
        self.assertTrue(self.queue.finish(one, success=True))
        self.assertFalse(self.queue.finish(one, success=True))
        self.assertEqual(self.queue.claim_next().id, two)

    def test_queued_requests_expire_but_running_never_reclaims_itself(self):
        running = self.queue.enqueue(A, "parse", "object-1")
        self.queue.claim_next()
        expired = self.queue.enqueue(B, "preview", "object-2")
        self.now += 60
        self.assertIsNone(self.queue.claim_next())
        self.assertIsNone(self.queue.status(B, expired))
        self.assertEqual(self.queue.status(A, running), "running")
        self.assertEqual(self.queue.fail_interrupted(), 1)
        self.assertEqual(self.queue.status(A, running), "failed")
        self.now += 60
        self.assertIsNone(self.queue.status(A, running))

    def test_reference_must_not_hold_document_content(self):
        for ref in ("long resume content", "../var/file", "x" * 129, "file/again"):
            with self.assertRaises(ValueError):
                self.queue.enqueue(A, "parse", ref)
