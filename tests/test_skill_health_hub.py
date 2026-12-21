import base64
import copy
import http.client
import json
import os
import stat
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from skill_pilot import skill_health as health, team, team_hub
from tests import set_up_home


class HealthHubFixture:
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='skill pilot health hub ')
        self.addCleanup(temporary.cleanup)
        set_up_home(self, temporary.name)
        self.data = self.home / 'hub'
        self.server = team_hub.HubServer(self.data, '127.0.0.1', 0)
        self.hub = self.server.store
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.01})
        self.thread.start()
        self.addCleanup(self.stop_hub)
        self.author = self.hub.add_member('上架人')
        self.member = self.hub.add_member('采集成员')
        self.timestamp = datetime.now(timezone.utc)
        self.path = self.data / 'skill-health.json'
        self.key = 'team:' + self.author['id'] + ':weekly'
        self.config = {'url': f'http://127.0.0.1:{self.server.server_port}', 'key': self.member['token']}

    def stop_hub(self):
        self.server.shutdown()
        self.thread.join(3)
        self.server.server_close()

    def publish(self, name='weekly', contents='published content\n'):
        source = {'kind': 'files', 'files': [{'path': 'SKILL.md', 'executable': False,
                                            'content': base64.b64encode(contents.encode()).decode()}]}
        config = {**self.config, 'key': self.author['token']}
        return team._request(config, '/api/listings/me', 'PUT', {
            'listings': [{'name': name, 'title': '周报', 'requires': [], 'source': source}]})

    def payload(self, device='1' * 16):
        count = dict.fromkeys(health.COUNTS, 0)
        count.update(invocations=3, script_errors=2, error_invocations=1, rework_invocations=1, thrash_count=1)
        day = self.timestamp.date().isoformat()
        return {'schema_version': 1, 'device_hash': device, 'generated_at': self.timestamp.isoformat(),
                'records': [{'card_key': self.key, 'skill_name': 'weekly', 'installed_version': '',
                             'drift': {**health.DRIFT, 'drifted': True, 'changed_file_count': 1,
                                       'added_lines': 2, 'skill_md_modified': True},
                             'buckets': {day: count}}]}

    def put(self, payload, author=False):
        config = {**self.config, 'key': self.author['token']} if author else self.config
        return team._request(config, '/api/skill-health/me', 'PUT', payload)

    def get(self, path='/api/skill-health'):
        return team._request(self.config, path)


class HubHealthTests(HealthHubFixture, unittest.TestCase):
    def test_protocol_retry_members_and_author_draft(self):
        self.publish()
        for route in ('/api/me', '/api/catalog'):
            self.assertIs(self.get(route)['skill_health_supported'], True)
        p = self.payload()
        previous = (self.timestamp.date() - timedelta(days=7)).isoformat()
        p['records'][0]['buckets'][previous] = {**dict.fromkeys(health.COUNTS, 0), 'invocations': 2}
        self.assertTrue(self.put(p)['saved'])
        self.put(p)
        self.put(self.payload('2' * 16))
        self.put(self.payload('3' * 16), author=True)
        for sort in health.SORTS:
            row = self.get(f'/api/skill-health?days=7&sort={sort}')['items'][0]
            self.assertEqual((row['invocations'], row['prev_invocations'], row['invocation_delta']), (9, 2, 7))
            self.assertEqual((row['active_members'], row['drifted_members'], row['error_rate']), (2, 1, .3333))
            self.assertEqual(row['drift_summary']['skill_md_members'], 1)
            self.assertTrue(row['author_unpushed_draft'])
        saved = self.path.read_text(encoding='utf-8')
        for member in (self.member, self.author):
            self.assertNotIn(member['id'], saved)
            self.assertNotIn(member['name'], saved)
        if os.name != 'nt':
            self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.hub.remove_member(self.member['id'])
        row = self.hub.health_summary()['items'][0]
        self.assertEqual((row['invocations'], row['drifted_members']), (3, 0))

    def test_card_intersection_and_query_validation(self):
        p = self.payload()
        self.assertEqual(self.put(p)['accepted'], 0)
        self.publish()
        p['records'][0]['skill_name'] = 'different-name'
        self.assertEqual(self.put(p)['accepted'], 0)
        self.assertEqual(self.get()['summary']['total_invocations'], 0)
        for query, expected in [('days=91', 400), ('days=zero', 400), ('sort=no', 400),
                                ('days=1&days=2', 404), ('other=1', 404)]:
            with self.subTest(query=query), self.assertRaises(team.RequestError) as raised:
                self.get('/api/skill-health?' + query)
            self.assertEqual(raised.exception.status, expected)

    def test_body_limit_and_duplicate_keys(self):
        requests = [(b' ' * (health.MAX_SKILL_HEALTH_BODY + 1), 413),
                    (b'{"schema_version": 1, "schema_version": 1}', 400)]
        for body, status in requests:
            conn = http.client.HTTPConnection(*self.server.server_address, timeout=3)
            try:
                conn.request('PUT', '/api/skill-health/me', body,
                             {'Authorization': 'Bearer ' + self.member['token']})
                with conn.getresponse() as response:
                    self.assertEqual(response.status, status)
                    response.read()
            finally:
                conn.close()
        self.assertFalse(self.path.exists())

    def test_rolling_retention_budget_and_startup_cleanup(self):
        self.publish()
        p = self.payload()
        self.put(p)
        with patch.object(team_hub, 'now', return_value=(self.timestamp + timedelta(days=20)).isoformat()):
            future = copy.deepcopy(p)
            future['generated_at'] = team_hub.now()
            day = health.utc_time(team_hub.now()).date().isoformat()
            future['records'][0]['buckets'] = {day: next(iter(p['records'][0]['buckets'].values()))}
            self.put(future)
            self.assertEqual(self.hub.health_summary(90)['items'][0]['invocations'], 6)
            state = json.loads(self.path.read_text(encoding='utf-8'))
            with patch.object(team_hub, 'SKILL_HEALTH_MAX_BYTES', 900):
                self.hub._prune_health(state, health.utc_time(team_hub.now()), [self.key])
            self.assertLessEqual(len(json.dumps(state, indent=2).encode()) + 1, 900)
            self.assertNotIn(self.timestamp.date().isoformat(), json.dumps(state))
            self.assertIn(day, json.dumps(state))
        with patch.object(team_hub, 'now', return_value=(self.timestamp + timedelta(days=91)).isoformat()):
            with team_hub.HubServer(self.data, '127.0.0.1', 0):
                saved = self.path.read_text(encoding='utf-8')
                self.assertNotIn(self.timestamp.date().isoformat(), saved)
                self.assertEqual(self.hub.health_summary(90)['items'][0]['invocations'], 3)

    def test_corrupt_state_does_not_prevent_startup_or_member_removal(self):
        self.path.write_text('corrupt', encoding='utf-8')
        with team_hub.HubServer(self.data, '127.0.0.1', 0):
            self.hub.remove_member(self.member['id'])
        self.assertEqual(self.path.read_text(encoding='utf-8'), 'corrupt')
