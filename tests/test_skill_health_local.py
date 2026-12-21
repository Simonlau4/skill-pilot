import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from skill_pilot import skill_health as health, team, team_hub
from tests import set_up_home


def codex(kind, **payload):
    return {'type': 'response_item', 'payload': {'type': kind, **payload}}


def write_log(home, path, rows, mode='w'):
    file = home / path
    file.parent.mkdir(parents=True, exist_ok=True)
    with file.open(mode, encoding='utf-8') as out:
        for row in rows:
            out.write(json.dumps(row, ensure_ascii=False) + '\n')
    return file


class LocalHealthTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='skill pilot space home ')
        self.addCleanup(temporary.cleanup)
        set_up_home(self, temporary.name)
        self.now = datetime.now(timezone.utc)
        self.day = self.now.date().isoformat()
        self.state = health.state(self.home)
        self.log = '.codex/sessions/2026/12/21/session.jsonl'

    def totals(self, name='weekly'):
        return health.scan(self.home, ['weekly', 'other'], self.state, self.now).get(
            health.digest(name), {}).get(self.day, dict.fromkeys(health.COUNTS, 0))

    def test_codex_incremental_batch_failures_patch_and_truncation(self):
        windows_path = str(self.home / '.skill-pilot/store/weekly/SKILL.md').replace('/', '\\')
        read = codex('function_call', name='exec_command', arguments={'cmd': f'cat "{windows_path}"'})
        file = write_log(self.home, self.log, [read, read, codex('function_call', name='exec_command',
                         call_id='a', arguments={'cmd': 'python /skills/weekly/run.py'})])
        self.assertEqual(self.totals()['invocations'], 1)
        write_log(self.home, self.log, [
            codex('function_call_output', call_id='a', output='Process exited with code 2'),
            codex('custom_tool_call_output', output='Script failed\nraw contents'),
            codex('custom_tool_call', name='apply_patch', input='*** Update File: /skills/weekly/edit.py'),
            codex('message', role='user', content=[{'type': 'input_text', 'text': '<USER_REQUEST>不对，重来</USER_REQUEST>'}]),
            {'type': 'event_msg', 'payload': {'type': 'turn_aborted'}},
        ], 'a')
        expected = dict(invocations=1, error_invocations=1, script_errors=2, rework_invocations=1,
                        abort_count=1, correction_count=1, thrash_count=1, patch_count=1)
        self.assertEqual(self.totals(), expected)
        self.assertEqual(self.totals(), expected)
        file.write_text(json.dumps(read) + '\n', encoding='utf-8')
        self.assertEqual(self.totals()['script_errors'], 0)
        self.assertEqual(self.totals()['invocations'], 1)

    def test_managed_codex_roots_claude_and_agy_ignore_duplicate_sources(self):
        read = codex('function_call', name='read_file', arguments={'path': '.skill-pilot/store/weekly/SKILL.md'})
        for location in ('Library/Application Support', 'AppData/Roaming', '.config'):
            write_log(self.home, location + '/CindyGlobal/codex-home/sessions/run.jsonl', [read])
        claude = {'type': 'assistant', 'message': {'id': 'response', 'content': [
            {'type': 'tool_use', 'name': 'Skill', 'input': {'skill': 'weekly'}, 'id': 'call'}]}}
        write_log(self.home, '.claude/projects/project/subagents/log.jsonl', [
            claude, claude, {**claude, 'type': 'api-request-blob'},
            {'type': 'user', 'message': {'content': [{'type': 'tool_result', 'tool_use_id': 'call',
                                                     'is_error': True}]}},
            {'type': 'user', 'toolUseResult': {'interrupted': True}}])
        agy = {'type': 'PLANNER_RESPONSE', 'tool_calls': [
            {'name': 'view_file', 'args': {'path': '.skill-pilot/store/weekly/SKILL.md'}}] * 2}
        for agent in ('antigravity-cli', 'antigravity'):
            root = f'.gemini/{agent}/brain/session/.system_generated/logs/'
            write_log(self.home, root + 'transcript.jsonl', [agy, {'type': 'GENERIC',
                      'content': 'Encountered error in tool execution: failed'}])
            write_log(self.home, root + 'transcript_full.jsonl', [agy])
            write_log(self.home, root + 'chunks/transcript.jsonl', [agy])
        totals = self.totals()
        self.assertEqual((totals['invocations'], totals['error_invocations'], totals['abort_count']), (6, 3, 1))

    def test_window_expiry_explicit_target_and_ignored_inputs(self):
        def read(name):
            return codex('function_call', name='exec', arguments={'cmd': 'cat .skill-pilot/store/' + name + '/SKILL.md'})

        write_log(self.home, self.log, [read('weekly'), read('other'),
                  codex('function_call', name='exec', call_id='run', arguments={'cmd': 'bash /other/script.sh'}),
                  codex('function_call_output', call_id='run', output='{"exit_code": 1}'),
                  codex('message', role='user', content='[消息来源] <USER_REQUEST>不对</USER_REQUEST>'),
                  *[codex('message', role='assistant', id=str(i)) for i in range(8)],
                  codex('message', role='user', content='不对'),
                  codex('function_call_output', output='Script failed'),
                  codex('function_call', name='exec', arguments={'cmd': 'cp .skill-pilot/store/weekly/SKILL.md .skill-pilot/store/other/SKILL.md'}),
                  codex('function_call', name='read_file', arguments={'path': '.skill-pilot/store/weekly/SKILL.md.backup'})])
        self.assertEqual(self.totals()['invocations'], 1)
        self.assertEqual(self.totals()['rework_invocations'], 0)
        self.assertEqual(self.totals('other')['error_invocations'], 1)

    def test_partial_line_and_14_day_cursor_cleanup(self):
        row = codex('function_call', name='read_file', arguments={'path': '.skill-pilot/store/weekly/SKILL.md'})
        file = write_log(self.home, self.log, [row])
        self.assertEqual(self.totals()['invocations'], 1)
        line = json.dumps({'type': 'event_msg', 'payload': {'type': 'turn_aborted'}})
        with file.open('a', encoding='utf-8') as out:
            out.write(line[:10])
        self.assertEqual(self.totals()['abort_count'], 0)
        with file.open('a', encoding='utf-8') as out:
            out.write(line[10:] + '\n')
        self.assertEqual(self.totals()['abort_count'], 1)
        old = (self.now - timedelta(days=15)).timestamp()
        os.utime(file, (old, old))
        self.assertEqual(self.totals()['invocations'], 0)
        self.assertEqual(self.state['files'], {})

    def test_rotated_session_keeps_recent_usage_without_counting_rename_twice(self):
        row = codex('function_call', name='read_file', arguments={'path': '.skill-pilot/store/weekly/SKILL.md'})
        file = write_log(self.home, self.log, [row])
        self.assertEqual(self.totals()['invocations'], 1)
        renamed = file.with_name('renamed.jsonl')
        file.rename(renamed)
        self.assertEqual(self.totals()['invocations'], 1)
        renamed.unlink()
        self.assertEqual(self.totals()['invocations'], 1)
        self.now += timedelta(days=15)
        self.assertEqual(self.totals()['invocations'], 0)
        self.assertFalse(self.state['files'])

    def test_registry_change_keeps_archived_counts_and_rescans_live_logs(self):
        weekly = codex('function_call', name='read_file', arguments={'path': '.skill-pilot/store/weekly/SKILL.md'})
        other = codex('function_call', name='read_file', arguments={'path': '.skill-pilot/store/other/SKILL.md'})
        archived = write_log(self.home, self.log, [weekly])
        write_log(self.home, '.codex/sessions/live.jsonl', [weekly, other])

        def scan(*names):
            totals = health.scan(self.home, names, self.state, self.now)
            return {name: totals.get(health.digest(name), {}).get(self.day, {}).get('invocations', 0)
                    for name in names}

        self.assertEqual(scan('weekly'), {'weekly': 2})
        archived.rename(archived.with_suffix('.zst'))
        self.assertEqual(scan('weekly', 'other'), {'weekly': 2, 'other': 1})
        self.assertEqual(scan('weekly', 'other'), {'weekly': 2, 'other': 1})
        self.assertEqual(scan('other'), {'other': 1})
        self.assertEqual(scan('weekly', 'other'), {'weekly': 1, 'other': 1})

    @unittest.skipIf(os.name == 'nt', 'Creating symbolic links requires Windows privileges.')
    def test_session_root_cannot_escape_home(self):
        with tempfile.TemporaryDirectory(prefix='skill pilot outside ') as external:
            write_log(Path(external), 'session.jsonl', [
                codex('function_call', name='read_file', arguments={'path': '.skill-pilot/store/weekly/SKILL.md'})])
            (self.home / '.codex').symlink_to(external, target_is_directory=True)
            (Path(external) / 'sessions').symlink_to(external, target_is_directory=True)
            self.assertEqual(self.totals()['invocations'], 0)
            self.assertEqual(self.state['files'], {})

    def test_drift_current_baseline_update_local_and_author_draft(self):
        base, current = (self.home / '.skill-pilot' / folder / 'weekly' for folder in ('bases', 'store'))
        for directory in (base, current):
            directory.mkdir(parents=True)
            (directory / 'SKILL.md').write_text('old\n', encoding='utf-8')

        def version(folder):
            return team_hub.package_version(team._files(folder)[0])

        old = version(current)
        source = {'kind': 'files', 'version': 'f' * 64}
        origin = {'kind': 'team', 'version': old}

        def drift(mine=False):
            return health.local_drift(self.home, 'weekly', source, origin, mine, version)[0]

        self.assertFalse(drift()['drifted'])
        (current / 'SKILL.md').write_text('new\n', encoding='utf-8')
        (current / 'check.py').write_text('print(1)\n', encoding='utf-8')
        result = drift()
        self.assertEqual((result['drifted'], result['skill_md_modified'], result['scripts_modified'],
                          result['changed_file_count'], result['added_lines'], result['removed_lines']),
                         (True, True, True, 2, 2, 1))
        for item in current.iterdir():
            (base / item.name).write_bytes(item.read_bytes())
        self.assertTrue(drift()['drifted'])
        self.assertEqual(drift()['changed_file_count'], 0)
        self.assertTrue(drift(mine=True)['drifted'])
        source['version'] = version(current)
        self.assertFalse(drift(mine=True)['drifted'])
