"""External Codex preferences must not block unrelated local or team installs."""
import json
import unittest
from pathlib import Path
from unittest.mock import patch

from skill_pilot import operations, plugin_skills, profiles, store
from skill_pilot.platform_support import rmtree
from skill_pilot.sources import github
from skill_pilot.sync import visibility
from skill_pilot.web.server import Dashboard
from tests import test_operations, test_team


class ExternalDisableTests(unittest.TestCase):
    setUp = test_operations.OperationsTests.setUp
    skill = test_operations.OperationsTests.skill
    repository = test_operations.OperationsTests.repository
    fingerprint = test_operations.OperationsTests.fingerprint
    assign = test_operations.OperationsTests.assign

    def disable(self, row):
        path = self.home / '.codex/config.toml'
        original = path.read_text()
        text = ', ' + ', '.join(k + '=' + (str(v).lower() if isinstance(v, bool) else json.dumps(v)) for k, v in row.items())
        # Preserve an existing unrelated config section in the fixture.
        original = original.replace('}] # keep', '}, {' + text[2:] + '}] # keep')
        path.write_text(original)
        return path.read_bytes()

    def review(self):
        review = github.inspect(self.repository())
        self.addCleanup(lambda: rmtree(review['temporary'], ignore_errors=True))
        return review

    def test_name_and_path_preferences_allow_install_and_exact_undo(self):
        self.disable({'name': 'other', 'enabled': False})
        config = self.disable({'path': str(self.home / '.codex/skills/grilling/SKILL.md'), 'enabled': False})
        before = self.fingerprint()
        table = operations.table(self.home)
        rows = {row['name']: row for row in table['skills']}
        self.assertNotIn('codex', rows['other']['assigned_agents'])
        self.assertNotIn('codex', rows['grilling']['assigned_agents'])
        self.assertIn('由你停用', rows['other']['cell_notes']['codex'])
        self.assertEqual(next(a['count'] for a in table['agents'] if a['id'] == 'codex'), 1)
        self.assertEqual(self.fingerprint(), before, 'Reading the effective state must not write back')
        result = operations.install(self.review(), ['installed'], ['codex', 'claude'], home=self.home)
        visible = visibility(self.home)
        self.assertEqual(visible['codex']['available'], ['grill-me', 'installed'])
        self.assertIn('installed', visible['claude']['available'])
        self.assertEqual((self.home / '.codex/config.toml').read_bytes(), config)
        operations.undo(result['id'], home=self.home)
        self.assertEqual(self.fingerprint(), before)

    def test_table_lists_user_disabled_agents_for_batch_enable(self):
        """批量「启用到…」靠这一栏跳过用户自己停用的格子，不替用户解除。"""
        self.disable({'name': 'other', 'enabled': False})
        self.disable({'path': str(self.home / '.codex/skills/grilling/SKILL.md'), 'enabled': False})
        before = self.fingerprint()
        rows = {row['name']: row for row in operations.table(self.home)['skills']}
        self.assertEqual(rows['other']['user_disabled'], ['codex'])
        self.assertEqual(rows['grilling']['user_disabled'], ['codex'])
        self.assertEqual(rows['grill-me']['user_disabled'], [])
        self.assertEqual(self.fingerprint(), before, 'Reading the table must not write back')

    def test_user_disabled_includes_unassigned_cells_disabled_by_path(self):
        """没分配、但在 Codex 里按路径停用的格子也算「由你停用」，批量启用会跳过它，而不是去解除停用。"""
        self.assign('grilling', 'codex', False)
        self.disable({'path': str(self.home / '.codex/skills/grilling/SKILL.md'), 'enabled': False})
        before = self.fingerprint()
        rows = {row['name']: row for row in operations.table(self.home)['skills']}
        self.assertEqual(rows['grilling']['user_disabled'], ['codex'])
        self.assertIn('由你停用', rows['grilling']['cell_notes']['codex'])
        self.assertEqual(rows['other']['user_disabled'], [])
        self.assertEqual(self.fingerprint(), before, 'Reading the table must not write back')

    def test_ordering_also_holds_when_external_review_is_on(self):
        """界面实际带 review_external：启用依赖方和撤下依赖谁先谁后，核对结果都一样。"""
        operations.decide_dependencies([{'skill': 'grill-me', 'requires': 'grilling', 'confirmed': True}], home=self.home)
        self.assign('grill-me', 'codex', False)
        self.disable({'name': 'grilling', 'enabled': False})
        self.disable({'name': 'other', 'enabled': False})
        enable = {'skill': 'grill-me', 'agent': 'codex', 'enabled': True}
        withdraw = {'skill': 'grilling', 'agent': 'codex', 'enabled': False}
        results = []
        for batch in ([enable, withdraw], [withdraw, enable]):
            review = operations.preview_assign(batch, home=self.home, recheck=True, review_external=True)
            results.append(([(c['skill'], c['agent']) for c in review['conflicts']],
                            sorted(review['assignments']['grill-me']), sorted(review['assignments']['grilling'])))
        self.assertEqual(results[0], results[1])
        self.assertEqual(results[0][0], [])
        self.assertIn('codex', results[0][1])

    def test_preview_marks_only_the_blocked_change_and_keeps_the_rest(self):
        """一批改动里只有一处走不通时，只把那一处记为冲突，其余照常出计划。"""
        operations.decide_dependencies([{'skill': 'grill-me', 'requires': 'grilling', 'confirmed': True}], home=self.home)
        self.assign('grill-me', 'codex', False)
        self.disable({'name': 'grilling', 'enabled': False})
        before = self.fingerprint()
        review = operations.preview_assign([
            {'skill': 'grill-me', 'agent': 'codex', 'enabled': True},
            {'skill': 'other', 'agent': 'claude', 'enabled': True},
        ], home=self.home, recheck=True, review_external=True)
        self.assertEqual([(c['skill'], c['agent']) for c in review['conflicts']], [('grill-me', 'codex')])
        self.assertIn('grilling', review['conflicts'][0]['message'])
        self.assertIn('claude', review['assignments']['other'])
        self.assertNotIn('codex', review['assignments']['grill-me'])
        self.assertEqual(self.fingerprint(), before, 'Preview must not write')

    def test_preview_lists_every_blocked_change_once_and_apply_refuses_the_same(self):
        """多处走不通、全部走不通、走不通的排在前面：每处只记一次，其余照常；应用时给出同样的冲突且不写入。"""
        operations.decide_dependencies([{'skill': 'grill-me', 'requires': 'grilling', 'confirmed': True},
                                        {'skill': 'other', 'requires': 'grilling', 'confirmed': True}], home=self.home)
        self.assign('grill-me', 'codex', False)
        self.assign('other', 'codex', False)
        self.disable({'name': 'grilling', 'enabled': False})
        before = self.fingerprint()
        blocked = [{'skill': 'grill-me', 'agent': 'codex', 'enabled': True},
                   {'skill': 'other', 'agent': 'codex', 'enabled': True}]
        everything = operations.preview_assign(blocked, home=self.home, recheck=True, review_external=True)
        self.assertEqual(sorted((c['skill'], c['agent']) for c in everything['conflicts']),
                         [('grill-me', 'codex'), ('other', 'codex')])
        self.assertNotIn('codex', everything['assignments']['grill-me'])
        mixed = blocked + [{'skill': 'grilling', 'agent': 'claude', 'enabled': True}]
        review = operations.preview_assign(mixed, home=self.home, recheck=True, review_external=True)
        keys = [(c['skill'], c['agent']) for c in review['conflicts']]
        self.assertEqual(sorted(keys), [('grill-me', 'codex'), ('other', 'codex')])
        self.assertEqual(len(keys), len(set(keys)), 'Each blocked change is reported once')
        self.assertIn('claude', review['assignments']['grilling'])
        result = operations.apply_assign(mixed, expected=review['revision'], home=self.home,
                                         recheck=True, review_external=True)
        self.assertTrue(result['needs_attention'])
        self.assertEqual(sorted((c['skill'], c['agent']) for c in result['conflicts']), sorted(keys))
        self.assertEqual(self.fingerprint(), before, 'Neither preview nor a refused apply may write')

    def test_enabling_a_dependent_still_works_when_its_dependency_is_withdrawn_later_in_the_batch(self):
        """逐项核对与顺序无关：启用排在撤下依赖之前时，不能因为批里另有一处走不通而被误判。"""
        operations.decide_dependencies([{'skill': 'grill-me', 'requires': 'grilling', 'confirmed': True}], home=self.home)
        self.assign('grill-me', 'codex', False)
        self.disable({'name': 'grilling', 'enabled': False})
        self.disable({'name': 'other', 'enabled': False})
        review = operations.preview_assign([
            {'skill': 'grill-me', 'agent': 'codex', 'enabled': True},
            {'skill': 'other', 'agent': 'codex', 'enabled': True},
            {'skill': 'grilling', 'agent': 'codex', 'enabled': False},
        ], home=self.home, recheck=True)
        self.assertEqual([(c['skill'], c['agent']) for c in review['conflicts']], [('other', 'codex')])
        self.assertIn('codex', review['assignments']['grill-me'])

    def test_user_disabled_selection_and_dependency_are_not_silently_enabled(self):
        config = self.disable({'name': 'grilling', 'enabled': False})
        before = self.fingerprint()
        with self.assertRaisesRegex(ValueError, 'grilling.*由你停用'):
            self.assign('grilling', 'codex')
        _, registry, agents = operations.load(self.home)
        registry['skills']['grill-me']['requires'] = ['grilling']
        registry['skills']['grill-me']['assigned_agents'].remove('codex')
        with self.assertRaisesRegex(ValueError, 'grilling.*由你停用'):
            operations.assignment_plan(registry, agents, [{'skill': 'grill-me', 'agent': 'codex', 'enabled': True}], self.home)
        self.assertEqual(self.fingerprint(), before)
        self.assertEqual((self.home / '.codex/config.toml').read_bytes(), config)

    def test_explicit_release_and_undo_preserve_other_entries_and_comments(self):
        path = self.home / '.codex/config.toml'
        changes = [{'skill': 'grilling', 'agent': 'codex', 'enabled': True}]
        for table in (False, True):
            for key, value in (
                    ('name', 'grilling'), ('path', '~/.codex/skills/grilling/SKILL.md')):
                with self.subTest(table=table, key=key):
                    target = f'{key} = "{value}"'
                    if table:
                        original = ('# heading\r\n[[skills.config]] # target\r\n' + target +
                                    ' # preserve this\r\nenabled = false\r\n'
                                    '[[skills.config]] # another\r\nname = "other"\r\nenabled = false\r\n'
                                    '[other]\r\nvalue = "keep exactly"\r\n')
                    else:
                        original = ('# heading\r\n[skills]\r\nconfig = [\r\n'
                                    '  {' + target + ', enabled = false}, # preserve this\r\n'
                                    '  {name = "other", enabled = false}, # another\r\n'
                                    ']\r\n[other]\r\nvalue = "keep exactly"\r\n')
                    path.write_bytes(original.encode())
                    before = self.fingerprint()
                    review = operations.preview_assign(changes, self.home, review_external=True)
                    json.dumps(review)  # The dashboard and CLI must both be able to return the preview.
                    self.assertFalse(review['conflicts'])
                    self.assertEqual(review['release_warnings'][0]['skill'], 'grilling')
                    self.assertEqual(self.fingerprint(), before)
                    result = operations.apply_assign(changes, review['revision'], True, self.home,
                                                     review_external=True)
                    self.assertTrue(result['needs_confirmation'])
                    self.assertEqual(self.fingerprint(), before)
                    result = operations.apply_assign(changes, review['revision'], True, self.home,
                                                     confirm_external=True)
                    config = path.read_bytes().decode()
                    self.assertNotIn(target, config)
                    self.assertIn('# preserve this\r\n', config)
                    self.assertIn('name = "other"', config)
                    self.assertTrue(config.endswith('[other]\r\nvalue = "keep exactly"\r\n'))
                    self.assertIn('grilling', visibility(self.home)['codex']['available'])
                    self.assertNotIn('other', visibility(self.home)['codex']['available'])
                    operations.undo(result['id'], home=self.home)
                    self.assertEqual(self.fingerprint(), before)
                    self.assertEqual(path.read_bytes(), original.encode())

    def test_same_name_plugin_notes_respect_codex_settings(self):
        for relative, name in (
                ('.codex/plugins/user/personal/skills/other', 'other'),
                ('.codex/plugins/cache/openai-curated-remote/desktop/1/skills/grilling', 'grilling'),
                ('.codex/plugins/cache/openai-bundled/stock/1/skills/other', 'other'),
                ('.codex/plugins/cache/openai-curated/disabled/1/skills/other', 'other'),
                ('.codex/plugins/cache/openai-primary-runtime/tools/1/skills/other', 'other'),
                ('.claude/plugins/cache/community/writer/1/skills/other', 'other')):
            self.skill(self.home / relative, name)
        (self.home / '.codex/plugins/cache/openai-curated-remote/desktop/.codex-remote-plugin-install.json').write_text('{}')
        self.disable({'name': 'stock:other', 'enabled': False})
        self.disable({'name': 'grilling', 'enabled': False})
        rows = {r['name']: r for r in operations.table(self.home)['skills']}
        self.assertEqual(rows['grilling']['plugin_notes']['codex'], 'Codex 插件已启用同名技能（desktop）')
        path = self.home / '.codex/config.toml'
        with path.open('a') as stream:
            stream.write('\n[plugins."disabled@openai-curated"]\nenabled = false\n')
        rows = {r['name']: r for r in operations.table(self.home)['skills']}
        self.assertEqual(rows['other']['plugin_notes']['codex'], 'Codex 插件已启用同名技能（personal、tools）')
        self.assertEqual(rows['other']['plugin_notes']['claude'], 'Claude 插件已启用同名技能（writer）')
        review = operations.preview_assign([{'skill': 'grilling', 'agent': 'codex', 'enabled': True}],
                                           self.home, review_external=True)
        self.assertIn('可能与插件版重复加载', review['release_warnings'][0]['message'])

    def test_plugin_market_catalogs_do_not_produce_plugin_notes(self):
        for relative in (
                '.workbuddy/skills-marketplace/skills/other',
                '.workbuddy/connectors-marketplace/market/plugin/skills/other',
                '.workbuddy/plugins/marketplaces/market/plugin/skills/other',
                '.claude/plugins/marketplaces/market/plugin/skills/other',
                '.cursor/plugins/skills/other',
                '.cursor/plugins/local/skills/other',
                '.claude/plugins/cache/skills/other'):
            self.skill(relative, 'other')
        catalog = profiles.by_id(self.home)
        agents = [catalog[agent] for agent in ('workbuddy', 'claude', 'cursor')]
        self.assertEqual(plugin_skills.matches(self.home, agents, {'other'}), {})

        self.skill('.cursor/plugins/local/local-writer/skills/other', 'other')
        self.skill('.cursor/plugins/cache/market/cached-writer/1/skills/other', 'other')
        self.assertEqual(plugin_skills.matches(self.home, agents, {'other'}), {
            'other': {'cursor': 'Cursor 插件已启用同名技能（cached-writer、local-writer）'},
        })

    def test_preexisting_path_disable_for_new_skill_is_respected(self):
        self.disable({'path': str(self.home / '.codex/skills/installed/SKILL.md'), 'enabled': False})
        review = self.review()
        before = self.fingerprint()
        with self.assertRaisesRegex(ValueError, 'installed.*由你停用'):
            operations.install(review, ['installed'], ['codex'], home=self.home)
        self.assertEqual(self.fingerprint(), before)

    def test_broken_new_install_still_rolls_back(self):
        self.disable({'name': 'other', 'enabled': False})
        review = self.review()
        before = self.fingerprint()
        reconcile = operations.reconcile_assignments
        def broken(registry, home, checked, changed):
            reconcile(registry, home, checked, changed)
            (home / '.codex/skills/installed').unlink()
        with patch.object(operations, 'reconcile_assignments', side_effect=broken):
            with self.assertRaisesRegex(ValueError, '实际技能名单'):
                operations.install(review, ['installed'], ['codex'], home=self.home)
        self.assertEqual(self.fingerprint(), before)

    def test_manager_owned_disable_can_be_reenabled(self):
        self.assign('other', 'codex', False, confirmed=True)
        self.assign('other', 'dsh')
        self.assertNotIn('other', visibility(self.home)['codex']['available'])
        self.assign('other', 'codex')
        self.assertIn('other', visibility(self.home)['codex']['available'])

    def test_assigning_other_agent_does_not_reenable_path_disabled_skill(self):
        config = self.disable({'path': str(self.home / '.codex/skills/other/SKILL.md'), 'enabled': False})
        before = self.fingerprint()
        result = self.assign('other', 'dsh')
        visible = visibility(self.home)
        self.assertIn('other', visible['dsh']['available'])
        self.assertNotIn('other', visible['codex']['available'])
        self.assertEqual((self.home / '.codex/config.toml').read_bytes(), config)
        operations.undo(result['id'], home=self.home)
        self.assertEqual(self.fingerprint(), before)

    def test_preview_counts_remain_effective_and_missing_unblocked_skill_is_not_ignored(self):
        self.disable({'name': 'other', 'enabled': False})
        preview = operations.preview_assign([{'skill': 'grill-me', 'agent': 'claude', 'enabled': True}], self.home)
        self.assertEqual(preview['after']['codex']['count'], 2)
        self.assertNotIn('codex', preview['assignments']['other'])
        (self.home / '.codex/skills/grilling').unlink()
        _, registry, agents = operations.load(self.home)
        with self.assertRaisesRegex(ValueError, '实际技能名单'):
            operations._validate(self.home, registry, agents)


class TeamExternalDisableTests(unittest.TestCase):
    setUp = test_team.TeamTests.setUp
    start = test_team.TeamTests.start
    skill = test_team.TeamTests.skill
    make_home = test_team.TeamTests.make_home
    registry = test_team.TeamTests.registry
    request = test_team.TeamTests.request
    ok = test_team.TeamTests.ok
    configure = test_team.TeamTests.configure
    publish = test_team.TeamTests.publish
    local_github = test_team.TeamTests.local_github
    wait_queue = test_team.TeamTests.wait_queue

    def test_team_files_and_github_install_with_unrelated_user_disable_and_undo(self):
        self.configure()
        self.publish()
        recipient = self.root / 'Recipient With Spaces'
        for agent in ('codex', 'claude'):
            self.skill(recipient / ('.' + agent) / 'skills/legacy', 'legacy')
        preview = store.preview(recipient, ['codex', 'claude'])
        store.apply(preview['plan_id'], recipient, ['codex', 'claude'])
        config_path = recipient / '.codex/config.toml'
        config_path.write_text('[skills]\nconfig=[{path=' + json.dumps(str(recipient / '.codex/skills/legacy/SKILL.md')) + ',enabled=false}]\n')
        config = config_path.read_bytes()
        member = self.hub.store.add_member('Recipient')
        server = self.start(Dashboard({'home': str(recipient)}))
        self.ok(server, '/api/team/settings', {'url': self.url, 'key': member['token']})
        for name in ('acme-local', 'acme-main'):
            with self.subTest(source=name):
                before = {str(p): store.physical_state(recipient / p) for p in
                          ('.codex/skills', '.claude/skills', '.codex/config.toml', '.skill-pilot/registry.json')}
                card = next(c for c in self.ok(server, '/api/team/catalog')['cards'] if c['name'] == name)
                with self.local_github():
                    queued = self.ok(server, '/api/team/queue', {'key': card['key']})['items'][-1]
                    result = next(item for item in self.wait_queue(server) if item['id'] == queued['id'])
                self.assertEqual(result['status'], 'done', result)
                registry = operations.load(recipient)[1]
                for installed in result['installed']:
                    self.assertEqual(registry['skills'][installed]['assigned_agents'], [])
                changes = [{'skill': name, 'agent': agent, 'enabled': True} for agent in ('codex', 'claude')]
                plan = operations.preview_assign(changes, recipient, recheck=True)
                enabled = operations.apply_assign(changes, plan['revision'], True, recipient, recheck=True)
                visible = visibility(recipient)
                self.assertIn(name, visible['codex']['available'])
                self.assertIn(name, visible['claude']['available'])
                self.assertNotIn('legacy', visible['codex']['available'])
                self.assertIn('legacy', visible['claude']['available'])
                self.assertEqual(config_path.read_bytes(), config)
                self.ok(server, '/api/undo', {'id': enabled['id'], 'confirmed': True,
                        'revision': operations.revision(recipient, ['codex', 'claude'])})
                self.ok(server, '/api/undo', {'id': result['operation'], 'confirmed': True,
                        'revision': operations.revision(recipient, ['codex', 'claude'])})
                self.assertEqual({p: store.physical_state(recipient / p) for p in before}, before)


if __name__ == '__main__':
    unittest.main()
