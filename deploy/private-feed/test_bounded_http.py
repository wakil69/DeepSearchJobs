import unittest
from threading import BoundedSemaphore
from unittest.mock import patch
from http.server import ThreadingHTTPServer
from bounded_http import BoundedHTTPServer


class ConcurrencyTests(unittest.TestCase):
    def test_request_slot_lifecycle(self):
        server = BoundedHTTPServer.__new__(BoundedHTTPServer)
        server._request_slots = BoundedSemaphore(1)
        with patch.object(ThreadingHTTPServer, "process_request") as start, \
             patch.object(ThreadingHTTPServer, "process_request_thread"), \
             patch.object(server, "shutdown_request") as close:
            server.process_request("first", None)
            server.process_request("second", None)
            start.assert_called_once_with("first", None)
            close.assert_called_once_with("second")
            server.process_request_thread("first", None)
            server.process_request("third", None)
            start.assert_called_with("third", None)

    def test_slot_released_when_worker_start_fails(self):
        server = BoundedHTTPServer.__new__(BoundedHTTPServer)
        server._request_slots = BoundedSemaphore(1)
        with patch.object(ThreadingHTTPServer, "process_request", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                server.process_request("first", None)
        self.assertTrue(server._request_slots.acquire(blocking=False))
