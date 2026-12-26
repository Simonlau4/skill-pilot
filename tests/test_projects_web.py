import json
import threading
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

from skill_pilot.scan import scan
from skill_pilot.web.server import Dashboard
from tests.test_projects import setup_project, write_skill


class ProjectsWebTests(unittest.TestCase):
    def setUp(self):
        setup_project(self)
        self.server = Dashboard(scan(self.home))
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': .01})
        self.thread.start()
        self.addCleanup(self.stop)

    def stop(self):
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()

    def call(self, route, body=None, code=200, authorized=True):
        headers = {'Origin': self.server.origin, 'Content-Type': 'application/json'}
        if authorized:
            headers['X-Skill-Pilot-Token'] = self.server.token
        request = urllib.request.Request(self.server.origin + route, headers=headers,
                                         data=None if body is None else json.dumps(body).encode())
        try:
            response = urllib.request.urlopen(request, timeout=10)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            result = json.load(response)
            self.assertEqual(response.code, code, result)
            return result

    def add(self):
        body = {'path': str(self.project), 'name': '新 项目'}
        preview = self.call('/api/projects/add/preview', body)
        return self.call('/api/projects/add/apply', {**body, 'revision': preview['revision'], 'confirmed': True})['project']

    def test_confirmed_move_assignment_and_undo_remain_compatible(self):
        self.call('/api/projects', code=403, authorized=False)
        self.assertEqual(self.call('/api/projects')['projects'], [])
        body = {'path': str(self.project)}
        self.assertTrue(self.call('/api/projects/add/preview', body)['needs_confirmation'])
        self.call('/api/projects/add/apply', body, code=400)
        with patch('skill_pilot.web.server.preview_allowed', return_value=False):
            self.call('/api/projects/add/apply', {**body, 'revision': 'example', 'confirmed': True}, code=403)
        project = self.add()
        changes = {'changes': [{'skill': 'example', 'project': project['id'], 'enabled': True,
                                'withdraw_global': True}]}
        review = self.call('/api/assignment/preview', changes)
        self.call('/api/assignment/apply', {**changes, 'revision': review['revision'], 'confirmed': True})
        self.assertTrue(self.entry.is_symlink())
        body = {'project': project['id'], 'path': str(self.external_project)}
        preview = self.call('/api/projects/move/preview', body)
        moved = self.call('/api/projects/move/apply', {**body, 'revision': preview['revision'], 'confirmed': True})
        other = self.external_project / '.agents/skills/example'
        self.assertTrue(other.is_symlink())
        self.assertFalse(self.entry.is_symlink())
        self.call('/api/undo', {'id': moved['id'], 'revision': self.call('/api/table')['revision'], 'confirmed': True})
        self.assertTrue(self.entry.is_symlink())
        self.assertFalse(other.is_symlink())
        legacy = {'changes': [{'skill': 'example', 'agent': 'codex', 'enabled': True}]}
        self.assertIn('assignments', self.call('/api/assignment/preview', legacy))

    def test_copy_preview_requires_current_content(self):
        project = self.add()
        own = write_skill(self.entry.parent, body='项目版')
        body = {'project': project['id'], 'entry': '.agents/skills/example', 'choice': 'project'}
        preview = self.call('/api/projects/copy/preview', body)
        self.assertEqual(preview['state'], 'different')
        self.assertIn('项目版', preview['comparison'])
        apply = {**body, 'confirmed': True, 'revision': preview['revision']}
        path = own / 'SKILL.md'
        path.write_text(path.read_text(encoding='utf-8') + 'changed\n', encoding='utf-8')
        def items(revision):
            return {'project': project['id'], 'confirmed': True,
                    'items': [{'entry': body['entry'], 'choice': 'project', 'revision': revision}]}
        self.call('/api/projects/copy/apply', items(preview['revision']), code=409)
        fresh = self.call('/api/projects/copy/preview', body)
        # 升级前打开的旧页面一项一项提交，超过 10 份会清掉最早的原件：不收，请他刷新。
        refused = self.call('/api/projects/copy/apply', {**apply, 'revision': fresh['revision']}, code=409)
        self.assertIn('刷新', refused['error'])
        self.assertFalse(own.is_symlink())
        self.call('/api/projects/copy/apply', items(fresh['revision']))
        self.assertTrue(own.is_symlink())
        self.assertIn('changed', (self.target / 'SKILL.md').read_text(encoding='utf-8'))

    def test_job_queue_accepts_project_assignment_and_withdraw_global(self):
        project = self.add()
        changes = [{'skill': 'example', 'project': project['id'], 'enabled': True, 'withdraw_global': True}]
        plan = self.call('/api/assignment/preview', {'changes': changes, 'recheck': True, 'review_external': True})
        queued = self.call('/api/jobs', {
            'kind': 'assignment',
            'confirmed': True,
            'changes': changes,
            'seen': {
                'changes': plan.get('changes', []),
                'release_warnings': plan.get('release_warnings', []),
                'dependency_warnings': plan.get('dependency_warnings', []),
                'path_warnings': plan.get('path_warnings', []),
            },
        })
        job_id = queued['job']['id']
        for _ in range(100):
            jobs = self.call('/api/jobs')['items']
            job = next(item for item in jobs if item['id'] == job_id)
            if job['status'] in {'done', 'failed', 'attention'}:
                break
            threading.Event().wait(0.02)
        self.assertEqual(job['status'], 'done', job)
        self.assertTrue(self.entry.is_symlink())
        table = self.call('/api/table')
        row = next(s for s in table['skills'] if s['name'] == 'example')
        self.assertEqual(row['assigned_projects'], [project['id']])
        self.assertEqual(row['assigned_agents'], [])

    def wait_job(self, job_id):
        for _ in range(100):
            jobs = self.call('/api/jobs')['items']
            job = next(item for item in jobs if item['id'] == job_id)
            if job['status'] in {'done', 'failed', 'attention'}:
                return job
            threading.Event().wait(0.02)
        self.fail('后台任务超时未结束')

    def test_project_only_assignment_records_project_message_not_unchanged(self):
        project = self.add()
        changes = [{'skill': 'example', 'project': project['id'], 'enabled': True}]
        plan = self.call('/api/assignment/preview', {'changes': changes, 'recheck': True, 'review_external': True})
        queued = self.call('/api/jobs', {
            'kind': 'assignment',
            'confirmed': True,
            'changes': changes,
            'seen': {
                'changes': plan.get('changes', []),
                'release_warnings': plan.get('release_warnings', []),
                'dependency_warnings': plan.get('dependency_warnings', []),
                'path_warnings': plan.get('path_warnings', []),
            },
        })
        job = self.wait_job(queued['job']['id'])
        self.assertEqual(job['status'], 'done', job)
        self.assertNotIn('分配没有变化', job['message'])
        self.assertIn('更新项目技能分配', job['message'])
        logs = self.call('/api/log')
        latest = next(item for item in logs if item['id'] == job['operations'][-1])
        self.assertNotIn('分配没有变化', latest['message'])
        self.assertIn('更新项目技能分配', latest['message'])
        self.assertTrue(latest.get('projects_changed'))

    def test_project_install_job_preserves_structured_project_copy_conflict(self):
        from skill_pilot.scan import content_digest

        project = self.add()
        own = write_skill(self.project / '.agents/skills', name='qa-conflict', body='项目原件内容')
        staged_root = self.home / '.skill-pilot' / 'tmp-review'
        incoming = write_skill(staged_root, name='qa-conflict', body='仓库新版内容')
        review = {
            'id': 'review-project-conflict',
            'temporary': str(staged_root),
            'skills': [{
                'name': 'qa-conflict',
                'description': 'words',
                'repository_path': 'qa-conflict',
                'path': str(incoming),
                'digest': content_digest(incoming),
                'source': {'source': 'github', 'repository': 'example/repo'},
            }],
        }
        self.server.install_reviews[review['id']] = review
        queued = self.call('/api/jobs', {
            'kind': 'install',
            'confirmed': True,
            'review_id': review['id'],
            'skills': ['qa-conflict'],
            'agents': [],
            'project': project['id'],
        })
        job = self.wait_job(queued['job']['id'])
        self.assertEqual(job['status'], 'attention', job)
        self.assertEqual(job['attention'], 'conflict', job)
        self.assertEqual(len(job['conflicts']), 1, job)
        conflict = job['conflicts'][0]
        self.assertEqual(conflict['skill'], 'qa-conflict')
        self.assertEqual(conflict['name'], 'qa-conflict')
        self.assertEqual(conflict['project'], project['id'])
        self.assertEqual(conflict['entry'], '.agents/skills/qa-conflict')
        self.assertIn('独立入口', conflict['message'])
        self.assertFalse(own.is_symlink())
        self.assertIn('项目原件内容', (own / 'SKILL.md').read_text(encoding='utf-8'))

        compared = self.call('/api/incoming/compare', {
            'name': conflict['name'],
            'review_id': job['review_id'],
            'project': conflict['project'],
            'entry': conflict['entry'],
        })
        self.assertIn('项目原件内容', compared['comparison'])
        self.assertIn('仓库新版内容', compared['comparison'])
        self.call('/api/incoming/compare', {
            'name': conflict['name'],
            'review_id': job['review_id'],
            'project': conflict['project'],
            'entry': '../escape',
        }, code=409)
