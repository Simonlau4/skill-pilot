"""看板的外观选项：节日装扮、团队页小宠物。存在本机，因为看板每次打开的端口不同，浏览器记不住。"""
import json
import threading
from pathlib import Path

from .labels import atomic_write

FILE_NAME = 'look.json'
CHOICES = {'festival': ('auto', 'christmas', 'off'), 'pets': ('on', 'off')}   # 第一个是默认值
_lock = threading.Lock()


def load(home):
    try:
        saved = json.loads((Path(home) / '.skill-pilot' / FILE_NAME).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        saved = None
    if not isinstance(saved, dict):
        saved = {}
    return {name: saved[name] if saved.get(name) in values else values[0] for name, values in CHOICES.items()}


def save(home, body):
    """只改送来的那几项，其余保持原样。"""
    picked = {name: body[name] for name in CHOICES if name in body}
    if not picked or any(value not in CHOICES[name] for name, value in picked.items()):
        raise ValueError('没有这个外观选项，请重新选择。')
    with _lock:
        look = {**load(home), **picked}
        atomic_write(home, FILE_NAME, json.dumps(look) + '\n')
    return look
