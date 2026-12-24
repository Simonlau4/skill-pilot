#!/usr/bin/env python3
"""生成看板的像素数字字体（0–9、逗号、小数点）。改了字形后运行一次，把产物一起提交。"""
import struct
from pathlib import Path

OUTPUT = Path(__file__).resolve().parents[1] / 'skill_pilot' / 'web' / 'static' / 'pixel-digits.ttf'
CELL = 200                       # 字高 5 格，所以字号等于 5 个像素格的高度
EM = CELL * 5
GLYPHS = {
    '0': '### #.# #.# #.# ###', '1': '##. .#. .#. .#. ###', '2': '### ..# ### #.. ###',
    '3': '### ..# ### ..# ###', '4': '#.# #.# ### ..# ..#', '5': '### #.. ### ..# ###',
    '6': '### #.. ### #.# ###', '7': '### ..# ..# ..# ..#', '8': '### #.# ### #.# ###',
    '9': '### #.# ### ..# ###', ',': '. . . # #', '.': '. . . . #',
}


def outline(rows):
    """每一行里连着的格子合成一个方块；y 轴向上，方块按顺时针画。"""
    contours = []
    for index, row in enumerate(rows):
        bottom, column = (4 - index) * CELL, 0
        while column < len(row):
            if row[column] != '#':
                column += 1
                continue
            start = column
            while column < len(row) and row[column] == '#':
                column += 1
            left, right, top = start * CELL, column * CELL, bottom + CELL
            contours.append([(left, bottom), (left, top), (right, top), (right, bottom)])
    points = [point for contour in contours for point in contour]
    xs, ys = [x for x, _ in points], [y for _, y in points]
    data = struct.pack('>hhhhh', len(contours), min(xs), min(ys), max(xs), max(ys))
    data += b''.join(struct.pack('>H', index * 4 + 3) for index in range(len(contours)))
    data += struct.pack('>H', 0) + b'\x01' * len(points)
    for axis in (0, 1):
        last = 0
        for point in points:
            data += struct.pack('>h', point[axis] - last)
            last = point[axis]
    return data + b'\0' * (-len(data) % 4), len(points), len(contours)


def build():
    order = sorted(GLYPHS)
    glyphs = [(b'', 0, 0)] + [outline(GLYPHS[char].split()) for char in order]
    advances = [CELL * 4] + [CELL * (len(GLYPHS[char].split()[0]) + 1) for char in order]
    offsets = [0]
    for data, _, _ in glyphs:
        offsets.append(offsets[-1] + len(data))
    segments = [(ord(char), ord(char), (index + 1 - ord(char)) & 0xFFFF) for index, char in enumerate(order)]
    segments.append((0xFFFF, 0xFFFF, 1))
    count = len(segments)
    power = 1
    while power * 2 <= count:
        power *= 2
    sub = struct.pack('>HHHH', count * 2, power * 2, power.bit_length() - 1, (count - power) * 2)
    sub += b''.join(struct.pack('>H', end) for _, end, _ in segments) + b'\0\0'
    sub += b''.join(struct.pack('>H', start) for start, _, _ in segments)
    sub += b''.join(struct.pack('>H', delta) for _, _, delta in segments) + b'\0\0' * count
    names = {1: 'SP Pixel Digits', 2: 'Regular', 3: 'SP Pixel Digits 1', 4: 'SP Pixel Digits', 6: 'SPPixelDigits'}
    strings, records = b'', b''
    for identity, text in names.items():
        raw = text.encode('utf-16-be')
        records += struct.pack('>HHHHHH', 3, 1, 0x409, identity, len(raw), len(strings))
        strings += raw
    tables = {
        b'OS/2': struct.pack('>HhHHH11h', 4, CELL * 4, 400, 5, 0, *([0] * 11)) + b'\0' * 10 + struct.pack('>4I', 1, 0, 0, 0)
                 + b'SPLT' + struct.pack('>HHHhhhHHII', 0x40, 0x2C, 0x39, EM, 0, 0, EM, 0, 1, 0)
                 + struct.pack('>hhHHH', EM, EM, 0, 0x20, 1),
        b'cmap': struct.pack('>HHHHI', 0, 1, 3, 1, 12) + struct.pack('>HHH', 4, len(sub) + 6, 0) + sub,
        b'glyf': b''.join(data for data, _, _ in glyphs),
        b'head': struct.pack('>IIIIHHqqhhhhHHhhh', 0x10000, 0x10000, 0, 0x5F0F3CF5, 0x0B, EM, 0, 0, 0, 0, CELL * 3, EM, 0, 8, 2, 1, 0),
        b'hhea': struct.pack('>IhhhHhhhhhhhhhhhH', 0x10000, EM, 0, 0, CELL * 4, 0, 0, CELL * 3, 1, 0, 0, 0, 0, 0, 0, 0, len(glyphs)),
        b'hmtx': b''.join(struct.pack('>Hh', advance, 0) for advance in advances),
        b'loca': b''.join(struct.pack('>I', offset) for offset in offsets),
        b'maxp': struct.pack('>IH13H', 0x10000, len(glyphs), max(g[1] for g in glyphs), max(g[2] for g in glyphs), 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0),
        b'name': struct.pack('>HHH', 0, len(names), 6 + 12 * len(names)) + records + strings,
        b'post': struct.pack('>IIhhIIIII', 0x30000, 0, 0, 0, 0, 0, 0, 0, 0),
    }

    def checksum(data):
        data += b'\0' * (-len(data) % 4)
        return sum(struct.unpack(f'>{len(data) // 4}I', data)) & 0xFFFFFFFF

    number = len(tables)
    header = struct.pack('>IHHHH', 0x10000, number, 128, 3, number * 16 - 128)
    position, directory, body = 12 + 16 * number, b'', b''
    for tag, data in sorted(tables.items()):
        directory += struct.pack('>4sIII', tag, checksum(data), position + len(body), len(data))
        body += data + b'\0' * (-len(data) % 4)
    font = bytearray(header + directory + body)
    head = position + sum(len(data) + -len(data) % 4 for tag, data in sorted(tables.items()) if tag < b'head')
    struct.pack_into('>I', font, head + 8, (0xB1B0AFBA - checksum(bytes(font))) & 0xFFFFFFFF)
    return bytes(font)


if __name__ == '__main__':
    OUTPUT.write_bytes(build())
    print(f'{OUTPUT.name}：{OUTPUT.stat().st_size} 字节')
