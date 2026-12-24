#!/usr/bin/env python3
"""画火箭标志：导航和标签页用的 favicon.svg，Mac 应用图标用的 SkillPilot.svg 和 SkillPilot.icns。

改了下面的字符画后运行一遍：python3 scripts/make-pixel-logo.py（图标合成需要 macOS 的 iconutil）。
index.html 导航里的那一份是 mark() 的原样拷贝，测试会核对两边一致。
"""
import struct
import subprocess
import tempfile
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COLORS = {'c': '#D97757', 'b': '#5566E8', 'B': '#3F4EC4', 'w': '#FFFDF8', 'k': '#25221E', 'y': '#F2B632', 'o': '#F0803C',
          't': '#36A89A', 's': '#CBD3FB', 'S': '#AEB9F9', 'p': '#E58AA8', 'P': '#C25E80', 'r': '#E24B4B',
          'n': '#EAD5A8', 'N': '#D2B37A', '1': '#86C3E6', '2': '#A9D6EE', '3': '#E3F2FA'}
ROCKET = '''
.......cc.......
......cccc......
.....cccccc.....
.....bbbbbB.....
....bbkkkbbB....
....bkwsskbB....
....bkssSkbB....
....bbkkkbbB....
....bbbbbbbB....
..c.bbbbbbbB.c..
.cc.bbbbbbbB.cc.
.cccbbbbbbbBccc.
.cc..BBBBBB..cc.
......yyyy......
......yooy......
.......yy.......'''.split()
CORAL = '.r....r.. .r.r..r.r .rrr..rrr ...rr.r.. r...rrr.. rr.rr.... .rrr..... ..rr.....'.split()
FAN = '.o.o.o. oo.o.oo .ooooo. ..ooo.. ...o...'.split()
WEED = '.tt tt. .tt ..t .tt tt.'.split()
JELLY = '..ppp.. .pwppp. ppppppp pkpppkp PPPPPPP .p.p.p. .p.p.p. p.p.p..'.split()
BAYER = [0, 8, 2, 10, 12, 4, 14, 6, 3, 11, 1, 9, 15, 7, 13, 5]


def paths(rows):
    """同色的格子并成一条路径，横着连续的合成一段。"""
    runs = {}
    for y, row in enumerate(rows):
        x = 0
        while x < len(row):
            end = x
            while end < len(row) and row[end] == row[x]:
                end += 1
            if row[x] != '.':
                runs.setdefault(row[x], []).append(f'M{x} {y}h{end - x}v1h-{end - x}Z')
            x = end
    return ''.join(f'<path fill="{COLORS[key]}" d="{"".join(parts)}"/>' for key, parts in runs.items())


def mark():
    return paths(ROCKET)


def scene(cells=36):
    """应用图标的画面：火箭从海底起飞，旁边是小珊瑚、海草和小水母。"""
    grid = [['1'] * cells for _ in range(cells)]
    for y in range(cells):
        for x in range(cells):
            if y / cells > (BAYER[(y & 3) * 4 + (x & 3)] + 0.5) / 16:
                grid[y][x] = '2'
            if y >= cells - 6 + (1 if 12 <= x <= 22 else 0):
                grid[y][x] = 'N' if (x * 3 + y) % 7 == 0 else 'n'

    def stamp(art, left, top, size=1):
        for y, row in enumerate(art):
            for x, key in enumerate(row):
                if key != '.':
                    for j in range(size):
                        for i in range(size):
                            grid[top + y * size + j][left + x * size + i] = key

    for x, y in ((5, 8), (7, 5), (30, 18)):
        grid[y][x] = '3'
    stamp(CORAL, 4, cells - 13)
    stamp(FAN, 25, cells - 10)
    stamp(WEED, 14, cells - 11)
    stamp(WEED, 21, cells - 11)
    stamp(JELLY, 26, 5)
    stamp(ROCKET, 10, 7)
    return [''.join(row) for row in grid]


def app_svg():
    return ('<svg xmlns="http://www.w3.org/2000/svg" width="1024" height="1024" viewBox="0 0 1024 1024" shape-rendering="crispEdges">\n'
            '  <defs><clipPath id="tile"><rect x="100" y="100" width="824" height="824" rx="184"/></clipPath></defs>\n'
            f'  <g clip-path="url(#tile)"><g transform="translate(98 98) scale(23)">{paths(scene())}</g></g>\n</svg>\n')


def png(size, pixel):
    raw = b''.join(b'\0' + b''.join(bytes(pixel(x, y)) for x in range(size)) for y in range(size))
    chunk = lambda kind, data: struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', size, size, 8, 6, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(raw, 9)) + chunk(b'IEND', b''))


def rgb(key):
    return [int(COLORS[key][at:at + 2], 16) for at in (1, 3, 5)]


def small(size):
    """32 像素以内只放火箭本身，加上底板就看不清了。"""
    def pixel(x, y):
        key = ROCKET[y * 16 // size][x * 16 // size]
        return (0, 0, 0, 0) if key == '.' else (*rgb(key), 255)
    return png(size, pixel)


def large(size):
    grid = scene()

    def pixel(x, y):
        total, cover = [0, 0, 0], 0
        for j in (0.25, 0.75):
            for i in (0.25, 0.75):
                u, v = (x + i) * 1024 / size, (y + j) * 1024 / size
                dx, dy = max(284 - u, u - 740, 0), max(284 - v, v - 740, 0)
                if dx * dx + dy * dy > 184 * 184:
                    continue
                cover += 1
                color = rgb(grid[int((v - 98) // 23)][int((u - 98) // 23)])
                total = [a + b for a, b in zip(total, color)]
        return (*(value // cover for value in total), cover * 255 // 4) if cover else (0, 0, 0, 0)
    return png(size, pixel)


def main():
    (ROOT / 'skill_pilot/web/static/favicon.svg').write_text(
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" shape-rendering="crispEdges">{mark()}</svg>\n', encoding='utf-8')
    (ROOT / 'assets/SkillPilot.svg').write_text(app_svg(), encoding='utf-8')
    with tempfile.TemporaryDirectory() as folder:
        icons = Path(folder) / 'SkillPilot.iconset'
        icons.mkdir()
        for size in (16, 32, 128, 256, 512):
            for scale, suffix in ((1, ''), (2, '@2x')):
                pixels = size * scale
                (icons / f'icon_{size}x{size}{suffix}.png').write_bytes(small(pixels) if pixels <= 32 else large(pixels))
        subprocess.run(['iconutil', '-c', 'icns', str(icons), '-o', str(ROOT / 'assets/SkillPilot.icns')], check=True)


if __name__ == '__main__':
    main()
