"""项目级技能前端静态检查：只读本地静态文件，不启动看板，也不联网。"""
import re
import subprocess
import unittest
from pathlib import Path

from tests.test_nav_static import extract_function

STATIC = Path(__file__).resolve().parents[1] / 'skill_pilot' / 'web' / 'static'


class ProjectsStaticTests(unittest.TestCase):
    def test_index_html_integrates_projects_into_skills_rail_without_extra_nav(self):
        html = (STATIC / 'index.html').read_text(encoding='utf-8')
        nav = re.search(r'<nav class="nav"[\s\S]*?</nav>', html)
        self.assertIsNotNone(nav)
        self.assertEqual(nav.group(0).count('class="nav-item"'), 7)

        for token in (
            'id="sp-folder"',
            'id="project-rail-section"',
            'id="project-rail"',
            'id="project-rail-empty"',
            'id="project-add-btn"',
            'id="project-empty-add"',
            'id="project-notices"',
            'id="project-dialog"',
            'id="project-path"',
            'id="project-name"',
            'id="project-preview"',
            'id="project-copy-dialog"',
            'id="project-copy-list"',
            'id="project-copy-apply"',
        ):
            self.assertIn(token, html, f'index.html 缺少项目 UI 节点：{token}')

        # 添加/更改项目对话框极简，不得出现多余的 Agent 引擎勾选框。
        dialog = re.search(r'<dialog id="project-dialog"[\s\S]*?</dialog>', html)
        self.assertIsNotNone(dialog)
        self.assertNotIn('type="checkbox"', dialog.group(0))

    def test_app_css_project_styles_use_only_semantic_tokens(self):
        css = (STATIC / 'app.css').read_text(encoding='utf-8')
        self.assertIn('#project-rail > .selection-plate { border-radius: var(--radius-lg); }', css)
        marker = '/* ---------- 项目级技能：'
        self.assertIn(marker, css)
        project_css = css[css.index(marker):]
        self.assertNotRegex(project_css, r'#[0-9a-fA-F]{3,8}\b', '项目区新增样式不能硬编码十六进制色值')
        self.assertNotRegex(project_css, r'\brgba?\s*\(', '项目区新增样式不能硬编码 rgb/rgba 色值')
        self.assertIn('tabular-nums', project_css)

    def test_app_js_wires_project_apis_and_cross_view_helpers(self):
        source = (STATIC / 'app.js').read_text(encoding='utf-8')
        for token in (
            '/api/projects/${mode}/preview',
            '/api/projects/${mode}/apply',
            '/api/projects/remove/preview',
            '/api/projects/remove/apply',
            '/api/projects/copy/preview',
            '/api/projects/copy/apply',
            'withdraw_global',
            'data-pick-project',
            'data-assign-to-project',
            'data-withdraw-global',
            '项目分配情况',
        ):
            self.assertIn(token, source, f'app.js 缺少项目联动实现：{token}')

        fns = '\n'.join(extract_function(source, sig) for sig in (
            'function rememberPlace(',
            'function projectNameOf(',
            'function withdrawGlobalControlHtml(',
            'function homeInUseCount(',
            'function cleanupTabSkills(',
        ))
        script = fns + r'''
const assert = require('node:assert/strict');
const state = {
  page: 'skills',
  agent: 'codex',
  project: 'p1',
  settingsBlock: 'ai',
  table: {
    skills: [
      {name: 'global-only', read_only: false, description_tokens: 300},
      {name: 'project-only', read_only: false, description_tokens: 450},
      {name: 'idle-one', read_only: false, description_tokens: 200},
    ],
  },
  saved: {'global-only': ['codex'], 'project-only': [], 'idle-one': []},
  projectSaved: {'global-only': [], 'project-only': ['p1'], 'idle-one': []},
  projectIndex: new Map([['p1', {id: 'p1', name: 'NST 建站'}]]),
  cleanupTab: 'on',
};
const escape = v => String(v ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
const nameOf = id => ({codex: 'Codex', claude: 'Claude'}[id] || id);
const tokenText = n => String(n);
const skillInUseNow = name => (state.saved[name] || []).length > 0 || (state.projectSaved[name] || []).length > 0;
const location = {pathname: '/', search: '?token=t'};
let written = '';
const history = {replaceState: (_, __, url) => { written = url; }};

rememberPlace();
assert(written.endsWith('#skills/project/p1'), '项目视图地址应记为 #skills/project/p1：' + written);
state.project = null;
rememberPlace();
assert(written.endsWith('#skills/codex'), '全局 Agent 视图地址应保持 #skills/codex：' + written);

assert.equal(projectNameOf('p1'), 'NST 建站');
assert.equal(homeInUseCount(), 2, '仅分配给项目的技能应计入首页在用总数');
assert.deepEqual(cleanupTabSkills('on').map(s => s.name), ['global-only', 'project-only']);
assert.deepEqual(cleanupTabSkills('off').map(s => s.name), ['idle-one']);

const opt = withdrawGlobalControlHtml({name: 'global-only', description_tokens: 300}, 'p1', false, false);
assert(opt.includes('同时从全局（Codex）撤下'), '全局在用技能应提供显式撤下勾选：' + opt);
assert(opt.includes('300 Token'), '应展示省下约多少 Token：' + opt);
assert.equal(withdrawGlobalControlHtml({name: 'project-only', description_tokens: 450}, 'p1', false, false), '');
'''
        result = subprocess.run(['node', '-e', script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
