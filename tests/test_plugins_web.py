"""Read-only plugin inventory and reversible local duplicate removal."""
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from skill_pilot import operations, plugin_skills, profiles, store
from skill_pilot.web.server import Dashboard
from tests import set_up_home, test_operations, test_web


class PluginInventoryTests(unittest.TestCase):
    skill = test_operations.OperationsTests.skill

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='skill pilot plugins ')
        self.addCleanup(temp.cleanup)
        set_up_home(self, Path(temp.name))

    def test_installed_layouts_and_effective_skills(self):
        paths = {
            'codex': {
                'personal': '.codex/plugins/user/personal',
                'remote': '.codex/plugins/cache/openai-curated-remote/remote/1',
            },
            'antigravity': {'helper': '.gemini/config/plugins/helper'},
            'claude': {
                'writer': '.claude/plugins/cache/community/writer/1',
                'reader': '.claude/plugins/store/reader',
            },
            'cursor': {
                'local-writer': '.cursor/plugins/local/local-writer',
                'cached-writer': '.cursor/plugins/cache/community/cached-writer/1',
            },
            'workbuddy': {'helper': '.workbuddy/plugins/helper'},
        }
        for plugins in paths.values():
            for folder in plugins.values():
                self.skill(folder + '/skills/sample', 'sample')
        for folder in (
            '.codex/plugins/cache/openai-curated/disabled/1',
            '.codex/plugins/cache/openai-curated-remote/uninstalled/1',
            '.claude/plugins/marketplaces/community/writer',
            '.claude/plugins/cache/skills/ignored',
            '.cursor/plugins/local/skills',
            '.workbuddy/skills-marketplace/helper',
            '.workbuddy/connectors-marketplace/helper',
            '.workbuddy/plugins/helper/marketplaces/ignored',
        ):
            self.skill(folder + '/skills/ignored', 'ignored')
        remote = self.home / paths['codex']['remote']
        (remote.parent / '.codex-remote-plugin-install.json').write_text('{}', encoding='utf-8')
        self.skill(paths['codex']['remote'] + '/skills/off', 'off')
        manifest = self.skill(paths['codex']['personal'] + '/skills/manual', 'manual') / 'SKILL.md'
        manifest.write_text('---\nname: manual\ndescription: Manual example\ndisable-model-invocation: true\n---\n', encoding='utf-8')
        (self.home / '.codex/config.toml').write_text(
            '[plugins."disabled@openai-curated"]\nenabled = false\n'
            '[skills]\nconfig = [{name="remote:off", enabled=false}]\n', encoding='utf-8')
        empty = self.home / '.gemini/config/plugins/empty'
        empty.mkdir()
        (empty / 'plugin.json').write_text('{}', encoding='utf-8')
        paths['antigravity']['empty'] = str(empty)
        catalog = profiles.by_id(self.home)
        for agent, expected in paths.items():
            with self.subTest(agent=agent):
                found = plugin_skills.installed(self.home, catalog[agent])
                self.assertEqual(found.keys(), expected.keys())
                for name, skills in found.items():
                    self.assertEqual(set(skills), {'sample', 'manual'} if name == 'personal' else
                                     set() if name == 'empty' else {'sample'})
        personal = plugin_skills.installed(self.home, catalog['codex'])['personal']
        self.assertTrue(personal['manual']['manual_only'])
        self.assertEqual(personal['manual']['description'], 'Manual example')
        self.assertGreater(personal['manual']['description_tokens'], 0)

    def test_plugins_describe_themselves_and_broken_manifests_are_ignored(self):
        root = self.home / '.codex/plugins/user'
        def manifest(name, text, kind='.codex-plugin'):
            path = root / name / kind / 'plugin.json'
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding='utf-8')
        manifest('mail', '{"description": "long", "apps": "./.app.json", "interface": {"displayName": "Mail", "shortDescription": "Read\\n mail"}}')
        manifest('mail', '{"description": "for another agent", "displayName": "Other"}', '.claude-plugin')
        manifest('plain', '{"description": "%s"}' % ('x' * 400))
        manifest('broken', '{not json')
        manifest('odd', '["list"]')
        manifest('types', '{"interface": "text", "displayName": 3, "description": {"a": 1}}')
        about = {}
        found = plugin_skills.installed(self.home, profiles.by_id(self.home)['codex'], about)
        self.assertEqual(found.keys(), about.keys())
        self.assertEqual(about['mail'], {'title': 'Mail', 'summary': 'Read mail', 'service': True})
        self.assertEqual(len(about['plain']['summary']), 200)
        for name in ('broken', 'odd', 'types'):
            self.assertEqual(about[name], {'title': '', 'summary': '', 'service': False})


class PluginWebTests(unittest.TestCase):
    skill = test_operations.OperationsTests.skill
    request = test_web.MigrationWebTests.request
    close = test_web.MigrationWebTests.close

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='skill pilot plugins web ')
        self.addCleanup(temp.cleanup)
        set_up_home(self, Path(temp.name))
        for root in ('.codex/skills', '.claude/skills'):
            self.skill(root + '/sample', 'sample')
        self.skill('.codex/skills/disabled-local', 'disabled-local')
        self.config = self.home / '.codex/config.toml'
        self.config.write_bytes(b'# preserve\n[skills]\nconfig = [{name="disabled-local",enabled=false}]\n')
        store.apply(store.preview(self.home)['plan_id'], self.home)
        for name in ('sample', 'disabled-local', 'plugin-only'):
            self.skill('.codex/plugins/user/example/skills/' + name, name)
        self.skill('.claude/plugins/store/example/skills/sample', 'sample')
        self.server = Dashboard({'home': str(self.home)})
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': .05})
        self.thread.start()
        self.addCleanup(self.close)

    def inventory(self):
        status, result = self.request('/api/plugins')
        self.assertEqual(status, 200, result)
        return {agent['id']: agent for agent in result['agents']}

    def fingerprint(self):
        return [store.physical_state(self.home / path) for path in
                ('.codex/plugins', '.claude/plugins', '.codex/config.toml')]

    def test_duplicate_removal_and_undo_preserve_plugin_bytes(self):
        before = self.fingerprint()
        agents = self.inventory()
        codex = agents['codex']
        self.assertEqual((codex['plugin_count'], codex['skill_count'], codex['duplicate_count']), (1, 3, 1))
        card = codex['plugins'][0]
        self.assertEqual([row['name'] for row in card['skills'] if row['local_duplicate']], ['sample'])
        self.assertEqual(card['description_tokens'], sum(row['description_tokens'] for row in card['skills']))
        self.assertEqual(agents['claude']['duplicate_count'], 1)
        changes = [{'skill': 'sample', 'agent': 'codex', 'enabled': False, 'local_duplicate': True}]
        status, plan = self.request('/api/assignment/preview', {'changes': changes, 'recheck': True})
        self.assertEqual(status, 200, plan)
        body = {'changes': changes, 'revision': plan['revision'], 'confirmed': True}
        with patch.dict('os.environ', {'SKILL_PILOT_READ_ONLY': '1'}):
            status, view = self.request('/api/plugins')
            self.assertEqual(status, 200, view)
            self.assertFalse(view['write_allowed'])
            self.assertEqual(self.request('/api/assignment/apply', body)[0], 403)
            self.assertEqual(self.fingerprint(), before)
        status, result = self.request('/api/assignment/apply', body)
        self.assertEqual(status, 200, result)
        self.assertFalse((self.home / '.codex/skills/sample').exists())
        self.assertTrue((self.home / '.claude/skills/sample/SKILL.md').is_file())
        self.assertEqual(self.inventory()['codex']['duplicate_count'], 0)
        self.assertEqual(self.inventory()['claude']['duplicate_count'], 1)
        self.assertEqual(self.fingerprint(), before)
        status, log = self.request('/api/log')
        self.assertEqual(status, 200, log)
        self.assertEqual(result['id'], log[0]['id'])
        status, result = self.request('/api/undo', {'id': result['id'], 'confirmed': True,
            'revision': operations.table(self.home)['revision']})
        self.assertEqual(status, 200, result)
        self.assertEqual(self.inventory()['codex']['duplicate_count'], 1)
        self.assertEqual(self.fingerprint(), before)

    def test_external_replacement_does_not_count_as_managed_duplicate(self):
        entry = self.home / '.codex/skills/sample'
        entry.unlink()
        self.skill('.codex/skills/sample', 'sample')
        self.assertEqual(self.inventory()['codex']['duplicate_count'], 0)

    def test_shared_entry_cannot_be_removed_by_changing_codex_configuration(self):
        self.skill('.agents/skills/shared', 'shared')
        self.skill('.codex/plugins/user/example/skills/shared', 'shared')
        with patch.object(operations.github, 'verify_source', return_value={'source': '自制'}):
            operations.absorb(selected=['.agents/skills/shared'], home=self.home)
        self.assertEqual(self.inventory()['codex']['duplicate_count'], 2)
        before = self.fingerprint()
        changes = [{'skill': 'shared', 'agent': 'codex', 'enabled': False, 'local_duplicate': True}]
        status, plan = self.request('/api/assignment/preview', {'changes': changes, 'recheck': True})
        self.assertEqual(status, 200, plan)
        self.assertTrue(plan['conflicts'])
        status, result = self.request('/api/assignment/apply', {
            'changes': changes, 'revision': plan['revision'], 'confirmed': True, 'recheck': True})
        self.assertEqual(status, 200, result)
        self.assertTrue(result['needs_attention'])
        self.assertEqual(self.fingerprint(), before)
        self.assertTrue((self.home / '.agents/skills/shared/SKILL.md').is_file())
