"""Only versions that passed their checks on this computer's own system are offered."""
import unittest
from unittest.mock import patch

from skill_pilot import self_update
from skill_pilot.sources.github import git
from tests.test_self_update import SelfUpdateWebTests, commit, make_fixture

SYSTEMS = {'windows': 'windows-latest', 'macos': 'macos-latest', 'ubuntu': 'ubuntu-latest'}


class Official:
    """Answers the official project's queries from the fixture repository."""

    def __init__(self, case):
        self.case, self.checks, self.queries = case, {}, []

    def release(self, name, **results):
        """Publish one commit; every system passes unless told otherwise."""
        (self.case.upstream / 'skill_pilot/added.py').write_text(f'edition = {name!r}\n')
        commit(self.case.upstream, name)
        return self.record(**results)

    def record(self, **results):
        revision = git(self.case.upstream, 'rev-parse', 'HEAD')
        self.checks[revision] = {system: results.get(system, 'success') for system in SYSTEMS}
        return revision

    def __call__(self, endpoint):
        self.queries.append(endpoint)
        repository = self.case.upstream
        ids = {revision: number for number, revision in enumerate(self.checks, 1)}
        if endpoint.startswith('commits?sha=main'):
            rows = (line.split('|') for line in git(repository, 'log', '--format=%H|%T|%P|%cI', 'main').splitlines())
            return [{'sha': sha, 'parents': [{'sha': parent} for parent in parents.split()],
                     'commit': {'tree': {'sha': tree}, 'committer': {'date': date}}}
                    for sha, tree, parents, date in rows]
        if endpoint.startswith('actions/workflows/tests.yml/runs?'):
            rows = []
            for revision, results in reversed(self.checks.items()):
                running = None in results.values()
                passed = set(results.values()) == {'success'}
                rows.append({'id': ids[revision], 'run_attempt': 1, 'head_sha': revision, 'event': 'push',
                             'head_branch': 'main', 'status': 'in_progress' if running else 'completed',
                             'conclusion': None if running else 'success' if passed else 'failure',
                             'head_commit': {'tree_id': git(repository, 'rev-parse', revision + '^{tree}')}})
            return {'workflow_runs': rows}
        if endpoint.startswith('actions/runs/'):
            number = int(endpoint.split('/')[2])
            results = next(self.checks[revision] for revision, key in ids.items() if key == number)
            return {'jobs': [{'labels': [SYSTEMS[system]], 'conclusion': result,
                              'status': 'completed' if result else 'in_progress'}
                             for system, result in results.items()]}
        if endpoint.startswith('git/commits/'):
            revision = endpoint.rpartition('/')[2]
            return {'tree': {'sha': git(repository, 'rev-parse', revision + '^{tree}')},
                    'committer': {'date': self.date(revision)}}
        if endpoint.startswith('git/trees/'):
            tree = endpoint.split('/')[2].partition('?')[0]
            rows = []
            for line in git(repository, 'ls-tree', '-rz', tree).split('\0'):
                if line:
                    header, name = line.split('\t', 1)
                    mode, kind, sha = header.split()
                    rows.append({'path': name, 'mode': mode, 'type': kind, 'sha': sha})
            return {'tree': rows, 'truncated': False}
        raise AssertionError('unexpected query: ' + endpoint)

    def date(self, revision):
        return git(self.case.upstream, 'show', '-s', '--format=%cI', revision)


def prepare(case, checkout, system='macos'):
    with patch.object(self_update, 'run_installer'):
        make_fixture(case, checkout=checkout)
    self_update.record_installation(case.code)
    case.transport = self_update.SOURCE  # The local stand-in for the official repository.
    connect(case, system)


def connect(case, system='macos'):
    case.official = Official(case)
    case.official.record()
    getattr(self_update, '_check_results', {}).clear()
    names = {'windows': 'Windows', 'macos': 'macOS', 'ubuntu': 'Linux'}
    for patcher in (patch.object(self_update, 'SOURCE', 'https://github.com/Simonlau4/skill-pilot.git'),
                    patch.object(self_update, 'official_metadata', case.official),
                    patch.object(self_update, 'check_system', lambda: (system, names[system]), create=True)):
        patcher.start()
        case.addCleanup(patcher.stop)


class CheckedVersionTests(unittest.TestCase):
    def check(self):
        return self_update.check(self.home, self.code)

    def test_a_version_that_failed_here_is_skipped_for_the_newest_one_that_passed(self):
        for checkout in (False, True):
            with self.subTest(checkout=checkout):
                prepare(self, checkout)
                good = self.official.release('Good')
                self.official.release('Broken on Mac', macos='failure')
                self.official.release('Stopped on Mac', macos='cancelled')
                review = self.check()
                self.assertTrue(review['available'])
                self.assertEqual(review['target'], good)
                self.assertIn(good[:7], review['latest_version'])
                with patch.object(self_update, 'SOURCE', self.transport), \
                        patch.object(self_update, 'run_installer'):
                    prepared = self_update.download(review, self.home, self.code)
                    self_update.apply(prepared, self.home, self.code)
                self.assertEqual(self_update.installed(self.code)['revision'], good)
                review = self.check()
                self.assertFalse(review['available'])
                self.assertEqual(review['latest_version'], review['current_version'])
                self.assertIn('没在 macOS 上检查通过', review['notice'])

    def test_only_the_result_for_this_system_counts(self):
        for system in SYSTEMS:
            with self.subTest(system=system):
                prepare(self, False, system)
                others = {name: 'failure' for name in SYSTEMS if name != system}
                target = self.official.release('Fails elsewhere', **others)
                self.assertEqual(self.check()['target'], target)
                self.official.release('Fails here', **{system: 'failure'})
                self.assertEqual(self.check()['target'], target)

    def test_a_finished_pass_here_counts_while_other_systems_still_run(self):
        prepare(self, False)
        target = self.official.release('Windows still running', windows=None)
        self.assertEqual(self.check()['target'], target)

    def test_a_running_check_is_announced_and_offered_once_it_passes(self):
        prepare(self, True)
        target = self.official.release('Being checked', macos=None)
        review = self.check()
        self.assertFalse(review['available'])
        self.assertIn('正在 macOS 上检查', review['notice'])
        self.official.checks[target]['macos'] = 'success'
        self.assertEqual(self.check()['target'], target)

    def test_an_installation_newer_than_the_last_pass_is_never_taken_back(self):
        for checkout in (False, True):
            for known in ((True, False) if not checkout else (True,)):
                with self.subTest(checkout=checkout, known=known):
                    prepare(self, checkout)
                    self.official.checks.clear()
                    self.official.release('Good')
                    newer = self.official.release('Installed by hand', macos='failure')
                    self.official.release('Newer still', macos='failure')
                    if checkout:
                        git(self.code, 'fetch', '-q', 'origin')
                        git(self.code, 'reset', '-q', '--hard', newer)
                        self_update.record_installation(self.code)
                    else:
                        added = git(self.upstream, 'show', newer + ':skill_pilot/added.py')
                        (self.code / 'skill_pilot/added.py').write_text(added + '\n')
                        self_update.record_installation(
                            self.code, *((newer, self.official.date(newer)) if known else ()))
                    review = self.check()
                    self.assertFalse(review['available'])
                    self.assertEqual(review['latest_version'], review['current_version'])

    def test_a_new_zip_whose_check_is_not_listed_yet_is_kept(self):
        prepare(self, False)
        good = self.official.release('Good')
        newer = self.official.release('Just published')
        del self.official.checks[newer]
        original = (self.code / 'skill_pilot/added.py')
        original.write_text(git(self.upstream, 'show', newer + ':skill_pilot/added.py') + '\n')
        self_update.record_installation(self.code)
        review = self.check()
        self.assertFalse(review['available'])
        self.assertEqual(review['latest_version'], review['current_version'])
        # An older ZIP without a recorded revision still moves up to the checked version.
        original.unlink()
        self_update.record_installation(self.code)
        self.assertEqual(self.check()['target'], good)
        # Without the order of versions nothing is offered.
        answer = self.official
        with patch.object(self_update, 'official_metadata',
                          lambda endpoint: [] if endpoint.startswith('commits?') else answer(endpoint)):
            review = self.check()
        self.assertFalse(review['available'])
        self.assertIn('没能确认当前版本和新版的先后', review['notice'])

    def test_no_recent_pass_and_no_readable_result_offer_nothing_and_say_so(self):
        prepare(self, False)
        self.official.checks.clear()
        for number in range(3):
            self.official.release(f'Broken {number}', macos='failure')
        review = self.check()
        self.assertFalse(review['available'])
        self.assertIn('最近的版本都没在 macOS 上检查通过', review['notice'])
        for answer in ({'workflow_runs': []}, {}, {'workflow_runs': [{'head_branch': 'main'}]}, None):
            with self.subTest(answer=answer), \
                    patch.object(self_update, 'official_metadata', return_value=answer), \
                    self.assertRaisesRegex(ValueError, '没能查到新版的检查结果，先不升级'):
                self.check()

    def test_repeated_checks_ask_only_for_what_can_still_change(self):
        prepare(self, False)
        for number in range(6):
            self.official.release(f'Broken {number}', macos='failure')
        self.check()
        self.assertLessEqual(len(self.official.queries), 20)
        self.official.queries.clear()
        self.check()
        self.assertLessEqual(len(self.official.queries), 3, self.official.queries)

    def test_a_local_package_with_newer_commits_still_installs_the_checked_version(self):
        prepare(self, True)
        good = self.official.release('Good')
        self.official.release('Broken on Mac', macos='failure')
        self.assertEqual(self.check()['target'], good)
        archive = self.root / 'Official update.bundle'
        git(self.upstream, 'bundle', 'create', str(archive), 'main')
        prepared = self_update.download(None, self.home, self.code, package=archive)
        self.assertEqual(prepared['target'], good)
        with patch.object(self_update, 'run_installer'):
            self_update.apply(prepared, self.home, self.code)
        self.assertEqual(git(self.code, 'rev-parse', 'HEAD'), good)


class CheckedVersionPageTests(SelfUpdateWebTests):
    def test_page_explains_a_version_that_is_held_back(self):
        connect(self)
        self.server.running_version = self_update.read_build(self.code)['version']
        self.official.checks.clear()
        self.official.release('Broken on Mac', macos='failure')
        self.assertEqual(self.request('/api/program/check', {})[0], 200)
        progress = self.finished()
        self.assertFalse(progress['available'], progress)
        self.assertNotEqual(progress['phase'], 'error', progress)
        self.assertIn('没在 macOS 上检查通过', progress['message'])


# Only the page test above belongs here; the inherited ones already run in their own file.
for name in [name for name in dir(SelfUpdateWebTests) if name.startswith('test_')]:
    setattr(CheckedVersionPageTests, name, None)
del SelfUpdateWebTests


if __name__ == '__main__':
    unittest.main()
