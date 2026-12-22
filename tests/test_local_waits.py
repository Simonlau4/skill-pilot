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

    def test_sources_are_looked_up_beside_other_writes_and_never_during_one(self):
        write_skill(self.home / '.codex/skills/late', 'late')
        review = self.request('/api/absorb/preview', {})
        self.assertEqual(review['selected'], ['.codex/skills/late'])
        free = []

        def verify(path, name):
            free.append(self.server.write_lock.acquire(timeout=1))
            if free[-1]:
                self.server.write_lock.release()
            return {'source': 'https://github.com/test/late'}
        with patch.object(github, 'verify_source', side_effect=verify):
            self.request('/api/absorb/sources', {'selected': review['selected']})
        self.assertEqual(free, [True], '等 GitHub 的时候其他操作要能照常写入')
        write_skill(self.home / '.codex/skills/missed', 'missed')
        review = self.request('/api/absorb/preview', {})
        with patch.object(github, 'verify_source', side_effect=AssertionError('写入时页面是锁着的，不能上网')):
            result = self.request('/api/absorb', {'selected': review['selected'], 'revision': review['revision'], 'confirmed': True})
        self.assertEqual(result['unknown_sources'], ['missed'])
        self.assertEqual(operations.load(self.home)[1]['skills']['late']['source']['source'], 'https://github.com/test/late')

    def test_windows_share_source_answers_and_never_remove_each_others(self):
        for name in ('first-window', 'second-window'):
            write_skill(self.home / '.codex/skills' / name, name)
        failing, asked = {'second-window'}, []

        def verify(path, name):
            asked.append(name)
            if name in failing:
                raise ValueError('查询暂时失败')
            return {'source': 'https://github.com/test/' + name}
        with patch.object(github, 'verify_source', side_effect=verify):
            self.request('/api/absorb/sources', {'selected': ['.codex/skills/first-window']})
            review = self.request('/api/absorb/preview', {'selected': ['.codex/skills/first-window']})
            self.request('/api/absorb/sources', {'selected': ['.codex/skills/second-window']})
            failing.clear()
            self.request('/api/absorb/sources', {})
        self.assertEqual(asked, ['first-window', 'second-window', 'second-window'], '查到的不再问，没查到的下次再问')
        result = self.request('/api/absorb', {'selected': review['selected'], 'revision': review['revision'], 'confirmed': True})
        self.assertNotIn('unknown_sources', result)
        self.assertEqual(operations.load(self.home)[1]['skills']['first-window']['source']['source'], 'https://github.com/test/first-window')

    def test_a_search_that_ran_out_of_budget_is_reported_and_tried_again(self):
        write_skill(self.home / '.codex/skills/common', 'common')
        write_skill(self.home / '.codex/skills/rare', 'rare')
        exhausted = {'source': '来源不明', 'source_path': '', 'confidence': '低', 'evidence': '查源达到时间预算上限'}
        replies = {'common': [exhausted, {'source': 'https://github.com/test/common'}], 'rare': [exhausted, exhausted]}
        with patch.object(github, 'verify_source', side_effect=lambda path, name: replies[name].pop(0)):
            for _ in range(2):
                self.request('/api/absorb/sources', {})
        review = self.request('/api/absorb/preview', {})
        result = self.request('/api/absorb', {'selected': review['selected'], 'revision': review['revision'], 'confirmed': True})
        self.assertEqual(result['unknown_sources'], ['rare'], '没查到的要说出来')
        skills = operations.load(self.home)[1]['skills']
        self.assertEqual(skills['common']['source']['source'], 'https://github.com/test/common', '预算用完的下次要再查')
        self.assertEqual(skills['rare']['source']['evidence'], '查源达到时间预算上限')

    def test_only_the_reviewed_copies_are_adopted(self):
        write_skill(self.home / '.codex/skills/seen', 'seen')
        review = self.request('/api/absorb/preview', {})
        write_skill(self.home / '.codex/skills/later', 'later')
        with patch.object(github, 'verify_source', return_value={'source': '自制'}) as verify:
            self.request('/api/absorb/sources', {'selected': review['selected']})
            review = self.request('/api/absorb/preview', {'selected': review['selected']})
            self.assertEqual(review['skills'], ['seen'])
            self.request('/api/absorb', {'selected': review['selected'], 'revision': review['revision'], 'confirmed': True})
        self.assertEqual([call.args[1] for call in verify.call_args_list], ['seen'])
        self.assertFalse((self.home / '.codex/skills/later').is_symlink(), '等的时候新冒出来的留给下一次')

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
            sources.update(operations.absorb_sources(self.home, known=sources))
            self.assertEqual(sorted(asked), ['edited', 'edited', 'same'], '内容没变的不再查第二次，变了的要重新查')
            operations.absorb(all_skills=True, home=self.home, sources=sources)
        self.assertEqual(sorted(asked), ['edited', 'edited', 'same'], '带着查好的来源写入时不再上网')
        skills = operations.load(self.home)[1]['skills']
        self.assertEqual(skills['same']['source']['source'], 'https://github.com/test/same-1')
        self.assertEqual(skills['edited']['source']['source'], 'https://github.com/test/edited-2')

    def test_an_edit_during_the_lookup_never_gets_the_answer_for_other_content(self):
        live = write_skill(self.home / '.codex/skills/moving', 'moving', 'first version')
        original, seen = (live / 'SKILL.md').read_text(encoding='utf-8'), []

        def verify(path, name):
            # 查的时候有人改了又改回来：查到的必须还是开始时那一份。
            write_skill(live, 'moving', 'second version')
            seen.append((Path(path) / 'SKILL.md').read_text(encoding='utf-8'))
            (live / 'SKILL.md').write_text(original, encoding='utf-8')
            return {'source': 'https://github.com/test/first', 'tree_sha': store.git_tree(path)}
        with patch.object(github, 'verify_source', side_effect=verify):
            sources = operations.absorb_sources(self.home)
            operations.absorb(all_skills=True, home=self.home, sources=sources)
        self.assertEqual(seen, [original])
        self.assertEqual([key for key in sources], [('moving', sources[('moving', store.git_tree(self.home / '.skill-pilot/bases/moving'))][0]['tree_sha'])])

    def test_an_edit_between_the_checks_and_the_copy_keeps_the_edit_and_drops_the_old_source(self):
        live = write_skill(self.home / '.codex/skills/racing', 'racing', 'first version')
        with patch.object(github, 'verify_source', return_value={'source': 'https://github.com/test/first'}):
            sources = operations.absorb_sources(self.home)
        snapshot = operations._snapshot

        def edited_after_the_backup(*args, **kwargs):
            result = snapshot(*args, **kwargs)
            write_skill(live, 'racing', 'second version')
            return result
        with patch.object(operations, '_snapshot', side_effect=edited_after_the_backup):
            result = operations.absorb(all_skills=True, home=self.home, sources=sources)
        self.assertEqual(result['unknown_sources'], ['racing'])
        self.assertEqual(operations.load(self.home)[1]['skills']['racing']['source']['source'], '来源不明')
        self.assertIn('second version', (live / 'SKILL.md').read_text(encoding='utf-8'), '外部刚改的内容不能被退回去')

    def test_a_copy_edited_during_the_lookup_is_asked_again(self):
        live, seen = write_skill(self.home / '.codex/skills/moving', 'moving', 'first version'), []

        def verify(path, name):
            text = (Path(path) / 'SKILL.md').read_text(encoding='utf-8')
            seen.append('second' if 'second version' in text else 'first')
            write_skill(live, 'moving', 'second version')
            return {'source': 'https://github.com/test/' + seen[-1]}
        with patch.object(github, 'verify_source', side_effect=verify):
            sources = operations.absorb_sources(self.home)
        operations.absorb(all_skills=True, home=self.home, sources=sources)
        self.assertEqual(seen, ['first', 'second'])
        self.assertEqual(operations.load(self.home)[1]['skills']['moving']['source']['source'], 'https://github.com/test/second')

    def test_copies_without_an_answer_are_adopted_as_unknown_instead_of_asking_during_the_write(self):
        write_skill(self.home / '.codex/skills/late', 'late')
        with patch.object(github, 'verify_source', side_effect=AssertionError('写入时不能上网')):
            result = operations.absorb(all_skills=True, home=self.home, sources={})
        self.assertEqual(result['unknown_sources'], ['late'])
        self.assertTrue((self.home / '.codex/skills/late').is_symlink())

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
