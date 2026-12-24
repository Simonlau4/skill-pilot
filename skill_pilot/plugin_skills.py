"""Read installed plugins without changing their files or configuration."""
from collections import defaultdict
import json
from pathlib import Path
import tomllib

from . import profiles
from .codex_config import CONFIG_PATH
from .scan import disabled_rules, is_disabled, scan_root


_MARKET_DIRECTORIES = {'marketplaces', 'skills-marketplace', 'connectors-marketplace'}
_PLUGIN_CONTAINERS = _MARKET_DIRECTORIES | {'skills', 'cache', 'local', 'store'}


def _sources(root, agent, category):
    if agent == 'codex' and category == 'plugin_cache':
        for folder in sorted(root.glob('*/*/*')):
            owner, marketplace = folder.parent.name, folder.parent.parent.name
            if marketplace not in _PLUGIN_CONTAINERS and owner not in _PLUGIN_CONTAINERS and folder.is_dir():
                yield folder, owner, marketplace
        return
    patterns = ['*']
    if agent in {'claude', 'cursor'}:
        patterns.extend(['cache/*/*', 'local/*', 'store/*'])
    for pattern in patterns:
        for folder in sorted(root.glob(pattern)):
            if pattern.startswith('cache/') and folder.parent.name in _PLUGIN_CONTAINERS:
                continue
            if not folder.is_dir() or _PLUGIN_CONTAINERS.intersection(folder.relative_to(root).parts[1:]):
                continue
            if folder.name.startswith('.') or folder.name in _PLUGIN_CONTAINERS:
                continue
            yield folder, folder.name, None


_MANIFESTS = ('.claude-plugin/plugin.json', '.codex-plugin/plugin.json', '.cursor-plugin/plugin.json', 'plugin.json')


def _line(value, limit):
    text = ' '.join(value.split()) if isinstance(value, str) else ''
    return text if len(text) <= limit else text[:limit - 1].rstrip() + '…'


def _about(packages, agent):
    """The plugin's own display name, one-line summary and whether it connects a service."""
    ordered = sorted(_MANIFESTS, key=lambda path: not path.startswith(f'.{agent}-'))
    about = {'title': '', 'summary': '', 'service': False}
    for package in packages:
        for path in ordered:
            manifest = package / path
            try:
                if not manifest.is_file() or manifest.stat().st_size > 1_000_000:
                    continue
                data = json.loads(manifest.read_text(encoding='utf-8'))
            except (OSError, ValueError, RecursionError):
                continue
            if not isinstance(data, dict):
                continue
            shown = data['interface'] if isinstance(data.get('interface'), dict) else {}
            about['title'] = about['title'] or _line(shown.get('displayName') or data.get('displayName'), 80)
            about['summary'] = about['summary'] or _line(shown.get('shortDescription') or data.get('description'), 200)
            about['service'] = about['service'] or bool(data.get('apps'))
            break
    return about


def installed(home, profile, about=None):
    """Skills per plugin; pass a dict as `about` to also collect how each plugin describes itself."""
    agent = profile['id']
    config_path = home / CONFIG_PATH
    config = {}
    if agent == 'codex' and config_path.is_file():
        try:
            config = tomllib.loads(config_path.read_text(encoding='utf-8'))
        except (OSError, UnicodeError, tomllib.TOMLDecodeError):
            return {}
    # Local skill stops are independent of plugin skills with the same name.
    rules = disabled_rules(
        [entry for entry in config.get('skills', {}).get('config', [])
         if ':' in entry.get('name', '') or 'path' in entry],
        config_path, home)
    found = {}
    for relative, category in profile['readonly_roots']:
        if category not in {'plugin', 'plugin_cache'} or _MARKET_DIRECTORIES.intersection(Path(relative).parts):
            continue
        root = home / relative
        for folder, owner, marketplace in _sources(root, agent, category):
            if agent == 'codex':
                settings = config.get('plugins', {})
                key = owner + '@' + (marketplace or 'user')
                keys = (key,) if marketplace else (key, owner + '@local')
                if any(settings.get(item, {}).get('enabled') is False for item in keys):
                    continue
                if marketplace == 'openai-curated-remote' and key not in settings and not any(
                        (location / '.codex-remote-plugin-install.json').is_file()
                        for location in (folder, folder.parent)):
                    continue
            scan_at = folder / 'skills' if marketplace else folder
            inventory = scan_root(scan_at, user_root=False, digest=False,
                                  excluded=[folder / part for part in _MARKET_DIRECTORIES])
            skills = [
                skill for skill in inventory['skills']
                if skill['valid'] and not _MARKET_DIRECTORIES.intersection(
                    Path(skill['path']).relative_to(folder).parts)
            ]
            packages = [folder]
            if folder.parent.parent.name == 'cache':
                packages.extend(path for path in folder.iterdir() if path.name not in _PLUGIN_CONTAINERS)
            if not skills and not any(
                    (package / 'skills').is_dir() or any((package / manifest).is_file() for manifest in _MANIFESTS)
                    for package in packages):
                continue
            plugin = found.setdefault(owner, {})
            if about is not None:
                about[owner] = _about(packages, agent)
            for skill in skills:
                name = skill['name']
                if agent == 'codex' and is_disabled({**skill, 'name': owner + ':' + name}, rules):
                    continue
                plugin[name] = {field: skill[field] for field in ('name', 'description', 'description_tokens')}
                plugin[name]['manual_only'] = profiles.manual_only(skill, profile)
    return found


def matches(home, catalog, names):
    result = defaultdict(dict)
    for profile in catalog:
        found = defaultdict(list)
        for owner, skills in sorted(installed(home, profile).items()):
            for name in skills.keys() & names:
                found[name].append(owner)
        for name, owners in found.items():
            result[name][profile['id']] = f'{profile["name"]} 插件已启用同名技能（{"、".join(owners)}）'
    return result
