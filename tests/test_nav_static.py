"""页头导航和只读标记：只读本地文件，不启动看板，也不联网。"""
import re
import subprocess
import unittest
from pathlib import Path


STATIC = Path(__file__).resolve().parents[1] / 'skill_pilot' / 'web' / 'static'


def extract_function(source, signature):
    start = source.index(signature)
    opening = source.index('{', start)
    depth = 0
    for index in range(opening, len(source)):
        if source[index] == '{':
            depth += 1
        elif source[index] == '}':
            depth -= 1
            if depth == 0:
                return source[start:index + 1]
    raise AssertionError('没有找到完整的函数：' + signature)


class NavStaticTests(unittest.TestCase):
    def test_startup_links_are_consumed_once_and_open_only_supported_targets(self):
        source = (STATIC / 'app.js').read_text()
        start = extract_function(source, 'async function start(')
        self.assertLess(start.index("showPage('home')"), start.index('openStartupLink(teamReady)'))
        function = extract_function(source, 'async function openStartupLink(')
        script = function + r'''
const assert = require('node:assert/strict');
let location, actions;
const store = {
  cards: [{key: 'other', name: 'first-mile'}, {key: 'first-mile', name: 'alias'}],
  deliverables: [
    {key: 'deliverable:a:show', id: 'show', title: ' 商业展厅（内部） '},
    {key: 'deliverable:b:second', id: 'second', title: 'Other Demo'},
  ],
  discussions_supported: true,
};
const state = {};
const history = {replaceState: (_, __, url) => { location = new URL(url); }};
async function showPage(page) {
  state.page = page;
  location.hash = page;
  actions.push(page);
  if (page === 'team') {
    await Promise.resolve();
    state.store = store;
  }
}
const setStoreView = view => actions.push(view);
const openStoreDetail = key => actions.push(key);
const openDeliverable = (key, tab) => actions.push(key, tab);
const toast = ({text}) => actions.push(text);

async function check(target, expected, team = {configured: true, member: {name: '示例'}}) {
  location = new URL('http://localhost/?token=example#skills');
  if (target !== null) {
    location.searchParams.set('open', target);
    location.searchParams.set('extra', 'discard');
  }
  actions = [];
  delete state.store;
  delete state.team;
  await showPage('home');
  await openStartupLink(Promise.resolve().then(() => { state.team = team; }));
  assert.deepEqual(actions, ['home', ...expected], target);
  assert.equal(location.search, '?token=example');
  assert.equal(location.hash, '#' + state.page);
  actions = [];
  await showPage('home');
  await openStartupLink(Promise.resolve());
  assert.deepEqual(actions, ['home']);
}

(async () => {
  await check(null, []);
  await check('home', []);
  await check('team/skill/first-mile/extra', []);
  await check('team/deliverable//discuss', []);
  await check('skills', ['skills']);
  await check('team', ['team']);
  await check('team/skill/first-mile', ['team', 'first-mile']);
  await check('team/skill/FIRST-MILE', ['team', 'other']);
  for (const target of ['deliverable:a:show', 'show', '商业展厅（内部）', '商业展厅']) {
    await check('team/deliverable/' + target + '/discuss',
      ['team', 'deliverables', 'deliverable:a:show', 'discuss']);
  }
  await check('team/deliverable/other demo/discuss',
    ['team', 'deliverables', 'deliverable:b:second', 'discuss']);
  await check('team', ['请先在设置里连接团队分享站。'], {configured: false});
  await check('team/skill/first-mile', ['请先在设置里连接团队分享站。'], {configured: true});
  await check('team/skill/missing', ['team', '团队里没有找到链接指向的技能。']);
  store.deliverables.push({key: 'deliverable:a:another', title: '商业展厅（外部）'});
  for (const target of ['missing', '商业展厅']) {
    await check('team/deliverable/' + target + '/discuss',
      ['team', 'deliverables', '团队里没有找到链接指向的成品。']);
  }
  store.discussions_supported = false;
  await check('team/deliverable/show/discuss', ['team', 'deliverables', '当前团队分享站还没有讨论区。']);
})().catch(error => { console.error(error); process.exit(1); });
'''
        result = subprocess.run(['node', '-'], input=script, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_header_starts_at_home_and_start_always_shows_home(self):
        html = (STATIC / 'index.html').read_text()
        nav = re.search(r'<nav class="nav"[\s\S]*?</nav>', html)
        self.assertIsNotNone(nav, '页头导航不见了')
        items = re.findall(r'data-page="([^"]+)"[\s\S]*?<span>([^<]+)</span>', nav.group(0))
        self.assertEqual(items, [('home', '首页'), ('skills', '技能'), ('plugins', '插件'), ('cleanup', '清理'),
                                 ('team', '团队'), ('tools', '工具'), ('settings', '设置')])
        self.assertEqual(nav.group(0).count('class="nav-item"'), 7)
        # 「工具」和「团队」一样，连上分享站后才出现。
        self.assertIn('data-page="tools" hidden', nav.group(0))
        self.assertLess(nav.group(0).index('data-page="home"'), nav.group(0).index('data-page="skills"'))
        # 「团队」只在连上分享站后出现，默认藏着。
        self.assertRegex(nav.group(0), r'data-page="team" hidden')
        self.assertIn('data-page="home" aria-current="page"', nav.group(0))
        self.assertIn('id="brand-home"', html)
        self.assertIn('aria-label="回到首页"', html)
        self.assertIn('id="mode-badge"', html)
        self.assertIn('只读预览', html)

        source = (STATIC / 'app.js').read_text()
        self.assertIn("page: 'home'", source)
        self.assertNotIn('function placeFromHash(', source)
        self.assertNotIn('placeFromHash()', source)
        start = extract_function(source, 'async function start(')
        self.assertIn("showPage('home')", start)
        self.assertNotIn('startPlace', start)

        function = extract_function(source, 'function rememberPlace(')
        script = function + r'''
const state = {page: 'home', agent: null, settingsBlock: 'ai'};
const location = {pathname: '/', search: '?token=secret'};
let written = '';
const history = {replaceState: (unused, title, url) => { written = url; }};
rememberPlace();
if (!written.endsWith('#home')) { console.error('首页地址应记成 #home：' + written); process.exit(1); }
state.page = 'skills';
state.agent = 'Acme';
rememberPlace();
if (!written.endsWith('#skills/Acme')) { console.error('技能页地址没写对：' + written); process.exit(1); }
'''
        result = subprocess.run(['node', '-e', script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_home_section_and_gsap_scripts_are_wired(self):
        html = (STATIC / 'index.html').read_text()
        self.assertIn('id="page-home"', html)
        self.assertIn('id="home-guide"', html)
        self.assertIn('id="home-main"', html)
        self.assertIn('id="home-map"', html)
        self.assertIn('id="home-agents"', html)
        self.assertIn('id="home-todos"', html)
        self.assertIn('id="home-log"', html)
        # 页面脚本等待读取数据时，导航和内容也都停在首页。
        self.assertRegex(html, r'<section id="page-home" class="page-section">')
        self.assertRegex(html, r'<section id="page-skills" class="page-section" hidden>')
        self.assertRegex(html, r'<p id="home-loading"[^>]*role="status">正在读取技能…</p>')

        app = html.index('/app.js?token=__SESSION_TOKEN__')
        gsap = html.index('/vendor/gsap.min.js?token=__SESSION_TOKEN__')
        self.assertLess(gsap, app)
        # 首页下半截直接显示，不等滚到眼前才出现，所以不再需要滚动插件。
        self.assertNotIn('ScrollTrigger', html + (STATIC / 'app.js').read_text())
        for path in ('/vendor/gsap.min.js',):
            tag = re.search(r'<script[^>]*src="' + re.escape(path) + r'[^"]*"[^>]*>', html)
            self.assertIsNotNone(tag, path + ' 没有加载')
            self.assertIn('defer', tag.group(0), path + ' 应该用 defer')
        self.assertNotRegex(html, r'<script(?![^>]*\bsrc=)[^>]*>', '首页不能写内联脚本')

        for name, marker in (('gsap.min.js', 'GSAP 3.13.0'),):
            text = (STATIC / 'vendor' / name).read_text()
            self.assertTrue(text.startswith('/*!'), name + ' 开头的版权说明不见了')
            self.assertIn('@license', text[:400])
            self.assertIn(marker, text[:400])

        source = (STATIC / 'app.js').read_text()
        # 星图的点不进 Tab 顺序，鼠标照样能点；分组名按钮仍然可以 Tab 到。
        self.assertIn('class="home-dot ${kind}" tabindex="-1"', source)
        self.assertIn('class="home-cluster-name"', source)
        self.assertNotIn("$('home-map').addEventListener('focusin'", source)
        self.assertNotIn("$('home-map').addEventListener('focusout'", source)

    def test_program_messages_use_full_name_without_changing_backend_state(self):
        source = (STATIC / 'app.js').read_text()
        function = '\n'.join((extract_function(source, 'function programVersionLabel('),
                              extract_function(source, 'function renderProgram(')))
        script = function + r'''
const elements = new Map();
function $(id) {
  if (!elements.has(id)) elements.set(id, {setAttribute() {}, querySelector() { return this; }});
  return elements.get(id);
}
const tasks = new Map();
const setTask = (key, task) => tasks.set(key, task);
const clearTask = key => tasks.delete(key);
const renderProgramPopup = () => {};
const programChangesHtml = () => "";
const programText = value => value;
const homeVisible = false, programActionRunning = false, writeBusy = false;
let programUpdate = {phase: 'latest', message: 'SP 已是最新版本', write_allowed: true};
renderProgram();
if ($('program-message').textContent !== 'Skill Pilot 已是最新版本') throw new Error('版本提示仍显示旧简称');
if (programUpdate.message !== 'SP 已是最新版本') throw new Error('不应改写后台返回的数据');
programUpdate = {...programUpdate, phase: 'check', running: true, message: '正在检查 SP 版本'};
renderProgram();
if (tasks.get('self-update').text !== '正在检查 Skill Pilot 版本') throw new Error('页头进度仍显示旧简称');
programUpdate = {phase: 'latest', message: 'Skill Pilot 已是最新版本'};
renderProgram();
if ($('program-message').textContent !== programUpdate.message) throw new Error('完整名称不应重复替换');
programUpdate = {phase: 'idle'};
renderProgram();
if ($('program-message').textContent !== '从 Skill Pilot 官方项目获取新版') throw new Error('缺少默认提示');
'''
        result = subprocess.run(['node', '-e', script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_program_popup_markup_and_rail_removal(self):
        html = (STATIC / 'index.html').read_text()
        source = (STATIC / 'app.js').read_text()
        css = (STATIC / 'app.css').read_text()
        self.assertRegex(html, r'<aside id="program-update-popup"[^>]+role="dialog"[^>]+aria-modal="false"[^>]+hidden>')
        self.assertIn('aria-labelledby="program-popup-title"', html)
        self.assertIn('id="program-changes"', html)
        self.assertNotIn('railUpdateNote', source)
        self.assertNotIn('data-program-rail', source)
        rail = extract_function(source, 'function renderRailNotes(')
        self.assertIn('发现新 Agent', rail)
        self.assertNotIn('program', rail)
        self.assertIn("'#program-popup-action'", source)
        # 小弹窗、提示条都按底部操作栏的高度让位，读同一个变量。
        self.assertRegex(css, r'\.program-popup \{[^}]*bottom: var\(--above-action-bar, 24px\)')
        self.assertRegex(css, r'\.notices \{[^}]*bottom: var\(--above-action-bar, 24px\)')
        self.assertIn("setProperty('--above-action-bar'", extract_function(source, 'function positionProgramPopup('))
        self.assertIn('new ResizeObserver(positionProgramPopup)', source)
        self.assertIn('prefers-reduced-motion: reduce', css)

    def test_program_popup_states_dismissal_content_and_controls(self):
        source = (STATIC / 'app.js').read_text()
        functions = '\n'.join(extract_function(source, signature) for signature in (
            'function programText(', 'function programVersionLabel(', 'function programChangesHtml(',
            'function programPopupPhase(', 'function positionProgramPopup(', 'function renderProgramPopup(', 'function programNextAction(',
            'function dismissProgramPopup(', 'function renderProgram('))
        events = source[source.index("$('program-popup-close').addEventListener"):source.index('setInterval(() => { if (programUpdate.running')]
        script = r'''
const assert = require('node:assert/strict');
const nodes = new Map();
const $ = id => {
  if (!nodes.has(id)) {
    const classes = new Set();
    nodes.set(id, {hidden: true, innerHTML: '', offsetHeight: 150, events: {},
      classList: {add: x => classes.add(x), remove: x => classes.delete(x), contains: x => classes.has(x)},
      style: {setProperty(key, value) {this[key] = value}},
      setAttribute(key, value) {this[key] = value}, querySelector() {return this},
      contains(node) {return node === $('program-popup-close')},
      addEventListener(key, fn) {this.events[key] = fn}});
  }
  return nodes.get(id);
};
const escape = value => String(value).replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;');
const feedbackButton = id => id ? `<button data-feedback="${escape(id)}">反馈问题</button>` : '';
const programPopupDismissed = new Set();
let programPopupHideTimer = null, writeBusy = false, programFailedAction = '', reduced = true;
let programUpdate = {write_allowed: true, phase: 'available', available: true, target: 'one', latest: '2026-11-17',
  changes: ['改进显示 <script>', '修复更新'], changes_total: 12, changes_partial: false};
const prefersReducedMotion = () => reduced;
const timers = new Map(); let timerId = 0;
const setTimeout = fn => {timers.set(++timerId, fn); return timerId};
const clearTimeout = id => timers.delete(id);
const requestAnimationFrame = fn => fn();
const ResizeObserver = class {observe() {}};
const MutationObserver = class {observe() {}};
let focused = false, reloaded = 0, applied = null;
const notices = {style: {setProperty(key, value) {this[key] = value}}};
const document = {activeElement: {}, querySelector: selector => selector === '.notices' ? notices : {focus() {focused = true}},
  body: {style: {setProperty(key, value) {this[key] = value}}}};
const location = {reload() {reloaded++}};
const programAction = (action, button) => {applied = {action, button}};
const homeVisible = false, programActionRunning = false;
const setTask = () => {}, clearTask = () => {}, appendFeedback = () => {};
''' + functions + '\n' + events + r'''
const popup = $('program-update-popup');
renderProgram();
assert.equal(popup.hidden, false);
assert.equal(focused, false, '自动打开不能抢焦点');
assert.equal($('program-popup-title').textContent, 'Skill Pilot 发现新版本');
assert($('program-popup-body').innerHTML.includes('2026'));
assert.equal($('program-popup-action').textContent, '下载更新包');
assert.equal($('program-download').hidden, false);
assert.equal($('program-apply').hidden, true);
$('program-popup-action').events.click({currentTarget: $('program-popup-action')});
assert.equal(applied.action, 'download');
programUpdate.downloaded = true; renderProgram();
assert.equal($('program-popup-title').textContent, '更新包已下载');
assert.equal($('program-download').hidden, true);
assert.equal($('program-apply').hidden, false);
assert($('program-popup-body').innerHTML.includes('另有更早的 10 项改进'));
assert($('program-popup-body').innerHTML.includes('改进显示 &lt;script&gt;'));
assert($('program-popup-body').innerHTML.includes($('program-changes').innerHTML));
$('program-popup-action').events.click({currentTarget: $('program-popup-action')});
assert.equal(applied.action, 'apply');
assert.equal(applied.button, $('program-popup-action'));
$('program-popup-later').events.click();
assert.equal(popup.hidden, true);
renderProgram(); renderProgramPopup();
assert.equal(popup.hidden, true, '轮询或切页不得重新弹出');
programUpdate.target = 'two'; renderProgram();
assert.equal(popup.hidden, false, '新版应再提醒');
document.activeElement = $('program-popup-close');
$('program-popup-close').events.click();
assert.equal(popup.hidden, true); assert(focused);
programUpdate.target = 'three'; renderProgram();
let stopped = false, prevented = false;
popup.events.keydown({key: 'Escape', stopPropagation() {stopped = true}, preventDefault() {prevented = true}});
assert(stopped && prevented); assert.equal(popup.hidden, true);
programUpdate = {...programUpdate, target: 'four', write_allowed: false}; renderProgram();
assert.equal(popup.hidden, true, '只读不得弹出');
programUpdate = {...programUpdate, write_allowed: true, phase: 'apply', running: true}; renderProgram();
assert.equal(popup.hidden, false);
assert.equal($('program-popup-action').disabled, true);
assert.equal($('program-apply').disabled, true);
assert.equal($('program-popup-action').textContent, '请稍候…');
$('program-popup-later').events.click();
programUpdate = {...programUpdate, phase: 'ready', running: false, available: false}; renderProgram();
assert.equal(popup.hidden, false, '关闭升级中提醒后，完成仍应提醒');
assert.equal($('program-popup-action').textContent, '刷新生效');
assert($('program-popup-body').innerHTML.includes('技能、分配和个人设置都会保留'));
writeBusy = true; renderProgram();
assert.equal($('program-popup-action').disabled, true);
assert.equal($('program-refresh').disabled, true);
writeBusy = false; renderProgram();
$('program-popup-action').events.click({currentTarget: $('program-popup-action')});
assert.equal(reloaded, 1);
$('program-popup-later').events.click(); renderProgram();
assert.equal(popup.hidden, true, '稍后刷新应记住关闭状态');
programUpdate = {...programUpdate, phase: 'error', downloaded: false, error: 'SP 无法连接更新服务器', error_id: 'failure'};
programUpdate.failed_action = 'check'; renderProgram(); assert.equal(popup.hidden, true);
programUpdate.failed_action = 'apply'; programUpdate.downloaded = true; programUpdate.can_retry_apply = true;
renderProgram(); assert.equal(popup.hidden, false);
assert($('program-popup-body').innerHTML.includes('Skill Pilot 无法连接更新服务器'));
assert($('program-popup-body').innerHTML.includes('data-feedback="failure"'));
assert.equal($('program-popup-action').textContent, '重试安装');
assert.equal($('program-changes').hidden, true);
programUpdate.write_allowed = false; renderProgram(); assert.equal(popup.hidden, true);
assert(programChangesHtml({}).includes('包含功能改进与问题修复'));
assert(!programChangesHtml({changes: [], changes_partial: true}).includes('最新一项'));
assert(programChangesHtml({changes: ['优化列表'], changes_partial: true}).includes('（显示最新一项改动）'));
assert(!programChangesHtml({changes: ['fix: SP 修复 git diff、SHA hash、commit、symlink、TOML']}).match(/\b(SP|git|diff|SHA|hash|commit|symlink|TOML)\b/));
assert(programChangesHtml({changes: ['Improve popup']}).includes('功能改进与问题修复'));
$('action-bar').classList.add('is-open'); positionProgramPopup();
assert.equal(popup.style['--above-action-bar'], '178px');
assert.equal(notices.style['--above-action-bar'], '178px');
$('action-bar').classList.remove('is-open'); positionProgramPopup();
assert.equal(popup.style['--above-action-bar'], '24px');
assert.equal(notices.style['--above-action-bar'], '24px');
reduced = false; programUpdate = {...programUpdate, write_allowed: true, target: 'animated'};
renderProgram(); dismissProgramPopup();
assert.equal(popup.inert, true); assert.equal(popup.hidden, false);
programUpdate.target = 'newer'; renderProgram();
for (const callback of timers.values()) callback();
assert.equal(popup.hidden, false, '收起动画不能藏掉更新的提醒');
reduced = true; dismissProgramPopup();
programUpdate = {...programUpdate, phase: 'available', available: true, downloaded: false}; renderProgram();
assert.equal(popup.hidden, true, '关闭失败提醒后重查同一版本不能再弹出');
programUpdate = {...programUpdate, phase: 'ready', available: false}; renderProgram();
assert.equal(popup.hidden, false, '忽略版本不能隐藏升级完成提醒');

// 明确版本号展示：已是最新、发现新版、正在升级、待刷新生效、升级失败、只读与缺版本回退，且不出现内部技术词。
const jargon = /\b(git|hash|commit|sha|symlink|toml)\b/i;
programFailedAction = '';
programUpdate = {write_allowed: true, phase: 'idle', available: false, current_version: 'v1.0.0-1111111'};
renderProgram();
assert.equal($('program-version').hidden, false);
assert.equal($('program-version').textContent, '当前版本：v1.0.0-1111111');
assert.equal($('program-check').disabled, false);
assert(!jargon.test($('program-version').textContent));

programUpdate = {write_allowed: true, phase: 'latest', available: false,
  current_version: 'v1.0.0-1111111', latest_version: 'v1.0.0-1111111'};
renderProgram();
assert.equal($('program-version').textContent, '当前版本：v1.0.0-1111111');

programUpdate = {write_allowed: true, phase: 'available', available: true, target: 'v2-target',
  current_version: 'v1.0.0-1111111', latest_version: 'v1.0.0-2222222',
  changes: ['展示明确版本号'], changes_total: 1, changes_partial: false};
renderProgram();
assert.equal($('program-version').textContent, '当前版本：v1.0.0-1111111 · 目标版本：v1.0.0-2222222');
assert($('program-popup-body').innerHTML.includes('当前 v1.0.0-1111111 → 新版 v1.0.0-2222222'));
assert(!jargon.test($('program-popup-body').innerHTML));

programUpdate = {...programUpdate, phase: 'apply', running: true, available: false};
renderProgram();
assert.equal($('program-version').textContent, '当前运行：v1.0.0-1111111 · 正在升级至：v1.0.0-2222222');
assert($('program-popup-body').innerHTML.includes('当前 v1.0.0-1111111 → 新版 v1.0.0-2222222'));

programUpdate = {...programUpdate, phase: 'ready', running: false, available: false,
  current_version: 'v1.0.0-1111111', pending_version: 'v1.0.0-2222222', latest_version: 'v1.0.0-2222222'};
renderProgram();
assert.equal($('program-version').textContent, '当前运行：v1.0.0-1111111 · 待刷新生效：v1.0.0-2222222');
assert.equal($('program-check').disabled, true, '待刷新期间应禁用检查更新');
assert($('program-popup-body').innerHTML.includes('当前运行 v1.0.0-1111111 → 待刷新生效 v1.0.0-2222222'));
assert(!jargon.test($('program-version').textContent + $('program-popup-body').innerHTML));

// 升级失败时，设置页与小弹窗均明确展示「本次尝试升级至」目标版本。
programFailedAction = 'apply';
programUpdate = {write_allowed: true, phase: 'error', running: false, available: false, target: 'v2-fail',
  failed_action: 'apply', current_version: 'v1.0.0-1111111', latest_version: 'v1.0.0-2222222',
  error: '无法连接更新服务器', error_id: 'err-apply-1'};
renderProgram();
assert.equal($('program-version').textContent, '当前版本：v1.0.0-1111111 · 本次尝试升级至：v1.0.0-2222222');
assert($('program-popup-body').innerHTML.includes('当前 v1.0.0-1111111 · 本次尝试升级至 v1.0.0-2222222'));

// 只读模式保留当前版本并清晰说明只读限制，禁用检查和升级按钮。
programFailedAction = '';
programUpdate = {write_allowed: false, phase: 'idle', running: false, available: true,
  current_version: 'v1.0.0-1111111', latest_version: 'v1.0.0-2222222', message: '有新版，可以一键升级'};
renderProgram();
assert.equal($('program-version').textContent, '当前版本：v1.0.0-1111111');
assert($('program-message').textContent.includes('只读预览模式'));
assert.equal($('program-check').disabled, true);
assert.equal($('program-apply').hidden, true);
assert.equal($('program-changes').hidden, true);
assert.equal(popup.hidden, true);

// 读不到版本号时显示明确兜底文案。
programUpdate = {write_allowed: true, phase: 'idle', running: false, available: false, current_version: ''};
renderProgram();
assert.equal($('program-version').hidden, false);
assert.equal($('program-version').textContent, '当前版本：暂未读到版本');
'''
        result = subprocess.run(['node', '-e', script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_home_navigation_auto_checks_program(self):
        source = (STATIC / 'app.js').read_text()
        function = extract_function(source, 'function showPage(')
        script = function + r'''
let checks = 0;
async function autoCheckProgram() { checks++; }
function stopGithubDigestPolling() {}
function fail(message) { console.error(message); process.exit(1); }
const state = {page: 'skills', agent: 'Acme'};
let homeVisible = true;
let homeIntroPlayed = true;
const window = {scrollTo() {}};
const document = {
  querySelectorAll: () => [],
  querySelector: () => null,
};
const requestAnimationFrame = () => {};
function rememberPlace() {}
function glideSelection() {}
function renderCleanup() {}
function loadCleanup() {}
function renderSettings() {}
function enterTeam() {}
function renderHome() {}
function enterPage() {}
function homeHideTip() {}
function renderActionBar() {}
function scheduleFilterRailFit() {}

showPage('home');
if (checks !== 1) fail('回到首页应自动检查一次新版，实际 ' + checks);
showPage('skills');
showPage('cleanup');
showPage('settings');
showPage('team');
if (checks !== 1) fail('切到其他页不应再检查新版，实际 ' + checks);
showPage('home');
if (checks !== 2) fail('再次回到首页应再问一次，实际 ' + checks);
'''
        result = subprocess.run(['node', '-e', script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_auto_check_program_posts_and_falls_back_quietly(self):
        source = (STATIC / 'app.js').read_text()
        function = extract_function(source, 'async function autoCheckProgram(')
        script = function + r'''
const requests = [];
let mode = 'ok';
async function api(path, body) {
  if (body === undefined) throw new Error('自动检查应发 POST');
  requests.push({path, body});
  if (mode === 'fail') throw new Error('网络断了');
  return {available: true, running: false, phase: 'available', write_allowed: true};
}
let programUpdate = {running: false, phase: 'idle', available: false, write_allowed: false};
let renders = 0;
function renderProgram() { renders++; }
let refreshes = 0;
async function refreshProgramUpdate() { refreshes++; }
const touched = [];
function $(id) { touched.push(id); return {textContent: '', hidden: true}; }
function fail(message) { console.error(message); process.exit(1); }

(async () => {
  await autoCheckProgram();
  if (requests.length !== 1) fail('自动检查应只发一次请求，实际 ' + requests.length);
  if (requests[0].path !== '/api/program/auto-check') fail('自动检查的接口不对：' + requests[0].path);
  if (JSON.stringify(requests[0].body) !== '{}') fail('自动检查的请求体应为空对象：' + JSON.stringify(requests[0].body));
  if (programUpdate.available !== true) fail('后台返回的新版进度没有并进来');
  if (renders !== 1) fail('拿到进度后应重画一次，实际 ' + renders);
  if (refreshes !== 0) fail('成功时不应再读一次进度');

  mode = 'fail';
  renders = 0;
  await autoCheckProgram();
  if (refreshes !== 1) fail('接口出错时应退回读一次当前进度，实际 ' + refreshes);
  if (renders !== 0) fail('接口出错时不应重画成错误');
  if (touched.includes('program-error')) fail('接口出错时不应写页头错误');
  if (programUpdate.available !== true) fail('出错不应丢掉已有的新版进度');
})().catch(error => { console.error(error); process.exit(1); });
'''
        result = subprocess.run(['node', '-e', script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_home_todo_rules(self):
        source = (STATIC / 'app.js').read_text()
        function = extract_function(source, 'function homeTodos(')
        script = function + r'''
const homeNumber = value => Number(value || 0).toLocaleString('zh-CN');
function fail(message) { console.error(message); process.exit(1); }
function keys(items) { return items.map(item => item.key).join(','); }
function only(items, key) { return items.length === 1 && items[0].key === key; }

const checked = extra => homeTodos({llm_configured: true, updates: {review: {update_count: 0}, count: 0}, ...extra});

const never = checked({updates: {review: null, starting: false}});
if (!only(never, 'updates-unchecked')) fail('从没检查过时应只有「尚未检查技能更新」：' + keys(never));
if (never[0].label !== '立即检查' || never[0].action !== 'check-updates') fail('没检查过时应给「立即检查」按钮');

const checking = checked({updates: {starting: true, review: null}});
if (!only(checking, 'updates-checking')) fail('正在检查时应只有「正在检查更新」：' + keys(checking));
if (checking[0].action || checking[0].target) fail('正在检查时不应放按钮');

// 数量用当前技能表里还有新版的个数，不用 review.update_count（更新完一个以后它会变少）。
const found = checked({updates: {review: {running: false, total: 3, done: 3, update_count: 2}, count: 1}});
if (keys(found) !== 'updates-found') fail('有新版时应显示新版条：' + keys(found));
if (found[0].title !== '1 个技能有可用更新' || found[0].target !== 'skills/updates') fail('新版条应按当前表里的数量写：' + found[0].title);

const latest = checked({updates: {review: {running: false, total: 3, done: 3, update_count: 3}, count: 0}});
if (latest.length) fail('检查后没有新版时不应显示更新条：' + keys(latest));

const suggested = checked({suggested: ['Acme', '示例 agent']});
if (keys(suggested) !== 'suggested') fail('发现新 agent 时应显示接入条：' + keys(suggested));
if (!suggested[0].text.includes('Acme') || !suggested[0].text.includes('示例 agent')) fail('新 agent 条应写出名字');
if (suggested[0].target !== 'settings/agents') fail('新 agent 条应去设置的 agent 一块');

const aiPending = homeTodos({llm_configured: false, labels_pending: 4, updates: {review: {update_count: 0}}});
if (keys(aiPending) !== 'ai') fail('没设 AI 服务时应提醒：' + keys(aiPending));
if (aiPending[0].title !== '未配置 AI 整理服务' || aiPending[0].target !== 'settings/ai') fail('AI 提醒的标题或去处不对：' + JSON.stringify(aiPending[0]));
if (!aiPending[0].text.includes('4 个技能缺少中文名称或说明')) fail('有缺中文名的技能时应写数量：' + aiPending[0].text);
const aiNoPending = homeTodos({llm_configured: false, labels_pending: 0, updates: {review: {update_count: 0}}});
if (keys(aiNoPending) !== 'ai') fail('没设 AI 服务时应提醒：' + keys(aiNoPending));
if (aiNoPending[0].text !== '配置 AI 服务后，将自动为新技能生成中文名称、说明与用途分组。') fail('没有缺中文名的技能时说明不对：' + aiNoPending[0].text);
const aiConfigured = homeTodos({llm_configured: true, labels_pending: 5, updates: {review: {update_count: 0}}});
if (aiConfigured.length) fail('已经设置 AI 服务时不应提醒：' + keys(aiConfigured));

const fresh = checked({new_skills: 2});
if (keys(fresh) !== 'new-skills' || fresh[0].target !== 'skills') fail('有还没统一管理的新技能时应提醒，并带去技能页：' + JSON.stringify(fresh));
if (!fresh[0].title.includes('2 个')) fail('新技能条应写出数量：' + fresh[0].title);
if (fresh[0].tone !== 'warm' || suggested[0].tone === 'warm') fail('要处理的和只是建议的，色调要分开，总览里的数字只数前一种');

const withdrawn = checked({withdrawn: 3});
if (withdrawn.length) fail('撤下过的技能不是要处理的事，不应占一条：' + JSON.stringify(withdrawn));

const unset = checked({team: {configured: false, member: null}});
if (keys(unset) !== 'team' || unset[0].title !== '未连接团队分享站') fail('没连分享站时应提醒连接：' + JSON.stringify(unset));
if (unset[0].target !== 'settings/team') fail('没连分享站时应去设置的团队分享一块');
const connected = checked({team: {configured: true, member: {name: 'Acme'}}});
if (connected.length) fail('连上分享站后不应再占一条团队提醒：' + keys(connected));

const program = checked({program: {write_allowed: true, available: true, phase: 'idle',
  current_version: 'v1.0.0-1111111', latest_version: 'v1.0.0-2222222'}});
if (keys(program) !== 'program' || program[0].target !== 'settings/version') fail('SP 有新版时应去设置的版本一块：' + JSON.stringify(program));
if (!program[0].text.includes('v1.0.0-2222222') || !program[0].text.includes('v1.0.0-1111111')) fail('首页新版提醒应包含版本号：' + program[0].text);
const programReady = checked({program: {write_allowed: true, phase: 'ready',
  current_version: 'v1.0.0-1111111', pending_version: 'v1.0.0-2222222'}});
if (!programReady[0].text.includes('v1.0.0-2222222') || !programReady[0].text.includes('当前运行 v1.0.0-1111111')) fail('首页待刷新提醒应区分当前运行与待生效版本：' + programReady[0].text);
const programFailed = checked({program: {write_allowed: true, phase: 'error', failed_action: 'apply',
  current_version: 'v1.0.0-1111111', latest_version: 'v1.0.0-2222222'}});
if (!programFailed[0].text.includes('本次尝试升级至 v1.0.0-2222222') || !programFailed[0].text.includes('当前 v1.0.0-1111111')) fail('首页升级失败提醒应包含本次尝试升级目标版本：' + programFailed[0].text);
const programHidden = checked({program: {write_allowed: false, available: true, phase: 'idle'}});
if (programHidden.length) fail('不能升级时不应显示 SP 新版条');

const all = homeTodos({
  program: {write_allowed: true, phase: 'ready'},
  updates: {review: {running: false, total: 5, done: 5, update_count: 5}, count: 1},
  new_skills: 1,
  suggested: ['Acme'],
  llm_configured: false,
  labels_pending: 2,
  withdrawn: 2,
  team: {configured: false, member: null},
});
const expected = 'program,new-skills,updates-found,suggested,ai,team';
if (keys(all) !== expected) fail('条目顺序应按版本、新技能、更新、新 agent、AI、团队排：' + keys(all));

const none = checked({updates: {review: {running: false, total: 5, done: 5, update_count: 0}}, team: {configured: true, member: {name: 'Acme'}}});
if (none.length) fail('全都没有时不应有提醒条：' + keys(none));
'''
        result = subprocess.run(['node', '-e', script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_home_intro_stays_short_for_many_agents_and_groups(self):
        source = (STATIC / 'app.js').read_text()
        function = extract_function(source, 'function playHomeIntro(')
        script = '(function () {\n' + function + r'''
const window = {gsap: require(process.argv[1]).gsap};
const node = () => ({querySelector: () => ({}), querySelectorAll: () => []});
const hero = node();
let groupCount = 0;
hero.querySelectorAll = name => name === '.home-cluster-name' ? Array.from({length: groupCount}, node) : [];
const $ = id => id === 'home-hero' ? hero : node();
const document = {querySelector: node, querySelectorAll: () => [node(), node()]};
let state = {table: {skills: []}, agents: []};
let homeAgentCards = [], homeDots = [], homeIntroPlayed, homeIntroDone, homeIntroTimeline;
const homeMotionOn = true;
const homeSetNumbersZero = () => {};
const homeInUseCount = () => 0;
const homeCountTo = () => {};
for (const [groups, agents] of [[0, 0], [3, 4], [80, 60]]) {
  groupCount = groups;
  homeAgentCards = Array.from({length: agents}, node);
  state.agents = homeAgentCards;
  playHomeIntro();
  homeIntroTimeline.pause();
  const duration = homeIntroTimeline.totalDuration();
  homeIntroTimeline.kill();
  if (duration >= 2) throw new Error(`${groups} 个分组、${agents} 个 agent 的开场长达 ${duration} 秒`);
}
window.gsap.ticker.sleep();
})();
'''
        result = subprocess.run(['node', '-e', script, str(STATIC / 'vendor' / 'gsap.min.js')], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_unorganized_readonly_user_sees_badge(self):
        source = (STATIC / 'app.js').read_text()
        function = extract_function(source, 'async function refreshMigrationStatus(')
        script = function + r'''
const elements = new Map();
function $(id) {
  if (!elements.has(id)) elements.set(id, {hidden: true, disabled: false, textContent: ''});
  return elements.get(id);
}
const state = {table: null, writeAllowed: true};
let readOnly = true;
function renderMigrationMode() {}
function renderTeamSettings() {}
function migrationError(error) { throw error; }
async function api(path) {
  if (path !== '/api/status') throw new Error(path);
  return {read_only: readOnly};
}
function fail(message) { console.error(message); process.exit(1); }
(async () => {
  readOnly = true;
  state.table = null;
  state.writeAllowed = true;
  $('mode-badge').hidden = true;
  await refreshMigrationStatus();
  if ($('mode-badge').hidden !== false) fail('还没整理过、又是只读时，右上角应显示「只读预览」');
  if (state.writeAllowed !== false) fail('只读状态没有记下来');

  readOnly = false;
  state.table = null;
  $('mode-badge').hidden = true;
  await refreshMigrationStatus();
  if ($('mode-badge').hidden !== true) fail('还没整理过、但可以修改时，不应显示「只读预览」');

  readOnly = true;
  state.table = {write_allowed: false};
  $('mode-badge').hidden = false;
  await refreshMigrationStatus();
  if ($('mode-badge').hidden !== false) fail('已经整理过的只读标记不应被清掉');
})().catch(error => { console.error(error); process.exit(1); });
'''
        result = subprocess.run(['node', '-e', script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_deepseek_default_model_is_flash(self):
        source = (STATIC / 'app.js').read_text()
        start = source.index('const LLM_DEFAULTS = {')
        end = source.index('};', start) + 2
        script = source[start:end] + '''
if (JSON.stringify(LLM_DEFAULTS.deepseek) !== JSON.stringify(['https://api.deepseek.com', 'deepseek-flash'])) {
  throw new Error('Unexpected deepseek defaults: ' + JSON.stringify(LLM_DEFAULTS.deepseek));
}
'''
        result = subprocess.run(['node', '-e', script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_home_agent_cards_prevent_header_overlap(self):
        css = (STATIC / 'app.css').read_text()
        self.assertIn(
            '.home-agents { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(268px, 100%), 1fr)); gap: 14px; }',
            css,
        )
        self.assertIn('.home-agent-top { display: flex; justify-content: space-between; align-items: center; gap: 8px; width: 100%; min-width: 0; }', css)
        self.assertIn('.home-agent-name { display: flex; align-items: center; gap: 8px; flex: 1 1 auto; min-width: 0; font-weight: 600; }', css)
        self.assertIn('.home-agent-label { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }', css)
        self.assertIn('.home-agent-act { flex: 0 0 auto; max-width: 55%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;', css)

        source = (STATIC / 'app.js').read_text()
        render = extract_function(source, 'function renderHomeAgents(')
        script = render + r'''
const box = {
  innerHTML: '',
  querySelectorAll() { return []; },
  querySelector() { return null; },
};
const renderButtons = (container, markup) => { container.innerHTML = markup; };
let homeAgents = [];
let homeAgentCards = [];
let homeFocusedAgent = 'x';
const $ = id => { if (id !== 'home-agents') throw new Error(id); return box; };
const escape = v => String(v ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
const homeNumber = n => String(n);
const tokenText = n => String(n);
const homeAgentInfo = () => [
  {id: 'antigravity', name: 'Antigravity', activation: '需新开对话生效', count: 93, tokens: 9800, color: '#6D4BC2', shared: []},
  {id: 'custom', name: '豆包工作', activation: '', count: 1, tokens: 176, color: '#3D7A1F', shared: []},
];
renderHomeAgents();
if (!box.innerHTML.includes('<span class="home-agent-label">Antigravity</span>')) {
  throw new Error('Agent 名称缺少独立单行截断容器');
}
if (!box.innerHTML.includes('<span class="home-agent-act" title="需新开对话生效">需新开对话生效</span>')) {
  throw new Error('生效提示未完整渲染');
}
if (box.innerHTML.split('data-home-agent="custom"')[1].includes('home-agent-act')) {
  throw new Error('空生效提示不应渲染占位标签');
}
'''
        result = subprocess.run(['node', '-e', script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_plugins_page_matches_skills_design_system_and_filters(self):
        html = (STATIC / 'index.html').read_text(encoding='utf-8')
        section = re.search(r'<section id="page-plugins"[\s\S]*?</section>', html)
        self.assertIsNotNone(section, '插件页节点不见了')
        markup = section.group(0)
        self.assertNotIn('<h1>插件</h1>', markup)
        self.assertNotIn('plugin-layout', markup)
        for token in (
            'class="skills-split"',
            'class="rail"',
            'id="plugin-agents" class="rail-list"',
            'class="skills-main"',
            'id="plugin-head" class="agent-head"',
            'class="toolbar"',
            'id="plugin-search"',
            'id="plugin-tabs" class="segmented"',
            'id="plugin-refresh"',
            'class="skills-results plugin-results"',
            'class="skills-results-head"',
            'id="plugin-result-title"',
            'id="plugin-clear-filters"',
            'id="plugin-result-count"',
            'id="plugin-list" class="skills-list plugin-list"',
            'id="plugin-detail" class="plugin-detail"',
        ):
            self.assertIn(token, markup, f'插件页缺少统一样式钩子：{token}')
        self.assertIn('id="sp-chevron-down"', html)

        css = (STATIC / 'app.css').read_text(encoding='utf-8')
        self.assertIn('#agent-rail > .selection-plate, #plugin-agents > .selection-plate', css)
        plugin_css = css[css.index('/* ---------- 插件页：'):]
        self.assertNotRegex(plugin_css, r'#[0-9a-fA-F]{3,8}\b', '插件页新增样式不能硬编码色值')
        self.assertNotRegex(plugin_css, r'\brgba?\s*\(', '插件页新增样式不能硬编码 rgb/rgba 色值')

        source = (STATIC / 'app.js').read_text(encoding='utf-8')
        # 左栏和分段按钮都用同一块滑动底板；分段按钮按 .segmented 统一接入，不再一个个点名。
        self.assertIn("container.matches('.segmented, #agent-rail, #project-rail, #plugin-agents,", source)
        functions = '\n'.join(extract_function(source, sig) for sig in (
            'function pluginAgentColor(',
            'function pluginAgentTokens(',
            'function pluginLoadMax(',
            'function pluginLoadHtml(',
            'function filterPlugins(',
            'function pluginGroups(',
            'function pluginItemHtml(',
            'function pluginDetailHtml(',
            'function fitPluginSkills(',
            'function renderPlugins(',
        ))
        script = r'''
const assert = require('node:assert/strict');
const AGENT_COLORS = ['#2F5BD3', '#C4552B', '#6D4BC2'];
const state = {
  agents: [{id: 'codex', name: 'Codex'}, {id: 'claude', name: 'Claude'}],
  table: {write_allowed: true},
};
const agentColor = id => ({codex: '#2F5BD3', claude: '#C4552B'}[id] || '#6D4BC2');
const escape = v => String(v ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
const number = n => String(n ?? 0);
const tokenText = n => String(n ?? 0);
const icon = (name, extra = '') => `<svg class="ico${extra ? ' ' + extra : ''}"><use href="#sp-${name}"/></svg>`;
const hint = text => `<button type="button" class="hint" data-hint="${escape(text)}"></button>`;
const emptyInner = (name, text, extra = '') => `${icon(name, 'ico-lg')}<span>${escape(text)}</span>${extra}`;
const PLUGIN_SCOPE_HINT = 'scope-hint';
const PLUGIN_TOKEN_HINT = 'token-hint';
const pluginSwatch = (id, index = 0) => `<span class="swatch" style="--c:${pluginAgentColor(id, index)}"></span>`;
const pluginView = {agent: null, data: null, request: 0, picked: new Map(), openSkills: new Set(), shown: '', tab: 'all'};
const writeBusy = null;
const jobsBlocked = () => false;
let pendingRemoved = new Set();
const assignedAfter = (name, agent) => !pendingRemoved.has(name + '|' + agent);
const assignmentJobAt = () => null;
const plain = {hidden: false, classList: {toggle() {}}};
const document = {activeElement: null, querySelector: () => plain, querySelectorAll: () => []};
const swaps = [];
const swapContent = (container, scope) => swaps.push(scope);
const nodes = new Map();
const makeNode = id => ({
  id, innerHTML: '', textContent: '', value: '', placeholder: '', hidden: false, dataset: {},
  querySelector: () => null,
  querySelectorAll: () => [],
});
const $ = id => {
  if (!nodes.has(id)) nodes.set(id, makeNode(id));
  return nodes.get(id);
};
const renderButtons = (container, markup) => { container.innerHTML = markup; };
''' + functions + r'''
const sampleData = {
  write_allowed: true,
  agents: [
    {
      id: 'codex', name: 'Codex', plugin_count: 3, skill_count: 3, duplicate_count: 1,
      plugins: [
        {
          name: 'alpha-kit', skill_count: 2, description_tokens: 180, duplicate_count: 1,
          skills: [
            {name: 'dup-skill', description: '重复技能说明', description_tokens: 100, manual_only: false, local_duplicate: true},
            {name: 'manual-skill', description: '仅手动说明', description_tokens: 80, manual_only: true, local_duplicate: false},
          ],
        },
        {
          name: 'beta-tools', skill_count: 1, description_tokens: 120, duplicate_count: 0,
          skills: [
            {name: 'chart-helper', description: '图表渲染工具', description_tokens: 120, manual_only: false, local_duplicate: false},
          ],
        },
        {name: 'empty-pack', skill_count: 0, description_tokens: 0, duplicate_count: 0, skills: []},
      ],
    },
    {
      id: 'claude', name: 'Claude', plugin_count: 1, skill_count: 0, duplicate_count: 0,
      plugins: [{name: 'quiet-pack', skill_count: 0, description_tokens: 0, duplicate_count: 0, skills: []}],
    },
  ],
};

// 1. filterPlugins: 标签筛选 + 按插件名/技能名/说明搜索
const codex = sampleData.agents[0];
assert.equal(filterPlugins(codex, 'all', '').length, 3);
assert.equal(filterPlugins(codex, 'with-skills', '').length, 2);
assert.equal(filterPlugins(codex, 'duplicates', '').length, 1);
const bySkill = filterPlugins(codex, 'all', '图表');
assert.equal(bySkill.length, 1);
assert.equal(bySkill[0].plugin.name, 'beta-tools');
assert.deepEqual(bySkill[0].skills.map(skill => skill.name), ['chart-helper']);
const byPlugin = filterPlugins(codex, 'all', 'alpha');
assert.equal(byPlugin.length, 1);
assert.equal(byPlugin[0].skills.length, 2);
const named = {plugins: [{name: 'dev-1', title: '会议助手', summary: 'Take notes', skill_count: 0, duplicate_count: 0, skills: []}]};
assert.equal(filterPlugins(named, 'all', '会议').length, 1);
assert.equal(filterPlugins(named, 'all', 'notes').length, 1);

// 2. renderPlugins: 左侧栏不刷屏 "0 个重名"，头部带同款色点与 Token 分布条，重名插件与空插件分层清晰
pluginView.data = sampleData;
renderPlugins();
assert.equal(pluginView.agent, 'codex');
assert.ok($('plugin-agents').innerHTML.includes('1 个重名'));
assert.ok(!$('plugin-agents').innerHTML.includes('0 个重名'));
assert.ok($('plugin-head').innerHTML.includes('--c:#2F5BD3'));
assert.ok($('plugin-head').innerHTML.includes('单次对话插件占用约'));
assert.ok($('plugin-head').innerHTML.includes('在原 Agent 里安装或开关插件'));
assert.equal($('plugin-result-title').textContent, '全部插件');
assert.equal($('plugin-result-count').textContent, '3 个插件 · 3 个技能');
assert.equal($('plugin-clear-filters').hidden, true);
assert.ok($('plugin-list').innerHTML.includes('class="plugin-item is-empty"'));
assert.ok($('plugin-list').innerHTML.includes('1 个与本地重名'));
assert.match($('plugin-list').innerHTML, /data-plugin="alpha-kit" aria-current="true"/);
assert.ok($('plugin-tabs').innerHTML.includes('有重名'));
assert.equal($('plugin-detail').hidden, false);
assert.ok($('plugin-detail').innerHTML.includes('仅手动调用'));
assert.ok($('plugin-detail').innerHTML.includes('撤下本地版'));
assert.ok(!$('plugin-detail').innerHTML.includes('chart-helper'), '右边只放选中的那个插件');

// 3. 搜索与筛选空态
$('plugin-search').value = '图表';
renderPlugins();
assert.equal($('plugin-result-title').textContent, '全部插件 · 搜索结果');
assert.equal($('plugin-result-count').textContent, '1 个插件 · 1 个技能');
assert.equal($('plugin-clear-filters').hidden, false);
assert.match($('plugin-list').innerHTML, /data-plugin="beta-tools" aria-current="true"/);
assert.ok($('plugin-detail').innerHTML.includes('chart-helper'));

$('plugin-search').value = '不存在的插件';
renderPlugins();
assert.ok($('plugin-list').innerHTML.includes('未找到匹配的插件或技能'));
assert.ok($('plugin-list').innerHTML.includes('data-plugin-reset="1"'));
assert.equal($('plugin-detail').hidden, true);

// 4. 待应用与只读态保护
$('plugin-search').value = '';
pluginView.tab = 'duplicates';
pendingRemoved.add('dup-skill|codex');
renderPlugins();
assert.equal($('plugin-result-title').textContent, '有重名插件');
assert.ok($('plugin-detail').innerHTML.includes('待应用'));

pendingRemoved.clear();
pluginView.data = {...sampleData, write_allowed: false};
renderPlugins();
assert.ok($('plugin-detail').innerHTML.includes('data-plugin-remove="dup-skill"'));
assert.ok($('plugin-detail').innerHTML.includes('disabled'));

// 5. 名单分组：带技能的按占用排在前面，不带技能的按用途收在下面
const pack = (name, more = {}) => ({plugin: {name, skill_count: 0, description_tokens: 0, duplicate_count: 0, skills: [], ...more}, skills: []});
const groups = pluginGroups([pack('tool'), pack('mail', {service: true}), pack('manual', {skill_count: 9}), pack('big', {skill_count: 2, description_tokens: 50})]);
assert.deepEqual(groups.map(([name, items]) => [name, items.map(entry => entry.plugin.name)]),
  [['带技能', ['big', 'manual']], ['连接服务', ['mail']], ['其他工具', ['tool']]]);
assert.ok(pluginItemHtml(groups[0][1][1], null).includes('仅手动调用'), '不占 Token 的要说明原因');
assert.ok(!pluginItemHtml(groups[2][1][0], null).includes('0 '), '不带技能的不写 0 个技能、0 Token');

// 6. 选中的插件记得住；没有重名时不显示那一栏；别的 Agent 也装了就能跳过去；说明里的标签按文字显示
const twin = {name: 'beta-tools', title: 'Beta <b>', summary: '<img src=x>', skill_count: 1, description_tokens: 5, duplicate_count: 0,
  skills: [{name: 'solo', description: 'x', description_tokens: 5, manual_only: false, local_duplicate: false}]};
pluginView.data = {write_allowed: true, agents: [sampleData.agents[0], {...sampleData.agents[1], plugins: [...sampleData.agents[1].plugins, twin]}]};
pluginView.agent = 'claude';
pluginView.tab = 'duplicates';
renderPlugins();
assert.equal(pluginView.tab, 'all');
assert.ok(!$('plugin-tabs').innerHTML.includes('有重名'));
assert.ok($('plugin-detail').innerHTML.includes('data-plugin-jump="codex"'));
assert.ok($('plugin-detail').innerHTML.includes('Beta &lt;b&gt;'));
assert.ok(!$('plugin-detail').innerHTML.includes('<img'));
pluginView.picked.set('claude', 'quiet-pack');
renderPlugins();
assert.match($('plugin-list').innerHTML, /data-plugin="quiet-pack" aria-current="true"/);
assert.ok($('plugin-detail').innerHTML.includes('不带技能'));
'''
        result = subprocess.run(['node', '-e', script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_hint_tooltip_supports_direct_click_and_dismiss(self):
        source = (STATIC / 'app.js').read_text(encoding='utf-8')
        start = source.index("const tip = $('tip');")
        end = source.index('/* index.html 里写死的说明图标只有 data-hint', start)
        snippet = source[start:end]
        script = r'''
const assert = require('node:assert/strict');
const listeners = new Map();
const document = {
  addEventListener(type, fn) {
    if (!listeners.has(type)) listeners.set(type, []);
    listeners.get(type).push(fn);
  },
};
const fire = (type, event) => { for (const fn of listeners.get(type) || []) fn(event); };
let popoverOpen = false;
const tipEl = {
  textContent: '',
  style: {},
  hidden: true,
  showPopover() { popoverOpen = true; },
  hidePopover() { popoverOpen = false; },
  getBoundingClientRect: () => ({width: 200, height: 40}),
};
const $ = id => { assert.equal(id, 'tip'); return tipEl; };
const innerHeight = 900, innerWidth = 1440;
let pendingTimer = null;
let waitHook = null;
const setTimeout = (fn, ms) => { pendingTimer = fn; waitHook?.(ms); return 1; };
const clearTimeout = () => { pendingTimer = null; };
const setInterval = () => 1;
let watching = null;
class MutationObserver {
  constructor(callback) { this.callback = callback; watching = this; }
  observe() { this.on = true; }
  disconnect() { this.on = false; }
}
''' + snippet + r'''
const makeHint = text => {
  const attrs = new Map();
  return {
    isConnected: true,
    dataset: {hint: text},
    focusedVisible: false,
    setAttribute(k, v) { attrs.set(k, v); },
    removeAttribute(k) { attrs.delete(k); },
    getAttribute(k) { return attrs.get(k); },
    getBoundingClientRect: () => ({top: 100, bottom: 124, left: 200, width: 24, height: 24}),
    matches(sel) { return sel === ':focus-visible' ? this.focusedVisible : sel === 'button.hint[data-hint]'; },
    contains(other) { return other === this; },
    closest(sel) { return sel === 'button.hint[data-hint]' || sel === '[data-hint]' ? this : null; },
  };
};
const blank = {closest: () => null};
const h1 = makeHint('范围说明');
const h2 = makeHint('Token 说明');

// 1. 直接点击立即打开，移出鼠标仍保持显示，再次点击关闭
fire('mouseover', {target: h1});
assert.equal(popoverOpen, false, '未到悬停延时前不应提前打开');
fire('click', {target: h1});
assert.equal(popoverOpen, true, '直接点击应立即打开提示');
assert.equal(tipEl.textContent, '范围说明');
fire('mouseout', {target: h1, relatedTarget: blank});
assert.equal(popoverOpen, true, '点击固定后移出鼠标不应立刻关闭');
fire('click', {target: h1});
assert.equal(popoverOpen, false, '再次点击应关闭提示');

// 2. 点击打开后点空白处关闭；再点另一枚后按 Esc 关闭
fire('click', {target: h2});
assert.equal(popoverOpen, true);
assert.equal(tipEl.textContent, 'Token 说明');
fire('click', {target: blank});
assert.equal(popoverOpen, false, '点击空白处应关闭提示');

fire('click', {target: h1});
assert.equal(popoverOpen, true);
fire('keydown', {key: 'Escape'});
assert.equal(popoverOpen, false, '按 Esc 应关闭提示');

// 3. 既有悬停与 Tab 聚焦仍正常
fire('mouseover', {target: h1});
assert.ok(pendingTimer);
pendingTimer();
assert.equal(popoverOpen, true);
fire('mouseout', {target: h1, relatedTarget: blank});
assert.equal(popoverOpen, false);

h2.focusedVisible = true;
fire('focusin', {target: h2});
assert.equal(popoverOpen, true);
fire('focusout', {target: h2});
assert.equal(popoverOpen, false);

// 4. 刚看完一个就移到旁边的：不用再等
const waits = [];
waitHook = ms => waits.push(ms);
fire('mouseover', {target: h1});
pendingTimer();
fire('mouseout', {target: h1, relatedTarget: blank});
h2.focusedVisible = false;
fire('mouseover', {target: h2});
assert.equal(waits.at(-1), 0, '紧接着看下一个说明时应立刻显示');
pendingTimer();
assert.equal(tipEl.textContent, 'Token 说明');

// 5. 说明所在的那一行被重画掉：浮层跟着收起，收起后不再盯着页面
assert.equal(watching.on, true);
h2.isConnected = false;
watching.callback();
assert.equal(popoverOpen, false, '图标不在了，说明不能留在原地');
assert.equal(watching.on, false);
'''
        result = subprocess.run(['node', '-e', script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
