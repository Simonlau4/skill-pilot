"""装完直接接上「启用到…」：去启用按钮带上刚装好的技能名，到技能页后直接放进选 Agent 的窗口，不动原有勾选。"""
import subprocess
import unittest

from tests.test_nav_static import STATIC


SCRIPT = r"""
const fs = require('fs'), vm = require('vm'), assert = require('assert');
const source = fs.readFileSync('skill_pilot/web/static/app.js', 'utf8');
const cut = (from, to) => { const a = source.indexOf(from); const b = source.indexOf(to, a); assert.ok(a >= 0 && b > a, from); return source.slice(a, b); };
const slice = source.slice(source.indexOf('const escape = '), source.indexOf('const clone = '))
  + cut('const gotoNamesAttr = ', '/* 装上一个就打开它')
  + cut('function githubQueueAction(', 'function storeQueueRowHtml(')
  + cut('/* 默认针对已选的技能', '/* 关窗后的处理')
  + cut('async function gotoStoreTag(', '/* 队列里刚装好的技能');

const calls = [];
let table = {skills: []};
const index = () => new Map(table.skills.map(skill => [skill.name, skill]));
const dialog = {open: false, returnValue: 'x', _names: null, showModal() { this.open = true; calls.push(['dialog', [...this._names]]); }};
const context = {
  state: {page: 'skills', table, skillIndex: index(), skillSelected: new Set(['old']), tab: 'on', chip: 'x', tag: ''},
  $: id => id === 'assign-to-dialog' ? dialog : {value: 'search'},
  closeDetail() {}, showPage() {}, renderSkillTable() {}, toast(t) { calls.push(['toast', t.text]); },
  agent: {id: 'codex'}, currentAgent: () => context.agent, assignedNow: () => false, locked: false,
  skillSelectionLocked: () => context.locked,
  batchSelectable: name => Boolean(context.state.skillIndex.get(name)) && !context.state.skillIndex.get(name).read_only,
  renderAssignTo(names) { calls.push(['render', [...names]]); },
  failRefresh: false,
  async refreshTable() {
    calls.push(['refresh']);
    if (context.failRefresh) throw Object.assign(new Error('读不到'), {error_id: 'e1'});
    table = {skills: [{name: 'a', tags: ['包']}, {name: 'b', tags: ['包']}, {name: 'ro', tags: ['包'], read_only: true}]};
    context.state.table = table; context.state.skillIndex = index();
  },
};
vm.createContext(context);
vm.runInContext(slice + '\nthis.api = {gotoNamesAttr, gotoNames, githubQueueAction, gotoStoreTag, openAssignTo};', context);
const api = context.api;
const plain = value => JSON.parse(JSON.stringify(value));

// 名字能安全写进按钮再读回来（含引号等特殊字符），重复的去掉。
const attr = api.gotoNamesAttr(['a', 'b"x', 'a']);
const raw = attr.match(/data-store-goto-names="([^"]*)"/)[1]
  .replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&amp;/g, '&');
assert.deepStrictEqual(plain(api.gotoNames({dataset: {storeGotoNames: raw}})), ['a', 'b"x']);
assert.strictEqual(api.gotoNamesAttr([]), '');
assert.deepStrictEqual(plain(api.gotoNames({dataset: {storeGotoNames: 'not json'}})), []);
assert.deepStrictEqual(plain(api.gotoNames({dataset: {storeGotoNames: '{"a":1}'}})), []);
assert.deepStrictEqual(plain(api.gotoNames({dataset: {}})), []);
// GitHub 队列一次装上多个：按钮带上这几个名字。
assert.ok(api.githubQueueAction({tag: 'repo', installed: ['a', 'b']}).includes('data-store-goto-names='));

const reset = () => { calls.length = 0; dialog.open = false; context.locked = false; context.state.page = 'skills'; context.agent = {id: 'codex'}; };
(async () => {
  // 刚装好的还不在技能表：先补读，再只把这批里能启用的放进窗口（只读、已不在的不算）；原来的勾选不动。
  await api.gotoStoreTag('包', ['a', 'b', 'ro', 'gone']);
  assert.deepStrictEqual(plain(calls), [['refresh'], ['render', ['a', 'b']], ['dialog', ['a', 'b']]]);
  assert.deepStrictEqual([...context.state.skillSelected], ['old']);
  assert.strictEqual(context.state.tag, '包');
  assert.strictEqual(context.state.tab, 'off');
  // 标签已在表里，但有名字缺失：照样补读。
  reset();
  await api.gotoStoreTag('包', ['a', 'new-one']);
  assert.strictEqual(calls[0][0], 'refresh');
  // 没带名字（旧按钮）或名字全都无效：只按标签筛，不弹窗、不动勾选。
  for (const names of [[], ['gone', 'ro']]) {
    reset();
    await api.gotoStoreTag('包', names);
    assert.ok(!calls.some(call => call[0] === 'dialog'), JSON.stringify(calls));
    assert.deepStrictEqual([...context.state.skillSelected], ['old']);
  }
  // 读表失败：报错，不弹窗。
  reset();
  context.failRefresh = true;
  await api.gotoStoreTag('包', ['zzz']);
  assert.deepStrictEqual(plain(calls), [['refresh'], ['toast', '读不到']]);
  context.failRefresh = false;
  // 正在处理其他改动：说一声，不弹窗。
  reset();
  context.locked = true;
  await api.gotoStoreTag('包', ['a']);
  assert.deepStrictEqual(plain(calls), [['toast', '正在处理其他改动，完成后可在技能页继续启用。']]);
  // 读表期间已离开技能页、窗口已经开着、没有接入任何 Agent：都不弹。
  for (const setup of [() => { context.state.page = 'team'; }, () => { dialog.open = true; }, () => { context.agent = null; }]) {
    reset();
    setup();
    await api.gotoStoreTag('包', ['a']);
    assert.ok(!calls.some(call => call[0] === 'dialog' || call[0] === 'render'), JSON.stringify(calls));
  }
  // 平时的「启用到…」仍按已选的技能。
  reset();
  context.state.skillSelected = new Set(['a', 'ro']);
  api.openAssignTo();
  assert.deepStrictEqual(plain(calls), [['render', ['a']], ['dialog', ['a']]]);
  // 技能页按钮点击时会传入事件对象：不能当成名单，仍按已选的技能打开。
  reset();
  dialog.open = false;
  api.openAssignTo({type: 'click', target: {}});
  assert.deepStrictEqual(plain(calls), [['render', ['a']], ['dialog', ['a']]]);
})().catch(error => { console.error(error); process.exit(1); });
"""


class InstallThenAssignStaticTests(unittest.TestCase):
    def test_goto_enable_opens_assign_to_for_installed_and_keeps_selection(self):
        result = subprocess.run(['node', '-e', SCRIPT], cwd=STATIC.parents[2], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_every_enable_entry_carries_installed_names(self):
        source = (STATIC / 'app.js').read_text()
        self.assertEqual(source.count('${gotoNamesAttr('), 4)
        self.assertIn("gotoStoreTag(gotoTags.dataset.storeGotoTag, gotoNames(gotoTags))", source)
        self.assertIn("gotoStoreTag(button.dataset.storeGotoTag, gotoNames(button))", source)
        # 「启用到…」按钮不能把点击事件直接当名单传进去。
        self.assertNotIn("addEventListener('click', openAssignTo)", source)
        self.assertIn("$('skills-assign-to').addEventListener('click', () => openAssignTo());", source)


if __name__ == '__main__':
    unittest.main()
