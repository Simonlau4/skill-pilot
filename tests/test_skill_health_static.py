"""团队页「健康排行」视图前端静态与行为单测：只读本地静态资源，不启动看板，也不联网。"""
from __future__ import annotations

import re
import subprocess
import unittest

from tests.test_governance_lints import BANNED_UI_JARGON, EMOJI_ICON_RE
from tests.test_nav_static import STATIC, extract_function


def line(source: str, prefix: str) -> str:
    match = re.search(re.escape(prefix) + r'[^\n]+', source)
    assert match is not None, f'未找到 {prefix}'
    return match.group(0)


def const_block(source: str, prefix: str) -> str:
    start = source.index(prefix)
    end = source.index('];', start) + 2
    return source[start:end]


def block(source: str, signature: str) -> str:
    start = source.index(signature)
    return source[start:source.index('\n}\n', start) + 2]


class SkillHealthStaticTests(unittest.TestCase):
    def test_html_rail_tab_order_and_privacy_hint(self) -> None:
        html = (STATIC / 'index.html').read_text(encoding='utf-8')
        rail_match = re.search(r'<div id="store-views"[^>]*>([\s\S]*?)</div>', html)
        self.assertIsNotNone(rail_match, '未找到 #store-views')
        tabs = re.findall(r'id="(store-tab-[a-z]+)"', rail_match.group(1))
        self.assertEqual(
            tabs,
            [
                'store-tab-overview',
                'store-tab-deliverables',
                'store-tab-docs',
                'store-tab-packs',
                'store-tab-skills',
                'store-tab-github',
                'store-tab-health',
            ],
            '既有 6 个 tab 顺序必须保持不变，健康排行必须追加在末尾',
        )
        health_btn = re.search(r'<button id="store-tab-health"[^>]*>[\s\S]*?</button>', rail_match.group(1))
        self.assertIsNotNone(health_btn)
        btn_html = health_btn.group(0)
        for marker in (
            'class="rail-item team-rail-item"',
            'role="tab"',
            'data-store-view="health"',
            'aria-controls="team-tabpanel"',
            'aria-selected="false"',
            'hidden',
            'id="store-nav-health-n"',
            '健康排行',
        ):
            self.assertIn(marker, btn_html)

        note_match = re.search(r'<p id="team-note"[\s\S]*?</p>', html)
        self.assertIsNotNone(note_match)
        self.assertIn(
            '仅汇总已上架团队技能的调用次数、返工与报错次数及本地改动规模，不上传任何对话内容、文件路径或个人未上架技能',
            note_match.group(0),
        )

    def test_css_responsive_container_rules_and_no_banned_copy(self) -> None:
        css = (STATIC / 'app.css').read_text(encoding='utf-8')
        for marker in (
            '.health-view',
            'grid-template-columns: minmax(0, 1fr);',
            '.health-view > * { min-width: 0; }',
            '.health-controls .segmented { max-width: 100%; min-width: 0; overflow-x: auto; }',
            '.health-table',
            'font-variant-numeric: tabular-nums',
            '@container team-main (inline-size < 760px)',
            '@container team-main (inline-size < 680px)',
            '.health-table tbody td[data-label]::before',
        ):
            self.assertIn(marker, css)

        source = (STATIC / 'app.js').read_text(encoding='utf-8')
        health_slice = source[source.index('const STORE_HEALTH_DAYS ='):source.index('function primeDeliverableCovers(')]
        for pat in BANNED_UI_JARGON:
            self.assertIsNone(re.search(pat, health_slice, flags=re.IGNORECASE), f'健康排行文案含禁用词：{pat}')
        self.assertEqual(EMOJI_ICON_RE.findall(health_slice), [], '健康排行不得使用 emoji')
        self.assertNotIn('助手', health_slice)

    def test_rail_hides_health_on_legacy_hub_and_shows_attention_count(self) -> None:
        source = (STATIC / 'app.js').read_text(encoding='utf-8')
        parts = [
            line(source, 'const number = value => '),
            line(source, 'const escape = value => '),
            extract_function(source, 'function storeHealthAttentionCount('),
            extract_function(source, 'function renderTeamRail('),
        ]
        script = '\n'.join(parts) + r'''
const assert = require('assert');
const tabs = ['overview', 'deliverables', 'docs', 'packs', 'skills', 'github', 'health'].map(view => ({
  dataset: {storeView: view},
  hidden: view !== 'overview' && view !== 'skills',
  tabIndex: -1,
  attrs: {},
  setAttribute(k, v) { this.attrs[k] = v; },
}));
const counts = {};
const nodes = {
  'store-views': {querySelectorAll: () => tabs},
  'store-nav-deliverables-n': counts.deliverables = {textContent: ''},
  'store-nav-docs-n': counts.docs = {textContent: ''},
  'store-nav-packs-n': counts.packs = {textContent: ''},
  'store-nav-skills-n': counts.skills = {textContent: ''},
  'store-nav-github-n': counts.github = {textContent: ''},
  'store-nav-health-n': counts.health = {textContent: ''},
  'team-rail-groups-wrap': {hidden: true},
  'team-rail-groups': {},
};
const $ = id => nodes[id] || null;
const syncTeamRailOrientation = () => {};
const githubRepos = () => [];
const storeDocs = () => [];
const storeGroups = () => [];
const glideSelection = () => {};
const renderButtons = () => {};
const storeQuery = () => '';

// 老版分享站：隐藏健康排行并把停留在 health 的视图回落到 overview
const state = {
  store: {cards: []},
  storeView: 'health',
  storeMine: false,
  storeGroup: '',
  storeHealth: null,
};
renderTeamRail([]);
const healthTab = tabs.find(t => t.dataset.storeView === 'health');
assert.equal(healthTab.hidden, true);
assert.equal(state.storeView, 'overview');
assert.equal(counts.health.textContent, '');

// 新版分享站：显示健康排行并展示需关注技能数
state.store = {cards: [], skill_health_supported: true};
state.storeView = 'health';
state.storeHealth = {
  items: [
    {rework_invocations: 2, error_invocations: 0, drifted_members: 0},
    {rework_invocations: 0, error_invocations: 1, drifted_members: 0},
    {rework_invocations: 0, error_invocations: 0, drifted_members: 1},
    {rework_invocations: 0, error_invocations: 0, drifted_members: 0},
  ],
};
renderTeamRail([]);
assert.equal(healthTab.hidden, false);
assert.equal(healthTab.attrs['aria-selected'], 'true');
assert.equal(healthTab.tabIndex, 0);
assert.equal(counts.health.textContent, '3');
'''
        result = subprocess.run(['node', '-e', script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_health_view_states_rendering_and_xss_escaping(self) -> None:
        source = (STATIC / 'app.js').read_text(encoding='utf-8')
        parts = [
            line(source, 'const escape = value => '),
            line(source, 'const icon = (name'),
            line(source, 'const number = value => '),
            line(source, 'const emptyInner = '),
            const_block(source, 'const STORE_HEALTH_DAYS ='),
            const_block(source, 'const STORE_HEALTH_SORTS ='),
            const_block(source, 'const STORE_HEALTH_BREAKDOWN ='),
            line(source, 'const STORE_HEALTH_PRIVACY = '),
            extract_function(source, 'function storeHealthAttentionCount('),
            extract_function(source, 'function formatHealthRate('),
            extract_function(source, 'function storeHealthDeltaHtml('),
            extract_function(source, 'function storeHealthBreakdownText('),
            extract_function(source, 'function storeHealthDriftHtml('),
            extract_function(source, 'function storeHealthRowHtml('),
            extract_function(source, 'function storeHealthViewHtml('),
        ]
        script = '\n'.join(parts) + r'''
const assert = require('assert');
let readOnly = false;
const teamReadOnly = () => readOnly;
const state = {
  storeHealthDays: 7,
  storeHealthSort: 'attention',
  storeHealth: null,
  storeHealthLoading: true,
  storeHealthError: '',
};

// 加载态
const loadingHtml = storeHealthViewHtml();
assert(loadingHtml.includes('正在读取团队技能健康排行…'));
assert(loadingHtml.includes('#sp-lock'));
assert(loadingHtml.includes('仅汇总已上架团队技能的调用次数、返工与报错次数及本地改动规模，不上传任何对话内容、文件路径或个人未上架技能'));
assert(loadingHtml.includes('同步并刷新'));

// 错误态（转义）
state.storeHealthLoading = false;
state.storeHealthError = '<img src=x> 连接失败';
const errHtml = storeHealthViewHtml();
assert(errHtml.includes('&lt;img src=x&gt; 连接失败'));
assert(errHtml.includes('data-health-retry'));

// 空态
state.storeHealthError = '';
state.storeHealth = {window_days: 7, summary: {tracked_cards: 0, total_invocations: 0}, items: []};
const emptyHtml = storeHealthViewHtml();
assert(emptyHtml.includes('近 7 天还没有可统计的团队技能'));

// 完整排行渲染 + 非致命告警 + 只读模式
readOnly = true;
state.storeHealthDays = 30;
state.storeHealthSort = 'rework';
state.storeHealthLoadedDays = 30;
state.storeHealthLoadedSort = 'rework';
state.storeHealth = {
  window_days: 30,
  message: '本机同步暂时失败：<script>alert(1)</script>',
  summary: {tracked_cards: 2, active_cards: 2, total_invocations: 25, rework_cards: 1, drifted_cards: 1},
  items: [
    {
      card_key: 'team:abc:weekly-report',
      name: 'weekly-report',
      title: '<b>周报生成</b>',
      author_name: '示例成员',
      active_members: 4,
      invocations: 20,
      prev_invocations: 12,
      invocation_delta: 8,
      error_invocations: 5,
      script_errors: 8,
      error_rate: 0.25,
      rework_invocations: 4,
      rework_rate: 0.2,
      rework_breakdown: {abort: 1, correction: 1, thrash: 2, patch: 0},
      drifted_members: 2,
      pending_suggestions_count: 0,
      drift_summary: {skill_md_members: 2, scripts_members: 1, max_changed_files: 2, total_changed_lines: 34},
      author_unpushed_draft: false,
    },
    {
      card_key: 'team:abc:notes',
      name: 'notes',
      title: '纪要整理',
      author_name: '成员乙',
      active_members: 2,
      invocations: 5,
      prev_invocations: 8,
      invocation_delta: -3,
      error_invocations: 0,
      script_errors: 0,
      error_rate: 0,
      rework_invocations: 0,
      rework_rate: 0,
      rework_breakdown: {abort: 0, correction: 0, thrash: 0, patch: 0},
      drifted_members: 1,
      pending_suggestions_count: 2,
      drift_summary: {skill_md_members: 1, scripts_members: 0, max_changed_files: 1, total_changed_lines: 4},
      author_unpushed_draft: true,
    },
  ],
};
const fullHtml = storeHealthViewHtml();
assert(fullHtml.includes('刷新汇总'), '只读模式下按钮文案应降级为刷新汇总');
assert(fullHtml.includes('data-health-days="30" aria-pressed="true"'));
assert(fullHtml.includes('data-health-sort="rework" aria-pressed="true"'));
assert(fullHtml.includes('&lt;script&gt;alert(1)&lt;/script&gt;'));
assert(!fullHtml.includes('<script>alert(1)'));
assert(fullHtml.includes('&lt;b&gt;周报生成&lt;/b&gt;'));
assert(fullHtml.includes('较上期 +8'));
assert(fullHtml.includes('较上期 -3'));
assert(fullHtml.includes('20.0%'));
assert(fullHtml.includes('4/20 · 中断 1 · 纠偏 1 · 报错拉锯 2'));
assert(fullHtml.includes('25.0%'));
assert(fullHtml.includes('5/20 · 共 8 次'));
assert(fullHtml.includes('改了说明与脚本'));
assert(fullHtml.includes('可邀请提交改进建议'));
assert(fullHtml.includes('已有 2 条待审建议'));
assert(fullHtml.includes('作者本地有草稿'));
assert(fullHtml.includes('data-health-open="team:abc:weekly-report"'));
assert(fullHtml.includes('data-health-row="team:abc:weekly-report"'));
assert(fullHtml.includes('table class="grid health-table"'));

// R1 回归 2：已有 7 天旧数据时，切到 30 天/报错率失败，仍标示 7 天与原排序，且显示可见错误横幅和重试
state.storeHealthLoadedDays = 7;
state.storeHealthLoadedSort = 'attention';
state.storeHealthDays = 30;
state.storeHealthSort = 'errors';
state.storeHealthError = '分享站暂时不可用';
state.storeHealth.window_days = 7;
const staleFailHtml = storeHealthViewHtml();
assert(staleFailHtml.includes('data-health-days="7" aria-pressed="true"'), '失败后应保持已显示数据对应的 7 天激活态');
assert(staleFailHtml.includes('data-health-days="30" aria-pressed="false"'), '失败后不得把 30 天标成激活态');
assert(staleFailHtml.includes('data-health-sort="attention" aria-pressed="true"'), '失败后应保持已显示数据对应的排序激活态');
assert(staleFailHtml.includes('近 7 天共 25 次调用'), '失败后摘要不得把旧数据标成 30 天');
assert(staleFailHtml.includes('<th class="col-num">近 7 天调用</th>'), '失败后表头不得把旧数据标成 30 天');
assert(staleFailHtml.includes('role="alert"') && staleFailHtml.includes('分享站暂时不可用') && staleFailHtml.includes('data-health-retry'),
  '已有旧数据时请求失败也必须展示错误反馈和重试入口');
'''
        result = subprocess.run(['node', '-e', script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_load_store_health_sync_fallback_and_click_bindings(self) -> None:
        source = (STATIC / 'app.js').read_text(encoding='utf-8')
        parts = [
            const_block(source, 'const STORE_HEALTH_SORTS ='),
            'let storeHealthSequence = 0;',
            extract_function(source, 'function resetStoreHealth('),
            extract_function(source, 'function healthFocusSelector('),
            extract_function(source, 'function renderTeamKeepingHealthFocus('),
            block(source, 'async function loadStoreHealth('),
        ]
        script = '\n'.join(parts) + r'''
const assert = require('assert');
const CSS = {escape: value => String(value)};
const calls = [], toasts = [], focused = [];
let renders = 0, readOnly = false;
const teamReadOnly = () => readOnly;
const renderTeam = () => { renders++; };
const toast = item => { toasts.push(item); };
const outsideEl = {id: 'store-search', dataset: {}};
const makeDataset = selector => {
  const days = selector.match(/data-health-days="([^"]+)"/);
  if (days) return {healthDays: days[1]};
  const sort = selector.match(/data-health-sort="([^"]+)"/);
  if (sort) return {healthSort: sort[1]};
  if (selector === '[data-health-sync]') return {healthSync: ''};
  if (selector === '[data-health-retry]') return {healthRetry: ''};
  const open = selector.match(/data-health-open="([^"]+)"/);
  if (open) return {healthOpen: open[1]};
  return {};
};
const insideBtn = selector => ({
  selector,
  dataset: makeDataset(selector),
  disabled: false,
  focus() { focused.push(selector); document.activeElement = this; },
});
const shelves = {
  contains(el) { return Boolean(el && el !== outsideEl); },
  querySelector(selector) { return insideBtn(selector); },
};
const $ = id => id === 'store-shelves' ? shelves : null;
const document = {activeElement: insideBtn('[data-health-days="7"]')};
const state = {
  page: 'team',
  storeView: 'health',
  store: {skill_health_supported: true},
  storeHealthDays: 7,
  storeHealthSort: 'attention',
  storeHealthLoadedDays: null,
  storeHealthLoadedSort: null,
  storeHealth: null,
  storeHealthLoading: false,
  storeHealthError: '',
  storeHealthErrorId: '',
};
let mockApi = async (url, body) => {
  calls.push([url, body]);
  return {window_days: body?.days || (url.includes('days=30') ? 30 : 7), summary: {tracked_cards: 1, total_invocations: 3}, items: []};
};
const api = (url, body) => mockApi(url, body);

(async () => {
  // 默认拉取
  await loadStoreHealth();
  assert.deepEqual(calls[0], ['/api/team/health?days=7&sort=attention', undefined]);
  assert.equal(state.storeHealthLoading, false);
  assert.equal(state.storeHealthError, '');
  assert.equal(state.storeHealthLoadedDays, 7);
  assert.equal(state.storeHealthLoadedSort, 'attention');

  // R1 回归 3a：键盘切换周期，开始与结束重绘都保留焦点到目标按钮
  focused.length = 0;
  document.activeElement = insideBtn('[data-health-days="30"]');
  state.storeHealthDays = 30;
  state.storeHealthSort = 'drift';
  await loadStoreHealth({force: true, focusSelector: '[data-health-days="30"]'});
  assert.deepEqual(calls[1], ['/api/team/health/sync', {days: 30, sort: 'drift'}]);
  assert.equal(toasts.at(-1).text, '已同步并刷新健康排行。');
  assert.deepEqual(focused, ['[data-health-days="30"]', '[data-health-days="30"]']);

  // R1 回归 3b：请求期间用户主动移走焦点到外部，响应后不强行抢回焦点
  focused.length = 0;
  document.activeElement = insideBtn('[data-health-sort="rework"]');
  let resolveSlow;
  mockApi = () => new Promise(resolve => { resolveSlow = resolve; });
  state.storeHealthSort = 'rework';
  const slowReq = loadStoreHealth({focusSelector: '[data-health-sort="rework"]'});
  assert.deepEqual(focused, ['[data-health-sort="rework"]']);
  document.activeElement = outsideEl;
  resolveSlow({window_days: 30, summary: {tracked_cards: 1, total_invocations: 5}, items: []});
  await slowReq;
  assert.deepEqual(focused, ['[data-health-sort="rework"]'], '用户移走焦点后，finally 重绘不应抢回焦点');
  assert.equal(document.activeElement, outsideEl);

  // R2 回归 1：请求期间用户在排行容器内 Tab 移到另一控件，响应后保留在用户当前所在控件，绝不抢回旧按钮
  focused.length = 0;
  document.activeElement = insideBtn('[data-health-sort="errors"]');
  let resolveTab;
  mockApi = () => new Promise(resolve => { resolveTab = resolve; });
  state.storeHealthSort = 'errors';
  const tabReq = loadStoreHealth({focusSelector: '[data-health-sort="errors"]'});
  assert.deepEqual(focused, ['[data-health-sort="errors"]']);
  document.activeElement = insideBtn('[data-health-sort="drift"]');
  resolveTab({window_days: 30, summary: {tracked_cards: 1, total_invocations: 6}, items: []});
  await tabReq;
  assert.deepEqual(focused, ['[data-health-sort="errors"]', '[data-health-sort="drift"]'],
    '容器内 Tab 移到私改人数后，finally 重绘应保留在私改人数上');
  assert.equal(document.activeElement.selector, '[data-health-sort="drift"]');

  // R1 回归 1：切换/断开分享站调用 resetStoreHealth() 后，缓存清空且在途旧响应失效
  let resolveStale;
  mockApi = () => new Promise(resolve => { resolveStale = resolve; });
  const staleReq = loadStoreHealth();
  resetStoreHealth();
  assert.equal(state.storeHealth, null);
  assert.equal(state.storeHealthLoadedDays, null);
  assert.equal(state.storeHealthLoadedSort, null);
  resolveStale({window_days: 30, summary: {tracked_cards: 9, total_invocations: 99}, items: [{card_key: 'old'}]});
  await staleReq;
  assert.equal(state.storeHealth, null, '切站后在途旧响应不得写回缓存');

  // 恢复默认 mock 测试只读模式手动刷新反馈
  mockApi = async (url, body) => ({window_days: body?.days || 7, summary: {tracked_cards: 1, total_invocations: 3}, items: []});
  readOnly = true;
  await loadStoreHealth({force: true});
  assert.equal(toasts.at(-1).text, '只读预览下已刷新团队汇总，未上报本机统计。');
  readOnly = false;

  // 老分享站降级
  mockApi = async () => ({skill_health_supported: false, message: '分享站升级后可查看团队汇总'});
  const rendersBefore = renders;
  await loadStoreHealth();
  assert.equal(state.store.skill_health_supported, false);
  assert.equal(state.storeHealth, null);
  assert.equal(toasts.at(-1).text, '分享站升级后可查看团队汇总');
  assert(renders > rendersBefore, '老分享站降级时应立即重绘隐藏入口');
})().catch(error => { console.error(error); process.exitCode = 1; });
'''
        result = subprocess.run(['node', '-e', script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

        # 验证点击事件、切站重置与详情抽屉联动绑定
        shelves = extract_function(source, 'function renderStoreShelves(')
        self.assertIn("if (state.storeView === 'health') { box.innerHTML = storeHealthViewHtml(); return; }", shelves)
        self.assertIn('resetStoreHealth();', extract_function(source, 'async function refreshTeam('))
        team_submit = source[source.index("$('team-form').addEventListener('submit'"):source.index('function pingTeamActivity(')]
        self.assertIn('resetStoreHealth();', team_submit)
        self.assertIn("event.target.closest('[data-health-days]')", source)
        self.assertIn("event.target.closest('[data-health-sort]')", source)
        self.assertIn("event.target.closest('[data-health-sync]')", source)
        self.assertIn("openStoreDetail(healthOpen.dataset.healthOpen, healthOpen)", source)
        self.assertIn("openStoreDetail(healthRow.dataset.healthRow, healthRow.querySelector('[data-health-open]') || healthRow)", source)


if __name__ == '__main__':
    unittest.main()
