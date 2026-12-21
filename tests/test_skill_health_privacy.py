import base64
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
from datetime import timedelta
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch

from skill_pilot import cli, operations, skill_health as health, store, team, updates
from skill_pilot.platform_support import rmtree
from skill_pilot.web.server import Dashboard
from tests.test_skill_health_hub import HealthHubFixture
from tests.test_skill_health_local import codex, write_log


class HealthPrivacyTests(HealthHubFixture, unittest.TestCase):
    def local_setup(self, publish=True):
        if publish:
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
            codex('function_call', name='read_file', arguments={'path': '.skill-pilot/store/PRIVATE_UNLISTED_SKILL/SKILL.md'}),
            codex('custom_tool_call_output', output='Script failed ' + sensitive),
            codex('message', role='user', content=sensitive)])
        write_log(self.home, '.claude/projects/PRIVATE_UNLISTED_SKILL/session.jsonl', [
            {'type': 'assistant', 'message': {'content': [
                {'type': 'tool_use', 'name': 'Skill', 'input': {'skill': 'weekly', 'extra': sensitive}},
                {'type': 'tool_use', 'name': 'Skill', 'input': {'skill': 'PRIVATE_UNLISTED_SKILL'}}]}},
            {'type': 'user', 'message': {'content': sensitive}}])
        write_log(self.home, '.gemini/antigravity/brain/session/.system_generated/logs/transcript.jsonl', [
            {'type': 'PLANNER_RESPONSE', 'tool_calls': [
                {'name': 'read_file', 'args': {'path': '.skill-pilot/store/weekly/SKILL.md', 'extra': sensitive}}]},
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

    def test_same_name_private_skill_never_reports_under_another_authors_card(self):
        root = self.local_setup()
        (root / 'registry.json').write_text(json.dumps({'skills': {'weekly': {'source': {'source': '自制'}}}}),
                                            encoding='utf-8')
        (root / 'bases/weekly/SKILL.md').write_bytes(b'private start')
        (root / 'store/weekly/SKILL.md').write_bytes(b'private draft')
        write_log(self.home, '.codex/sessions/session.jsonl', [
            codex('function_call', name='read_file', arguments={'path': '.skill-pilot/store/weekly/SKILL.md'})])
        with patch.object(team, '_request', wraps=team._request) as network:
            self.assertTrue(team.sync_skill_health(self.home)['sent'])
        uploads = [args[3] for args, _ in network.call_args_list if len(args) == 4 and args[2] == 'PUT']
        self.assertEqual([report['records'] for report in uploads], [[]])
        row = self.get()['items'][0]
        self.assertEqual((row['invocations'], row['drifted_members']), (0, 0))

    def test_project_private_copy_is_filtered_with_team_install_present(self):
        root = self.local_setup()
        project = self.home / 'Project A'
        private = project / '.agents/skills/weekly/SKILL.md'
        private.parent.mkdir(parents=True)
        private.write_bytes(b'unrelated private copy')
        log = '.codex/sessions/project.jsonl'
        write_log(self.home, log, [
            {'type': 'session_meta', 'payload': {'cwd': str(project)}},
            codex('function_call', name='exec_command', arguments={'cmd': f'cat "{private}"'}),
        ])
        self.assertTrue(team.sync_skill_health(self.home)['sent'])
        self.assertEqual(self.get()['items'][0]['invocations'], 0)
        write_log(self.home, log, [
            {'type': 'event_msg', 'payload': {'type': 'turn_started'}},
            codex('function_call', name='read_file', arguments={'path': '.agents/skills/weekly/SKILL.md'}),
        ], 'a')
        write_log(self.home, '.claude/projects/private.jsonl', [
            {'type': 'assistant', 'cwd': str(project), 'message': {'content': [
                {'type': 'tool_use', 'name': 'Read', 'input': {'file_path': str(private)}}]}},
        ])
        write_log(self.home, '.gemini/antigravity/brain/project/.system_generated/logs/transcript.jsonl', [
            {'type': 'PLANNER_RESPONSE', 'tool_calls': [
                {'name': 'view_file', 'args': {'AbsolutePath': str(private)}}]},
        ])
        self.assertTrue(team.sync_skill_health(self.home, force=True)['sent'])
        self.assertEqual(self.get()['items'][0]['invocations'], 0)
        self.assertNotIn(str(project), (root / 'skill-health.json').read_text(encoding='utf-8'))

        write_log(self.home, log, [
            {'type': 'event_msg', 'payload': {'type': 'turn_started'}},
            codex('function_call', name='read_file', arguments={'path': str(root / 'store/weekly/SKILL.md')}),
        ], 'a')
        if os.name != 'nt':
            link = private.parent.with_name('linked')
            link.mkdir()
            (link / 'weekly').symlink_to(root / 'store/weekly', target_is_directory=True)
            write_log(self.home, log, [
                {'type': 'event_msg', 'payload': {'type': 'turn_started'}},
                codex('function_call', name='read_file', arguments={'path': 'linked/weekly/SKILL.md',
                                                                 'workdir': str(link.parent)}),
            ], 'a')
        self.assertTrue(team.sync_skill_health(self.home, force=True)['sent'])
        self.assertEqual(self.get()['items'][0]['invocations'], 1 if os.name == 'nt' else 2)

    def test_author_draft_requires_matching_published_copy_or_baseline(self):
        root = self.local_setup()
        config = {**self.config, 'key': self.author['token']}
        (root / 'registry.json').write_text(json.dumps({'skills': {'weekly': {'source': {'source': '自制'}}}}),
                                            encoding='utf-8')
        (root / 'bases/weekly/SKILL.md').write_bytes(b'different private skill')
        (root / 'store/weekly/SKILL.md').write_bytes(b'unrelated draft')
        write_log(self.home, '.codex/sessions/session.jsonl', [
            codex('function_call', name='read_file', arguments={'path': '.skill-pilot/store/weekly/SKILL.md'})])
        self.assertTrue(team.sync_skill_health(self.home, config)['sent'])
        row = self.get()['items'][0]
        self.assertEqual(row['invocations'], 0)
        self.assertFalse(row['author_unpushed_draft'])
        (root / 'bases/weekly/SKILL.md').write_bytes(b'published content\n')
        self.assertTrue(team.sync_skill_health(self.home, config, force=True)['sent'])
        row = self.get()['items'][0]
        self.assertEqual(row['invocations'], 1)
        self.assertTrue(row['author_unpushed_draft'])
        self.assertEqual(row['drifted_members'], 0)

    def test_windows_executable_manifest_and_local_content_drift(self):
        published = {'SKILL.md': b'published content\n', 'run.sh': b'echo team\n'}
        files = [{'path': path, 'content': base64.b64encode(data).decode(), 'executable': path == 'run.sh'}
                 for path, data in published.items()]
        config = {**self.config, 'key': self.author['token']}
        team._request(config, '/api/listings/me', 'PUT', {'listings': [
            {'name': 'weekly', 'requires': [], 'source': {'kind': 'files', 'files': files}}]})
        root = self.local_setup(publish=False)
        for folder in ('bases', 'store'):
            for name, data in published.items():
                path = root / folder / 'weekly' / name
                path.write_bytes(data)
                path.chmod(0o644)
        with patch.object(team, 'os', SimpleNamespace(name='nt')):
            # A legacy installation reads the pinned package. The saved modes also work after republishing.
            self.assertTrue(team.sync_skill_health(self.home)['sent'])
            self.assertEqual(self.get()['items'][0]['drifted_members'], 0)
            registry_path = root / 'registry.json'
            registry = json.loads(registry_path.read_text(encoding='utf-8'))
            registry['skills']['weekly']['source']['team']['executable_paths'] = ['run.sh']
            registry_path.write_text(json.dumps(registry), encoding='utf-8')
            self.publish(contents='new upstream version')
            self.assertTrue(team.sync_skill_health(self.home, force=True)['sent'])
            self.assertEqual(self.get()['items'][0]['drifted_members'], 0)
            for folder in ('bases', 'store'):
                (root / folder / 'weekly/run.sh').write_bytes(b'echo modified locally\n')
            self.assertTrue(team.sync_skill_health(self.home, force=True)['sent'])
            self.assertEqual(self.get()['items'][0]['drifted_members'], 1)
            (root / 'store/weekly/run.sh').unlink()
            (root / 'store/weekly/new.sh').write_bytes(b'echo new\n')
            self.assertTrue(team.sync_skill_health(self.home, force=True)['sent'])
            self.assertEqual(self.get()['items'][0]['drift_summary']['scripts_members'], 1)

    def test_windows_team_update_refreshes_executable_manifest(self):
        root = self.home / '.skill-pilot'
        seed = self.home / '.codex/skills/fixture'
        seed.mkdir(parents=True)
        (seed / 'SKILL.md').write_bytes(b'---\nname: fixture\ndescription: fixture\n---\n')
        plan = store.preview(self.home, ['codex'])
        store.apply(plan['plan_id'], home=self.home, agent_ids=['codex'])
        (root / 'team.json').write_text(json.dumps(self.config), encoding='utf-8')
        config = {**self.config, 'key': self.author['token']}
        rows = [
            {'path': 'SKILL.md', 'content': base64.b64encode(
                b'---\nname: weekly\ndescription: team fixture\n---\n').decode(), 'executable': False},
            {'path': 'run.sh', 'content': 'ZWNobyB0ZWFtCg==', 'executable': False},
        ]

        def publish():
            team._request(config, '/api/listings/me', 'PUT', {'listings': [
                {'name': 'weekly', 'requires': [], 'source': {'kind': 'files', 'files': rows}}]})
            return self.get('/api/catalog')['cards'][0]['listings'][0]['source']['version']

        def installed():
            return json.loads((root / 'registry.json').read_text(encoding='utf-8'))['skills']['weekly']['source']['team']

        chmod = Path.chmod

        def without_posix_executable(path, mode, **kwargs):
            return chmod(path, mode & ~0o111 if path.name == 'run.sh' else mode, **kwargs)

        with patch.object(team, 'os', SimpleNamespace(name='nt')), patch.object(Path, 'chmod', without_posix_executable):
            old = publish()
            self.assertEqual(team.install(self.home, self.key)['installed'], ['weekly'])
            operations.apply_assign([{'skill': 'weekly', 'agent': 'codex', 'enabled': True}], home=self.home)
            self.assertEqual(installed()['executable_paths'], [])
            self.assertEqual(installed()['version'], old)
            rows[1]['executable'] = True
            new = publish()
            self.assertNotEqual(old, new)
            review = updates.check(self.home)
            self.addCleanup(rmtree, review['temporary'], ignore_errors=True)
            self.assertTrue(updates.apply(review, ['weekly'], confirmed=True)['complete'])
            self.assertEqual(installed()['version'], new)
            self.assertEqual(installed()['executable_paths'], ['run.sh'])
            self.assertFalse((root / 'store/weekly/run.sh').stat().st_mode & 0o111)
            self.assertTrue(team.sync_skill_health(self.home)['sent'])
            self.assertEqual(self.get()['items'][0]['drifted_members'], 0)

    def test_large_snapshot_uploads_all_cards_and_removes_unlisted_records(self):
        root = self.home / '.skill-pilot'
        names = [f'weekly-{i:02}' for i in range(32)]
        config = {**self.config, 'key': self.author['token']}
        source = {'kind': 'files', 'files': [{'path': 'SKILL.md', 'content': 'YQ==', 'executable': False}]}
        team._request(config, '/api/listings/me', 'PUT', {'listings': [
            {'name': name, 'requires': [], 'source': source} for name in names]})
        skills = {}
        for card in self.get('/api/catalog')['cards']:
            row = card['listings'][0]
            name = row['name']
            skills[name] = {'source': {'source': '团队商店', 'team': {
                'member': self.author['id'], 'member_name': self.author['name'], 'name': name,
                'key': card['key'], 'version': row['source']['version']}}}
            for folder in ('bases', 'store'):
                path = root / folder / name
                path.mkdir(parents=True)
                (path / 'SKILL.md').write_bytes(b'local drift' if folder == 'store' and name in
                                                {names[0], names[-1]} else b'a')
        (root / 'registry.json').write_text(json.dumps({'skills': skills}), encoding='utf-8')
        (root / 'team.json').write_text(json.dumps(self.config), encoding='utf-8')
        # Each day has its own reply, so all 14 buckets count for each card.
        rows = []
        for day in range(14):
            stamp = (self.timestamp - timedelta(days=day)).isoformat()
            rows.append({'type': 'event_msg', 'payload': {'type': 'turn_started'}, 'timestamp': stamp})
            rows.extend({**codex('function_call', name='read_file', arguments={'path': f'.skill-pilot/store/{name}/SKILL.md'}),
                         'timestamp': stamp} for name in names)
        write_log(self.home, '.codex/sessions/large.jsonl', rows)
        with patch.object(team, '_request', wraps=team._request) as network:
            self.assertTrue(team.sync_skill_health(self.home)['sent'])
        report = next(args[3] for args, _ in network.call_args_list if len(args) == 4 and args[2] == 'PUT')
        self.assertGreater(len(json.dumps(report, separators=(',', ':')).encode()), 64 * 1024)
        self.assertEqual(len(report['records']), len(names))
        results = self.get('/api/skill-health?days=14')
        self.assertEqual(results['summary']['total_invocations'], 14 * len(names))
        self.assertEqual(results['summary']['drifted_cards'], 2)
        team._request(config, '/api/listings/me/' + names[0], 'DELETE')
        self.assertTrue(team.sync_skill_health(self.home, force=True)['sent'])
        results = self.get('/api/skill-health?days=14')
        self.assertEqual(results['summary']['total_invocations'], 14 * (len(names) - 1))
        self.assertEqual(results['summary']['drifted_cards'], 1)
        self.assertNotIn(health.digest(skills[names[0]]['source']['team']['key']), self.path.read_text())

    def test_upload_failure_is_visible_even_during_the_retry_interval(self):
        self.local_setup()
        original = team._request

        def request(config, path, method='GET', data=None):
            if path == '/api/skill-health/me':
                raise team.RequestError(413, '上报超过限制')
            return original(config, path, method, data)

        with patch.object(team, '_request', side_effect=request):
            for _ in range(2):
                self.assertEqual(team.skill_health(self.home)['message'], team.HEALTH_SYNC_WARNING)
        self.assertNotIn('message', team.skill_health(self.home, force=True))
        self.assertNotIn('message', team.skill_health(self.home))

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
        log = codex('function_call', name='read_file', arguments={'path': '.skill-pilot/store/weekly/SKILL.md'})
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
        log = codex('function_call', name='read_file', arguments={'path': '.skill-pilot/store/weekly/SKILL.md'})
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
