"""重磅更新公告：用模拟 DOM 检查首次展示、互斥和已读记录。"""
import re
import subprocess
import unittest

from tests.test_governance_lints import BANNED_UI_JARGON, EMOJI_ICON_RE
from tests.test_nav_static import STATIC
from tests.test_team_static import block, line


class MajorReleaseStaticTests(unittest.TestCase):
    def test_dialog_actions_links_and_copy(self):
        html = (STATIC / 'index.html').read_text()
        markup = re.search(r'<dialog id="major-release-dialog"[^>]*>.*?</dialog>', html, re.S).group()
        self.assertIn('aria-labelledby="major-release-title"', markup)
        self.assertIn('<form method="dialog"', markup)
        self.assertIn('aria-label="关闭更新公告"', markup)
        self.assertIn('value="dismiss" autofocus>知道了</button>', markup)
        self.assertIn('value="team">去团队商店看看</button>', markup)
        self.assertRegex(markup, r'<a id="major-release-github"[^>]*target="_blank" rel="noopener noreferrer"')

        source = (STATIC / 'app.js').read_text()
        notice = block(source, 'const MAJOR_RELEASE_NOTICE =')
        for phrase in ('重磅更新：团队技能共创上线', '自制技能默认开放共创', '你的 Agent',
                       '多人同时改', '每次发布都有记录和署名', 'Issue', 'PR',
                       'https://github.com/Simonlau4/skill-pilot'):
            self.assertIn(phrase, notice)
        copy = re.sub(r'<[^>]+>', ' ', markup) + notice
        self.assertNotRegex(copy, EMOJI_ICON_RE)
        self.assertNotIn('助手', copy)
        for pattern in BANNED_UI_JARGON:
            self.assertNotRegex(copy, re.compile(pattern, re.I))
        self.assertIn('showMajorReleaseNotice(teamReady);', block(source, 'async function start()'))

    def test_already_read_other_dialog_first_run_and_next_announcement(self):
        source = (STATIC / 'app.js').read_text()
        script = '\n'.join([line(source, 'const escape = value => '),
                            block(source, 'const MAJOR_RELEASE_NOTICE ='),
                            block(source, 'function showMajorReleaseNotice(')]) + r'''
const assert = require('node:assert/strict');
const stored = new Map();
const localStorage = {
  getItem: key => stored.get(key),
  setItem: (key, value) => stored.set(key, value),
};
const handlers = {};
const dialog = {
  open: false, returnValue: '',
  showModal() { this.open = true; },
  addEventListener(type, listener) { handlers[type] = listener; },
  close() { this.open = false; handlers.close(); },
};
const nodes = {'major-release-dialog': dialog};
const $ = id => nodes[id] ??= {};
let firstRun = true, anotherDialog = false;
const awaitingFirstOrganization = () => firstRun;
const document = {querySelector: selector => {
  assert.match(selector, /dialog\[open\]/);
  return anotherDialog;
}};
const teamReady = Promise.resolve();
const pages = [];
const showPage = (...args) => pages.push(args);

showMajorReleaseNotice(teamReady);
assert.equal(dialog.open, false);
firstRun = false;
anotherDialog = true;
showMajorReleaseNotice(teamReady);
assert.equal(dialog.open, false);
assert.equal(stored.size, 0);
anotherDialog = false;
showMajorReleaseNotice(teamReady);
assert.equal(dialog.open, true);
assert.equal($('major-release-github').href, 'https://github.com/Simonlau4/skill-pilot');
assert.equal($('major-release-highlights').innerHTML.match(/<li>/g).length, 3);
assert.equal(stored.size, 0);

handlers.pointerdown({target: {}});
handlers.click({target: dialog});
assert.equal(dialog.open, true);
handlers.pointerdown({target: dialog});
handlers.click({target: dialog});
assert.equal(dialog.open, false);
assert.deepEqual([...stored.values()], ['2027-01-cocreate']);
assert.deepEqual(pages, []);
showMajorReleaseNotice(teamReady);
assert.equal(dialog.open, false);

MAJOR_RELEASE_NOTICE.id = 'next-release';
showMajorReleaseNotice(teamReady);
assert.equal(dialog.open, true);
dialog.returnValue = 'team';
dialog.close();
assert.deepEqual([...stored.values()], ['next-release']);
assert.deepEqual(pages, [['team', teamReady]]);
showMajorReleaseNotice(teamReady);
assert.equal(dialog.open, false);
'''
        result = subprocess.run(['node', '-'], input=script, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
