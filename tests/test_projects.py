import errno
import json
import os
from pathlib import Path
import tempfile
import sys
import unittest
from unittest.mock import patch

from skill_pilot import agents, cleanup, diagnostics, external, operations, profiles, projects, sharing, store, team, updates
from tests import set_up_home


def write_skill(parent, name='example', body='原版'):
    folder = parent / name
    folder.mkdir(parents=True)
    (folder / 'SKILL.md').write_text(f'---\nname: {name}\ndescription: words\n---\n{body}\n', encoding='utf-8')
    return folder


def setup_project(case):
    sandbox = tempfile.TemporaryDirectory(prefix='skill-pilot-projects-')
    case.addCleanup(sandbox.cleanup)
    set_up_home(case, Path(sandbox.name) / 'space home')
    case.project = case.home / '项目 工作'
    case.project.mkdir(parents=True)
    case.external_project = Path(sandbox.name).resolve() / '外置 项目'
    case.external_project.mkdir()
    write_skill(case.home / '.codex/skills')
    plan = store.preview(case.home, ['codex'])
    store.apply(plan['plan_id'], case.home, ['codex'])
    case.entry = case.project / '.agents/skills/example'
    case.target = case.home / '.skill-pilot/store/example'


class ProjectsTests(unittest.TestCase):
    def setUp(self):
        setup_project(self)

    def add(self, path=None, name='本地项目'):
        return projects.manage('add', self.home, path=str(path or self.project), name=name, confirmed=True)

    def assign(self, enabled=True, **options):
        return operations.apply_assign([{'skill': 'example', 'project': '本地项目', 'enabled': enabled, **options}],
                                       confirmed=True, home=self.home)

    def test_registration_and_temporary_home_guard(self):
        preview = projects.manage('add', self.home, path=str(self.project))
        self.assertTrue(preview['needs_confirmation'])
        self.assertFalse((self.home / projects.FILE).exists())
        roots = [Path(self.home.anchor), Path(__file__).resolve().parent, self.home, self.target,
                 self.home / '.codex/skills', Path(tempfile.gettempdir())]
        for root in roots:
            with self.subTest(root=root), self.assertRaises(ValueError):
                self.add(root)
        with patch.dict(os.environ, {'SKILL_PILOT_READ_ONLY': '1'}), self.assertRaises(ValueError):
            self.add()
        self.assertFalse((self.home / projects.FILE).exists())
        self.assertEqual(self.add()['project']['path'], '~/项目 工作')
        self.assertEqual(self.add(self.external_project, '外置项目')['project']['path'], str(self.external_project))
        with self.assertRaises(ValueError):
            self.add(self.project, '重复')
        nested = self.project / '子目录'
        nested.mkdir()
        self.assertTrue(self.add(nested, '子项目')['warnings'])
        text = diagnostics.sanitize(f'本地项目 ~/项目 工作 {self.project} {self.external_project}', self.home)
        for private in ('本地项目', '项目 工作', str(self.external_project)):
            self.assertNotIn(private, text)

    @unittest.skipUnless(sys.platform == 'darwin', '仅 macOS 使用系统临时目录别名和名称折叠')
    def test_macos_path_aliases_cannot_register_home_or_register_project_twice(self):
        self.add()
        with self.assertRaises(ValueError):
            self.add(str(self.home).upper(), '主目录别名')
        with self.assertRaises(ValueError):
            self.add(str(self.project).upper(), '项目别名')

    def test_assign_withdraw_global_uses_one_undo_and_preserves_other_files(self):
        self.add()
        unrelated = write_skill(self.entry.parent, 'own')
        doc = self.project / 'README.txt'
        doc.write_text('project file')
        result = self.assign(withdraw_global=True)
        self.assertEqual(self.entry.resolve(), self.target)
        row = operations.table(self.home)['skills'][0]
        self.assertEqual(row['assigned_agents'], [])
        self.assertTrue(row['assigned_projects'])
        self.assertTrue(row['in_use'])
        self.assertFalse(sharing.export_config(self.home)['skills'])
        operations.undo(result['id'], home=self.home)
        self.assertFalse(self.entry.is_symlink())
        self.assertTrue(unrelated.is_dir())
        self.assertEqual(doc.read_text(), 'project file')
        self.assertEqual(operations.table(self.home)['skills'][0]['assigned_agents'], ['codex'])

    def test_adoption_and_removal_keep_only_owned_entry_in_undo(self):
        self.entry.parent.mkdir(parents=True)
        self.entry.symlink_to(self.target, target_is_directory=True)
        add = self.add()
        self.assertEqual(add['copies'][0]['state'], 'managed')
        operations.undo(add['id'], home=self.home)
        self.assertEqual(self.entry.resolve(), self.target)
        self.add()
        other = self.entry.parent / 'custom'
        other.symlink_to(self.external_project, target_is_directory=True)
        removed = projects.manage('remove', self.home, project='本地项目', confirmed=True)
        self.assertFalse(self.entry.is_symlink())
        self.assertEqual(other.resolve(), self.external_project)
        operations.undo(removed['id'], home=self.home)
        self.assertEqual(self.entry.resolve(), self.target)

    def test_parent_link_escape_and_stale_preview(self):
        self.add()
        external_skills = self.external_project / 'skills'
        external_skills.mkdir()
        redirect = self.project / '.agents'
        redirect.symlink_to(self.external_project, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, '经过链接'):
            self.assign()
        self.assertFalse((external_skills / 'example').exists())
        self.assertTrue(operations.table(self.home)['projects'][0]['blocked'])
        redirect.unlink()
        review = operations.preview_assign([{'skill': 'example', 'project': '本地项目', 'enabled': True}], self.home)
        write_skill(self.entry.parent)
        result = operations.apply_assign([{'skill': 'example', 'project': '本地项目', 'enabled': True}],
                                         review['revision'], True, self.home, recheck=True)
        self.assertTrue(result['conflicts'])
        self.assertFalse(self.entry.is_symlink())

    def test_missing_can_move_and_undo_checks_missing_location(self):
        self.add()
        self.assign()
        self.project.rename(self.external_project / 'moved')
        self.assertTrue(operations.table(self.home)['projects'][0]['missing'])
        moved = projects.manage('move', self.home, project='本地项目', path=str(self.external_project / 'moved'), confirmed=True)
        self.assertEqual((self.external_project / 'moved/.agents/skills/example').resolve(), self.target)
        operations.undo(moved['id'], home=self.home)
        self.assertTrue(operations.table(self.home)['projects'][0]['missing'])

    def test_copy_three_choices_and_exact_undo(self):
        self.add()
        write_skill(self.entry.parent)
        review = projects.resolve_copy(self.home, '本地项目', '.agents/skills/example')
        self.assertEqual(review['state'], 'identical')
        document = self.entry / 'SKILL.md'
        original = document.read_text(encoding='utf-8').replace('原版', '项目版')
        document.write_text(original, encoding='utf-8')
        self.assertEqual(projects.resolve_copy(self.home, '本地项目', '.agents/skills/example')['state'], 'different')
        for choice in ('store', 'project'):
            with self.subTest(choice=choice):
                review = projects.resolve_copy(self.home, '本地项目', '.agents/skills/example', choice=choice)
                result = projects.resolve_copy(self.home, '本地项目', '.agents/skills/example', choice=choice,
                                               confirmed=True, expected=review['revision'])
                self.assertTrue(self.entry.is_symlink())
                self.assertEqual('项目版' in document.read_text(encoding='utf-8'), choice == 'project')
                manifest = self.home / '.skill-pilot/backups' / result['backup_id']
                import tarfile
                with tarfile.open(manifest / 'files.tar') as archive:
                    self.assertIn(projects.FILE, archive.getnames())
                    self.assertFalse(any('项目 工作' in p for p in archive.getnames()))
                operations.undo(result['id'], home=self.home)
                self.assertFalse(self.entry.is_symlink())
                self.assertEqual(document.read_text(encoding='utf-8'), original)

    def test_copy_cross_volume_and_link_failure_roll_back(self):
        self.add()
        write_skill(self.entry.parent, body='独立副本')
        review = projects.resolve_copy(self.home, '本地项目', '.agents/skills/example', choice='store')
        original_rename = Path.rename

        def cross_volume(source, destination):
            if ((source == self.entry and 'project_copies' in destination.parts) or
                    (destination == self.entry and 'project_copies' in source.parts)):
                raise OSError(errno.EXDEV, '跨磁盘')
            return original_rename(source, destination)

        with patch.object(Path, 'rename', cross_volume), patch.object(projects, '_make_link', side_effect=OSError):
            with self.assertRaisesRegex(ValueError, '恢复原样'):
                projects.resolve_copy(self.home, '本地项目', '.agents/skills/example', choice='store',
                                      confirmed=True, expected=review['revision'])
        self.assertFalse(self.entry.is_symlink())
        self.assertIn('独立副本', (self.entry / 'SKILL.md').read_text(encoding='utf-8'))
        with patch.object(Path, 'rename', cross_volume):
            result = projects.resolve_copy(self.home, '本地项目', '.agents/skills/example', choice='store',
                                           confirmed=True, expected=review['revision'])
            self.assertTrue(self.entry.is_symlink())
            operations.undo(result['id'], home=self.home)
        self.assertFalse(self.entry.is_symlink())
        self.assertIn('独立副本', (self.entry / 'SKILL.md').read_text(encoding='utf-8'))
        self.assertEqual([p.name for p in self.entry.parent.iterdir()], ['example'])

    def test_project_only_copy_import_and_undo(self):
        self.add()
        own = write_skill(self.entry.parent, 'own')
        review = projects.resolve_copy(self.home, '本地项目', '.agents/skills/own', choice='project')
        self.assertEqual(review['state'], 'project_only')
        result = projects.resolve_copy(self.home, '本地项目', '.agents/skills/own', choice='project',
                                       confirmed=True, expected=review['revision'])
        self.assertTrue(own.is_symlink())
        operations.undo(result['id'], home=self.home)
        self.assertFalse(own.is_symlink())
        self.assertTrue((own / 'SKILL.md').is_file())
        self.assertNotIn('own', operations.load(self.home)[1]['skills'])

    def test_update_release_team_and_cleanup_for_project_only_skill(self):
        self.add()
        self.assign(withdraw_global=True)
        _, registry, _ = operations.load(self.home)
        registry['skills']['example']['source'] = {'source': 'GitHub', 'repository': 'example/repository',
                                                    'source_path': '.'}
        (self.home / '.skill-pilot/registry.json').write_text(json.dumps(registry), encoding='utf-8')
        review = updates.create(self.home)
        from shutil import rmtree
        self.addCleanup(rmtree, review['temporary'])
        self.assertEqual(review['total'], 1)
        with self.assertRaisesRegex(ValueError, '仍有项目在用'):
            external.preview('example', self.home)
        registry = operations.load(self.home)[1]
        rows = team._candidates(self.home, registry, {'id': 'fixture'}, [])
        self.assertIn('example', rows)
        withdrawn = cleanup.apply(['example'], True, self.home)
        self.assertFalse(self.entry.is_symlink())
        self.assertTrue(cleanup.list_withdrawn(self.home)['withdrawn'][0]['previous_projects'])
        restored = cleanup.restore(['example'], self.home)
        self.assertTrue(self.entry.is_symlink())
        operations.undo(restored['id'], home=self.home)
        operations.undo(withdrawn['id'], home=self.home)
        deleted = cleanup.delete(['example'], True, self.home)
        self.assertFalse(self.entry.is_symlink())
        self.assertFalse(self.target.exists())
        operations.undo(deleted['id'], home=self.home)
        self.assertEqual(self.entry.resolve(), self.target)

    def test_new_agent_reconciles_project_links(self):
        self.add()
        self.assign()
        review = agents.preview_join(['claude'], self.home)
        joined = agents.join(['claude'], review['plan_id'], home=self.home)
        other = self.project / '.claude/skills/example'
        self.assertEqual(other.resolve(), self.target)
        self.assertEqual(profiles.project_link_roots(self.home), set(projects.ROOTS))
        operations.undo(joined['id'], home=self.home)
        self.assertFalse(other.is_symlink())

    @unittest.skipUnless(os.name == 'nt', '仅 Windows 使用 Junction')
    def test_windows_junction_and_extended_path(self):
        import _winapi
        self.entry.parent.mkdir(parents=True)
        _winapi.CreateJunction(str(self.target), str(self.entry))
        self.add('\\\\?\\' + str(self.project))
        removed = projects.manage('remove', self.home, project='本地项目', confirmed=True)
        self.assertFalse(self.entry.is_junction())
        self.assertTrue(self.target.is_dir())
        operations.undo(removed['id'], home=self.home)
        self.assertTrue(self.entry.is_junction())
