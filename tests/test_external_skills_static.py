"""独立副本提示按技能计数，已有技能变化不能再显示为新安装。"""
import subprocess
import unittest

from tests.test_nav_static import STATIC, extract_function


class ExternalSkillsStaticTests(unittest.TestCase):
    def test_banner_distinguishes_new_and_existing_copies(self):
        source = (STATIC / 'app.js').read_text()
        script = extract_function(source, 'function renderNewSkills(') + r'''
const elements = new Map();
const $ = id => {
  if (!elements.has(id)) elements.set(id, {
    attributes: new Map(),
    setAttribute(name, value) { this.attributes.set(name, value); },
    removeAttribute(name) { this.attributes.delete(name); },
  });
  return elements.get(id);
};
let absorbing = false;
const hint = () => '';
const escape = value => value;
const pathLabel = value => value;
let writeBusy = null;
const state = {table: {new_skills: [], changed_skills: [], write_allowed: true}};
const fail = message => { throw new Error(message); };
renderNewSkills();
if (!$('new-banner').hidden) fail('没有独立副本时不应显示提醒');
const fresh = {name: 'new', relative: '.codex/skills/new', registered: false};
state.table.new_skills = [fresh, {...fresh, relative: '.claude/skills/new'}];
renderNewSkills();
if ($('new-text').innerHTML !== '发现 1 个还没统一管理的新技能') fail('多份新技能应只算一个');
if ($('new-absorb').textContent !== '统一管理') fail('新技能和已有技能用同一个说法');
const existing = {name: 'existing', relative: '.codex/skills/existing', registered: true, same_content: true};
state.table.new_skills = [];
state.table.changed_skills = [existing, {...existing, relative: '.claude/skills/existing', same_content: false}];
renderNewSkills();
if ($('new-text').innerHTML !== '1 个已有技能出现外部副本') fail('已有技能不能当成新安装，也不能按副本数计数');
if ($('new-absorb').textContent !== '统一管理') fail('已有技能应提示统一管理');
if ($('new-absorb').disabled) fail('核对完成后应可继续统一管理');
writeBusy = '正在收编…';
renderNewSkills();
if (!$('new-absorb').disabled) fail('正在写入时应保持禁用');
writeBusy = null;
renderNewSkills();
if ($('new-absorb').disabled) fail('写入结束后应重新启用按钮');
absorbing = true;
renderNewSkills();
if (!$('new-absorb').disabled || $('new-absorb').attributes.get('aria-busy') !== 'true') fail('正在查来源时不能重复点');
if (!$('new-text').innerHTML.includes('可以先忙别的')) fail('查来源要等一会儿，应说明不用等在这里');
absorbing = false;
renderNewSkills();
if ($('new-absorb').disabled || $('new-absorb').attributes.has('aria-busy')) fail('查完应恢复');
state.table.write_allowed = false;
renderNewSkills();
if (!$('new-absorb').disabled) fail('只读时不能统一管理');
state.table.write_allowed = true;
if (!$('new-list').innerHTML.includes('内容相同') || !$('new-list').innerHTML.includes('内容有变化')) fail('应显示各副本的内容状态');
state.table.new_skills = [fresh];
renderNewSkills();
if ($('new-text').innerHTML !== '发现 1 个还没统一管理的新技能；1 个已有技能出现外部副本') fail('混合出现时应分别计数');
for (const path of ['.codex/skills/new', '.codex/skills/existing', '.claude/skills/existing']) {
  if (!$('new-list').innerHTML.includes(path)) fail('明细不能遗漏副本位置');
}
'''
        result = subprocess.run(['node', '-e', script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('renderNewSkills();', extract_function(source, 'function renderBusyAreas('))

    def test_resolution_requires_choices_and_submits_the_reviewed_revision(self):
        source = (STATIC / 'app.js').read_text()
        script = extract_function(source, 'function renderAbsorbApply(')
        script += extract_function(source, 'async function applyAbsorb(')
        script += r'''
const elements = new Map();
let closed = false;
const $ = id => {
  if (!elements.has(id)) elements.set(id, {close: () => {closed = true;}});
  return elements.get(id);
};
const inputs = [{value: ''}, {value: 'store'}];
const document = {querySelectorAll: () => inputs};
let absorbReview = {revision: 'reviewed', skills: ['one', 'two'], selected: ['.agents/skills/one', '.agents/skills/two']};
let writeBusy = null;
const state = {table: {write_allowed: true, revision: 'changed-after-review'}};
const assert = (value, message) => {if (!value) throw Error(message);};
renderAbsorbApply();
assert($('absorb-apply').disabled, '没有选全版本不能提交');
inputs[0].value = '.agents/skills/one';
renderAbsorbApply();
assert(!$('absorb-apply').disabled, '选完版本应可提交');
writeBusy = 'writing';
renderAbsorbApply();
assert($('absorb-apply').disabled, '写入中不能重复提交');
writeBusy = null;
state.table.write_allowed = false;
renderAbsorbApply();
assert($('absorb-apply').disabled, '只读时不能提交');
state.table.write_allowed = true;
let submitted;
const api = async (path, body) => {submitted = {path, body}; return {id: 'operation'};};
const runWrite = async options => options.work();
const refreshEverything = async () => {};
(async () => {
  const choices = {one: inputs[0].value, two: 'store'};
  await applyAbsorb(absorbReview, choices, $('absorb-apply'));
  assert(submitted.path === '/api/absorb', '必须使用收编接口');
  assert(submitted.body.revision === 'reviewed', '不能用刷新后的编号冒充已核对版本');
  assert(submitted.body.choices === choices && submitted.body.confirmed, '提交必须包含所选版本');
  assert(submitted.body.selected.length === 2 && !submitted.body.all, '只统一管理核对过的那几份');
  assert(closed && absorbReview === null, '成功后结束核对');
})().catch(error => {console.error(error); process.exit(1);});
'''
        result = subprocess.run(['node', '-e', script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
