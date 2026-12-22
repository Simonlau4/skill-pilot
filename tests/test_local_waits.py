"""Writes answer without rereading the whole home, and GitHub lookups never block local work."""
from tests import set_up_home
import io
import json
import subprocess
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

from skill_pilot import normalization, operations, scan, store, team_hub
from skill_pilot.sources import github
from skill_pilot.web import server as web


def write_skill(folder, name, body='正文'):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'SKILL.md').write_text(f'---\nname: {name}\ndescription: 示例技能\n---\n{body}\n', encoding='utf-8')
    return folder


class HomeCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='skill pilot waits test ')
        self.addCleanup(temporary.cleanup)
        set_up_home(self, Path(temporary.name))
        curated = patch.object(operations, 'curated_dependencies', return_value=({}, {}))
        curated.start(); self.addCleanup(curated.stop)
        write_skill(self.home / '.codex/skills/first', 'first')
        store.apply(store.preview(self.home)['plan_id'], self.home)


class WriteWaitTests(HomeCase):
    def setUp(self):
        super().setUp()
        self.server = web.Dashboard({'home': str(self.home), 'generated_at': 'at start'})
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.thread.join, 5)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, path, body=None):
        request = urllib.request.Request(
            self.server.origin + path, data=json.dumps(body).encode() if body is not None else None,
            headers={'X-Skill-Pilot-Token': self.server.token, 'Origin': self.server.origin,
                     'Content-Type': 'application/json'})
        with urllib.request.urlopen(request, timeout=15) as response:
            return json.loads(response.read())

    def test_a_write_answers_without_a_full_scan_and_the_next_reading_is_fresh(self):
        folder = write_skill(self.home / 'My Sources/sample', 'sample')
        with patch.object(web, 'scan', side_effect=AssertionError('a write must not wait for a full scan')):
            self.request('/api/settings/extra-sources', {'path': str(folder)})
        self.assertEqual([s['name'] for s in self.request('/api/scan')['source_copies']], ['sample'])

    def test_a_write_during_a_scan_keeps_the_inventory_out_of_date(self):
        self.server.invalidate_inventory()

        def scanning(home):
            self.server.invalidate_inventory()
            return {'generated_at': 'before the write'}
        with patch.object(web, 'scan', side_effect=scanning):
            self.assertEqual(self.request('/api/scan')['generated_at'], 'before the write')
        with patch.object(web, 'scan', return_value={'generated_at': 'after the write'}) as again:
            self.assertEqual(self.request('/api/scan')['generated_at'], 'after the write')
            self.request('/api/scan')
        again.assert_called_once()

    def test_page_files_are_not_dropped_when_many_connections_open_at_once(self):
        for kind in (web.Dashboard, web.DemoFiles, team_hub.HubServer):
            self.assertGreaterEqual(kind.request_queue_size, 64, kind.__name__)

    def test_agent_run_records_are_not_searched_for_skills(self):
        write_skill(self.home / '.demo/brain/one/.system_generated/steps/1', 'record')
        write_skill(self.home / '.demo/tools/real', 'real')
        found = {p.relative_to(self.home).as_posix() for p in scan.discover(self.home, set(), [])}
        self.assertIn('.demo/tools', found)
        self.assertFalse([p for p in found if 'system_generated' in p])


class AdoptionTests(HomeCase):
    def test_one_failed_source_lookup_does_not_stop_the_others(self):
        for name in ('found', 'missing', 'own'):
            write_skill(self.home / '.codex/skills' / name, name, name)

        def verify(path, name):
            if name == 'missing':
                raise ValueError('来源搜索次数已到本分钟上限，请稍后重新收编。')
            return {'source': 'https://github.com/test/upstream' if name == 'found' else '自制'}
        with patch.object(github, 'verify_source', side_effect=verify):
            result = operations.absorb(all_skills=True, home=self.home)
        self.assertEqual(result['unknown_sources'], ['missing'])
        skills = operations.load(self.home)[1]['skills']
        self.assertEqual({n: skills[n]['source']['source'] for n in ('found', 'missing', 'own')},
                         {'found': 'https://github.com/test/upstream', 'missing': '来源不明', 'own': '自制'})
        self.assertIn('上限', skills['missing']['source']['evidence'])
        self.assertTrue((self.home / '.codex/skills/missing').is_symlink())

    def test_sources_found_beforehand_are_used_only_for_the_same_content(self):
        for name in ('same', 'edited'):
            write_skill(self.home / '.codex/skills' / name, name, name)
        asked = []

        def verify(path, name):
            asked.append(name)
            return {'source': f'https://github.com/test/{name}-{asked.count(name)}'}
        with patch.object(github, 'verify_source', side_effect=verify):
            sources = operations.absorb_sources(self.home)
            self.assertEqual(sorted(asked), ['edited', 'same'])
            self.assertFalse((self.home / '.codex/skills/same').is_symlink(), '查来源不能改文件')
            self.assertEqual(operations.load(self.home)[1]['skills'].keys() & {'same', 'edited'}, set())
            write_skill(self.home / '.codex/skills/edited', 'edited', 'changed while looking')
            operations.absorb(all_skills=True, home=self.home, sources=sources)
        self.assertEqual(sorted(asked), ['edited', 'edited', 'same'], '内容没变的不再查第二次，变了的要重新查')
        skills = operations.load(self.home)[1]['skills']
        self.assertEqual(skills['same']['source']['source'], 'https://github.com/test/same-1')
        self.assertEqual(skills['edited']['source']['source'], 'https://github.com/test/edited-2')

    def test_commits_leave_no_housekeeping_running_during_the_next_backup(self):
        write_skill(self.home / '.codex/skills/later', 'later')
        with patch.object(github, 'verify_source', return_value={'source': '自制'}), \
                patch.object(github, 'git', wraps=github.git) as git:
            operations.absorb(all_skills=True, home=self.home)
        commit = next(call.args for call in git.call_args_list if 'commit' in call.args)
        self.assertIn('maintenance.autoDetach=false', commit)
        self.assertIn('gc.autoDetach=false', commit)


class PublicLookupTests(unittest.TestCase):
    def answer(self, value):
        return patch.object(urllib.request, 'urlopen', return_value=io.BytesIO(json.dumps(value).encode()))

    def test_public_data_is_read_without_the_tool_or_a_sign_in(self):
        signed_out = subprocess.CompletedProcess(['gh'], 4, '', 'private hint')
        for outcome in ({'side_effect': FileNotFoundError('gh')}, {'return_value': signed_out}):
            with patch('subprocess.run', **outcome), self.answer({'sha': 'abc'}) as opened:
                self.assertEqual(github.api('repos/example/demo/commits/abc'), {'sha': 'abc'})
            request = opened.call_args.args[0]
            self.assertEqual(request.full_url, 'https://api.github.com/repos/example/demo/commits/abc')
            self.assertIsNone(request.get_header('Authorization'))

    def test_other_failures_of_the_tool_do_not_turn_into_public_requests(self):
        failed = subprocess.CompletedProcess(['gh'], 1, '', 'private')
        for outcome in ({'return_value': failed}, {'side_effect': subprocess.TimeoutExpired('gh', 1)}):
            with patch('subprocess.run', **outcome), self.answer({}) as opened:
                with self.assertRaises(ValueError):
                    github.api('repos/example/private')
            opened.assert_not_called()

    def test_the_public_limit_is_explained(self):
        limited = urllib.error.HTTPError('https://api.github.com', 403, 'limited', {}, None)
        self.addCleanup(limited.close)
        with patch('subprocess.run', side_effect=FileNotFoundError('gh')), \
                patch.object(urllib.request, 'urlopen', side_effect=limited):
            with self.assertRaisesRegex(ValueError, '限制了查询次数'):
                github.api('repos/example/demo')


class ProcessedTreeTests(unittest.TestCase):
    def test_unchanged_content_is_processed_once_and_every_change_is_noticed(self):
        with tempfile.TemporaryDirectory(prefix='skill pilot tree test ') as folder:
            root = write_skill(Path(folder) / 'demo', 'demo', '见 examples/SKILL.md')
            write_skill(root / 'examples', 'example')
            first = normalization.tree(root)
            self.assertEqual(first, normalization._processed_tree(root))
            with patch.object(normalization, '_processed_tree', side_effect=AssertionError('processed again')):
                self.assertEqual(normalization.tree(root), first)
            (root / 'examples/SKILL.md').write_text('改过的内容', encoding='utf-8')
            changed = normalization.tree(root)
            self.assertNotEqual(changed, first)
            self.assertEqual(changed, normalization._processed_tree(root))


if __name__ == '__main__':
    unittest.main()
