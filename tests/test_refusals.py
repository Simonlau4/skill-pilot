"""A refused request is received to the end, so the sender can read why it was refused."""
import http.client
import os
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from tests import set_up_home
from skill_pilot.web.server import Dashboard


class RefusalTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='skill pilot refusals ')
        self.addCleanup(temporary.cleanup)
        set_up_home(self, Path(temporary.name) / 'home folder')
        self.home.mkdir()
        environment = patch.dict(os.environ, {'SKILL_PILOT_HOME': str(self.home), 'SKILL_PILOT_READ_ONLY': '1'})
        environment.start()
        self.addCleanup(environment.stop)
        self.server = Dashboard({"home": str(self.home)})
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def post(self, path, size, token=None):
        connection = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=15)
        self.addCleanup(connection.close)
        connection.request('POST', path, b'x' * size, {
            'Origin': self.server.origin, 'Content-Type': 'application/octet-stream',
            'X-Skill-Pilot-Token': self.server.token if token is None else token})
        response = connection.getresponse()
        return response.status, response.read().decode()

    def test_every_refusal_reaches_the_sender_of_a_large_request(self):
        size = 6 * 1024 * 1024
        for path, token, status, reason in (
                ('/api/jobs', 'wrong', 403, '请求来源不属于本次看板'),
                ('/api/not-there', None, 405, '当前阶段没有这个操作'),
                ('/api/team/upload/x', None, 404, '没有这个团队商店操作'),
                ('/api/diagnostics/bundle', None, 413, '诊断内容太长'),
                ('/api/program/import', None, 403, '当前处于只读模式'),
                ('/api/jobs', None, 400, '请求内容格式不正确')):
            with self.subTest(path=path, status=status):
                got, text = self.post(path, size, token)
                self.assertEqual(got, status)
                self.assertIn(reason, text)

    def test_a_sender_that_stops_halfway_does_not_hold_the_dashboard(self):
        with socket.create_connection(('127.0.0.1', self.server.server_port), timeout=10) as client:
            client.sendall(f'POST /api/jobs HTTP/1.0\r\nHost: 127.0.0.1:{self.server.server_port}\r\n'
                           'Content-Length: 5000000\r\n\r\nshort'.encode())
            self.assertIn(b' 403 ', client.recv(200))
            started = time.monotonic()
            while client.recv(65536):
                pass
            self.assertLess(time.monotonic() - started, 6)
        self.assertEqual(self.server.active_requests, 0)


if __name__ == '__main__':
    unittest.main()
