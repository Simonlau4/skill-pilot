"""体验与动效的约定：一次只问一件事、按下去有回应、同一类变化同一种节奏、减少动态效果时直接到位。"""
import re
import subprocess
import unittest

from tests.test_detail_focus_static import STATIC
from tests.test_team_static import block

SOURCE = (STATIC / 'app.js').read_text(encoding='utf-8')
CSS = (STATIC / 'app.css').read_text(encoding='utf-8')
HTML = (STATIC / 'index.html').read_text(encoding='utf-8')


def functions(*names):
    return '\n'.join(block(SOURCE, name) for name in names)


class UxStaticTests(unittest.TestCase):
    def run_script(self, source):
        # 脚本里有等不到的结果时，node 会当成正常结束；跑到最后一行才算通过。
        if '(async () => {' in source:
            source = source.replace('})().catch(', "  finished = true;\n})().catch(")
            source = "let finished = false;\nprocess.on('exit', code => { if (!code && !finished) { console.error('没有跑完'); process.exitCode = 1; } });\n" + source
        result = subprocess.run(['node', '-e', source], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_questions_wait_for_each_other(self):
        self.run_script(r"""
const assert = require('node:assert/strict');
let confirmQueue = Promise.resolve();
const open = [];
const askConfirm = options => new Promise((resolve, reject) => open.push({options, resolve, reject}));
""" + functions('function confirmDialog(') + r"""
(async () => {
  const tick = () => new Promise(setImmediate);
  const first = confirmDialog({title: '一'}), second = confirmDialog({title: '二'}), third = confirmDialog({title: '三'});
  await tick();
  assert.deepEqual(open.map(item => item.options.title), ['一'], '同时来两个问题时一次只问一个');
  open[0].resolve(true);
  assert.equal(await first, true);
  await tick();
  assert.deepEqual(open.map(item => item.options.title), ['一', '二']);
  open[1].reject(new Error('窗口打不开'));
  await assert.rejects(second);
  await tick();
  assert.equal(open.length, 3, '前一个出错不能堵住后面的');
  open[2].resolve(false);
  assert.equal(await third, false);
})().catch(error => { console.error(error); process.exit(1); });
""")

    def test_copied_shows_on_the_button_and_restores_after_repeat_clicks(self):
        self.run_script(r"""
const assert = require('node:assert/strict');
const copiedTimers = new WeakMap();
const timers = new Map(); let id = 0;
const setTimeout = fn => { timers.set(++id, fn); return id; };
const clearTimeout = key => timers.delete(key);
const icon = name => `[${name}]`, escape = value => value;
const resize = (element, side, change) => change();
""" + functions('function showCopied(') + r"""
const button = {innerHTML: '<b>复制</b>', isConnected: true};
showCopied(button);
assert.match(button.innerHTML, /已复制/);
showCopied(button, '已复制，去粘贴');
assert.match(button.innerHTML, /去粘贴/);
assert.equal(timers.size, 1, '连点时只留最后一次倒计时');
[...timers.values()][0]();
assert.equal(button.innerHTML, '<b>复制</b>', '连点以后也要换回最初的字，不能把「已复制」当成原文');
showCopied(null);
""")

    def test_project_dialog_checks_by_itself_and_adds_in_one_click(self):
        self.run_script(r"""
const assert = require('node:assert/strict');
const nodes = {};
const $ = id => nodes[id] ||= {id, value: '', textContent: '', innerHTML: '', hidden: true, open: true, disabled: false,
  focus() {}, close() { this.open = false; }, querySelector: () => ({})};
const projectDialogState = {mode: 'add', projectId: '', busy: false, preview: null};
let projectCheckTimer = null, wait = null, plan = {project: {name: 'demo', path: '/w/demo'}, copies: [], warnings: [], revision: 'r1'};
const setTimeout = fn => { wait = fn; return 1; }, clearTimeout = () => { wait = null; };
const calls = []; let previewError = null, applyError = null;
const api = async (path, body) => {
  calls.push([path, body]);
  if (path.endsWith('/preview')) { if (previewError) throw previewError; return structuredClone(plan); }
  return {id: 'op1', project: {id: 'p1', name: 'demo'}};
};
const escape = value => String(value), resize = (element, side, change) => change();
const refreshTable = async () => {}, pickProject = () => {}, undoOperation = () => {};
const runWrite = async ({work, onError}) => { try { if (applyError) throw applyError; return await work(); } catch (error) { onError(error); return null; } };
const paths = () => calls.map(call => call[0].split('/').slice(-2).join('/')).join(' ');
""" + functions('function resetProjectPreview(', 'function checkProjectPath(', 'function projectDialogBody(', 'function showProjectPlan(',
                'function renderProjectPreview(', 'async function submitProjectDialog(') + r"""
const submit = () => submitProjectDialog({preventDefault() {}});
(async () => {
  // 填好位置、停下来：自动核对；按一下就加好。
  $('project-path').value = ' /w/demo ';
  checkProjectPath();
  await wait();
  assert.equal(paths(), 'add/preview');
  assert.equal($('project-preview').hidden, false, '核对结果应直接显示');
  await submit();
  assert.equal(paths(), 'add/preview add/apply');
  assert.deepEqual(calls[1][1], {path: '/w/demo', revision: 'r1', confirmed: true});
  assert.equal($('project-dialog').open, false);

  // 手快，没等核对就按：没有要先知道的事，也是一下做完。
  calls.length = 0; $('project-dialog').open = true; resetProjectPreview();
  await submit();
  assert.equal(paths(), 'add/preview add/apply');

  // 有内容不同的副本而人还没看到：先停下来给看，再按一次才加。
  calls.length = 0; $('project-dialog').open = true; resetProjectPreview();
  plan = {...plan, copies: [{state: 'different'}]};
  await submit();
  assert.equal(paths(), 'add/preview');
  assert.equal($('project-dialog').open, true);
  assert.match($('project-preview').innerHTML, /内容不同/);
  await submit();
  assert.equal(paths(), 'add/preview add/apply');

  // 还没填完时读不到：不报错；按下去才说哪里不对。
  calls.length = 0; $('project-dialog').open = true; previewError = new Error('没有这个文件夹。');
  $('project-path').value = '/w/de';
  checkProjectPath();
  await wait();
  assert.equal($('project-dialog-error').hidden, true, '打字途中不应报错');
  await submit();
  assert.equal($('project-dialog-error').textContent, '没有这个文件夹。');
  assert.equal(projectDialogState.busy, false);

  // 写入没成：窗口留着，原因写在窗口里，下次重新核对。
  previewError = null; applyError = new Error('内容已变化，请重试。'); plan = {...plan, copies: []};
  await submit();
  assert.equal($('project-dialog').open, true);
  assert.equal($('project-dialog-error').textContent, '内容已变化，请重试。');
  assert.equal(projectDialogState.preview, null, '没成以后不能拿旧的核对结果再交一次');
})().catch(error => { console.error(error); process.exit(1); });
""")

    def test_unify_looks_up_sources_without_locking_the_page(self):
        start = SOURCE.index("$('new-absorb').addEventListener('click', ")
        self.run_script(r"""
const assert = require('node:assert/strict');
let click; const button = {};
const $ = () => ({addEventListener: (name, fn) => { click = fn; }});
let absorbing = false, absorbSources = null, answer, conflicts = [];
const events = [];
const api = async path => {
  events.push(path.split('/').pop());
  if (path.endsWith('/sources')) return new Promise((resolve, reject) => { answer = {resolve, reject}; });
  return {skills: ['one'], conflicts, revision: 'r' + events.length};
};
const renderNewSkills = () => {}, refreshEverything = async () => {}, toast = item => events.push('toast:' + item.text);
const chooseAbsorb = () => events.push('choose');
const applyAbsorb = async review => events.push('apply:' + review.revision);
const tick = () => new Promise(setImmediate);
""" + functions('function findAbsorbSources(') + SOURCE[start:SOURCE.index('\n});\n', start) + 4] + r"""
(async () => {
  const first = click({currentTarget: button});
  await tick();
  assert.deepEqual(events, ['preview', 'sources']);
  await click({currentTarget: button});
  assert.equal(events.length, 2, '还在查时再按不能重复开始');
  answer.resolve({});
  await first;
  assert.deepEqual(events, ['preview', 'sources', 'preview', 'apply:r3'], '查完按最新状态重新核对，再写入');

  events.length = 0;
  const failed = click({currentTarget: button});
  await tick();
  answer.reject(new Error('没有网络'));
  await failed;
  assert.equal(events.at(-1), 'apply:r3', '查不到来源也照样统一管理');

  // 有冲突要选时马上给选，不用等网络。
  events.length = 0; conflicts = [{}];
  await click({currentTarget: button});
  assert.deepEqual(events, ['preview', 'sources', 'choose']);
  assert.equal(absorbing, false);
})().catch(error => { console.error(error); process.exit(1); });
""")

    def test_a_submitted_job_is_checked_soon_then_every_second(self):
        self.run_script(r"""
const assert = require('node:assert/strict');
let jobsPollTimer = null, jobsPollSoon = 0; const waits = [];
let fire = null; const readJobs = () => {};
const setTimeout = (fn, ms) => { waits.push(ms); fire = fn; return waits.length; }, clearTimeout = () => {};
""" + functions('function scheduleJobsPoll(') + r"""
scheduleJobsPoll(); scheduleJobsPoll();
assert.deepEqual(waits, [1000], '平时每秒问一次，不重复排');
scheduleJobsPoll({fresh: true});
assert.equal(waits.at(-1), 150, '刚提交时不用等上一次的一秒');
for (let i = 0; i < 9; i++) { fire(); scheduleJobsPoll(); }
assert.equal(waits.filter(ms => ms === 150).length, 8, '勤问只有几次');
assert.equal(waits.at(-1), 1000);
""")

    def test_a_switch_replaces_the_previous_switch_message(self):
        self.run_script(r"""
const assert = require('node:assert/strict');
const TOAST_MAX = 3;
const classList = {contains: () => false};
const box = {children: [], prepend(item) { this.children.unshift(item); }};
const $ = () => box, play = () => null, rearrange = (b, key, change) => change();
const takeAway = item => { box.children = box.children.filter(node => node !== item); };
const item = (name, slot = '') => ({name, _slot: slot, classList,
  replaceWith(next) { box.children[box.children.indexOf(this)] = next; }});
""" + functions('function showToast(') + r"""
const names = () => box.children.map(node => node.name).join();
showToast(item('装好了'));
showToast(item('撤下甲', 'switch'));
showToast(item('启用甲', 'switch'));
assert.equal(names(), '启用甲,装好了', '开关的提示只留最新一条，别的提示不受影响');
showToast(item('更新了'));
showToast(item('启用乙', 'switch'));
assert.equal(names(), '更新了,启用乙,装好了');
""")

    def test_motion_helpers_move_what_stays_and_stop_for_reduced_motion(self):
        self.run_script(r"""
const assert = require('node:assert/strict');
let reduced = false;
const innerHeight = 800, MOVE_MARGIN = 200, itemMoves = new WeakMap();
const prefersReducedMotion = () => reduced;
const played = [];
const play = (item, frames, options = {}) => {
  if (reduced) return null;
  const motion = {item, frames, options, cancelled: false, cancel() { this.cancelled = true; }};
  played.push(motion);
  return motion;
};
""" + functions('function rearrange(', 'function takeAway(') + r"""
const row = (key, top) => ({key, top, style: {}, isConnected: true,
  getBoundingClientRect() { return {top: this.top, bottom: this.top + 40, left: 0, width: 300, height: 40}; },
  remove() { this.isConnected = false; box.children.splice(box.children.indexOf(this), 1); }});
const a = row('a', 0), b = row('b', 40), c = row('c', 80), far = row('far', 5000);
const box = {offsetHeight: 400, children: [a, b, c, far], getBoundingClientRect: () => ({top: 0, left: 0})};
for (const item of box.children) item.parentElement = box;
rearrange(box, item => item.key, () => { box.children = [b, a, c, far]; b.top = 0; a.top = 40; });
const moves = () => played.map(motion => `${motion.item.key}:${motion.frames[0].transform || motion.frames[0].opacity}`).join(' ');
assert.equal(moves(), 'b:translateY(40px) a:translateY(-40px)', '换了位置的滑过去，没动的和看不见的不碰');

played.length = 0;
const fresh = row('new', 120); fresh.parentElement = box;
rearrange(box, item => item.key, () => { box.children = [b, a, c, fresh, far]; });
assert.equal(moves(), 'new:0', '新来的只淡入');

played.length = 0;
takeAway(a);
assert.equal(a.inert, true, '正在离开的不能再点到');
assert.equal(a.isConnected, true);
played.at(-1).onfinish();
assert.equal(a.isConnected, false);

reduced = true; played.length = 0;
takeAway(b);
assert.equal(b.isConnected, false, '减少动态效果时直接拿走');
rearrange(box, item => item.key, () => { c.top = 0; });
assert.equal(played.length, 0);
""")

    def test_messages_at_the_bottom_leave_where_they_are(self):
        # 底部提示贴着窗口底边、从下往上排：收起一条，整组往下缩，离开的那条不能跟着掉下去。
        self.run_script(r"""
const assert = require('node:assert/strict');
const innerHeight = 800, MOVE_MARGIN = 200, itemMoves = new WeakMap();
const prefersReducedMotion = () => false;
const played = [];
const play = (item, frames) => { const motion = {item, frames, cancel() {}}; played.push(motion); return motion; };
""" + functions('function rearrange(', 'function takeAway(') + r"""
const HEIGHT = 50, BOTTOM = 780;
const box = {children: [], offsetHeight: 1, get firstElementChild() { return this.children[0]; }, get lastElementChild() { return this.children.at(-1); },
  flow() { return this.children.filter(item => item.style.position !== 'absolute'); },
  getBoundingClientRect() { return {top: BOTTOM - this.flow().length * HEIGHT, left: 0}; }};
const item = key => ({key, style: {}, isConnected: true, parentElement: box, getBoundingClientRect() {
  const top = this.style.position === 'absolute' ? box.getBoundingClientRect().top + parseFloat(this.style.top)
    : BOTTOM - (box.flow().indexOf(this) + 1) * HEIGHT;
  return {top, bottom: top + HEIGHT, left: 0, width: 300, height: HEIGHT};
}});
const [newest, middle, oldest] = box.children = ['newest', 'middle', 'oldest'].map(item);
const before = middle.getBoundingClientRect().top;
takeAway(middle);
assert.equal(middle.getBoundingClientRect().top, before, '在原地淡出');
const moved = played.filter(motion => motion.item === oldest && motion.frames[0].transform);
assert.equal(moved[0].frames[0].transform, 'translateY(-50px)', '上面那条滑下来补位');

// 最新的在窗口外时，后面看得见的照样要量。
played.length = 0;
const at = (key, top) => ({key, top, getBoundingClientRect() { return {top: this.top, bottom: this.top + HEIGHT}; }});
const low = at('low', 5000), high = at('high', 300);
box.children = [low, high];
rearrange(box, node => node.key, () => { high.top = 200; });
assert.deepEqual(played.map(motion => motion.item.key), ['high']);
""")

    def test_switching_again_continues_from_what_is_on_screen(self):
        self.run_script(r"""
const assert = require('node:assert/strict');
const shownContent = new WeakMap(), contentMoves = new WeakMap();
const getComputedStyle = () => ({opacity: '0.82', transform: 'matrix(1, 0, 0, 1, 0, 1.5)'});
const played = [];
const play = (box, frames) => { const motion = {frames, playState: 'running', cancel() { this.playState = 'idle'; }}; played.push(motion); return motion; };
""" + functions('function swapContent(') + r"""
const box = {};
swapContent(box, 'a');
assert.equal(played.length, 0, '第一次显示不用动');
swapContent(box, 'b');
assert.deepEqual(played[0].frames[0], {opacity: 0.4, transform: 'translateY(6px)'});
swapContent(box, 'c');
assert.deepEqual(played[1].frames[0], {opacity: '0.82', transform: 'matrix(1, 0, 0, 1, 0, 1.5)'}, '不退回去重来');
assert.equal(played[0].playState, 'idle');
played[1].playState = 'finished';
swapContent(box, 'd');
assert.equal(played[2].frames[0].opacity, 0.4);
""")

    def test_a_slow_single_switch_speaks_up_on_its_own(self):
        lines = [next(line for line in SOURCE.splitlines() if line.startswith(start))
                 for start in ('const QUIET_MS', 'const quietJobs', 'const jobQuiet')]
        self.run_script(r"""
const assert = require('node:assert/strict');
const jobActive = job => job.status === 'running';
const timers = [], drawn = [];
const setTimeout = (fn, ms) => timers.push([fn, ms]);
const state = {jobs: [{id: 'slow', status: 'running'}, {id: 'quick', status: 'running'}]};
const renderJobs = () => drawn.push('jobs'), renderJobState = () => drawn.push('rows');
""" + '\n'.join(lines) + functions('function keepJobQuiet(') + r"""
keepJobQuiet('slow'); keepJobQuiet('quick');
assert.equal(jobQuiet(state.jobs[0]), true);
state.jobs[1].status = 'done';
assert.deepEqual(timers.map(([, ms]) => ms), [QUIET_MS, QUIET_MS]);
timers[1][0]();
assert.deepEqual(drawn, [], '已经做完的不用再画');
timers[0][0]();
assert.deepEqual(drawn, ['jobs', 'rows'], '任务没有变化时轮询不会重画，要自己说出来');
assert.equal(jobQuiet(state.jobs[0]), false);
assert.equal(quietJobs.size, 0, '不留着用过的记录');
""")

    def test_undo_of_organizing_asks_only_when_it_would_take_later_changes(self):
        self.run_script(r"""
const assert = require('node:assert/strict');
let answers, asked, agree, sent;
const api = async (path, body) => { sent.push(body.revision || ''); const next = answers.shift(); if (next instanceof Error) throw next; return next; };
const confirmDialog = async options => { asked.push(options); return agree; };
const finishMigration = async (title, result) => result, migrationError = () => {};
const runWrite = async ({work}) => { try { return await work(); } catch { return null; } };
""" + functions('async function restoreBackup(') + r"""
const run = async (replies, yes, options) => { answers = replies; agree = yes; asked = []; sent = []; return restoreBackup('b', null, options); };
(async () => {
  assert.equal(await run([{restored: true}], false, {revision: 'r'}), true);
  assert.equal(asked.length, 0, '什么都没动过，直接退回');
  assert.equal(await run([{restored: false}, {restored: true}], true, {revision: 'r'}), true);
  assert.ok(asked[0].lines[0].includes('一起退掉') && asked[0].danger);
  assert.deepEqual(sent, ['r', '']);
  assert.equal(await run([{restored: false}], false, {revision: 'r'}), false, '不同意就不动，提示里的「撤销」留着');
  assert.deepEqual(sent, ['r']);
  assert.equal(await run([new Error('失败')], true, {revision: 'r'}), false, '没做成也要留着「撤销」');
  assert.equal(asked.length, 0);
  assert.equal(await run([{restored: true}], true), true);
  assert.equal(asked.length, 1, '从备份里还原照旧先问');
  assert.equal(await run([new Error('失败')], true), false);
})().catch(error => { console.error(error); process.exit(1); });
""")

    def test_first_run_list_grows_without_interrupting_the_person(self):
        self.run_script(r"""
const assert = require('node:assert/strict');
const nodes = new Map(), steps = [];
const $ = id => { if (!nodes.has(id)) nodes.set(id, {hidden: false, innerHTML: '', textContent: ''}); return nodes.get(id); };
let unticked = [];
const document = {querySelectorAll: () => unticked.map(id => ({dataset: {migrationAgent: id}}))};
const state = {agentsView: {managed: [], suggested: [], discovery: {running: true}}};
let migrationPlan = null, backupId = null;
const escape = value => value, nameOf = value => value, icon = () => '', hint = () => '';
const clearMigrationError = () => steps.push('clear');
""" + functions('function migrationChoices(', 'function renderMigrationChoices(', 'function migrationStep(',
                'function awaitingFirstOrganization(', 'function renderFirstRun(', 'function renderMigrationStatus(') + r"""
$('migration-review').hidden = true;
renderMigrationStatus();
assert.ok($('migration-agents').innerHTML.includes('正在找这台电脑上的 Agent…'));
assert.equal($('migration-preview').hidden, true, '还没得选时不给按钮');
state.agentsView.suggested = [{id: 'codex', name: 'Codex', profile_available: true}, {id: 'claude', name: 'Claude', profile_available: true}];
renderMigrationStatus();
assert.equal($('migration-preview').hidden, false);
assert.equal($('migration-agents').innerHTML.match(/ checked>/g).length, 2);
unticked = ['claude'];
renderMigrationStatus();
assert.ok(/"codex" checked>/.test($('migration-agents').innerHTML) && /"claude" >/.test($('migration-agents').innerHTML), '取消过的勾选要留着');
assert.deepEqual(steps, [], '正在选的时候，报错和步骤都不动');
migrationStep('review');
renderMigrationStatus();
assert.equal($('migration-review').hidden, false, '正在核对时不踢回第一步');
migrationStep('complete');
renderMigrationStatus();
assert.equal($('migration-select').hidden, false, '还原以后回到第一步');
state.agentsView = {managed: [], suggested: [], discovery: {running: false}}; unticked = [];
renderMigrationStatus();
assert.ok($('migration-agents').innerHTML.includes('还没找到 Agent'));
""")

    def test_a_write_does_not_wait_for_the_full_inventory(self):
        self.run_script(r"""
const assert = require('node:assert/strict');
const state = {page: 'skills', detail: 'one', inventory: {n: 0}};
let inventoryRequest = null, inventoryOutdated = false, scans = [];
const api = path => new Promise(resolve => scans.push(() => resolve({n: scans.length})));
const refreshTable = async () => {}, refreshLog = async () => {}, refreshAgents = async () => {}, loadCleanup = async () => {}, toast = () => {};
const renderDiagnostics = () => {}, renderDetail = () => {}, renderFooter = () => {}, setTask = () => {}, clearTask = () => {};
const tick = () => new Promise(setImmediate);
""" + functions('async function refreshInventory(', 'async function refreshEverything(') + r"""
(async () => {
  await refreshEverything();
  assert.equal(scans.length, 1, '盘点在后台读，写入不等它');
  await refreshEverything();
  assert.equal(scans.length, 1);
  const reading = inventoryRequest;
  scans[0](); await tick();
  assert.equal(scans.length, 2, '读到一半又写过，要再读一次');
  scans[1](); await reading;
  assert.deepEqual(state.inventory, {n: 2});
  assert.equal(inventoryRequest, null);
})().catch(error => { console.error(error); process.exit(1); });
""")

    def test_choosing_versions_waits_for_sources_before_locking_the_page(self):
        self.run_script(r"""
const assert = require('node:assert/strict');
const nodes = {'absorb-dialog': {open: true}, 'absorb-message': {}};
const $ = id => nodes[id];
let absorbSources = null, absorbReview = {selected: ['a'], conflicts: [{name: 'one'}], revision: 'old'}, latest, finish;
const events = [];
const api = async (path, body) => { events.push(body.selected.join()); return latest; };
const withBusy = async (button, text, work) => work();
const chooseAbsorb = review => { absorbReview = review; events.push('choose'); };
const escape = value => value, feedbackButton = () => '';
""" + functions('async function settleAbsorbReview(') + r"""
const wait = () => { absorbSources = new Promise(resolve => { finish = resolve; }); };
(async () => {
  const review = absorbReview;
  assert.equal(await settleAbsorbReview(review), review, '已经查完就直接用');
  wait(); latest = {...review, revision: 'new'};
  let waiting = settleAbsorbReview(review); finish();
  assert.equal((await waiting).revision, 'new', '等的时候别处改过，用最新的编号');
  wait(); waiting = settleAbsorbReview(review); nodes['absorb-dialog'].open = false; finish();
  assert.equal(await waiting, null, '关掉窗口就是不继续了');
  assert.deepEqual(events, ['a']);
  nodes['absorb-dialog'].open = true;
  wait(); latest = {...review, conflicts: [{name: 'one', changed: true}]};
  waiting = settleAbsorbReview(review); finish();
  assert.equal(await waiting, null);
  assert.deepEqual(events, ['a', 'a', 'choose'], '副本变了，请人重新选');
})().catch(error => { console.error(error); process.exit(1); });
""")

    def test_single_switch_does_not_flash_in_between_states(self):
        lines = [next(line for line in SOURCE.splitlines() if line.startswith(start))
                 for start in ('const QUIET_MS', 'const quietJobs', 'const jobQuiet', 'const jobCalm', 'const rowWaits')]
        self.run_script(r"""
const assert = require('node:assert/strict');
const jobActive = job => ['queued', 'running'].includes(job.status);
let now = 10000, single = true;
Date.now = () => now;
const quickApplying = () => single;
""" + '\n'.join(lines) + r"""
const job = {id: 'j', status: 'running'};
quietJobs.set('j', now + QUIET_MS);
assert.equal(jobCalm(job), true, '刚拨完开关时，开关本身就是回应');
now += QUIET_MS;
assert.equal(jobCalm(job), false, '超过一秒还没做完就要说');
assert.equal(jobCalm(null), false);
assert.equal(jobCalm({id: '别的任务', status: 'running'}), false);
assert.equal(rowWaits(true), false, '单个开关会自己写进去，不标「待应用」');
single = false;
assert.equal(rowWaits(true), true, '要人按「应用」的改动照常标出来');
assert.equal(rowWaits(false), false);
""")

    def test_phone_keeps_names_and_actions_readable(self):
        phone = '\n'.join(part[:part.index('\n}\n')] for part in CSS.split('@media (max-width: 720px) {')[1:] if '\n}\n' in part)
        self.assertRegex(phone, r'\.store-row-main \{ grid-column: 1 / -1;', '团队技能的名字在手机上独占一行')
        self.assertRegex(phone, r'\.action-buttons \{ flex: 1 1 100%; \}', '底部操作栏的按钮在手机上另起一行，不把说明挤成一条')

    def test_long_lists_only_lay_out_what_is_in_view(self):
        row = CSS[CSS.index('\n.skill-row {'):]
        self.assertIn('content-visibility: auto;', row[:row.index('\n}')])

    def test_one_set_of_durations_and_curves(self):
        root = CSS[CSS.index(':root {'):CSS.index('/* ---------- 基础')]
        for token in ('--motion-press', '--motion-quick', '--motion-base', '--motion-move', '--ease', '--ease-exit', '--ease-spring'):
            self.assertIn(token + ':', root)
        rest = re.sub(r'/\*.*?\*/', '', CSS[CSS.index('/* ---------- 基础'):], flags=re.S)
        for rule in re.findall(r'transition(?:-duration)?:[^;}]*', rest):
            self.assertNotRegex(rule, r'(?<![\w-])(?!0s)[\d.]+(?:ms|s)\b', '过渡的时长只用 --motion-* 这四档：' + rule)
        self.assertNotRegex(rest, r'cubic-bezier\(', '曲线只在 :root 里定')
        script = re.sub(r'/\*.*?\*/', '', SOURCE, flags=re.S)
        self.assertNotRegex(script, r'\.animate\([^)]*\d{2,}\s*[,}]', '脚本里的动效也按名字取时长')
        self.assertEqual(script.count('.animate('), 1, '动效都从 play() 走，减少动态效果才能一处管住')

    def test_reduced_motion_keeps_a_sign_of_work_in_progress(self):
        rule = CSS[CSS.index('@media (prefers-reduced-motion: reduce) {'):]
        rule = rule[:rule.index('\n}\n')]
        self.assertIn('transition: none !important; animation: none !important;', rule)
        self.assertIn('.btn[aria-busy="true"]', rule)
        self.assertIn('.task-track-busy .task-fill', rule)
        self.assertIn('animation: breathe', rule)

    def test_warnings_do_not_look_like_success(self):
        self.assertIn("warn: ' toast-warn'", block(SOURCE, 'function toast('))
        self.assertIn('.toast-warn {', CSS)

    def test_every_style_variable_is_defined(self):
        used = set(re.findall(r'var\((--[a-z0-9-]+)\)', CSS))
        defined = set(re.findall(r'(--[a-z0-9-]+)\s*:', CSS + SOURCE + HTML)) | set(re.findall(r"setProperty\('(--[a-z0-9-]+)'", SOURCE))
        self.assertEqual(used - defined, set())


if __name__ == '__main__':
    unittest.main()
