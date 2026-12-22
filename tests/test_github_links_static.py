"""一次粘贴多个 GitHub 链接：识别、去重，逐个加入安装队列，失败只重试没装完的，装好后直接去启用。"""
import json
import subprocess
import unittest

from skill_pilot.sources import github
from tests.test_nav_static import STATIC


PRELUDE = r"""
const fs = require('fs'), vm = require('vm'), assert = require('assert');
const source = fs.readFileSync('skill_pilot/web/static/app.js', 'utf8');
const cut = (from, to) => { const a = source.indexOf(from); const b = source.indexOf(to, a); assert.ok(a >= 0 && b > a, from); return source.slice(a, b); };
const slice = cut('const escape = ', '\n', 0) + '\n' + cut('const icon = ', '\n') + '\n'
  + cut('const installDismissButton = ', '/* 左栏安装区')
  + cut('const GITHUB_LINK_LIMIT', "$('install-url').addEventListener('input'");
"""

SCRIPT = PRELUDE + r"""
const calls = [];
const context = {
  assert, calls, URL, process, console, queue: [], blocked: false, failQueue: false, failRefresh: false, agent: {id: 'codex'},
  state: {skillIndex: new Map()},
  storeQueueItem(key) { return context.queue.find(item => item.key === key) || null; },
  queueActive: item => item.status === 'waiting' || item.status === 'running',
  clearInstallRail() { calls.push(['clear']); },
  renderInstallRail() { calls.push(['render']); },
  jobsBlocked: () => context.blocked,
  async withBusy(button, text, work) { await work(); },
  async addToStoreQueue(body) { calls.push(['queue', body]); if (context.failQueue) throw Object.assign(new Error('加不进'), {error_id: 'q1'}); return {items: [], links: context.keys}; },
  applyQueue() { calls.push(['apply']); },
  toast(t) { calls.push(['toast', t.text]); },
  currentAgent: () => context.agent,
  async refreshTable() { calls.push(['refresh']); if (context.failRefresh) throw new Error('读不到'); context.state.skillIndex = new Map([['a', {}], ['b', {}], ['c', {}]]); },
  pickInstalledForAssign(names) { calls.push(['assign', [...names]]); },
};
context.context = context;
vm.createContext(context);
vm.runInContext('let linkBatch = null, installInspectSequence = 0, installReadingUrl = "x";\n' + slice + `
const plain = value => JSON.parse(JSON.stringify(value));
(async () => {
  // 一段带说明文字的多行粘贴：同一仓库大小写、结尾斜杠、.git 算一个；SKILL.md 文件链接按文件夹算；问题页跳过；结尾标点去掉。
  const text = [
    '先装这几个：https://github.com/acme/skills',
    'https://github.com/ACME/Skills/ 和 https://github.com/acme/skills.git，',
    '(https://github.com/other/two/tree/main/skills/x)',
    'https://github.com/other/two/blob/main/skills/x/SKILL.md。',
    'https://github.com/other/two/issues/3',
    'http://www.github.com/third/one',
    'https://gitlab.com/no/thanks',
  ].join('\\n');
  const found = githubLinksIn(text);
  assert.deepStrictEqual(plain(found.links.map(link => link.id)), ['acme/skills', 'other/two/tree/main/skills/x', 'third/one']);
  assert.deepStrictEqual(plain(found.links.map(link => link.key)), ['github:acme/skills', 'github:other/two/tree/main/skills/x', 'github:third/one']);
  assert.strictEqual(found.duplicates, 3);
  assert.strictEqual(found.ignored, 1);
  // 文件夹名分大小写：不同文件夹各留一个。
  assert.strictEqual(githubLinksIn('https://github.com/a/b/tree/main/X https://github.com/a/b/tree/main/x').links.length, 2);
  for (const bad of ['https://github.com/a', 'https://github.com/a/b/tree/main/../c', 'https://github.com/a/b/tree/main/x%20y',
                     'https://u:p@github.com/a/b', 'https://github.com/a/b/blob/main/README.md', 'https://github.com/a/b/pulls']) {
    assert.strictEqual(githubLinkId(bad), '', bad);
  }

  // 只有一个链接：照旧按单个链接读，不进批量。
  assert.strictEqual(startLinkBatch('https://github.com/acme/skills 说明'), false);
  assert.strictEqual(linkBatch, null);
  // 两个以上：作废正在读的单个链接，收起旧卡片，换成批量卡片。
  assert.strictEqual(startLinkBatch(text), true);
  assert.strictEqual(installInspectSequence, 1);
  assert.strictEqual(installReadingUrl, '');
  assert.deepStrictEqual(plain(calls), [['clear'], ['render']]);
  assert.strictEqual(linkBatch.queued, false);
  let html = linkBatchCard(linkBatch, true);
  assert.ok(html.includes('识别到 3 个 GitHub 链接'), html);
  assert.ok(html.includes('去掉 3 个重复链接；1 个不是技能链接，已跳过。'), html);
  assert.ok(html.includes('other/two · x'), html);
  assert.ok(html.includes('data-link-batch-install>全部安装'), html);
  assert.ok(linkBatchCard(linkBatch, false).includes('data-link-batch-install disabled'));
  // 超过 20 个只取前 20 个，并说明其余的下一批再贴。
  startLinkBatch(Array.from({length: 22}, (_, n) => 'https://github.com/o/r' + n).join(' '));
  assert.strictEqual(linkBatch.links.length, 20);
  assert.ok(linkBatchCard(linkBatch, true).includes('其余 2 个请下一批再粘贴'));
  // 名字里的特殊字符要转义。
  startLinkBatch('https://github.com/o/r/tree/main/%3Cb%3E https://github.com/o/s');
  assert.ok(!linkBatchCard(linkBatch, true).includes('<b>'));

  // 全部安装：一次把这批链接交给安装队列；加不进去时报错，卡片停在加入前。
  startLinkBatch(text);
  calls.length = 0;
  context.failQueue = true;
  await installLinkBatch({});
  assert.strictEqual(linkBatch.queued, false);
  assert.deepStrictEqual(plain(calls.map(call => call[0])), ['queue', 'toast', 'render']);
  context.failQueue = false;
  calls.length = 0;
  await installLinkBatch({});
  assert.deepStrictEqual(plain(calls[0]), ['queue', {links: ['https://github.com/acme/skills', 'https://github.com/other/two/tree/main/skills/x', 'https://github.com/third/one']}]);
  assert.strictEqual(linkBatch.queued, true);
  // 任务停止时不再加入。
  context.blocked = true; calls.length = 0;
  await installLinkBatch({});
  assert.deepStrictEqual(plain(calls), []);
  context.blocked = false;

  // 还在装：显示还剩几个，不给「去启用」和重试。
  context.queue = [
    {key: 'github:acme/skills', status: 'done', installed: ['a', 'b'], reuse: ['c'], skipped: ['d']},
    {key: 'github:other/two/tree/main/skills/x', status: 'running'},
    {key: 'github:third/one', status: 'waiting'},
  ];
  html = linkBatchCard(linkBatch, true);
  assert.ok(html.includes('正在安装，还剩 2 个链接'), html);
  assert.ok(html.includes('装好 2 个，1 个本来就有，1 个同名保留本机'), html);
  assert.ok(!html.includes('data-link-batch-assign') && !html.includes('data-link-batch-retry'), html);
  // 都结束、有一个失败：装好的和已装过的合在一起去启用，失败的只重试它。
  context.queue[1] = {key: 'github:other/two/tree/main/skills/x', status: 'failed', installed: ['b'], message: '示例下载失败'};
  context.queue[2] = {key: 'github:third/one', status: 'done', installed: [], reuse: []};
  html = linkBatchCard(linkBatch, true);
  assert.ok(html.includes('这批有 3 个技能可以启用'), html);
  assert.ok(html.includes('data-link-batch-assign>去启用这 3 个'), html);
  assert.ok(html.includes('data-link-batch-retry>重试未完成项'), html);
  assert.ok(html.includes('1 个链接没装完，装好的已保留'), html);
  assert.ok(html.includes('部分装好') && html.includes('示例下载失败') && html.includes('没有新技能'), html);
  calls.length = 0;
  await retryLinkBatch({});
  assert.deepStrictEqual(plain(calls[0]), ['queue', {links: ['https://github.com/other/two/tree/main/skills/x']}]);
  // 一个技能也没装上：不给「去启用」。
  context.queue = context.queue.map(item => ({...item, status: 'failed', installed: [], reuse: []}));
  html = linkBatchCard(linkBatch, true);
  assert.ok(html.includes('这批没有装成技能') && !html.includes('data-link-batch-assign'), html);

  // 同一个仓库早就在排队、大小写不同：按后台实际的那一条显示进度。
  startLinkBatch('https://github.com/Acme/Kit https://github.com/other/kit');
  context.keys = ['github:acme/kit', 'github:other/kit'];
  context.queue = [{key: 'github:acme/kit', status: 'waiting'}, {key: 'github:other/kit', status: 'done', installed: ['z']}];
  await installLinkBatch({});
  assert.ok(linkBatchCard(linkBatch, true).includes('还剩 1 个链接') && linkBatchCard(linkBatch, true).includes('排队中'), linkBatchCard(linkBatch, true));
  context.keys = undefined;
  startLinkBatch(text);
  linkBatch.queued = true;

  // 去启用：刚装好的不在技能表就先补读，再直接打开「启用到…」。
  context.queue = [{key: 'github:acme/skills', status: 'done', installed: ['a', 'b'], reuse: ['c']}];
  calls.length = 0;
  await assignLinkBatch();
  assert.deepStrictEqual(plain(calls), [['refresh'], ['assign', ['a', 'b', 'c']]]);
  calls.length = 0;
  await assignLinkBatch();
  assert.deepStrictEqual(plain(calls), [['assign', ['a', 'b', 'c']]]);
  // 读表失败、还没接入 Agent：说明原因，不打开窗口。
  context.state.skillIndex = new Map(); context.failRefresh = true; calls.length = 0;
  await assignLinkBatch();
  assert.deepStrictEqual(plain(calls), [['refresh'], ['toast', '读不到']]);
  context.failRefresh = false; context.agent = null; calls.length = 0;
  await assignLinkBatch();
  assert.deepStrictEqual(plain(calls), [['refresh'], ['toast', '还没有接入 Agent，接入后才能启用。']]);
})().catch(error => { console.error(error); process.exit(1); });
`, context);
"""

IDS = PRELUDE + r"""
const context = {URL};
vm.createContext(context);
vm.runInContext(slice + '\nthis.ids = JSON.parse(process_urls).map(githubLinkId);', Object.assign(context, {process_urls: process.argv[1]}));
console.log(JSON.stringify(context.ids));
"""

SAME = ['https://github.com/a/b', 'https://github.com/a/b.git', 'https://github.com/a/b/', 'https://github.com/A-1/b.c_d',
        'https://github.com/a/b/tree/main/s/x', 'https://github.com/a/b/tree/feature/one/s/x/',
        'https://github.com/a/b/blob/main/s/x/SKILL.md', 'https://github.com/a/b/issues/3',
        'https://github.com/a/b/blob/main/README.md', 'https://github.com/a', 'https://github.com/a/b/tree/main/../c',
        'https://github.com/a/b/tree/main/x%20y', 'https://u:p@github.com/a/b',
        'https://github.com/a/b/tree/main/%2e%2e/c', 'https://github.com/a/b/tree/main/./c']


class GitHubLinksStaticTests(unittest.TestCase):
    def test_paste_recognise_dedupe_queue_retry_and_enable(self):
        result = subprocess.run(['node', '-e', SCRIPT], cwd=STATIC.parents[2], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_reading_one_link_replaces_the_batch_card(self):
        script = PRELUDE + r"""
const inspect = cut('async function inspectInstall(', '/* 「全部安装」');
const context = {URL, assert, input: {value: 'https://github.com/acme/kit'}, shown: []};
context.context = context;
vm.createContext(context);
vm.runInContext(`
let linkBatch = {links: []}, installReadingUrl = '', installInspectedUrl = '', installInspectSequence = 0, railReview = null,
  installReadError = '', installReadErrorId = '', installSummaryExpanded = false, installTargets = new Set();
const INSTALL_URL_PATTERN = /github/;
const $ = () => context.input, startLinkBatch = () => false, api = async () => ({id: 'one'});
const renderInstallRail = () => context.shown.push(linkBatch ? 'batch' : installReadingUrl ? 'reading' : railReview ? 'review' : '');
${inspect}
this.run = inspectInstall;
`, context);
context.run().then(() => assert.deepStrictEqual([...context.shown], ['reading', 'review'])).catch(error => { console.error(error); process.exit(1); });
"""
        result = subprocess.run(['node', '-e', script], cwd=STATIC.parents[2], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_page_and_server_read_links_the_same_way(self):
        result = subprocess.run(['node', '-e', IDS, json.dumps(SAME)], cwd=STATIC.parents[2], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        for url, page in zip(SAME, json.loads(result.stdout)):
            with self.subTest(url=url):
                try:
                    server = github.link_identifier(url)
                except ValueError:
                    server = ''
                self.assertEqual(page, server)
                if page:   # 页面交给后台的链接，后台读回来还是同一个
                    self.assertEqual(github.link_identifier('https://github.com/' + page), page)

    def test_paste_box_entry_points(self):
        source = (STATIC / 'app.js').read_text()
        # 输入框会吞掉换行：粘贴时按剪贴板原文找链接，找到两个以上就不让默认粘贴。
        self.assertIn("if (startLinkBatch(event.clipboardData?.getData('text') || '')) {\n    event.preventDefault();", source)
        # 回车和停下输入自动读取也先看是不是多个链接。
        self.assertIn("const url = $('install-url').value.trim();\n  if (startLinkBatch(url)) return;", source)
        # 队列刷新时批量卡片跟着变；队列里的重试对粘贴来的链接不走最近热门。
        self.assertIn("if (linkBatch?.queued) renderInstallRail();", source)
        self.assertIn("item.link ? {links: [`https://github.com/${item.repository}`]} : {github: item.repository}", source)
        self.assertIn("const body = item.links ? {links: item.links} :", source)
        # 关掉卡片也丢掉批量结果；批量卡片排在单个链接的读取状态前面。
        self.assertIn("function clearInstallRail(clearUrl = false) {\n  linkBatch = null;", source)
        self.assertLess(source.index('card.innerHTML = linkBatchCard('), source.index("card.innerHTML = `<p class=\"rail-note-title\"><strong>正在读取…"))
        self.assertIn("const GITHUB_LINK_LIMIT = 20;", source)
        html = (STATIC / 'index.html').read_text()
        self.assertIn('placeholder="粘贴 GitHub 链接，可多个"', html)

    def test_limit_matches_server(self):
        from skill_pilot.web import server
        self.assertEqual(server.GITHUB_LINK_LIMIT, 20)


if __name__ == '__main__':
    unittest.main()
