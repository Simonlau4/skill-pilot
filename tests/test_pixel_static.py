"""像素外观：文件能取到、顺序对、认得的和不认得的 Agent 都有小人。"""
import importlib.util
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

from skill_pilot.web.assets import STATIC_TYPES

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / 'skill_pilot' / 'web' / 'static'


class PixelStaticTests(unittest.TestCase):
    def test_files_are_served_and_loaded_in_order(self):
        for path in ('/pixel.js', '/pixel.css', '/pixel-digits.ttf'):
            self.assertIn(path, STATIC_TYPES)
            self.assertTrue((STATIC / STATIC_TYPES[path][0]).is_file())
        html = (STATIC / 'index.html').read_text(encoding='utf-8')
        self.assertLess(html.index('/app.css?token='), html.index('/pixel.css?token='))
        self.assertLess(html.index('/vendor/gsap.min.js?token='), html.index('/pixel.js?token='))
        self.assertLess(html.index('/pixel.js?token='), html.index('/app.js?token='))

    def test_digit_font_matches_its_generator(self):
        spec = importlib.util.spec_from_file_location('make_pixel_digits', ROOT / 'scripts' / 'make-pixel-digits.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual((STATIC / 'pixel-digits.ttf').read_bytes(), module.build())

    def test_logo_is_the_same_everywhere_and_matches_its_generator(self):
        spec = importlib.util.spec_from_file_location('make_pixel_logo', ROOT / 'scripts' / 'make-pixel-logo.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertTrue(all(len(row) == 16 for row in module.ROCKET) and len(module.ROCKET) == 16)
        self.assertIn(module.mark(), (STATIC / 'favicon.svg').read_text(encoding='utf-8'))
        self.assertIn(module.mark(), (STATIC / 'index.html').read_text(encoding='utf-8'))
        self.assertEqual((ROOT / 'assets' / 'SkillPilot.svg').read_text(encoding='utf-8'), module.app_svg())
        self.assertEqual((ROOT / 'assets' / 'SkillPilot.icns').read_bytes()[:4], b'icns')

    def test_dashboard_works_without_the_scenery(self):
        source = (STATIC / 'app.js').read_text(encoding='utf-8')
        self.assertEqual(re.findall(r'SPPixel(?!\?\.)', source), [])

    def test_team_pets_are_real_buttons_and_never_move_when_motion_is_reduced(self):
        html = (STATIC / 'index.html').read_text(encoding='utf-8')
        team = html[html.index('id="team-tabpanel"'):html.index('id="store-all"')]
        self.assertIn('id="team-pets"', team)
        source = (STATIC / 'pixel.js').read_text(encoding='utf-8')
        self.assertIn("document.createElement('button')", source)
        self.assertIn('随手翻一张', source)
        self.assertIn("say.setAttribute('role', 'status')", source)
        # 走动只发生在动画循环里，循环本身在减少动态效果时停下。
        self.assertEqual(source.count('movePets('), 2)
        self.assertRegex(source, r"if \(!reduced\.matches && at - last > 66\) \{\n\s+if \(page === 'team' && paths\.length\) movePets\(")
        self.assertIn('if (!pet || reduced.matches', source)
        self.assertIn('if (!card || reduced.matches', source)

    def test_thrown_pets_sulk_for_a_minute_and_skip_the_flight_when_motion_is_reduced(self):
        source = (STATIC / 'pixel.js').read_text(encoding='utf-8')
        self.assertIn('const SULK = 60,', source)
        release = source[source.index('  function letGo()'):source.index('  function pickCard(pet)')]
        self.assertLess(release.index('if (reduced.matches)'), release.index("mode: 'fly'"))
        self.assertIn('if (thrown) { thrown = false; return; }', source)      # 砸完不会误点
        self.assertIn('pet.node.style.translate =', source)                    # 转身用 scale，位置不能写在 transform 里
        self.assertIn('touch-action: none', (STATIC / 'pixel.css').read_text(encoding='utf-8'))

    def test_every_resident_on_the_team_page_has_a_figure(self):
        source = (STATIC / 'pixel.js').read_text(encoding='utf-8')
        sprites = source[source.index('  const SPRITES = {'):source.index('  /* 每个 Agent 的地盘')]
        listed = source[source.index('  const RESIDENTS = ['):source.index('  // 名单比空地长')]
        kinds = re.findall(r"\['(\w+)', '[^']+'\]", listed)
        self.assertEqual(len(kinds), 10)
        for kind in kinds:
            self.assertRegex(sprites, rf"\n    {kind}: \[")
        self.assertIn('[...next, ...RESIDENTS].map(', source)

    def test_long_pages_scroll_inside_their_own_frame(self):
        css = (STATIC / 'pixel.css').read_text(encoding='utf-8')
        fixed = css[css.index('@media (min-width: 1024px) and (min-height: 600px) {'):]
        self.assertIn('  html[data-page] {', fixed)
        for frame in ('#cleanup-ready > .table-wrap', '#page-tools > .tools-list', '#team-tabpanel, .settings-main'):
            rule = fixed[fixed.index(frame):]
            self.assertIn('overflow-y: auto', rule[:rule.index('}')])
        source = (STATIC / 'app.js').read_text(encoding='utf-8')
        self.assertIn("{passive: true, capture: true}", source)   # 设置页右边自己滚时，目录高亮也要跟着走

    @unittest.skipUnless(shutil.which('node'), '需要 node')
    def test_every_agent_gets_a_figure(self):
        source = (STATIC / 'pixel.js').read_text(encoding='utf-8')
        sprites = source[source.index('  const SPRITES = {'):source.index('  /* 每个 Agent 的地盘')]
        kind = source[source.index('  function kindOf('):source.index('  const BRAND')]
        script = sprites + kind + '''
const kinds = [{id: 'codex', name: 'Codex'}, {id: 'custom-1', name: '豆包工作'}, {id: 'custom-2', name: 'Cursor'}, {id: 'new-tool', name: 'New'}].map(kindOf);
const even = Object.values(SPRITES).every(rows => rows.every(row => row.length === rows[0].length));
console.log(JSON.stringify({kinds, even, drawn: kinds.every(kind => SPRITES[kind])}));'''
        result = subprocess.run(['node', '-e', script], capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(result.stdout), {'kinds': ['codex', 'doubao', 'cursor', 'other'], 'even': True, 'drawn': True})


if __name__ == '__main__':
    unittest.main()
