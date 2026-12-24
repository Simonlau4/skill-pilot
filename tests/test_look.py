"""节日装扮和小宠物开关存在本机，打开看板时随页面送来，只读时不写。"""
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from skill_pilot import look
from skill_pilot.web.server import Dashboard
from tests import set_up_home


class LookTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='skill pilot look ')
        self.addCleanup(self.temp.cleanup)
        set_up_home(self, Path(self.temp.name) / 'home')
        self.file = self.home / '.skill-pilot' / look.FILE_NAME
        self.server = Dashboard({'home': str(self.home)})
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.05})
        self.thread.start()
        self.addCleanup(self.close)

    def close(self):
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()

    def save(self, value, name='festival'):
        request = urllib.request.Request(self.server.origin + '/api/settings/look', data=json.dumps({name: value}).encode(), headers={
            'X-Skill-Pilot-Token': self.server.token, 'Origin': self.server.origin, 'Content-Type': 'application/json'})
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                return response.status
        except urllib.error.HTTPError as error:
            with error:
                return error.code

    def page(self):
        with urllib.request.urlopen(self.server.origin + '/?token=' + self.server.token, timeout=15) as response:
            return response.read().decode('utf-8')

    def test_choice_is_saved_and_sent_with_the_page(self):
        self.assertIn('data-festival-choice="auto"', self.page())
        self.assertEqual(self.save('off'), 200)
        self.assertEqual(json.loads(self.file.read_text(encoding='utf-8')), {'festival': 'off', 'pets': 'on'})
        self.assertIn('<html lang="zh-CN" data-festival-choice="off" data-pets="on">', self.page())
        self.assertEqual(self.save('christmas'), 200)
        self.assertIn('<html lang="zh-CN" data-festival-choice="christmas" data-pets="on">', self.page())

    def test_pets_and_festival_do_not_overwrite_each_other(self):
        self.assertEqual(self.save('christmas'), 200)
        self.assertEqual(self.save('off', 'pets'), 200)
        self.assertIn('data-festival-choice="christmas" data-pets="off">', self.page())
        self.assertEqual(self.save('auto'), 200)
        self.assertEqual(look.load(self.home), {'festival': 'auto', 'pets': 'off'})

    def test_unknown_choice_or_broken_file_never_reaches_the_page(self):
        for value in ('"><script>', None, ['off']):
            self.assertGreaterEqual(self.save(value), 400)
            self.assertGreaterEqual(self.save(value, 'pets'), 400)
        self.assertGreaterEqual(self.save('on', 'other'), 400)
        self.assertFalse(self.file.exists())
        self.file.parent.mkdir(parents=True, exist_ok=True)
        for text in ('{"festival": "\\"><script>"}', '{"festival": ["off"]}', '[]', '不是 JSON'):
            self.file.write_text(text, encoding='utf-8')
            self.assertEqual(look.load(self.home), {'festival': 'auto', 'pets': 'on'})

    def test_read_only_keeps_the_file_untouched(self):
        with mock.patch.dict(os.environ, {'SKILL_PILOT_READ_ONLY': '1'}):
            self.assertEqual(self.save('off'), 403)
            self.assertEqual(self.save('off', 'pets'), 403)
        self.assertFalse(self.file.exists())


if __name__ == '__main__':
    unittest.main()
