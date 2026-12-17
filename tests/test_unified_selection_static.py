"""统一多选：清理页隐藏的已选要说清，批量打标签用已选，冲突只放弃走不通的那几处。"""
import subprocess
import unittest

from tests.test_nav_static import STATIC


SCRIPT = r"""
const fs = require('fs'), vm = require('vm'), assert = require('assert');
const source = fs.readFileSync('skill_pilot/web/static/app.js', 'utf8');
const cut = (from, to) => { const a = source.indexOf(from); const b = source.indexOf(to, a); assert.ok(a >= 0 && b > a, from); return source.slice(a, b); };
const slice = cut('function cleanupHidden(', 'async function loadCleanup(')
  + '\n' + cut('const tagBatchNames = ', '/* 批量窗口：')
  + '\n' + cut('const conflictKeys = ', 'const toggleAssignment = ');

const els = {};
const el = id => els[id] || (els[id] = {id, hidden: false, disabled: false, textContent: ''});
const bars = [], reverted = [];
let visible = [];
const skills = ['a', 'b', 'c', 'd', 'ro'].map(name => ({name, read_only: name === 'ro', description_tokens: 10}));
const context = {
  $: el, bars, reverted,
  state: {
    page: 'cleanup', cleanupTab: 'on', cleanupSelected: new Set(), idleSelected: new Set(),
    agents: [{id: 'codex', name: 'Codex'}], saved: {a: ['codex'], b: ['codex'], c: ['codex']},
    skillIndex: new Map(skills.map(s => [s.name, s])), skillSelected: new Set(), table: {write_allowed: true},
    pending: null, assignmentIntents: new Map(),
  },
  writeBusy: null, assignmentSubmitting: false, listedSkillNames: [],
  cleanupVisibleRows: () => visible.map(name => context.state.skillIndex.get(name)),
  cleanupSelection: () => context.state.cleanupTab === 'on' ? context.state.cleanupSelected : context.state.idleSelected,
  renderCleanup() { context.renderCleanupActionBar(); },
  awaitingFirstOrganization: () => false, hideActionBar() { bars.push(null); }, showActionBar(opts) { bars.push(opts); },
  cleanupLocked: () => false, cleanupMeta: () => ({withdrawn: true, previous_agents: []}), tokenText: n => String(n),
  cleanupPickHtml: name => `<li>${name}</li>`,
  skillByName: name => context.state.skillIndex.get(name),
  assignedNow: () => false,
  changeAssignments(names, agent, enabled) { reverted.push([[...names], agent, enabled]); context.state.pending = null; return true; },
};
vm.createContext(context);
vm.runInContext(slice + '\nthis.renderCleanupActionBar = renderCleanupActionBar; this.api = {conflictKeys, cleanupHidden, cleanupHiddenLine, cleanupConfirmItems, keepVisibleCleanup, tagBatchNames, renderTagsBatchButton, discardConflicts};', context);
const api = context.api;
const sel = context.state.cleanupSelected;
const last = () => bars[bars.length - 1];

// 1. 清理页：全选 3 个后搜索只剩 1 个，托盘写清 2 个不在当前列表，并给「只留当前列表的 1 个」。
['a', 'b', 'c'].forEach(name => sel.add(name));
visible = ['a', 'b', 'c'];
context.renderCleanupActionBar();
assert.strictEqual(last().text, '已选 3 个技能');
visible = ['b'];
context.renderCleanupActionBar();
assert.strictEqual(last().text, '已选 3 个技能，其中 2 个不在当前列表');
assert.ok(last().note.startsWith('下面的操作也会包括这 2 个。'));
const labels = JSON.parse(JSON.stringify(last().buttons.map(b => b.label)));
assert.deepStrictEqual(labels, ['全部取消', '只留当前列表的 1 个', '删除 (3)', '确认撤下 (3)']);
// 确认框文字和名单标注
assert.strictEqual(api.cleanupHiddenLine(api.cleanupHidden(['a', 'b', 'c']), '删除'), '其中 2 个不在当前列表（被搜索或筛选隐藏），也会一并删除。');
assert.deepStrictEqual(JSON.parse(JSON.stringify(api.cleanupConfirmItems(['a', 'b'], ['a']))), [{name: 'a', note: '不在当前列表'}, {name: 'b', note: ''}]);
assert.strictEqual(api.cleanupHiddenLine([], '删除'), '');
// 只留当前列表的
last().buttons[1].action();
assert.deepStrictEqual(JSON.parse(JSON.stringify([...sel])), ['b']);
assert.strictEqual(last().text, '已选 1 个技能');
assert.ok(!last().buttons.some(b => b.label.startsWith('只留')));
// 未启用栏：恢复只作用于撤下过的，只能说删除会包括隐藏的。
context.state.cleanupTab = 'off';
visible = ['a'];
['a', 'c'].forEach(name => context.state.idleSelected.add(name));
context.renderCleanupActionBar();
assert.strictEqual(last().text, '已选 2 个技能，其中 1 个不在当前列表');
assert.ok(last().note.startsWith('删除会包括这 1 个。'), last().note);
context.state.cleanupTab = 'on';

// 2. 批量打标签：有勾选用勾选的（只读的不算），没有才用当前列表。
context.listedSkillNames = ['c', 'd'];
assert.deepStrictEqual(JSON.parse(JSON.stringify(api.tagBatchNames())), ['c', 'd']);
api.renderTagsBatchButton();
assert.strictEqual(els['tags-batch'].textContent, '批量打标签');
assert.strictEqual(els['tags-batch'].hidden, false);
context.state.skillSelected = new Set(['a', 'ro']);
assert.deepStrictEqual(JSON.parse(JSON.stringify(api.tagBatchNames())), ['a']);
api.renderTagsBatchButton();
assert.strictEqual(els['tags-batch'].textContent, '给已选的 1 个打标签');
assert.strictEqual(els['tags-batch'].hidden, false);
context.state.skillSelected = new Set();
context.listedSkillNames = ['c'];
api.renderTagsBatchButton();
assert.strictEqual(els['tags-batch'].hidden, true, '没勾选且当前列表不足 2 个时不显示');

// 3. 只放弃走不通的那几处，其余选择不动。
// 同一处挂多条原因只算一次；按 Agent 和方向分组，每组只调一次（中途 pending 被清空也不漏）。
const intent = (skill, agent, enabled) => [skill + '|' + agent, {skill, agent, enabled}];
context.state.assignmentIntents = new Map([intent('a', 'codex', true), intent('b', 'codex', true),
  intent('c', 'codex', true), intent('d', 'claude', false)]);
context.assignedNow = (skill, agent) => agent === 'claude';
context.state.pending = {conflicts: [{skill: 'b', agent: 'codex', message: 'x'}, {skill: 'b', agent: 'codex', message: 'y'},
  {skill: 'c', agent: 'codex', message: 'z'}, {skill: 'd', agent: 'claude', message: 'w'}, {skill: 'gone', agent: 'codex', message: 'v'}]};
assert.strictEqual(api.conflictKeys().size, 4);
api.discardConflicts();
assert.deepStrictEqual(JSON.parse(JSON.stringify(reverted)), [[['b', 'c'], 'codex', false], [['d'], 'claude', true]]);
// 忙碌时不动。
reverted.length = 0;
context.state.pending = {conflicts: [{skill: 'b', agent: 'codex', message: 'x'}]};
context.writeBusy = {kind: 'job'};
api.discardConflicts();
assert.strictEqual(reverted.length, 0);
context.writeBusy = null;
"""


BAR_SCRIPT = r"""
const fs = require('fs'), vm = require('vm'), assert = require('assert');
const source = fs.readFileSync('skill_pilot/web/static/app.js', 'utf8');
const cut = (from, to) => { const a = source.indexOf(from); const b = source.indexOf(to, a); assert.ok(a >= 0 && b > a, from); return source.slice(a, b); };
const slice = cut('function renderSkillsActionBar(', '/* 拨开关：')
  + '\n' + cut('const conflictKeys = ', '/* 只放弃标出冲突')
  + '\n' + cut('function renderPick(', '\n}\n') + '\n}\n';
const els = {};
const el = id => els[id] || (els[id] = {id, hidden: false, disabled: false, textContent: '', innerHTML: '', value: ''});
let bar = null, changes = [];
const context = {
  $: el, state: {page: 'skills', table: {skills: [], write_allowed: true}, agents: [{id: 'codex', name: 'Codex'}], pending: null},
  pendingChanges: () => changes, hideActionBar() { bar = null; }, showActionBar(opts) { bar = opts; },
  autoAddedBy: () => '', assignedAfter: () => false, titleOf: name => name, escape: s => String(s), swatch: () => '',
  pathLabel: s => s, changeSummary: () => '摘要', feedbackButton: () => '', jobsBlocked: () => false,
  previewBusy: false, previewProblem: null, assignmentSubmitting: false, writeBusy: null,
  storeCandidates: [], storePick: {selected: new Map()}, storePickRowHtml: () => '', emptyInner: () => '',
};
vm.createContext(context);
vm.runInContext(slice + '\nthis.renderSkillsActionBar = renderSkillsActionBar; this.renderPick = renderPick;', context);
const label = text => bar.buttons.find(b => b.label.startsWith(text));

// 一处改动走不通、同一处挂两条原因：只算 1 处，不出现「其余 0 处」。
changes = [{skill: 'a', agent: 'codex', enabled: true}];
context.state.pending = {conflicts: [{skill: 'a', agent: 'codex', message: 'x'}, {skill: 'a', agent: 'codex', message: 'y'}]};
context.renderSkillsActionBar();
assert.strictEqual(bar.note, '有 1 处走不通，原因已在下方标出；放弃这几处即可。');
assert.ok(label('放弃走不通的 1 处'));
assert.strictEqual(label('应用更改').disabled, true);
// 三处里一处走不通：其余 2 处。
changes = [{skill: 'a', agent: 'codex', enabled: true}, {skill: 'b', agent: 'codex', enabled: true}, {skill: 'c', agent: 'codex', enabled: false}];
context.renderSkillsActionBar();
assert.strictEqual(bar.note, '有 1 处走不通，原因已在下方标出；放弃这几处后即可应用其余 2 处。');
assert.strictEqual(label('放弃走不通的').disabled, false);
// 忙碌时放弃按钮也置灰。
context.writeBusy = {kind: 'job'};
context.renderSkillsActionBar();
assert.strictEqual(label('放弃走不通的').disabled, true);
context.writeBusy = null;
// 没有冲突：照常可应用。
context.state.pending = {conflicts: []};
context.renderSkillsActionBar();
assert.strictEqual(label('应用更改 (3)').disabled, false);
assert.ok(!label('放弃走不通的'));

// 推荐选择：已选里有不在搜索结果的，写明数量。
context.storeCandidates = [{name: 'x'}, {name: 'y'}, {name: 'z'}];
context.storePick.selected = new Map([['x', {}], ['z', {}]]);
els['store-pick-search'] = {value: 'y'};
context.renderPick();
assert.strictEqual(els['store-publish-message'].textContent, '已选 2 个，其中 2 个不在当前搜索结果，仍会一起推荐。');
assert.strictEqual(els['store-publish-next'].textContent, '下一步：核对 2 个');
els['store-pick-search'].value = '';
context.renderPick();
assert.strictEqual(els['store-publish-message'].textContent, '');
"""


class UnifiedSelectionStaticTests(unittest.TestCase):
    def test_conflict_counts_and_publish_hidden_count(self):
        result = subprocess.run(['node', '-e', BAR_SCRIPT], cwd=STATIC.parents[2], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_cleanup_hidden_tag_selection_and_conflict_discard(self):
        result = subprocess.run(['node', '-e', SCRIPT], cwd=STATIC.parents[2], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_apply_waits_for_conflicts_and_dialogs_mention_hidden(self):
        source = (STATIC / 'app.js').read_text()
        self.assertIn('blocked.size > 0 || assignmentSubmitting', source)
        self.assertIn("cleanupHiddenLine(hidden, '撤下')", source)
        self.assertIn("cleanupHiddenLine(hidden, '删除')", source)
        self.assertIn("cleanupHiddenLine(cleanupHidden(skills), '恢复')", source)
        self.assertIn('仍会一起推荐', source)


if __name__ == '__main__':
    unittest.main()
