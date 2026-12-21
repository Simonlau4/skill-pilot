import json
import os
import subprocess
import sys
import unittest

from skill_pilot import store
from tests.test_projects import setup_project, write_skill


class ProjectsCliTests(unittest.TestCase):
    def setUp(self):
        setup_project(self)

    def call(self, *args, code=0):
        response = subprocess.run([sys.executable, '-m', 'skill_pilot', *args, '--json'], cwd=store.PROJECT,
                                  capture_output=True, encoding='utf-8', timeout=20,
                                  env={**os.environ, 'SKILL_PILOT_HOME': str(self.home), 'PYTHONUTF8': '1'})
        self.assertEqual(response.returncode, code, response.stderr + response.stdout)
        return json.loads(response.stdout)

    def test_project_commands_install_and_withdraw(self):
        self.assertEqual(self.call('project', 'list')['projects'], [])
        self.call('project', 'add', str(self.project), '--name', '新 项目', code=2)
        self.assertFalse((self.home / '.skill-pilot/projects.json').exists())
        project = self.call('project', 'add', str(self.project), '--name', '新 项目', '--yes')['project']
        example = ('assign', 'example', '--project', project['id'], '--withdraw-global')
        self.call(*example, code=2)
        self.assertFalse(self.entry.is_symlink())
        self.call(*example, '--yes')
        self.assertEqual(self.call('list', '--agent', 'codex')['skills'], [])
        self.assertEqual([s['name'] for s in self.call('list', '--project', '新 项目')['skills']], ['example'])
        loc = write_skill(self.external_project, 'another')
        self.call('install', str(loc), '--project', '新 项目', code=2)
        installed = self.call('install', str(loc), '--project', '新 项目', '--yes')
        self.assertTrue((self.entry.parent / 'another').is_symlink())
        self.call('undo', installed['id'])
        self.assertFalse((self.entry.parent / 'another').is_symlink())
        self.call('unassign', 'example', '--project', '新 项目')
        self.assertFalse(self.entry.is_symlink())
        self.call('project', 'remove', '新 项目', code=2)
        self.call('project', 'remove', '新 项目', '--yes')
        self.assertEqual(self.call('project', 'list')['projects'], [])
