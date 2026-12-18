"""单个开关直接生效、搜索拆字、操作记录写技能名。"""
import io
import subprocess
import unittest
import urllib.error
from unittest.mock import patch

from skill_pilot import self_update
from tests.test_nav_static import STATIC


SCRIPT = r"""
const fs = require('fs'), vm = require('vm'), assert = require('assert');
const source = fs.readFileSync('skill_pilot/web/static/app.js', 'utf8');
const cut = (from, to) => { const a = source.indexOf(from); const b = source.indexOf(to, a); assert.ok(a >= 0 && b > a, from); return source.slice(a, b); };
const slice = cut('const matchesQuery = ', 'function matchesLoosely(') + cut('function matchesLoosely(', '\n}\n') + '\n}\n'
  + cut('function pastTense(', '/* 底部托盘：每一处改动一行')
  + cut('const QUICK_APPLY_MS', 'function scheduleQuickApply(')
  + cut('function settleAssignments(', 'function finishJobs(')
  + '\nthis.quickKeys = quickKeys; this.matchesQuery = matchesQuery; this.namedMessage = namedMessage;';
const context = {
  previewProblem: null, jobsBlocked: () => false, titleOf: name => ({v: '爆款视频拆解', b: '乙', c: '丙', d: '丁'}[name] || name),
  setDraft: (s, a, on) => { context.draft = [s, a, on]; },
  state: {assignmentIntents: new Map(), pending: null, saved: {v: ['codex', 'claude']}, groupIndex: new Map([['v', '视频制作']])},
};
vm.createContext(context);
vm.runInContext(slice, context);

const skill = {name: 'v', title: '爆款视频拆解', summary: '拆出脚本和画面', tags: []};
assert.ok(context.matchesQuery(skill, '拆视频'));
assert.ok(context.matchesQuery(skill, '视频 制作'));
assert.ok(!context.matchesQuery(skill, '周报'));
assert.ok(!context.matchesQuery({...skill, name: 'x', summary: ''}, '做'));

const change = {skill: 'v', agent: 'codex', enabled: false};
const clean = {changes: [change], conflicts: [], dependency_warnings: [], release_warnings: [], path_warnings: [], auto_added: []};
assert.ok(!context.quickApplying());
context.state.assignmentIntents.set('v|codex', change);
assert.ok(!context.quickApplying(), '批量改动不直接生效');
context.quickKeys.add('v|codex');
assert.ok(context.quickApplying());
context.state.pending = clean;
assert.ok(context.quickApplying());
for (const key of ['conflicts', 'dependency_warnings', 'release_warnings', 'path_warnings', 'auto_added']) {
  context.state.pending = {...clean, [key]: [{}]};
  assert.ok(!context.quickApplying(), key + ' 要用户确认');
}
context.state.pending = {...clean, changes: [change, {skill: 'b', agent: 'codex', enabled: true}]};
assert.ok(!context.quickApplying(), '牵连别的技能要用户确认');
context.state.pending = clean;
context.previewProblem = {};
assert.ok(!context.quickApplying(), '核对没成功不能直接生效');

context.state.assignmentIntents.clear();
context.settleAssignments([{kind: 'assignment', status: 'failed', changes: [change]}]);
assert.strictEqual(context.state.saved.v.length, 2);
context.settleAssignments([{kind: 'assignment', status: 'done', changes: [change]}]);
assert.strictEqual(context.state.saved.v.join(), 'claude');

assert.strictEqual(context.namedMessage('从 Codex 撤下 1 个', ['v']), '从 Codex 撤下了「爆款视频拆解」');
assert.strictEqual(context.namedMessage('从 Codex 撤下 4 个', ['v', 'b', 'c', 'd']), '从 Codex 撤下了 4 个：「爆款视频拆解」「乙」「丙」等');
assert.strictEqual(context.namedMessage('更新完成', ['v']), '更新完成');
"""


class QuickAssignStaticTests(unittest.TestCase):
    def test_quick_assignment_search_and_named_messages(self):
        result = subprocess.run(['node', '-e', SCRIPT], cwd=STATIC.parents[2], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_github_rate_limit_is_not_reported_as_a_network_problem(self):
        for code, text in ((403, '限制了查询次数'), (429, '限制了查询次数'), (500, '检查网络')):
            error = urllib.error.HTTPError('https://example.com', code, '', {}, io.BytesIO())
            self.addCleanup(error.close)
            with self.subTest(code=code), patch('urllib.request.urlopen', side_effect=error), \
                    self.assertRaisesRegex(ValueError, text):
                self_update.official_metadata('/commits/main')


if __name__ == '__main__':
    unittest.main()
