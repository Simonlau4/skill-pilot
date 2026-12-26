"""Backup lifetime and exact undo, using synthetic homes with spaces."""
import errno
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

from skill_pilot import operations, projects, store
from skill_pilot.scan import scan
from skill_pilot.web.server import Dashboard
from tests import set_up_home, test_operations, test_update_batch


class BackupRetentionTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_operations.OperationsTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.home = self.fixture.home
        self.assertIn(' ', str(self.home))
        self.root = self.home / '.skill-pilot/backups'
        self.organize = store.backups(self.home)[0]['backup_id']

    def manifests(self):
        return {p.parent.name: json.loads(p.read_text()) for p in self.root.glob('*/manifest.json')}

    def change(self):
        assigned = operations.load(self.home)[1]['skills']['other']['assigned_agents']
        return self.fixture.assign('other', 'claude', 'claude' not in assigned)

    def legacy(self, backup_id, paths):
        directory = self.root / backup_id
        directory.mkdir()
        (directory / 'manifest.json').write_text(json.dumps({'backup_id': backup_id, 'paths': paths}))
        with tarfile.open(directory / 'files.tar', 'w'):
            pass
        return directory

    def command(self, *args, read_only=False):
        return subprocess.run([sys.executable, '-m', 'skill_pilot', *args], cwd=store.PROJECT,
                              env={**os.environ, 'HOME': str(self.home), 'SKILL_PILOT_HOME': str(self.home),
                                   'SKILL_PILOT_READ_ONLY': '1' if read_only else '0',
                                   'PYTHONDONTWRITEBYTECODE': '1'},
                              capture_output=True, text=True, timeout=20)

    def test_fifteen_changes_keep_ten_and_each_undo_restores_exact_state(self):
        states, results = [], []
        incoming = self.home / 'local changes'
        incoming.mkdir()
        for index in range(15):
            states.append(self.fixture.fingerprint())
            if index % 3 == 0:
                self.fixture.skill('local changes', 'other', '新版 ' + str(index))
                result = operations.update_local('other', incoming, home=self.home, confirmed=True)
            else:
                result = self.change()
            results.append(result)
        self.assertEqual(set(self.manifests()), {self.organize, *(r['backup_id'] for r in results[-10:])})
        for result in results[:5]:
            before = store.physical_state(self.home)
            with self.assertRaisesRegex(ValueError, '^这次操作太早了，备份已经清掉，不能再撤销。$'):
                operations.undo(result['id'], home=self.home)
            self.assertEqual(store.physical_state(self.home), before)
        recent = operations.history(self.home)[:10]
        self.assertEqual([r['id'] for r in recent], [r['id'] for r in reversed(results[-10:])])
        for index in range(14, 4, -1):
            undone = operations.undo(results[index]['id'], home=self.home)
            self.assertEqual(self.fixture.fingerprint(), states[index])
            self.assertFalse((self.root / results[index]['backup_id']).exists())
            self.assertFalse((self.root / undone['backup_id']).exists())
        self.assertEqual(set(self.manifests()), {self.organize})

    def test_undo_only_takes_one_full_snapshot_and_discards_filtered_scratch(self):
        result = self.change()
        restore = operations._restore
        scratch_ids = []

        def inspect_scratch(home, backup_id, checked):
            manifest = self.manifests()[backup_id]
            self.assertEqual(manifest['kind'], 'undo')
            self.assertNotIn('.skill-pilot/store', manifest['paths'])
            self.assertNotIn('.skill-pilot/logs', manifest['paths'])
            with tarfile.open(self.root / backup_id / 'files.tar') as archive:
                self.assertFalse(any(m.name == p or m.name.startswith(p + '/') for m in archive.getmembers()
                                     for p in ('.skill-pilot/store', '.skill-pilot/logs')))
            scratch_ids.append(backup_id)
            return restore(home, backup_id, checked)

        with patch.object(operations, '_snapshot', wraps=operations._snapshot) as snapshot, \
                patch.object(operations, '_restore', side_effect=inspect_scratch):
            undone = operations.undo(result['id'], home=self.home)
        self.assertEqual(snapshot.call_count, 1)
        self.assertEqual(len(scratch_ids), 1)
        self.assertFalse((self.root / scratch_ids[0]).exists())
        self.assertFalse((self.root / undone['backup_id']).exists())
        self.assertEqual(set(self.manifests()), {self.organize})

    def test_failed_scratch_restore_is_discarded_and_operation_rolls_back(self):
        result = self.change()
        before = self.fixture.fingerprint()
        restore = operations._restore

        def fail_scratch(home, backup_id, checked):
            if self.manifests()[backup_id]['kind'] == 'undo':
                raise OSError('injected scratch restore failure')
            return restore(home, backup_id, checked)

        with patch.object(operations, '_restore', side_effect=fail_scratch):
            with self.assertRaisesRegex(ValueError, '已经自动恢复原样'):
                operations.undo(result['id'], home=self.home)
        self.assertEqual(self.fixture.fingerprint(), before)
        self.assertEqual(set(self.manifests()), {self.organize, result['backup_id']})

    def test_first_change_prunes_legacy_operations_and_scratch_only(self):
        manifest_path = self.root / self.organize / 'manifest.json'
        manifest = json.loads(manifest_path.read_text())
        manifest.pop('kind')
        manifest_path.write_text(json.dumps(manifest))
        results = []
        with patch.object(operations, '_prune_backups'):
            for _ in range(12):
                result = self.change()
                path = self.root / result['backup_id'] / 'manifest.json'
                value = json.loads(path.read_text())
                value.pop('kind')
                path.write_text(json.dumps(value))
                results.append(result)
        scratch = self.legacy('20000101T000000000001', ['.skill-pilot/registry.json'])
        orphan = self.legacy('20000101T000000000002', ['.skill-pilot/store', '.skill-pilot/logs'])
        absorbed = self.root / 'absorbed-20000101T000000000000'
        absorbed.mkdir()
        (absorbed / 'original.txt').write_text('keep the original')
        incomplete = self.root / '20000101T000000000003'
        incomplete.mkdir()
        (incomplete / 'files.tar').write_text('no manifest')
        named = self.legacy('unmanaged-folder', ['.skill-pilot/store', '.skill-pilot/logs'])
        untouched = {p: store.physical_state(p) for p in (absorbed, incomplete, named)}
        current = self.change()
        self.assertEqual(set(self.manifests()), {self.organize, 'unmanaged-folder', current['backup_id'],
                                                *(r['backup_id'] for r in results[-9:])})
        self.assertFalse(scratch.exists())
        self.assertFalse(orphan.exists())
        self.assertEqual({p: store.physical_state(p) for p in untouched}, untouched)
        self.assertEqual([m['backup_id'] for m in store.backups(self.home)], [self.organize])

    def test_successful_rollback_discards_failed_operation_backup(self):
        before, backups = self.fixture.fingerprint(), self.manifests()
        with patch.object(operations, '_validate', side_effect=OSError('injected verification failure')):
            with self.assertRaisesRegex(ValueError, '已经自动恢复原样'):
                self.change()
        self.assertEqual(self.fixture.fingerprint(), before)
        self.assertEqual(self.manifests(), backups)
        self.assertEqual(operations.history(self.home), [])

    def test_batch_expires_as_one_group_after_ten_later_operations(self):
        run = operations._run
        with patch.object(operations, '_run', side_effect=lambda *a, **kw: run(*a, **kw, batch='older batch')):
            batch = [self.change() for _ in range(12)]
        for _ in range(9):
            self.change()
        self.assertTrue(all((self.root / r['backup_id']).is_dir() for r in batch))
        self.change()
        self.assertTrue(all(not (self.root / r['backup_id']).exists() for r in batch))
        self.assertEqual(len(self.manifests()), 11)

    def test_failed_rollback_backup_stays_after_fifteen_more_changes(self):
        home, registry, agents = operations.load(self.home)

        def fail(current, checked):
            raise OSError('injected operation failure')

        with patch.object(operations, '_restore', side_effect=OSError('injected rollback failure')):
            with self.assertRaises(operations.RollbackError):
                operations._run(home, registry, agents, operations.revision(home, agents), '失败测试', fail)
        retained = next(m for m in self.manifests().values() if m.get('preserve'))
        fingerprint = store.physical_state(self.root / retained['backup_id'])
        for _ in range(15):
            self.change()
        self.assertEqual(store.physical_state(self.root / retained['backup_id']), fingerprint)
        self.assertEqual(len(self.manifests()), 12)

    def test_cleanup_error_logs_warning_without_undoing_success(self):
        orphan = self.legacy('20000101T000000000001', ['.skill-pilot/logs'])
        with patch.object(operations, 'remove', side_effect=PermissionError('injected cleanup failure')), \
                self.assertLogs('skill_pilot.operations', level='WARNING') as warnings:
            result = self.change()
        self.assertIn('旧备份没能清理', warnings.output[0])
        self.assertTrue(orphan.exists())
        self.assertEqual(operations.history(self.home)[0]['id'], result['id'])
        self.assertIn('claude', operations.load(self.home)[1]['skills']['other']['assigned_agents'])
        self.change()
        self.assertFalse(orphan.exists())

    def test_deletion_guard_rejects_backup_pointing_outside_home(self):
        outside = self.home.parent / (self.home.name + ' outside')
        outside.mkdir()
        self.addCleanup(shutil.rmtree, outside)
        (outside / 'keep').write_text('do not delete')
        link = self.root / '20000101T000000000001'
        link.symlink_to(outside, target_is_directory=True)
        before = store.physical_state(outside)
        with self.assertLogs('skill_pilot.operations', level='WARNING'):
            operations._discard_backup(link, lambda p: store.guard(p, self.home))
        self.assertEqual(store.physical_state(outside), before)
        self.assertTrue(link.is_symlink())

    def test_damaged_manifests_do_not_block_other_cleanup(self):
        iterdir = type(self.root).iterdir
        for index, content in enumerate(('{"paths":', '{}',
                '{"kind":"future-kind","paths":[".skill-pilot/logs"]}',
                '{"kind":"operation","paths":".skill-pilot/logs"}',
                '{"kind":null,"paths":[".skill-pilot/logs"]}',
                '{"kind":"","paths":[".skill-pilot/logs"]}',
                '{"kind":false,"paths":[".skill-pilot/logs"]}',
                '{"kind":0,"paths":[".skill-pilot/logs"]}',
                '{"kind":[],"paths":[".skill-pilot/logs"]}',
                '{"kind":{},"paths":[".skill-pilot/logs"]}')):
            with self.subTest(manifest=content):
                damaged = self.legacy(f'20000101T{index * 2 + 1:012}', ['.skill-pilot/logs'])
                (damaged / 'manifest.json').write_text(content)
                expired = self.legacy(f'20000101T{index * 2 + 2:012}', ['.skill-pilot/logs'])
                before = store.physical_state(damaged)

                def damaged_first(path):
                    entries = iterdir(path)
                    return iter(sorted(entries, key=lambda p: p != damaged)) if path == self.root else entries

                with patch.object(type(self.root), 'iterdir', damaged_first), \
                        self.assertLogs('skill_pilot.operations', level='WARNING') as warnings:
                    result = self.change()
                self.assertEqual(store.physical_state(damaged), before)
                self.assertFalse(expired.exists())
                self.assertTrue(any(damaged.name in warning for warning in warnings.output))
                self.assertEqual(operations.history(self.home)[0]['id'], result['id'])
                self.assertEqual('claude' in operations.load(self.home)[1]['skills']['other']['assigned_agents'],
                                 index % 2 == 0)
                self.assertTrue((self.root / result['backup_id'] / 'files.tar').is_file())

    def test_cli_lists_only_organize_and_readonly_commands_never_prune(self):
        self.change()
        self.legacy('20000101T000000000001', ['.skill-pilot/logs'])
        before = store.physical_state(self.home)
        for command in [('backups', '--json'), ('backups',), ('log', '--json'), ('status', '--json')]:
            result = self.command(*command, read_only=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            if command == ('backups', '--json'):
                self.assertEqual([m['backup_id'] for m in json.loads(result.stdout)], [self.organize])
            elif command == ('backups',):
                self.assertEqual(result.stdout.strip(), self.organize + '：整理前的备份')
        self.assertEqual(store.physical_state(self.home), before)
        denied = self.command('undo', operations.history(self.home)[0]['id'], read_only=True)
        self.assertNotEqual(denied.returncode, 0)
        self.assertIn('只读', denied.stderr + denied.stdout)
        self.assertEqual(store.physical_state(self.home), before)

    def _run_interrupted_copy_child(self, home, project_name, entry_rel, revision, stage):
        script = f"""
import os
from pathlib import Path
from skill_pilot import operations, projects

stage = {stage!r}
if stage == 'before_move':
    projects._transfer_copy = lambda *a, **kw: os._exit(99)
elif stage == 'before_link':
    projects._change_link = lambda *a, **kw: os._exit(99)
elif stage == 'before_log':
    orig = operations.write_json
    def hook(path, value, checked):
        if Path(path).parent.name == 'logs':
            os._exit(99)
        return orig(path, value, checked)
    operations.write_json = hook

projects.resolve_copy(
    Path({str(home)!r}),
    {project_name!r},
    {entry_rel!r},
    choice='store',
    confirmed=True,
    expected={revision!r},
)
"""
        env = {
            **os.environ,
            'HOME': str(home),
            'SKILL_PILOT_HOME': str(home),
            'SKILL_PILOT_READ_ONLY': '0',
            'PYTHONDONTWRITEBYTECODE': '1',
        }
        return subprocess.run(
            [sys.executable, '-c', script],
            cwd=store.PROJECT,
            env=env,
            capture_output=True,
            text=True,
            timeout=20,
        )

    def test_interrupted_project_copy_recovers_original_and_retries_cleanly(self):
        for stage in ('before_move', 'before_link', 'before_log'):
            with self.subTest(stage=stage):
                fixture = test_operations.OperationsTests()
                fixture.setUp()
                self.addCleanup(fixture.doCleanups)
                home = fixture.home
                with patch.dict(os.environ, {'HOME': str(home), 'SKILL_PILOT_HOME': str(home), 'SKILL_PILOT_READ_ONLY': '0'}):
                    temporary = Path(tempfile.gettempdir()).resolve()
                    self.assertTrue(home.is_relative_to(temporary) and home != temporary)
                    self.assertEqual(Path(os.environ['HOME']).resolve(), home)
                    self.assertEqual(store.target_home(), home)

                    project = home / f'项目 中断-{stage}'
                    project.mkdir()
                    projects.manage('add', home, path=str(project), name='中断测试项目', confirmed=True)
                    entry = project / '.agents/skills/grilling'
                    entry.mkdir(parents=True)
                    skill_text = f'---\nname: grilling\ndescription: 示例技能\n---\n项目唯一原件-{stage}\n'
                    (entry / 'SKILL.md').write_text(skill_text, encoding='utf-8')
                    script_file = entry / 'tool.sh'
                    script_file.write_text('#!/bin/sh\necho keep\n', encoding='utf-8')
                    if os.name != 'nt':
                        script_file.chmod(0o755)
                    note_file = entry / 'note.txt'
                    note_file.write_text('不可丢失原件\n', encoding='utf-8')
                    if os.name != 'nt':
                        note_file.chmod(0o600)
                    original_state = store.physical_state(entry)

                    review = projects.resolve_copy(home, '中断测试项目', '.agents/skills/grilling', choice='store')
                    self.assertEqual(review['state'], 'different')
                    proc = self._run_interrupted_copy_child(
                        home, '中断测试项目', '.agents/skills/grilling', review['revision'], stage
                    )
                    self.assertEqual(proc.returncode, 99, proc.stderr)
                    # 旧版不认识「进行中」，只认保留标记；没做完就退回旧版，也不能把这份备份清掉。
                    pending = [m for m in (json.loads(p.read_text()) for p in (home / '.skill-pilot/backups').glob('*/manifest.json'))
                               if m.get('in_progress')]
                    self.assertEqual([m.get('preserve') for m in pending], [True])

                    # 中断后做一次无关技能分配，不能清掉唯一原件，并先对账恢复原件
                    unrelated = fixture.assign('other', 'claude', True)
                    self.assertIn('claude', operations.load(home)[1]['skills']['other']['assigned_agents'])
                    self.assertFalse(entry.is_symlink())
                    self.assertTrue(entry.is_dir())
                    self.assertEqual(store.physical_state(entry), original_state)
                    self.assertEqual((entry / 'SKILL.md').read_text(encoding='utf-8'), skill_text)
                    self.assertEqual((entry / 'note.txt').read_text(encoding='utf-8'), '不可丢失原件\n')
                    self.assertFalse((project / '.claude/skills/grilling').exists())

                    # 重试切换为库版本不会重复移动，且撤销仍能逐字节找回原件
                    retry_review = projects.resolve_copy(home, '中断测试项目', '.agents/skills/grilling', choice='store')
                    self.assertEqual(retry_review['state'], 'different')
                    applied = projects.resolve_copy(
                        home, '中断测试项目', '.agents/skills/grilling',
                        choice='store', confirmed=True, expected=retry_review['revision'],
                    )
                    self.assertTrue(entry.is_symlink())
                    copy_holders = [
                        p for p in (home / '.skill-pilot/backups').glob('*/project_copies')
                        if any(f.is_file() for f in p.rglob('*'))
                    ]
                    self.assertEqual(len(copy_holders), 1)
                    operations.undo(applied['id'], home=home)
                    self.assertFalse(entry.is_symlink())
                    self.assertEqual(store.physical_state(entry), original_state)
                    self.assertIn('claude', operations.load(home)[1]['skills']['other']['assigned_agents'])
                    self.assertTrue(unrelated['id'])
                    finished = json.loads((home / '.skill-pilot/backups' / unrelated['backup_id'] / 'manifest.json').read_text())
                    self.assertFalse({'in_progress', 'preserve'} & set(finished))

    def _run_cross_disk_child(self, home, project, body, stop=0):
        """假装项目和备份在两块盘上跑 body；做完第 stop 个改名或删除就强退，0 表示不强退。"""
        script = f"""
import errno, os
from pathlib import Path
from skill_pilot import operations, projects
home, project, stop, seen = Path({str(home)!r}), Path({str(project)!r}), {stop}, 0
rename, unlink = Path.rename, projects._unlink
def step():
    global seen
    seen += 1
    if seen == stop:
        os._exit(99)
def cross_disk(source, destination):
    source, destination = Path(source), Path(destination)
    if (source.is_relative_to(project) and 'project_copies' in destination.parts or
            destination.is_relative_to(project) and 'project_copies' in source.parts):
        raise OSError(errno.EXDEV, 'cross-disk')
    result = rename(source, destination)
    step()
    return result
def counted_unlink(path):
    unlink(path)
    step()
Path.rename, projects._unlink = cross_disk, counted_unlink
{body}
"""
        env = {**os.environ, 'HOME': str(home), 'SKILL_PILOT_HOME': str(home), 'SKILL_PILOT_READ_ONLY': '0',
               'PYTHONDONTWRITEBYTECODE': '1'}
        return subprocess.run([sys.executable, '-c', script], cwd=store.PROJECT, env=env,
                              capture_output=True, text=True, timeout=20)

    def test_cross_disk_copy_survives_a_forced_quit_at_every_step(self):
        # 跨盘要先复制再删。放进备份、或从备份放回时断在任何一步，重开后原件都要完整地回到项目里。
        recover = 'operations.reconcile_interrupted(home)'
        for interrupted in ('放进备份', '从备份放回'):
            for stop in range(1, 40):
                with self.subTest(interrupted=interrupted, stop=stop):
                    fixture = test_operations.OperationsTests()
                    fixture.setUp()
                    self.addCleanup(fixture.doCleanups)
                    home = fixture.home
                    with patch.dict(os.environ, {'HOME': str(home), 'SKILL_PILOT_HOME': str(home), 'SKILL_PILOT_READ_ONLY': '0'}):
                        project = home / '跨盘 项目'
                        project.mkdir()
                        projects.manage('add', home, path=str(project), name='跨盘项目', confirmed=True)
                        entry = project / '.agents/skills/grilling'
                        entry.mkdir(parents=True)
                        (entry / 'SKILL.md').write_text('---\nname: grilling\ndescription: 示例\n---\n唯一原件\n', encoding='utf-8')
                        (entry / 'note.txt').write_text('不可丢失\n', encoding='utf-8')
                        original = store.physical_state(entry)
                        review = projects.resolve_copy(home, '跨盘项目', '.agents/skills/grilling', choice='store')
                        apply = (f"projects.resolve_copy(home, '跨盘项目', '.agents/skills/grilling', choice='store', "
                                 f"confirmed=True, expected={review['revision']!r})")
                        if interrupted == '放进备份':
                            first = self._run_cross_disk_child(home, project, apply, stop)
                        else:
                            quit_before_link = 'projects._change_link = lambda *a, **kw: os._exit(98)\n' + apply
                            self.assertEqual(self._run_cross_disk_child(home, project, quit_before_link).returncode, 98)
                            self.assertFalse(entry.exists())
                            first = self._run_cross_disk_child(home, project, recover, stop)
                        if first.returncode == 0:
                            break
                        self.assertEqual(first.returncode, 99, first.stderr)
                        again = self._run_cross_disk_child(home, project, recover)
                        self.assertEqual(again.returncode, 0, again.stderr)
                        self.assertTrue(entry.is_dir() and not entry.is_symlink())
                        self.assertEqual(store.physical_state(entry), original)
                        if stop == 1:  # 新的一份刚放好、旧的还没挪走：两边一样，多出来的那份要收掉
                            kept = [f for f in (home / '.skill-pilot/backups').glob('*/project_copies/**/*') if f.is_file()]
                            self.assertEqual(kept, [])
            else:
                self.fail('没有跑到正常结束的那一次')
            self.assertGreaterEqual(stop, 4)  # 两次改名加两份文件的删除，每一步都断过

    def test_blocked_interrupted_recovery_and_unknown_operation_backup_never_pruned(self):
        with patch.dict(os.environ, {'HOME': str(self.home), 'SKILL_PILOT_HOME': str(self.home), 'SKILL_PILOT_READ_ONLY': '0'}):
            temporary = Path(tempfile.gettempdir()).resolve()
            self.assertTrue(self.home.is_relative_to(temporary) and self.home != temporary)
            self.assertEqual(Path(os.environ['HOME']).resolve(), self.home)
            self.assertEqual(store.target_home(), self.home)

            project = self.home / '项目 阻断恢复'
            project.mkdir()
            projects.manage('add', self.home, path=str(project), name='阻断恢复项目', confirmed=True)
            entry = project / '.agents/skills/grilling'
            entry.mkdir(parents=True)
            (entry / 'SKILL.md').write_text('---\nname: grilling\ndescription: 示例技能\n---\n阻断恢复唯一原件\n', encoding='utf-8')
            (entry / 'extra.bin').write_bytes(b'\x00\x01\x02unique-original')
            original_state = store.physical_state(entry)

            review = projects.resolve_copy(self.home, '阻断恢复项目', '.agents/skills/grilling', choice='store')
            proc = self._run_interrupted_copy_child(
                self.home, '阻断恢复项目', '.agents/skills/grilling', review['revision'], 'before_link'
            )
            self.assertEqual(proc.returncode, 99, proc.stderr)
            self.assertFalse(entry.exists())

            # 原位置出现冲突文件，使自动回滚无法覆盖回原位
            entry.mkdir(parents=True)
            (entry / 'SKILL.md').write_text('---\nname: grilling\ndescription: 示例技能\n---\n新放进去的冲突文件\n', encoding='utf-8')
            blocking_state = store.physical_state(entry)

            # 另造一个无日志的现代未知事务目录，同样不得被清理
            unknown = self.root / '20260101T000000000099'
            unknown.mkdir()
            (unknown / 'manifest.json').write_text(json.dumps({
                'backup_id': unknown.name,
                'kind': 'operation',
                'home': str(self.home),
                'paths': ['.skill-pilot/logs'],
                'existing': [],
            }), encoding='utf-8')
            with tarfile.open(unknown / 'files.tar', 'w'):
                pass

            # 连续执行 12 次无关操作触发清理，原件备份与未知事务必须原样留存
            for _ in range(12):
                self.change()

            self.assertEqual(store.physical_state(entry), blocking_state)
            self.assertTrue(unknown.is_dir())
            saved_copies = list(self.root.glob('*/project_copies/*/.agents/skills/grilling'))
            self.assertEqual(len(saved_copies), 1)
            self.assertEqual(store.physical_state(saved_copies[0]), original_state)
            self.assertEqual((saved_copies[0] / 'extra.bin').read_bytes(), b'\x00\x01\x02unique-original')

    def test_interrupted_project_copy_recovery_preserves_later_manual_edits_and_backup(self):
        for stage in ('before_move', 'before_link', 'before_log'):
            with self.subTest(stage=stage):
                fixture = test_operations.OperationsTests()
                fixture.setUp()
                self.addCleanup(fixture.doCleanups)
                home = fixture.home
                with patch.dict(os.environ, {'HOME': str(home), 'SKILL_PILOT_HOME': str(home), 'SKILL_PILOT_READ_ONLY': '0'}):
                    temporary = Path(tempfile.gettempdir()).resolve()
                    self.assertTrue(home.is_relative_to(temporary) and home != temporary)
                    self.assertEqual(Path(os.environ['HOME']).resolve(), home)
                    self.assertEqual(store.target_home(), home)

                    project_a = home / f'项目 甲-{stage}'
                    project_a.mkdir()
                    project_a_row = projects.manage('add', home, path=str(project_a), name='项目甲', confirmed=True)['project']

                    project_b = home / f'项目 乙-{stage}'
                    project_b.mkdir()
                    project_b_row = projects.manage('add', home, path=str(project_b), name='项目乙', confirmed=True)['project']
                    operations.apply_assign(
                        [{'skill': 'grill-me', 'project': project_b_row['id'], 'enabled': True}],
                        confirmed=True,
                        home=home,
                    )

                    entry = project_a / '.agents/skills/grilling'
                    entry.mkdir(parents=True)
                    skill_text = f'---\nname: grilling\ndescription: 示例技能\n---\n项目唯一原件-{stage}\n'
                    (entry / 'SKILL.md').write_text(skill_text, encoding='utf-8')
                    script_file = entry / 'tool.sh'
                    script_file.write_text('#!/bin/sh\necho keep\n', encoding='utf-8')
                    note_file = entry / 'note.txt'
                    note_file.write_text('不可丢失原件\n', encoding='utf-8')
                    if os.name != 'nt':
                        script_file.chmod(0o755)
                        note_file.chmod(0o600)
                    original_state = store.physical_state(entry)

                    before_backups = {p.name for p in (home / '.skill-pilot/backups').iterdir()}
                    review = projects.resolve_copy(home, '项目甲', '.agents/skills/grilling', choice='store')
                    proc = self._run_interrupted_copy_child(
                        home, '项目甲', '.agents/skills/grilling', review['revision'], stage
                    )
                    self.assertEqual(proc.returncode, 99, proc.stderr)
                    created_backups = {p.name for p in (home / '.skill-pilot/backups').iterdir()} - before_backups
                    self.assertEqual(len(created_backups), 1)
                    interrupted_id = next(iter(created_backups))
                    interrupted_dir = home / '.skill-pilot/backups' / interrupted_id

                    # 中断之后、下次写入之前，人手改动 5 类内容
                    other_store = home / '.skill-pilot/store/other'
                    other_note = other_store / '我的笔记.md'
                    other_note.write_text('中断后手写的笔记\n', encoding='utf-8')
                    other_doc = other_store / 'SKILL.md'
                    other_doc.write_text(other_doc.read_text(encoding='utf-8') + '\n中断后手改别的技能正文\n', encoding='utf-8')

                    same_store = home / '.skill-pilot/store/grilling'
                    same_doc = same_store / 'SKILL.md'
                    same_doc.write_text(same_doc.read_text(encoding='utf-8') + '\n中断后手改同技能正文\n', encoding='utf-8')
                    same_note = same_store / '同技能手写.md'
                    same_note.write_text('同技能新增手写笔记\n', encoding='utf-8')

                    agent_added = home / '.claude/skills/自己放的'
                    agent_added.mkdir(parents=True, exist_ok=True)
                    (agent_added / 'SKILL.md').write_text('---\nname: mine\ndescription: 自己放的技能\n---\n手动放进目录\n', encoding='utf-8')

                    config_path = home / '.codex/config.toml'
                    config_bytes = config_path.read_bytes() + b'\n# manual edit after crash\n'
                    config_path.write_bytes(config_bytes)

                    project_b_note = project_b / '新增说明.txt'
                    project_b_note.write_text('另一个项目里手写的文件\n', encoding='utf-8')
                    project_b_copy = project_b / '.agents/skills/other'
                    project_b_copy.mkdir(parents=True)
                    (project_b_copy / 'SKILL.md').write_text('---\nname: other\ndescription: 乙项目独立副本\n---\n乙项目内容\n', encoding='utf-8')

                    other_store_state = store.physical_state(other_store)
                    same_store_state = store.physical_state(same_store)
                    agent_added_state = store.physical_state(agent_added)
                    project_b_state = store.physical_state(project_b)

                    # 只点预览、不确认时，不得修改磁盘上的任何文件，也不得触发恢复
                    before_preview_a = store.physical_state(project_a)
                    before_preview_projects = store.physical_state(home / projects.FILE)
                    before_preview_backup = store.physical_state(interrupted_dir)
                    projects.resolve_copy(home, '项目乙', '.agents/skills/other', choice='store', confirmed=False)
                    projects.resolve_copy(home, '项目乙', '.agents/skills/other', choice='keep')
                    self.assertEqual(store.physical_state(project_a), before_preview_a)
                    self.assertEqual(store.physical_state(home / projects.FILE), before_preview_projects)
                    self.assertEqual(store.physical_state(interrupted_dir), before_preview_backup)
                    self.assertTrue(json.loads((interrupted_dir / 'manifest.json').read_text())['in_progress'])

                    # 连续执行 12 次无关操作：只把那次挪走的项目原件放回，所有人手改动和中断备份均须保留
                    for step in range(12):
                        fixture.assign('other', 'antigravity', step % 2 == 0)

                    self.assertFalse(entry.is_symlink())
                    self.assertTrue(entry.is_dir())
                    self.assertEqual(store.physical_state(entry), original_state)
                    self.assertFalse((project_a / '.claude/skills/grilling').exists())

                    self.assertEqual(store.physical_state(other_store), other_store_state)
                    self.assertEqual(store.physical_state(same_store), same_store_state)
                    self.assertEqual(store.physical_state(agent_added), agent_added_state)
                    self.assertEqual(config_path.read_bytes(), config_bytes)
                    self.assertEqual(store.physical_state(project_b), project_b_state)
                    self.assertTrue((project_b / '.agents/skills/grill-me').is_symlink())

                    rows_by_id = {row['id']: row for row in projects.load(home)}
                    self.assertNotIn('grilling', rows_by_id[project_a_row['id']]['assigned_skills'])
                    self.assertNotIn('grilling', rows_by_id[project_a_row['id']]['entries'])
                    self.assertIn('grill-me', rows_by_id[project_b_row['id']]['assigned_skills'])

                    self.assertTrue(interrupted_dir.is_dir())
                    manifest = json.loads((interrupted_dir / 'manifest.json').read_text())
                    self.assertTrue(manifest.get('preserve'))
                    self.assertFalse(manifest.get('in_progress'))

    def test_interrupted_assign_and_update_do_not_rollback_and_preserve_backup(self):
        for kind in ('assign', 'update_local'):
            with self.subTest(kind=kind):
                fixture = test_operations.OperationsTests()
                fixture.setUp()
                self.addCleanup(fixture.doCleanups)
                home = fixture.home
                with patch.dict(os.environ, {'HOME': str(home), 'SKILL_PILOT_HOME': str(home), 'SKILL_PILOT_READ_ONLY': '0'}):
                    temporary = Path(tempfile.gettempdir()).resolve()
                    self.assertTrue(home.is_relative_to(temporary) and home != temporary)
                    self.assertEqual(Path(os.environ['HOME']).resolve(), home)
                    self.assertEqual(store.target_home(), home)

                    if kind == 'update_local':
                        reg_path = home / '.skill-pilot/registry.json'
                        reg = json.loads(reg_path.read_text(encoding='utf-8'))
                        reg['skills']['grilling']['source'] = {'source': '自制'}
                        reg_path.write_text(json.dumps(reg, ensure_ascii=False), encoding='utf-8')
                        incoming = home / 'incoming-update/grilling'
                        incoming.mkdir(parents=True)
                        (incoming / 'SKILL.md').write_text('---\nname: grilling\ndescription: 示例技能\n---\n本地更新版正文\n', encoding='utf-8')
                        action_code = f"operations.update_local('grilling', Path({str(incoming)!r}), home=Path({str(home)!r}), confirmed=True)"
                    else:
                        action_code = f"operations.apply_assign([{{'skill': 'grilling', 'agent': 'claude', 'enabled': True}}], home=Path({str(home)!r}))"

                    before_backups = {p.name for p in (home / '.skill-pilot/backups').iterdir()}
                    script = f"""
import os
from pathlib import Path
from skill_pilot import operations

orig = operations.write_json
def hook(path, value, checked):
    if Path(path).parent.name == 'logs':
        os._exit(99)
    return orig(path, value, checked)
operations.write_json = hook
{action_code}
"""
                    proc = subprocess.run(
                        [sys.executable, '-c', script],
                        cwd=store.PROJECT,
                        env={
                            **os.environ,
                            'HOME': str(home),
                            'SKILL_PILOT_HOME': str(home),
                            'SKILL_PILOT_READ_ONLY': '0',
                            'PYTHONDONTWRITEBYTECODE': '1',
                        },
                        capture_output=True,
                        text=True,
                        timeout=20,
                    )
                    self.assertEqual(proc.returncode, 99, proc.stderr)
                    created_backups = {p.name for p in (home / '.skill-pilot/backups').iterdir()} - before_backups
                    self.assertEqual(len(created_backups), 1)
                    interrupted_dir = home / '.skill-pilot/backups' / next(iter(created_backups))

                    # 中断后手改技能库、Agent 目录和配置文件
                    other_note = home / '.skill-pilot/store/other/我的笔记.md'
                    other_note.write_text('普通操作中断后手写\n', encoding='utf-8')
                    same_note = home / '.skill-pilot/store/grilling/手写补充.md'
                    same_note.write_text('同技能手写补充\n', encoding='utf-8')
                    agent_added = home / '.claude/skills/自己放的'
                    agent_added.mkdir(parents=True, exist_ok=True)
                    (agent_added / 'SKILL.md').write_text('---\nname: mine\ndescription: 自己放的\n---\n', encoding='utf-8')
                    config_path = home / '.codex/config.toml'
                    config_bytes = config_path.read_bytes() + b'\n# keep after interrupted op\n'
                    config_path.write_bytes(config_bytes)

                    grilling_state_after_crash = store.physical_state(home / '.skill-pilot/store/grilling')

                    for step in range(12):
                        fixture.assign('other', 'antigravity', step % 2 == 0)

                    # 普通操作中断后不自动回退、不冲掉手改内容、中断备份永久保留
                    self.assertEqual(store.physical_state(home / '.skill-pilot/store/grilling'), grilling_state_after_crash)
                    if kind == 'assign':
                        self.assertTrue((home / '.claude/skills/grilling').is_symlink())
                    else:
                        self.assertIn('本地更新版正文', (home / '.skill-pilot/store/grilling/SKILL.md').read_text(encoding='utf-8'))
                    self.assertEqual(other_note.read_text(encoding='utf-8'), '普通操作中断后手写\n')
                    self.assertEqual(same_note.read_text(encoding='utf-8'), '同技能手写补充\n')
                    self.assertTrue((agent_added / 'SKILL.md').is_file())
                    self.assertEqual(config_path.read_bytes(), config_bytes)
                    self.assertTrue(interrupted_dir.is_dir())
                    manifest = json.loads((interrupted_dir / 'manifest.json').read_text())
                    self.assertTrue(manifest.get('preserve'))
                    self.assertFalse(manifest.get('in_progress'))

    def test_ambiguous_interrupted_project_change_is_untouched_and_preserved(self):
        with patch.dict(os.environ, {'HOME': str(self.home), 'SKILL_PILOT_HOME': str(self.home), 'SKILL_PILOT_READ_ONLY': '0'}):
            temporary = Path(tempfile.gettempdir()).resolve()
            self.assertTrue(self.home.is_relative_to(temporary) and self.home != temporary)
            self.assertEqual(Path(os.environ['HOME']).resolve(), self.home)
            self.assertEqual(store.target_home(), self.home)

            project = self.home / '项目 歧义恢复'
            project.mkdir()
            project_row = projects.manage('add', self.home, path=str(project), name='歧义项目', confirmed=True)['project']
            entry = project / '.agents/skills/grilling'
            entry.mkdir(parents=True)
            (entry / 'SKILL.md').write_text('---\nname: grilling\ndescription: 示例技能\n---\n原件不可丢\n', encoding='utf-8')
            original_state = store.physical_state(entry)

            before_backups = {p.name for p in self.root.iterdir()}
            review = projects.resolve_copy(self.home, '歧义项目', '.agents/skills/grilling', choice='store')
            proc = self._run_interrupted_copy_child(
                self.home, '歧义项目', '.agents/skills/grilling', review['revision'], 'before_log'
            )
            self.assertEqual(proc.returncode, 99, proc.stderr)
            interrupted_dir = self.root / next(iter({p.name for p in self.root.iterdir()} - before_backups))

            # 中断后用户把项目入口软链替换成了自己的真实文件夹（分不清是谁改的，不能覆盖）
            entry.unlink()
            entry.mkdir()
            (entry / 'SKILL.md').write_text('---\nname: grilling\ndescription: 示例技能\n---\n用户自己新建的版本\n', encoding='utf-8')
            user_state = store.physical_state(entry)

            for _ in range(12):
                self.change()

            self.assertEqual(store.physical_state(entry), user_state)
            self.assertTrue(interrupted_dir.is_dir())
            manifest = json.loads((interrupted_dir / 'manifest.json').read_text())
            self.assertTrue(manifest.get('preserve'))
            saved_copy = interrupted_dir / 'project_copies' / project_row['id'] / '.agents/skills/grilling'
            self.assertEqual(store.physical_state(saved_copy), original_state)

    def test_unwritable_recovery_marker_does_not_loop_and_next_change_still_succeeds(self):
        with patch.dict(os.environ, {'HOME': str(self.home), 'SKILL_PILOT_HOME': str(self.home), 'SKILL_PILOT_READ_ONLY': '0'}):
            temporary = Path(tempfile.gettempdir()).resolve()
            self.assertTrue(self.home.is_relative_to(temporary) and self.home != temporary)
            self.assertEqual(store.target_home(), self.home)

            project = self.home / '项目 标记写不进'
            project.mkdir()
            projects.manage('add', self.home, path=str(project), name='标记项目', confirmed=True)
            entry = project / '.agents/skills/grilling'
            entry.mkdir(parents=True)
            (entry / 'SKILL.md').write_text('---\nname: grilling\ndescription: 示例技能\n---\n原件不可丢\n', encoding='utf-8')
            original_state = store.physical_state(entry)

            before_backups = {p.name for p in self.root.iterdir()}
            review = projects.resolve_copy(self.home, '标记项目', '.agents/skills/grilling', choice='store')
            proc = self._run_interrupted_copy_child(
                self.home, '标记项目', '.agents/skills/grilling', review['revision'], 'before_link'
            )
            self.assertEqual(proc.returncode, 99, proc.stderr)
            interrupted_dir = self.root / next(iter({p.name for p in self.root.iterdir()} - before_backups))
            note = self.home / '.skill-pilot/store/other/中断后手写.md'
            note.write_text('不能丢\n', encoding='utf-8')

            # 磁盘满或没有权限时，中断备份的保留标记写不进去；对账只能重来一次，不能原地打转
            write, reconcile, calls = operations.write_json_atomic, operations.reconcile_interrupted, []

            def refuse_marker(path, value, checked):
                if Path(path).parent == interrupted_dir:
                    raise OSError(errno.ENOSPC, 'No space left on device')
                return write(path, value, checked)

            def counted(home=None):
                calls.append(home)
                if len(calls) > 3:
                    raise AssertionError('对账一直重来')
                return reconcile(home)

            with patch.object(operations, 'write_json_atomic', refuse_marker), \
                    patch.object(operations, 'reconcile_interrupted', counted):
                self.change()

            self.assertEqual(len(calls), 1)
            self.assertIn('claude', operations.load(self.home)[1]['skills']['other']['assigned_agents'])
            self.assertEqual(store.physical_state(entry), original_state)
            self.assertEqual(note.read_text(encoding='utf-8'), '不能丢\n')
            self.assertTrue(json.loads((interrupted_dir / 'manifest.json').read_text()).get('in_progress'))

            # 磁盘恢复后，下一次操作补上保留标记
            self.change()
            manifest = json.loads((interrupted_dir / 'manifest.json').read_text())
            self.assertTrue(manifest.get('preserve'))
            self.assertFalse(manifest.get('in_progress'))
            self.assertEqual(note.read_text(encoding='utf-8'), '不能丢\n')


class UpdateBatchRetentionTests(unittest.TestCase):
    def test_twelve_updates_stay_together_and_undo_exactly(self):
        # 夹具目录名里已经有空格。不要把全进程的临时目录都换成同一个：
        # Windows 整理前会另建一个临时目录检查链接，用完就删，换掉之后会把夹具主目录一起删掉。
        fixture = test_update_batch.UpdateBatchTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.assertIn(' ', str(fixture.home))
        for index in range(11):
            fixture.add_skill('extra-' + str(index))
        before = fixture.fingerprint()
        review = fixture.review()
        names = [row['name'] for row in review['skills'] if row['has_update']]
        self.assertEqual(len(names), 12)
        result = test_update_batch.updates.apply(review, names, confirmed=True)
        self.assertTrue(result['complete'], result)
        self.assertEqual(len(result['operations']), 12)
        logs = {r['id']: r for r in operations.history(fixture.home)}
        self.assertEqual(len({logs[r['id']]['batch'] for r in result['operations']}), 1)
        for operation in result['operations']:
            self.assertTrue((fixture.home / '.skill-pilot/backups' / operation['backup_id']).is_dir())
        fixture.undo(result)
        self.assertEqual(fixture.fingerprint(), before)
        for operation in result['operations']:
            self.assertFalse((fixture.home / '.skill-pilot/backups' / operation['backup_id']).exists())


class ProjectCopyBatchRetentionTests(unittest.TestCase):
    def _api(self, server, route, body=None, code=200):
        headers = {
            'Origin': server.origin,
            'Content-Type': 'application/json',
            'X-Skill-Pilot-Token': server.token,
        }
        request = urllib.request.Request(
            server.origin + route,
            headers=headers,
            data=None if body is None else json.dumps(body).encode(),
        )
        try:
            response = urllib.request.urlopen(request, timeout=20)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            data = json.load(response)
            self.assertEqual(response.code, code, data)
            return data

    def _setup_batch_case(self, count):
        sandbox = tempfile.TemporaryDirectory(prefix='skill-pilot-copy-batch-')
        self.addCleanup(sandbox.cleanup)
        home = (Path(sandbox.name) / 'space home').resolve()
        home.mkdir(parents=True)
        set_up_home(self, home)
        env = patch.dict(os.environ, {
            'HOME': str(home),
            'SKILL_PILOT_HOME': str(home),
            'SKILL_PILOT_READ_ONLY': '0',
        })
        env.start()
        self.addCleanup(env.stop)
        temporary = Path(tempfile.gettempdir()).resolve()
        self.assertTrue(home.is_relative_to(temporary) and home != temporary)
        self.assertEqual(Path(os.environ['HOME']).resolve(), home)
        self.assertEqual(store.target_home(), home)

        names = [f'copy-{i:02}' for i in range(count)]
        for i, name in enumerate(names):
            folder = home / '.codex/skills' / name
            folder.mkdir(parents=True)
            (folder / 'SKILL.md').write_text(
                f'---\nname: {name}\ndescription: 示例技能 {i}\n---\n库正本-{i:02}\n',
                encoding='utf-8',
            )
        plan = store.preview(home, ['codex'])
        store.apply(plan['plan_id'], home, ['codex'])

        project = home / '项目 批量副本'
        project.mkdir()
        originals = {}
        for i, name in enumerate(names):
            entry = project / '.agents/skills' / name
            entry.mkdir(parents=True)
            skill_text = f'---\nname: {name}\ndescription: 示例技能 {i}\n---\n项目独立正文-{i:02}\n'
            note_text = f'独立原件内容-{i:02}\n'
            script_text = f'#!/bin/sh\necho copy-{i:02}\n'
            (entry / 'SKILL.md').write_text(skill_text, encoding='utf-8')
            note = entry / 'note.txt'
            note.write_text(note_text, encoding='utf-8')
            script = entry / 'run.sh'
            script.write_text(script_text, encoding='utf-8')
            if os.name != 'nt':
                script.chmod(0o755)
                note.chmod(0o600)
            (entry / 'alias.txt').symlink_to('note.txt')
            originals[name] = {
                'entry': entry,
                'rel': f'.agents/skills/{name}',
                'skill_text': skill_text,
                'note_text': note_text,
                'script_text': script_text,
                'state': store.physical_state(entry),
            }

        server = Dashboard(scan(home))
        thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .01})
        thread.start()
        def close():
            server.shutdown()
            thread.join()
            server.server_close()
        self.addCleanup(close)

        add_preview = self._api(server, '/api/projects/add/preview', {'path': str(project), 'name': '批量项目'})
        project_row = self._api(server, '/api/projects/add/apply', {
            'path': str(project),
            'name': '批量项目',
            'revision': add_preview['revision'],
            'confirmed': True,
        })['project']
        return home, project, project_row, server, names, originals

    def _assert_restored_originals(self, originals):
        for name, expected in originals.items():
            entry = expected['entry']
            self.assertFalse(entry.is_symlink(), name)
            self.assertTrue(entry.is_dir(), name)
            self.assertEqual(store.physical_state(entry), expected['state'], name)
            self.assertEqual((entry / 'SKILL.md').read_text(encoding='utf-8'), expected['skill_text'], name)
            self.assertEqual((entry / 'note.txt').read_text(encoding='utf-8'), expected['note_text'], name)
            self.assertEqual((entry / 'run.sh').read_text(encoding='utf-8'), expected['script_text'], name)
            self.assertTrue((entry / 'alias.txt').is_symlink(), name)
            self.assertEqual(os.readlink(entry / 'alias.txt'), 'note.txt', name)
            if os.name != 'nt':
                self.assertEqual((entry / 'run.sh').stat().st_mode & 0o777, 0o755, name)
                self.assertEqual((entry / 'note.txt').stat().st_mode & 0o777, 0o600, name)

    def test_ten_eleven_twelve_project_copies_batch_undo_same_and_cross_volume(self):
        original_rename = Path.rename
        for count in (10, 11, 12):
            for cross_volume in (False, True):
                with self.subTest(count=count, cross_volume=cross_volume):
                    home, project, project_row, server, names, originals = self._setup_batch_case(count)
                    before_project = store.physical_state(project)
                    previews = [
                        self._api(server, '/api/projects/copy/preview', {
                            'project': project_row['id'],
                            'entry': originals[name]['rel'],
                            'choice': 'store',
                        })
                        for name in names
                    ]
                    items = [
                        {'entry': p['entry'], 'choice': 'store', 'revision': p['revision']}
                        for p in previews
                    ]

                    def maybe_cross_volume(source, destination):
                        if (cross_volume and (
                            (source.is_relative_to(project) and 'project_copies' in destination.parts) or
                            (destination.is_relative_to(project) and 'project_copies' in source.parts)
                        )):
                            raise OSError(errno.EXDEV, '跨磁盘')
                        return original_rename(source, destination)

                    with patch.object(Path, 'rename', maybe_cross_volume):
                        result = self._api(server, '/api/projects/copy/apply', {
                            'project': project_row['id'],
                            'items': items,
                            'confirmed': True,
                        })
                        self.assertTrue(result['complete'], result)
                        self.assertTrue(result.get('batch'), result)
                        self.assertEqual(len(result['operations']), count)
                        logs = {r['id']: r for r in self._api(server, '/api/log')}
                        batches = {logs[op['id']].get('batch') for op in result['operations']}
                        self.assertEqual(batches, {result['batch']})
                        for op in result['operations']:
                            self.assertTrue((home / '.skill-pilot/backups' / op['backup_id']).is_dir())
                        for name in names:
                            self.assertTrue(originals[name]['entry'].is_symlink())
                            self.assertEqual(originals[name]['entry'].resolve(), home / '.skill-pilot/store' / name)

                        for op in reversed(result['operations']):
                            rev = self._api(server, '/api/table')['revision']
                            self._api(server, '/api/undo', {'id': op['id'], 'revision': rev, 'confirmed': True})

                    self.assertEqual(store.physical_state(project), before_project)
                    self._assert_restored_originals(originals)
                    for op in result['operations']:
                        self.assertFalse((home / '.skill-pilot/backups' / op['backup_id']).exists())

    def test_partial_batch_failure_after_eleven_copies_remains_fully_reversible(self):
        home, project, project_row, server, names, originals = self._setup_batch_case(12)
        before_project = store.physical_state(project)
        previews = [
            self._api(server, '/api/projects/copy/preview', {
                'project': project_row['id'],
                'entry': originals[name]['rel'],
                'choice': 'store',
            })
            for name in names
        ]
        items = [{'entry': p['entry'], 'choice': 'store', 'revision': p['revision']} for p in previews]

        real_make_link = projects._make_link
        def fail_twelfth(path, target, junction=False):
            if path.name == 'copy-11':
                raise OSError('injected twelfth link error')
            return real_make_link(path, target, junction)

        with patch.object(projects, '_make_link', side_effect=fail_twelfth):
            result = self._api(server, '/api/projects/copy/apply', {
                'project': project_row['id'],
                'items': items,
                'confirmed': True,
            })

        self.assertFalse(result['complete'], result)
        self.assertTrue(result.get('batch'), result)
        self.assertEqual(len(result['operations']), 11)
        self.assertTrue(any(f.get('entry') == '.agents/skills/copy-11' for f in result.get('failed', [])), result)
        logs = {r['id']: r for r in self._api(server, '/api/log')}
        self.assertEqual({logs[op['id']].get('batch') for op in result['operations']}, {result['batch']})
        for op in result['operations']:
            self.assertTrue((home / '.skill-pilot/backups' / op['backup_id']).is_dir())
        # 第 12 项失败回滚后原件未动
        self.assertFalse(originals['copy-11']['entry'].is_symlink())
        self.assertEqual(store.physical_state(originals['copy-11']['entry']), originals['copy-11']['state'])

        # 半批 11 项全部可逆，撤销后 12 份原件逐文件一致
        for op in reversed(result['operations']):
            rev = self._api(server, '/api/table')['revision']
            self._api(server, '/api/undo', {'id': op['id'], 'revision': rev, 'confirmed': True})

        self.assertEqual(store.physical_state(project), before_project)
        self._assert_restored_originals(originals)
        for op in result['operations']:
            self.assertFalse((home / '.skill-pilot/backups' / op['backup_id']).exists())
