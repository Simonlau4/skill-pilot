"""The platform checks run once per pull request commit and stop when a newer one arrives."""
import re
import unittest
from pathlib import Path

WORKFLOW = Path(__file__).resolve().parents[1] / '.github/workflows/tests.yml'


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.text = WORKFLOW.read_text(encoding='utf-8')

    def section(self, name):
        return re.search(rf'^{name}:\n((?:[ #].*\n|\n)+)', self.text, re.M)[1]

    def test_a_pull_request_commit_is_checked_once(self):
        triggers = self.section('on')
        self.assertRegex(triggers, r'(?m)^  pull_request:\s*$')
        self.assertRegex(triggers, r'(?m)^  push:\n    branches: \[main\]$')

    def test_a_new_commit_stops_the_old_check_but_main_keeps_every_result(self):
        concurrency = self.section('concurrency')
        self.assertIn('github.event.pull_request.number || github.sha', concurrency)
        self.assertRegex(concurrency, r'(?m)^  cancel-in-progress: true$')


if __name__ == '__main__':
    unittest.main()
