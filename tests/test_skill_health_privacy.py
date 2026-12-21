import builtins
import copy
import io
import json
import os
import sys
import threading
import urllib.request
import unittest
from contextlib import ExitStack, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from skill_pilot import cli, skill_health as health, store, team
from skill_pilot.web.server import Dashboard
from tests.test_skill_health_hub import HealthHubFixture
from tests.test_skill_health_local import codex, write_log


class HealthPrivacyTests(HealthHubFixture, unittest.TestCase):
    def local_setup(self):
        self.publish()
        root = self.home / '.skill-pilot'
        version = self.get('/api/catalog')['cards'][0]['listings'][0]['source']['version']
        origin = {'source': '团队商店', 'team': {'member': self.author['id'], 'member_name': self.author['name'],
                  'name': 'weekly', 'key': self.key, 'version': version}}
        for folder in ('bases', 'store'):
            package = root / folder / 'weekly'
            package.mkdir(parents=True)
            (package / 'SKILL.md').write_text('published content\n', encoding='utf-8')
        (root / 'registry.json').write_text(json.dumps({'skills': {
            'weekly': {'source': origin}, 'PRIVATE_UNLISTED_SKILL': {'source': {'source': '自制'}}}}),
            encoding='utf-8')
        (root / 'team.json').write_text(json.dumps(self.config), encoding='utf-8')
        return root

    def test_canaries_are_absent_from_network_and_both_state_files(self):
        root = self.local_setup()
        canaries = ('CANARY_CLIENT_NAME', 'CANARY_REVENUE_987654', 'sk-canarysecret1234567890',
                    str(self.home), 'PRIVATE_UNLISTED_SKILL', 'CANARY_DIFF_LINE', 'secret_script.py')
        sensitive = ' '.join(canaries)
        (root / 'store/weekly/SKILL.md').write_text('CANARY_DIFF_LINE\n', encoding='utf-8')
        (root / 'store/weekly/secret_script.py').write_text('print(42)\n', encoding='utf-8')
        write_log(self.home, '.codex/sessions/2026/12/21/PRIVATE_UNLISTED_SKILL.jsonl', [
            codex('function_call', name='read_file', arguments={'path': str(root / 'store/weekly/SKILL.md')}),
            codex('function_call', name='read_file', arguments={'path': '/PRIVATE_UNLISTED_SKILL/SKILL.md'}),
            codex('custom_tool_call_output', output='Script failed ' + sensitive),
            codex('message', role='user', content=sensitive)])
        write_log(self.home, '.claude/projects/PRIVATE_UNLISTED_SKILL/session.jsonl', [
            {'type': 'assistant', 'message': {'content': [
                {'type': 'tool_use', 'name': 'Skill', 'input': {'skill': 'weekly', 'extra': sensitive}},
                {'type': 'tool_use', 'name': 'Skill', 'input': {'skill': 'PRIVATE_UNLISTED_SKILL'}}]}},
            {'type': 'user', 'message': {'content': sensitive}}])
        write_log(self.home, '.gemini/antigravity/brain/session/.system_generated/logs/transcript.jsonl', [
            {'type': 'PLANNER_RESPONSE', 'tool_calls': [
                {'name': 'read_file', 'args': {'path': '/weekly/SKILL.md', 'extra': sensitive}}]},
            {'type': 'GENERIC', 'content': 'Command exited with code 9 ' + sensitive}])
        requests = []
        make_request = team.urllib.request.Request

        def record(*args, **kwargs):
            request = make_request(*args, **kwargs)
            if request.get_method() == 'PUT':
                requests.append(request.data)
            return request

        with patch.object(team.urllib.request, 'Request', side_effect=record):
            self.assertTrue(team.sync_skill_health(self.home)['sent'])
            self.assertEqual(team.sync_skill_health(self.home)['reason'], 'recent')
        self.assertEqual(len(requests), 1)
        for raw in (requests[0].decode(), (root / 'skill-health.json').read_text(), self.path.read_text()):
            for canary in canaries:
                self.assertNotIn(canary, raw)
        row = self.get()['items'][0]
        self.assertEqual((row['invocations'], row['script_errors'], row['drifted_members']), (3, 2, 1))
        self.assertEqual(row['drift_summary']['scripts_members'], 1)

    def test_unknown_keys_and_out_of_range_values_are_rejected_before_writing(self):
        self.publish()
        valid = self.payload()
        day = self.timestamp.date().isoformat()
        for parent, key, value in [
            ((), 'member_name', 'canary'),
            (('records', 0), 'path', 'canary'),
            (('records', 0), 'message', 'canary'),
            (('records', 0, 'drift'), 'changed_files', ['canary']),
            (('records', 0, 'buckets', day), 'detail', 'canary'),
            ((), 'device_hash', 'x' * 16),
            ((), 'schema_version', True),
            ((), 'generated_at', 'canary'),
            (('records', 0, 'drift'), 'scripts_modified', 1),
            (('records', 0, 'drift'), 'changed_file_count', -1),
            (('records', 0, 'buckets', day), 'invocations', True),
            (('records', 0, 'buckets', day), 'error_invocations', 4),
            (('records', 0, 'buckets', day), 'rework_invocations', 4),
            (('records', 0, 'buckets', day), 'script_errors', 100001),
            (('records', 0, 'buckets'), '2026-02-31', {}),
        ]:
            payload = copy.deepcopy(valid)
            row = payload
            for part in parent:
                row = row[part]
            row[key] = value
            with self.subTest(key=key), self.assertRaises(team.RequestError) as error:
                self.put(payload)
            self.assertEqual(error.exception.status, 400)
            self.assertFalse(self.path.exists())

    def test_read_only_has_no_put_disk_write_or_legacy_database_access(self):
        root = self.local_setup()
        for suffix in ('', '-wal', '-shm'):
            (root / ('usage.sqlite' + suffix)).write_bytes(b'sentinel')
        before = store.physical_state(root, include_times=True)
        log = codex('function_call', name='read_file', arguments={'path': '/weekly/SKILL.md'})
        write_log(self.home, '.codex/sessions/session.jsonl', [log])
        original = team._request

        def request(config, path, method='GET', data=None):
            self.assertEqual(method, 'GET')
            return original(config, path, method, data)

        def check_open(opener):
            def checked(file, *args, **kwargs):
                if isinstance(file, (str, os.PathLike)):
                    self.assertFalse(Path(file).name.startswith('usage.sqlite'))
                return opener(file, *args, **kwargs)
            return checked

        with ExitStack() as stack:
            stack.enter_context(patch.dict(os.environ, {'SKILL_PILOT_HOME': str(self.home), 'SKILL_PILOT_READ_ONLY': '1'}))
            for module in (builtins, io, os):
                stack.enter_context(patch.object(module, 'open', side_effect=check_open(module.open)))
            stack.enter_context(patch.object(team, '_request', side_effect=request))
            stack.enter_context(patch.object(sys, 'argv', ['skill-pilot', 'team', 'health', '--json']))
            output = stack.enter_context(redirect_stdout(io.StringIO()))
            self.assertEqual(team.sync_skill_health(self.home), {'sent': False, 'reason': 'read_only'})
            state = health.state(self.home)
            totals = health.scan(self.home, ['weekly'], state, self.timestamp)
            self.assertIn(health.digest('weekly'), totals)
            health.save(self.home, state)
            cli.main()
        self.assertEqual(json.loads(output.getvalue())['window_days'], 7)
        self.assertEqual(store.physical_state(root, include_times=True), before)
        self.assertFalse(self.path.exists())

    def test_dashboard_background_and_manual_refresh(self):
        root = self.local_setup()
        log = codex('function_call', name='read_file', arguments={'path': 'weekly/SKILL.md'})
        write_log(self.home, '.codex/sessions/session.jsonl', [log])
        with Dashboard({'home': str(self.home)}) as dashboard:
            thread = threading.Thread(target=dashboard.serve_forever, kwargs={'poll_interval': .01})
            thread.start()

            def request(path, data=None):
                headers = {'Origin': dashboard.origin, 'X-Skill-Pilot-Token': dashboard.token}
                req = urllib.request.Request(dashboard.origin + path, data=data, headers=headers)
                with urllib.request.urlopen(req, timeout=3) as response:
                    return json.load(response)

            try:
                dashboard._send_team_activity()
                self.assertTrue(self.path.exists())
                self.assertEqual(request('/api/team/health?days=7&sort=usage')['items'][0]['invocations'], 1)
                state = (root / 'skill-health.json').read_bytes()
                with patch.dict(os.environ, {'SKILL_PILOT_READ_ONLY': '1'}):
                    self.assertEqual(request('/api/team/health/sync', b'{}')['items'][0]['invocations'], 1)
                    self.assertEqual((root / 'skill-health.json').read_bytes(), state)
                abort = {'type': 'event_msg', 'payload': {'type': 'turn_aborted'}}
                write_log(self.home, '.codex/sessions/session.jsonl', [abort], 'a')
                dashboard.activity_last_ping = None
                dashboard._send_team_activity()
                self.assertEqual(self.get()['items'][0]['rework_breakdown']['abort'], 0)
                self.assertEqual(request('/api/team/health/sync', b'{}')['items'][0]['rework_breakdown']['abort'], 1)
            finally:
                dashboard.shutdown()
                thread.join(3)

    def test_old_hub_cooldown_and_local_cli_fallback(self):
        self.local_setup()
        original = team._request
        put_attempts = []

        def old_hub(config, path, method='GET', data=None):
            if path == '/api/skill-health/me':
                put_attempts.append(path)
                raise team.RequestError(405, '旧版')
            if path.startswith('/api/skill-health?'):
                raise team.RequestError(404, '旧版')
            return original(config, path, method, data)

        with patch.object(team, '_request', side_effect=old_hub):
            result = team.skill_health(self.home)
            self.assertFalse(result['skill_health_supported'])
            self.assertEqual(result['items'][0]['name'], 'weekly')
            self.assertTrue(team.sync_skill_health(self.home)['unsupported'])
            self.assertEqual(len(put_attempts), 1)
