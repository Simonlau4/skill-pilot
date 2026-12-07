"""Regression tests for core backend performance optimizations and cache safety."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from skill_pilot import diagnostics, external, normalization, operations, profiles, scan, store, sync
from tests import set_up_home


class CorePerfCacheTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='skill pilot perf ')
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name) / 'home with spaces'
        self.home.mkdir()
        set_up_home(self, self.home)
        for relative in ('.codex', '.claude', '.gemini/config', '.gemini/antigravity', '.dsh', '.cursor'):
            (self.home / relative).mkdir(parents=True, exist_ok=True)
        (self.home / '.codex/config.toml').write_bytes(b'[skills]\nconfig = []\n')

    def _make_skill(self, relative, name, body='说明内容', extra=None):
        folder = self.home / relative
        folder.mkdir(parents=True, exist_ok=True)
        (folder / 'SKILL.md').write_text(
            f'---\nname: {name}\ndescription: 示例技能 {name}\n---\n{body}\n',
            encoding='utf-8',
        )
        for rel_file, content in (extra or {}).items():
            target = folder / rel_file
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding='utf-8')
        return folder

    def test_racy_git_guard_rehashes_fresh_edits_and_caches_aged_files(self):
        sample = self.home / 'sample.txt'
        sample.write_text('aaaa', encoding='utf-8')
        st = sample.stat()

        # Within 2 seconds of mtime/ctime: must NOT cache (re-reads same-size in-place edits).
        first = scan.cached_file_digest(sample, algo='sha256')
        sample.write_text('bbbb', encoding='utf-8')
        second = scan.cached_file_digest(sample, algo='sha256')
        self.assertNotEqual(first, second)

        # Older than 2 seconds: must populate and hit cache without re-reading file.
        st2 = sample.stat()
        aged_now = max(st2.st_mtime_ns, st2.st_ctime_ns) + 10_000_000_000
        reads = {'n': 0}
        real_read_bytes = Path.read_bytes

        def counting_read_bytes(candidate):
            if os.fspath(candidate) == os.fspath(sample):
                reads['n'] += 1
            return real_read_bytes(candidate)

        with patch.object(scan.time, 'time_ns', return_value=aged_now):
            with patch.object(Path, 'read_bytes', counting_read_bytes):
                d1 = scan.cached_file_digest(sample, algo='sha256')
                d2 = scan.cached_file_digest(sample, algo='sha256')
                g1 = scan.cached_file_digest(sample, algo='git_blob')
                g2 = scan.cached_file_digest(sample, algo='git_blob')
        self.assertEqual(d1, second)
        self.assertEqual(d1, d2)
        self.assertEqual(g1, g2)
        self.assertEqual(reads['n'], 2)  # 1 for sha256, 1 for git_blob; hits did not re-read

        # Modifying the file (even if clock stays ahead) invalidates via stat signature.
        sample.write_text('cccc-longer', encoding='utf-8')
        st3 = sample.stat()
        aged_now3 = max(st3.st_mtime_ns, st3.st_ctime_ns) + 10_000_000_000
        with patch.object(scan.time, 'time_ns', return_value=aged_now3):
            d3 = scan.cached_file_digest(sample, algo='sha256')
        self.assertNotEqual(d3, d1)

    def test_content_digest_physical_state_and_normalization_parity(self):
        plain = self._make_skill('plain', 'plain', extra={'references/doc.md': 'hello\n', 'scripts/a.sh': '#!/bin/sh\n'})
        nested = self._make_skill('nested', 'nested', extra={
            'sub/SKILL.md': '---\nname: ex\ndescription: ex\n---\n',
            'references/guide.md': 'See sub/SKILL.md for details.\n',
        })
        broken_dir = self._make_skill('with-link', 'with-link')
        (broken_dir / 'dangling').symlink_to(broken_dir / 'does-not-exist')

        # Cold vs aged-warm parity for all three directories.
        for folder in (plain, nested, broken_dir):
            cd_cold = scan.content_digest(folder)
            ps_cold = store.physical_state(folder)
            ps_times = store.physical_state(folder, include_times=True)
            gt_cold = store.git_tree(folder)
            nt_cold = normalization.tree(folder)

            future_ns = (folder.stat().st_mtime_ns) + 30_000_000_000
            with patch.object(scan.time, 'time_ns', return_value=future_ns):
                self.assertEqual(scan.content_digest(folder), cd_cold)
                self.assertEqual(store.physical_state(folder), ps_cold)
                self.assertEqual(store.physical_state(folder, include_times=True), ps_times)
                self.assertEqual(store.git_tree(folder), gt_cold)
                self.assertEqual(normalization.tree(folder), nt_cold)
                # Second call hits cache
                self.assertEqual(scan.content_digest(folder), cd_cold)
                self.assertEqual(store.physical_state(folder), ps_cold)
                self.assertEqual(store.git_tree(folder), gt_cold)
                self.assertEqual(normalization.tree(folder), nt_cold)

        # Plain skill normalization.tree matches git_tree; nested SKILL.md differs because of rename.
        self.assertEqual(normalization.tree(plain), store.git_tree(plain))
        self.assertNotEqual(normalization.tree(nested), store.git_tree(nested))

        # Symlink loop still raises OSError.
        loop_dir = self._make_skill('loop', 'loop')
        (loop_dir / 'self_loop').symlink_to(loop_dir)
        with self.assertRaises(OSError):
            scan.content_digest(loop_dir)

    def test_profiles_reads_and_is_relative_to_parity(self):
        cases = [
            '.agents/skills/foo',
            '.agents/skills/sub/foo',
            '.agents/skills',
            '.agents/skills/../other',
            './.agents/skills/foo',
            '.agents/skills/foo/',
            '.agents//skills/foo',
            '/abs/.agents/skills/foo',
            '',
            '.',
            Path('.agents/skills/foo'),
            Path('.agents/skills/a/b'),
        ]
        for nested in (True, False):
            profile = {'skill_roots': ['.agents/skills', '.codex/skills'], 'nested': nested}
            for entry in cases:
                expected = any(
                    Path(entry).is_relative_to(r) and Path(entry) != Path(r) and
                    (nested or Path(entry).parent == Path(r))
                    for r in profile['skill_roots']
                )
                self.assertEqual(profiles.reads(profile, entry), expected, (nested, entry))

        # Simulated Windows case-insensitivity and backslashes.
        with patch.object(profiles, '_IS_NT', True):
            profile = {'skill_roots': ['.agents/skills'], 'nested': False}
            self.assertTrue(profiles.reads(profile, '.Agents\\Skills\\Foo'))
            self.assertFalse(profiles.reads(profile, '.Agents\\Skills\\Sub\\Foo'))
            self.assertTrue(profiles.is_relative_to('.Agents\\Skills\\Foo', '.agents/skills'))

    def test_cell_notes_isolation_and_visibility_digest_false_parity(self):
        self._make_skill('.agents/skills/skill-a', 'skill-a')
        self._make_skill('.agents/skills/skill-b', 'skill-b')
        self._make_skill('.agents/skills/nested/skill-c', 'skill-c')
        plan = store.preview(self.home)
        store.apply(plan['plan_id'], self.home)

        # Assign both skill-a and skill-b to dsh + cursor (shared .agents/skills -> auto-disables in codex).
        _, reg, agents = operations.load(self.home)
        for name in ('skill-a', 'skill-b'):
            reg['skills'][name]['assigned_agents'] = ['cursor', 'dsh']
        notes = sync.cell_notes(reg, self.home, agents)
        self.assertIn('codex', notes['skill-a'])
        self.assertEqual(notes['skill-a'], notes['skill-b'])
        # Mutating one skill's note dict must not affect another skill with identical assignments.
        notes['skill-a']['codex'] = 'mutated'
        self.assertNotEqual(notes['skill-b']['codex'], 'mutated')

        # visibility(digest=False) matches available & automatic of visibility(digest=True).
        vis_full = sync.visibility(self.home, digest=True)
        vis_fast = sync.visibility(self.home, digest=False)
        for agent_id in vis_full:
            self.assertEqual(vis_fast[agent_id]['available'], vis_full[agent_id]['available'])
            self.assertEqual(vis_fast[agent_id]['automatic'], vis_full[agent_id]['automatic'])

    def test_table_external_and_unmanaged_parity(self):
        self._make_skill('.codex/skills/managed-one', 'managed-one')
        self._make_skill('.claude/skills/managed-two', 'managed-two')
        plan = store.preview(self.home)
        store.apply(plan['plan_id'], self.home)

        # Add an unmanaged skill and an external_skills record.
        self._make_skill('.claude/skills/fresh-unmanaged', 'fresh-unmanaged')
        ext_dir = self._make_skill('.claude/skills/ext-tool', 'ext-tool')
        reg_path = self.home / '.skill-pilot/registry.json'
        reg = json.loads(reg_path.read_text(encoding='utf-8'))
        reg.setdefault('external_skills', {})['ext-tool'] = {
            'owner': 'ExternalTool', 'entries': ['.claude/skills/ext-tool'], 'released_at': '2026-11-01T00:00:00+00:00',
        }
        reg_path.write_text(json.dumps(reg, ensure_ascii=False, indent=2), encoding='utf-8')

        tbl = operations.table(self.home)
        names = {s['name'] for s in tbl['skills']}
        self.assertEqual(names, {'managed-one', 'managed-two', 'ext-tool'})
        self.assertEqual([s['name'] for s in tbl['new_skills']], ['fresh-unmanaged'])
        self.assertTrue(tbl['new_skills'][0]['digest'])
        # external.entries with digest=True still returns exact digest for preview().
        found = external.entries(self.home, ['ext-tool'], digest=True)['ext-tool']
        self.assertEqual(found[0]['digest'], scan.content_digest(ext_dir))

    def test_table_finds_nested_external_skill_when_only_non_nested_agent_onboarded(self):
        import shutil
        for d in ('.codex', '.cursor'):
            shutil.rmtree(self.home / d, ignore_errors=True)
        self._make_skill('.dsh/skills/dsh-only', 'dsh-only')
        plan = store.preview(self.home, ['dsh'])
        store.apply(plan['plan_id'], self.home, ['dsh'])

        # .agents/skills is shared with codex (nested=True), while only dsh (nested=False) is onboarded.
        self._make_skill('.agents/skills/nested/ext-nested', 'ext-nested')
        reg_path = self.home / '.skill-pilot/registry.json'
        reg = json.loads(reg_path.read_text(encoding='utf-8'))
        reg.setdefault('external_skills', {})['ext-nested'] = {
            'owner': 'ExternalTool',
            'entries': ['.agents/skills/nested/ext-nested'],
            'released_at': '2026-11-01T00:00:00+00:00',
        }
        reg_path.write_text(json.dumps(reg, ensure_ascii=False, indent=2), encoding='utf-8')

        tbl = operations.table(self.home)
        ext_row = next(s for s in tbl['skills'] if s['name'] == 'ext-nested')
        self.assertFalse(ext_row['external_missing'])
        self.assertEqual(ext_row['description'], '示例技能 ext-nested')

    def test_scan_root_empty_name_and_physical_state_not_a_directory(self):
        bad_dir = self.home / '.claude/skills/empty-name'
        bad_dir.mkdir(parents=True, exist_ok=True)
        (bad_dir / 'SKILL.md').write_text('---\nname: \ndescription: has desc\n---\nbody\n', encoding='utf-8')
        inv = scan.scan_root(self.home / '.claude/skills', recursive=True, digest=False)
        entry = next(s for s in inv['skills'] if s['directory_name'] == 'empty-name')
        self.assertEqual(entry['name'], '')
        self.assertFalse(entry['valid'])

        regular_file = self.home / 'plain-file.txt'
        regular_file.write_text('hello', encoding='utf-8')
        self.assertEqual(
            store.physical_state(regular_file / 'child'),
            store.physical_state(self.home / 'nonexistent-path'),
        )

    def test_diagnostics_recent_matches_per_field_sanitize_exactly(self):
        sp = self.home / '.skill-pilot'
        (sp / 'logs').mkdir(parents=True, exist_ok=True)
        (sp / 'settings.json').write_text(json.dumps({
            'llm': {'api_key': 'sk-secret-value-1234567890', 'base_url': 'https://secret.example.invalid/v1'}
        }), encoding='utf-8')
        (sp / 'registry.json').write_text(json.dumps({
            'schema_version': 1,
            'skills': {'alpha-skill': {}, 'alpha-skill-pro': {}},
        }), encoding='utf-8')

        raw_rows = [
            {
                'error_id': f'{i:032x}',
                'fingerprint': f'{i:020x}',
                'time': f'2026-11-15T10:{i:02d}:00+00:00',
                'source': 'backend',
                'action': '检查更新',
                'user_message': f'Error for alpha-skill-pro and alpha-skill at {self.home}/file_{i}.txt',
                'error_type': 'RuntimeError',
                'detail': f'token=sk-secret-value-1234567890 host=SECRET.EXAMPLE.INVALID\x07\nline {i}',
                'environment': {
                    'os': 'macOS', 'architecture': 'arm64', 'python_version': '3.12',
                    'install_mode': 'source', 'app_version': '2026-11-19',
                },
            }
            for i in range(10)
        ]
        (sp / 'logs/errors.jsonl').write_text('\n'.join(json.dumps(r) for r in raw_rows) + '\n', encoding='utf-8')

        actual = diagnostics.recent(self.home)
        expected = []
        for row in raw_rows[::-1]:
            clean = {k: diagnostics.sanitize(row[k], self.home)
                     for k in ('error_id', 'fingerprint', 'time', 'source', 'action', 'user_message', 'error_type', 'detail')}
            clean['environment'] = {k: diagnostics.sanitize(row['environment'][k], self.home, 160)
                                    for k in diagnostics.SNAPSHOT_FIELDS}
            expected.append(clean)
        self.assertEqual(actual, expected)

    def test_windows_bypasses_direntry_stat_and_zero_ino_cache_sig(self):
        folder = self._make_skill('win-skill', 'win-skill', extra={'references/doc.md': 'hello\n'})
        sample = folder / 'references/doc.md'
        baseline_ps = store.physical_state(folder, include_times=True)
        baseline_gt = store.git_tree(folder)
        baseline_cd = scan.content_digest(folder)
        baseline_nt = normalization.tree(folder)

        real_scandir = os.scandir

        class _NoEntryStat:
            def __init__(self, entry):
                self._entry = entry
                self.name = entry.name
                self.path = entry.path

            def is_symlink(self):
                return self._entry.is_symlink()

            def is_dir(self, *, follow_symlinks=True):
                return self._entry.is_dir(follow_symlinks=follow_symlinks)

            def is_file(self, *, follow_symlinks=True):
                return self._entry.is_file(follow_symlinks=follow_symlinks)

            def stat(self, *, follow_symlinks=True):
                raise AssertionError('DirEntry.stat() must not be used on Windows')

        class _WrappedScandir:
            def __init__(self, path):
                self._cm = real_scandir(path)

            def __enter__(self):
                self._it = self._cm.__enter__()
                return (_NoEntryStat(e) for e in self._it)

            def __exit__(self, *exc):
                return self._cm.__exit__(*exc)

        with patch.object(scan, '_IS_NT', True), patch.object(os, 'scandir', _WrappedScandir):
            self.assertEqual(store.physical_state(folder, include_times=True), baseline_ps)
            self.assertEqual(store.git_tree(folder), baseline_gt)
            self.assertEqual(scan.content_digest(folder), baseline_cd)
            self.assertEqual(normalization.tree(folder), baseline_nt)

        # On Windows, a WIN32_FIND_DATA-like stat with st_ino == 0 and stale mtime must re-stat
        # via os.stat() so cached_file_digest uses the real inode/mtime signature and shares cache
        # entries with callers passing st=None.
        real_st = os.stat(sample)
        stale_win_st = os.stat_result((
            real_st.st_mode, 0, 0, real_st.st_nlink, real_st.st_uid, real_st.st_gid,
            real_st.st_size, 1, 1, 1,
        ))
        aged_now = max(real_st.st_mtime_ns, real_st.st_ctime_ns) + 10_000_000_000
        sample_key = (os.fspath(sample), 'sha256')
        with scan._HASH_CACHE_LOCK:
            scan._HASH_CACHE.pop(sample_key, None)

        reads = {'n': 0}
        real_read_bytes = Path.read_bytes

        def counting_read_bytes(candidate):
            if os.fspath(candidate) == os.fspath(sample):
                reads['n'] += 1
            return real_read_bytes(candidate)

        with (
            patch.object(scan, '_IS_NT', True),
            patch.object(scan.time, 'time_ns', return_value=aged_now),
            patch.object(Path, 'read_bytes', counting_read_bytes),
        ):
            d_from_zero_ino = scan.cached_file_digest(sample, stale_win_st, 'sha256')
            d_from_none = scan.cached_file_digest(sample, None, 'sha256')
        self.assertEqual(d_from_zero_ino, d_from_none)
        self.assertEqual(reads['n'], 1)
        with scan._HASH_CACHE_LOCK:
            cached_sig = scan._HASH_CACHE[sample_key][0]
        self.assertEqual(cached_sig, scan._file_stat_sig(real_st))
        self.assertNotEqual(cached_sig[0], 0)

        # On POSIX, entry_lstat uses DirEntry.stat(follow_symlinks=False) directly.
        calls = []

        class _PosixEntry:
            path = os.fspath(sample)

            def stat(self, *, follow_symlinks=True):
                calls.append(follow_symlinks)
                return real_st

        with (
            patch.object(scan, '_IS_NT', False),
            patch.object(os, 'lstat', side_effect=AssertionError('os.lstat should not run on POSIX')),
        ):
            self.assertIs(scan.entry_lstat(_PosixEntry()), real_st)
        self.assertEqual(calls, [False])


if __name__ == '__main__':
    unittest.main()
