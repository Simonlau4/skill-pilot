"""多技能 × 多 Agent 批量分配：勾选跨搜索和 Agent 保留，「启用到…」一次放进待应用栏。"""
import subprocess
import unittest

from tests.test_nav_static import STATIC


SCRIPT = r"""
const fs = require('fs'), vm = require('vm'), assert = require('assert');
const source = fs.readFileSync('skill_pilot/web/static/app.js', 'utf8');
const cut = (from, to) => { const a = source.indexOf(from); const b = source.indexOf(to, a); assert.ok(a >= 0 && b > a, from); return source.slice(a, b); };
const slice = cut('const skillSelectionBoxes = ', '/* 右边顶部：agent 名字')
  + '\n' + cut("$('skills-select-all').addEventListener", '/* 筛选：点已选中的就取消。 */');

const handlers = {};
function el(id, extra = {}) {
  return Object.assign({id, hidden: false, disabled: false, checked: false, indeterminate: false, open: false,
    textContent: '', innerHTML: '', value: '', returnValue: '', dataset: {}, tabIndex: 0,
    addEventListener(type, fn) { handlers[id + ':' + type] = fn; }, focus() {},
    showModal() { this.open = true; }, close(value) { this.open = false; this.returnValue = value; }}, extra);
}
const els = {};
for (const id of ['skills-selection', 'skills-select-all', 'skills-selected-count', 'skills-selection-clear',
  'skills-assign-to', 'skills-stage-selected', 'skills-select-like', 'assign-to-ok', 'assign-to-summary',
  'assign-to-dialog', 'assign-to-skills', 'assign-to-cancel', 'action-summary']) els[id] = el(id);
// 对话框里的 Agent 勾选框：从 innerHTML 解析出来，checked 状态可改。
let agentBoxes = [];
els['assign-to-agents'] = el('assign-to-agents', {querySelectorAll: () => agentBoxes.filter(box => box.checked)});
// Object.assign 不会带上读写器，这里单独定义：写入 innerHTML 时解析出勾选框。
Object.defineProperty(els['assign-to-agents'], 'innerHTML', {
  set(html) { this._html = html; agentBoxes = [...html.matchAll(/data-assign-to="([^"]+)"([^>]*)>/g)]
    .map(m => ({dataset: {assignTo: m[1]}, checked: m[2].includes(' checked'), disabled: m[2].includes(' disabled')})); },
  get() { return this._html; },
});
// 技能列表：visible 是显示的行，boxed 是其中有勾选框的。
let visible = [], boxed = null;
const listBoxes = () => (boxed || visible).map(name => ({dataset: {skillSelect: name}, checked: false, disabled: false}));
let currentBoxes = [];
els['skills-list'] = el('skills-list', {querySelectorAll(selector) {
  if (selector === '[data-skill-select]') return (currentBoxes = listBoxes());
  if (selector === '[data-row]') return visible.map(name => ({dataset: {row: name}}));
  return [];
}});
const skills = ['a', 'b', 'c', 'd', 'e', 'ext'].map(name => ({name, read_only: name === 'ext', user_disabled: name === 'e' ? ['agy'] : []}));
const staged = [], toasts = [];
const context = {
  els, staged, toasts,
  $: id => els[id],
  state: {
    table: {write_allowed: true, skills},
    skillIndex: new Map(skills.map(skill => [skill.name, skill])),
    agents: [{id: 'codex', name: 'Codex'}, {id: 'claude', name: 'Claude'}, {id: 'agy', name: 'Antigravity'}],
    draft: {a: ['claude'], b: ['claude', 'agy'], c: [], d: [], e: []},
    skillSelected: new Set(), tab: 'off', agent: 'codex',
  },
  writeBusy: null, blocked: false, busyCells: new Set(),
  jobsBlocked: () => context.blocked,
  assignmentJobAt: (name, agent) => context.busyCells.has(name + '|' + agent) ? {} : null,
  // 用真正的转义函数，下面会验证名字里的尖括号被转掉。
  escape: value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])),
  swatch: () => '', nameOf: id => id,
  confirmItems: items => items.map(item => `<li>${item.name}</li>`).join(''),
  toast: item => toasts.push(item),
  renderTagsBatchButton() {},
  changeAssignments(names, agentId, enabled) {
    const kept = names.filter(name => !context.busyCells.has(name + '|' + agentId));
    if (kept.length) staged.push({names: kept, agentId, enabled});
    return kept.length > 0;
  },
};
context.assignedAfter = (name, agentId) => (context.state.draft[name] || []).includes(agentId);
context.state.saved = JSON.parse(JSON.stringify(context.state.draft));
context.assignedNow = (name, agentId) => (context.state.saved[name] || []).includes(agentId);
context.currentAgent = () => context.state.agents.find(agent => agent.id === context.state.agent);
vm.createContext(context);
vm.runInContext(slice + '\nthis.api = {renderSkillSelection, batchAdds, batchSplit, likeCandidates, stageBatchAssignments, openAssignTo, finishAssignTo, renderAssignTo};', context);
const api = context.api;
const sel = context.state.skillSelected;
const codex = () => context.currentAgent();
const count = () => els['skills-selected-count'].textContent;
const reset = () => { sel.clear(); staged.length = 0; toasts.length = 0; context.busyCells = new Set(); context.blocked = false; boxed = null; };

// 1. 勾 a、b，搜索只剩 b：两个都还在，并说明 1 个不在当前列表；换 Agent 不清空。
visible = ['a', 'b', 'c', 'd'];
sel.add('a'); sel.add('b');
api.renderSkillSelection(codex());
assert.strictEqual(count(), '已选 2 个');
visible = ['b'];
api.renderSkillSelection(codex());
assert.strictEqual(count(), '已选 2 个，其中 1 个不在当前列表');
assert.strictEqual(els['skills-select-all'].checked, true);
context.state.agent = 'claude'; visible = ['a', 'b', 'c', 'd'];
api.renderSkillSelection(codex());
assert.deepStrictEqual([...sel].sort(), ['a', 'b']);
context.state.agent = 'codex';

// 2. 「全选当前列表」只增减眼前的，看不见的已选不动。
visible = ['c', 'd'];
api.renderSkillSelection(codex());
handlers['skills-select-all:change']({target: {checked: true}});
assert.deepStrictEqual([...sel].sort(), ['a', 'b', 'c', 'd']);
handlers['skills-select-all:change']({target: {checked: false}});
assert.deepStrictEqual([...sel].sort(), ['a', 'b']);

// 3. 行还在但没有勾选框（待应用或处理中）：说清楚，不说成「不在当前列表」。
visible = ['a', 'b', 'c']; boxed = ['b', 'c'];
api.renderSkillSelection(codex());
assert.strictEqual(count(), '已选 2 个，其中 1 个待应用或处理中');
boxed = null;

// 4. 只读和已不在的移出；列表读取中不清理。
sel.add('ext'); sel.add('gone');
api.renderSkillSelection(codex());
assert.deepStrictEqual([...sel].sort(), ['a', 'b']);
const table = context.state.table; context.state.table = null; sel.add('gone');
api.renderSkillSelection(null);
assert.ok(sel.has('gone'));
context.state.table = table; sel.delete('gone');

// 5. 锁住时按钮禁用，并把原因写在看得见的文字里。
context.blocked = true;
api.renderSkillSelection(codex());
assert.strictEqual(els['skills-assign-to'].disabled, true);
assert.ok(count().endsWith('；正在处理其他改动，完成后可继续'));
context.blocked = false;
api.renderSkillSelection(codex());
assert.strictEqual(els['skills-assign-to'].disabled, false);

// 6. 参照其他 Agent 选：文案说清「有、这里还没有」；内容不变不重写选项。
assert.strictEqual(els['skills-select-like'].hidden, false);
assert.ok(els['skills-select-like'].innerHTML.includes('选中 Claude 有、这里还没有的 2 个'));
assert.deepStrictEqual(context.api.likeCandidates('codex', 'agy'), []);
context.state.draft.e = ['codex'];
assert.deepStrictEqual(context.api.likeCandidates('codex', 'agy'), [], '已由你停用的不算进参照');
context.state.draft.e = [];
els['skills-select-like'].innerHTML = 'SENTINEL';
api.renderSkillSelection(codex());
assert.strictEqual(els['skills-select-like'].innerHTML, 'SENTINEL', '选项没变时不重写');

// 7. 归类：已启用、正在处理、已由你停用分别计数。
reset();
context.busyCells = new Set(['c|claude']);
assert.deepStrictEqual(JSON.parse(JSON.stringify(api.batchSplit(['a', 'b', 'c', 'e', 'ext'], 'claude'))), {adds: ['e'], on: 2, busy: 1, off: 0});
assert.deepStrictEqual(JSON.parse(JSON.stringify(api.batchSplit(['a', 'b', 'e'], 'agy'))), {adds: ['a'], on: 1, busy: 0, off: 1});

// 8. 打开对话框：可添加页签默认勾当前 Agent，无新增的禁用，说明逐项写清。
reset();
for (const name of ['a', 'b', 'e']) sel.add(name);
context.state.tab = 'off';
api.openAssignTo();
const box = id => agentBoxes.find(item => item.dataset.assignTo === id);
assert.strictEqual(box('codex').checked, true);
assert.strictEqual(box('claude').checked, false);
assert.ok(els['assign-to-agents'].innerHTML.includes('新增 1 个，1 个已启用，1 个已由你停用，跳过'));
assert.ok(els['assign-to-agents'].innerHTML.includes('新增 1 个，2 个已启用'));
assert.ok(els['assign-to-skills'].innerHTML.includes('查看已选的 3 个技能'));
assert.strictEqual(els['assign-to-ok'].textContent, '给 1 个 Agent 启用（共 3 处）');
box('agy').checked = true;
handlers['assign-to-agents:change']();
assert.strictEqual(els['assign-to-ok'].textContent, '给 2 个 Agent 启用（共 4 处）');

// 9. 取消：不放进待应用栏，选择保留。
els['assign-to-dialog'].close('cancel');
handlers['assign-to-dialog:close']();
assert.strictEqual(staged.length, 0);
assert.strictEqual(sel.size, 3);

// 10. 确认时被锁住：提示一句，选择保留，不放进待应用栏。
api.openAssignTo(); box('agy').checked = true;
context.blocked = true;
els['assign-to-dialog'].close('ok');
handlers['assign-to-dialog:close']();
assert.strictEqual(staged.length, 0);
assert.strictEqual(sel.size, 3);
assert.ok(toasts[0].text.includes('选择已保留'));
context.blocked = false;

// 11. 确认：每个 Agent 只放真正新增的，停用的不碰，未选 Agent 不动；然后清空选择。
api.openAssignTo(); box('agy').checked = true;
els['assign-to-dialog'].close('ok');
handlers['assign-to-dialog:close']();
assert.deepStrictEqual(JSON.parse(JSON.stringify(staged)), [
  {names: ['a', 'b', 'e'], agentId: 'codex', enabled: true},
  {names: ['a'], agentId: 'agy', enabled: true},
]);
assert.strictEqual(sel.size, 0);

// 11b. 装好后直接传入的一批：确认后只去掉这一批，用户另外勾着的保留。
reset(); sel.add('a'); sel.add('c');
assert.strictEqual(api.stageBatchAssignments(['a'], ['agy']), 1);
assert.deepStrictEqual([...sel], ['c']);

// 12. 「已启用」页签不预勾任何 Agent。
reset(); sel.add('c'); context.state.tab = 'on';
api.openAssignTo();
assert.ok(agentBoxes.every(item => !item.checked));
assert.strictEqual(els['assign-to-ok'].disabled, true);
els['assign-to-dialog'].close('cancel'); handlers['assign-to-dialog:close']();

// 13. 撤下：按钮上的数和真正处理的是同一批；处理中的留在选择里。
reset();
context.state.draft.c = ['codex']; context.state.draft.d = ['codex'];
context.state.saved.c = ['codex']; context.state.saved.d = ['codex'];
sel.add('c'); sel.add('d'); sel.add('a');
context.busyCells = new Set(['d|codex']);
api.renderSkillSelection(codex());
assert.strictEqual(els['skills-stage-selected'].textContent, '从 Codex 撤下 1 个');
handlers['skills-stage-selected:click']();
assert.deepStrictEqual(JSON.parse(JSON.stringify(staged)), [{names: ['c'], agentId: 'codex', enabled: false}]);
assert.deepStrictEqual([...sel].sort(), ['a', 'd']);

// 14. 只在草稿里待启用的不算进「撤下」：否则点下去其实是在取消看不到的草稿。
reset();
context.busyCells = new Set();
context.state.draft.b = ['claude', 'agy', 'codex'];
sel.add('b'); sel.add('c');
api.renderSkillSelection(codex());
assert.strictEqual(els['skills-stage-selected'].textContent, '从 Codex 撤下 1 个');

// 15. 名字会被转义：Agent 名里的尖括号不会变成页面元素。
reset(); sel.add('c');
const agy = context.state.agents[2];
agy.name = 'Anti<b>gravity';
api.openAssignTo();
assert.ok(els['assign-to-agents'].innerHTML.includes('Anti&lt;b&gt;gravity'), els['assign-to-agents'].innerHTML);
assert.ok(!els['assign-to-agents'].innerHTML.includes('<b>'));
els['assign-to-dialog'].close('cancel'); handlers['assign-to-dialog:close']();
agy.name = 'Antigravity';
"""


class BatchAssignStaticTests(unittest.TestCase):
    def test_selection_dialog_confirm_cancel_and_withdraw(self):
        result = subprocess.run(['node', '-e', SCRIPT], cwd=STATIC.parents[2], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_page_markup(self):
        source = (STATIC / 'app.js').read_text()
        html = (STATIC / 'index.html').read_text()
        self.assertNotIn('skillSelectionScope', source)
        for marker in ('id="skills-assign-to"', 'id="assign-to-dialog"', 'id="skills-selection-clear"',
                       'id="skills-select-like"', 'id="assign-to-skills"'):
            self.assertIn(marker, html)
        dialog = html[html.index('id="assign-to-dialog"'):html.index('</dialog>', html.index('id="assign-to-dialog"'))]
        # 说明文字在 .dialog-body 里才有灰色小字样式；「取消」不是提交按钮，回车落到「启用」。
        body = dialog[dialog.index('class="dialog-body"'):dialog.index('class="dialog-actions"')]
        self.assertIn('class="confirm-note"', body)
        self.assertIn('id="assign-to-cancel" type="button"', dialog)


if __name__ == '__main__':
    unittest.main()
