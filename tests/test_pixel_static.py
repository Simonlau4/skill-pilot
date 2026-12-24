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

    def test_dashboard_works_without_the_scenery(self):
        source = (STATIC / 'app.js').read_text(encoding='utf-8')
        self.assertEqual(re.findall(r'SPPixel(?!\?\.)', source), [])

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
