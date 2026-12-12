"""Read same-name plugin skills without changing plugin files or assignments."""
from collections import defaultdict
from pathlib import Path
import tomllib

from .codex_config import CONFIG_PATH
from .scan import disabled_rules, is_disabled, scan_root


def matches(home, catalog, names):
    result = defaultdict(dict)
    for profile in catalog:
        agent = profile['id']
        config_path = home / CONFIG_PATH
        config = {}
        if agent == 'codex' and config_path.is_file():
            try:
                config = tomllib.loads(config_path.read_text(encoding='utf-8'))
            except (OSError, UnicodeError, tomllib.TOMLDecodeError):
                continue
        # Local skill stops are independent of plugin skills with the same name.
        rules = disabled_rules(
            [entry for entry in config.get('skills', {}).get('config', [])
             if ':' in entry.get('name', '') or 'path' in entry],
            config_path, home)
        found = defaultdict(set)
        for relative, category in profile['readonly_roots']:
            if category not in {'plugin', 'plugin_cache'}:
                continue
            root = home / relative
            if agent == 'codex' and category == 'plugin_cache':
                sources = ((folder, folder.parent.parent.parent.name, folder.parent.parent.name)
                           for folder in root.glob('*/*/*/skills'))
            else:
                sources = ((root, None, None),)
            for folder, marketplace, plugin in sources:
                for skill in scan_root(folder, user_root=False, digest=False)['skills']:
                    name = skill['name']
                    if not skill['valid'] or name not in names:
                        continue
                    locations = Path(skill['path']).relative_to(root).parts
                    owner = plugin or (locations[2] if locations[:1] == ('cache',) and len(locations) > 2
                                       else locations[0] if locations else name)
                    if agent == 'codex':
                        settings = config.get('plugins', {})
                        key = owner + '@' + (marketplace or 'user')
                        keys = (key,) if marketplace else (key, owner + '@local')
                        if any(settings.get(item, {}).get('enabled') is False for item in keys):
                            continue
                        if marketplace == 'openai-curated-remote' and key not in settings and not any(
                                (location / '.codex-remote-plugin-install.json').is_file()
                                for location in (folder.parent, folder.parent.parent)):
                            continue
                        if is_disabled({**skill, 'name': owner + ':' + name}, rules):
                            continue
                    found[name].add(owner)
        for name, owners in found.items():
            result[name][agent] = f'{profile["name"]} 插件已启用同名技能（{"、".join(sorted(owners))}）'
    return result
