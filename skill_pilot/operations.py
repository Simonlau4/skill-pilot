from .platform_support import copytree
from .platform_support import rmtree
"""M3 assignment, installation, absorption and reversible local operations."""
import copy
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from .platform_support import fcntl, is_junction, readlink
import hashlib
import json
import logging
import os
import re
import shutil
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path

from . import codex_config, plugin_skills, profiles, projects
from .scan import SKIP_CONTENT, content_digest, metadata, scan_root, tokens, disabled_rules, read_disabled, is_disabled
from .store import (PROJECT, _restore, backup, backup_kind, check_links, git_tree, guard, physical_state, remove,
                    target_home, transaction, write_allowed, write_json, write_json_atomic)
from .sync import (assignment_entries, reconcile_assignments, visibility, cell_notes, notes,
                   external_disable_rules, externally_disabled, effective_assignments, disabled_lists,
                   reuse_directory_lookups)
from .sources import github, normalize
from . import labels, tags, normalization

DEPENDENCY_DECISIONS = PROJECT / 'docs/dependency-decisions.json'
operation_batch = ContextVar('operation_batch', default=None)
_CURATED_LOCK = threading.Lock()
_CURATED_CACHE = None  # (path_str, mtime_ns, size, tuple_of_(name, frozenset))
_SKILL_NAME_RE = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]*')


class RollbackError(ValueError):
    """A failed operation could not be restored; later writes must stop."""


class AssignmentChanged(ValueError):
    """The page should recheck its pending assignments against the latest state."""


class PreviewSuperseded(Exception):
    """A newer read-only assignment check replaced this one before it finished."""


def curated_dependencies():
    """agent 已判定的依赖（用户不逐条确认）：只读取已确认依赖；正文猜测和否定建议不再参与。"""
    global _CURATED_CACHE
    path = DEPENDENCY_DECISIONS
    try:
        st = path.stat()
    except OSError:
        return {}, {}
    sig = (os.fspath(path), st.st_mtime_ns, st.st_size)
    with _CURATED_LOCK:
        cached = _CURATED_CACHE
        if cached is not None and cached[:3] == sig:
            return {name: set(deps) for name, deps in cached[3]}, {}
    data = json.loads(path.read_text())
    confirmed = {}
    for name, dependency in data.get('confirmed', []):
        confirmed.setdefault(name, set()).add(dependency)
    frozen = tuple((name, frozenset(deps)) for name, deps in confirmed.items())
    with _CURATED_LOCK:
        _CURATED_CACHE = (*sig, frozen)
    return confirmed, {}


def load(home=None):
    home = target_home() if home is None else Path(home).resolve()
    path = home / '.skill-pilot/registry.json'
    if not path.is_file():
        raise ValueError('请先完成首次整理，再管理技能分配。')
    registry = json.loads(path.read_text())
    all_profs = profiles.all_profiles(home)
    catalog = {p['id']: p for p in all_profs}
    agents_file = home / '.skill-pilot/agents.json'
    agent_ids = profiles.state(home)['onboarded'] if agents_file.is_file() else [p['id'] for p in profiles.PROFILES]
    if not set(agent_ids) <= catalog.keys():
        raise ValueError('有 Agent 的接入档案没有读懂，请先核对。')
    builtin_ids = {p['id'] for p in profiles.PROFILES}
    managed_profiles = ([p for p in profiles.PROFILES if p['id'] in agent_ids] +
                        [catalog[a] for a in agent_ids if a not in builtin_ids])
    agents = [p['id'] for p in managed_profiles]
    readonly = ({r for p in all_profs for r, _ in p['readonly_roots']} |
                {r for r, category in profiles.CATALOG['classified_roots'] if category != 'ignored'})
    readonly_norm = tuple(profiles._norm_rel(r) for r in readonly)
    readonly_prefixes = tuple(r if r.endswith('/') else r + '/' for r in readonly_norm)
    readonly_exact = set(readonly_norm)
    for name, skill in registry['skills'].items():
        if not _SKILL_NAME_RE.fullmatch(name):
            raise ValueError('登记表中的技能名称不正确。')
        for entry in skill.get('entries', []):
            if not any(profiles.reads(p, entry) for p in managed_profiles):
                raise ValueError('登记表中有不属于已接入 Agent 的技能入口。')
            has_parent_ref = ('..' in entry.split('/') if isinstance(entry, str) and '\\' not in entry
                              else '..' in Path(entry).parts)
            if has_parent_ref:
                raise ValueError('登记表涉及只读目录，已停止操作。')
            norm_entry = profiles._norm_rel(entry)
            if norm_entry in readonly_exact or norm_entry.startswith(readonly_prefixes):
                raise ValueError('登记表涉及只读目录，已停止操作。')
    confirmed, _ = curated_dependencies()
    known = registry['skills'].keys() | registry.get('external_skills', {}).keys()
    for name, skill in registry['skills'].items():
        rejected = {n for n, decision in skill.get('dependency_decisions', {}).items() if decision == 'rejected'}
        extra = confirmed.get(name, set()) & known - rejected
        if extra - set(skill.get('requires', [])):
            skill['requires'] = sorted(set(skill.get('requires', [])) | extra)
    return home, registry, agents


def revision(home, agents):
    catalog = profiles.managed(home, agents)
    roots = sorted({r for p in catalog for r in p['skill_roots']})
    paths = roots + profiles.config_paths(home, agents) + ['.agents/.skill-lock.json', '.skill-pilot/registry.json',
                     '.skill-pilot/agents.json', '.skill-pilot/bases']
    state = {p: physical_state(home / p) for p in paths}
    state[projects.FILE] = physical_state(home / projects.FILE)
    state['project_entries'] = projects.revision_state(home)
    state['store'] = content_digest(home / '.skill-pilot/store')
    # Executable-only changes must invalidate an update or merge review too.
    state['skill_trees'] = {p.name: git_tree(p)
                            for p in (home / '.skill-pilot/store').iterdir()
                            if p.is_dir() and not p.name.startswith('.')}
    return hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()


def _scan_managed_roots(home, agents, *, catalog=None, scanned_roots=None):
    catalog = profiles.managed(home, agents) if catalog is None else catalog
    roots = sorted({r for p in catalog for r in p['skill_roots']})
    inventories = []
    for root in roots:
        recursive = bool(profiles.root_nested(root, catalog))
        cache_key = (root, recursive)
        if scanned_roots is not None and cache_key in scanned_roots:
            inventory = scanned_roots[cache_key]
        else:
            inventory = scan_root(home / root, recursive,
                                  excluded=profiles.exclusions(home / root, home), digest=False)
            if scanned_roots is not None:
                scanned_roots[cache_key] = inventory
        if inventory['errors']:
            raise ValueError('有技能目录没有完整读出，请刷新后再统一管理。')
        inventories.append(inventory)
    return catalog, inventories


def external_skills(home, agents, registry=None, *, actual=None, scanned_roots=None):
    registry = load(home)[1] if registry is None else registry
    result = []
    catalog = profiles.managed(home, agents)
    visible = visibility(home, catalog, digest=False, root_cache=scanned_roots) if actual is None else actual
    _, inventories = _scan_managed_roots(home, agents, catalog=catalog, scanned_roots=scanned_roots)
    store_root = (home / '.skill-pilot/store').resolve()
    external_names = registry.get('external_skills', {})
    for inventory in inventories:
        for skill in inventory['skills']:
            if skill['name'] in external_names:
                continue
            path = Path(skill['path'])
            if not skill['valid'] or path.is_symlink() or not path.is_dir():
                continue
            if not _SKILL_NAME_RE.fullmatch(skill['name']):
                raise ValueError('新装技能的名称不能安全用作文件夹名称，请先核对。')
            if Path(skill['resolved_path']).is_relative_to(store_root):
                continue
            check_links(path, home)
            relative = path.relative_to(home).as_posix()
            readers = [p['id'] for p in catalog if profiles.reads(p, relative) and skill['name'] in visible[p['id']]['available']]
            registered = skill['name'] in registry['skills']
            same = (normalization.tree(path) == normalization.tree(home / '.skill-pilot/store' / skill['name'])
                    if registered else None)
            digest_val = skill['digest'] if skill['digest'] is not None else content_digest(path)
            result.append({**skill, 'digest': digest_val, 'relative': relative, 'assigned_agents': readers,
                           'registered': registered, 'same_content': same,
                           'manual_only_for': [p['id'] for p in catalog if profiles.reads(p, relative) and profiles.manual_only(skill, p)]})
    return result


def new_skills(home, agents):
    return [s for s in external_skills(home, agents) if not s['registered']]


def listing_tokens(name, info):
    """agent 每次新对话会读到的内容：技能名加说明。"""
    return tokens(info.get('name', name) + ' ' + info.get('description', ''))


def table(home=None):
    home, registry, agents = load(home)
    catalog = profiles.by_id(home)
    managed = [catalog[a] for a in agents]
    with reuse_directory_lookups():
        cells = cell_notes(registry, home, agents)
        plugins = plugin_skills.matches(home, managed, registry['skills'])
        rules = external_disable_rules(registry, home)
        active = effective_assignments(registry, home, rules, catalog=catalog)
        # 用户在 Agent 自己的设置里停用的格子：批量启用时跳过，不替用户解除。
        user_disabled = {}
        path_agents = [agent for agent in agents if agent in rules and rules[agent]['paths']]
        placement = profiles.managed(home) if path_agents else None

        def disabled_by_path(name, skill, agent):
            # 还没分配的格子也可能被按路径停用：按「分配后会落在哪」核对，免得批量启用时又要解除停用。
            # 和别的 Agent 共用目录、放不下的格子本来就启用不了（预览时会说明原因），这里当作没停用。
            try:
                return externally_disabled(name, skill, agent, home, rules, planned=True, catalog=catalog, managed=placement)
            except ValueError:
                return False

        for name, skill in registry['skills'].items():
            off = set(skill['assigned_agents']) - set(active[name])
            off |= {agent for agent in agents if agent in rules and name in rules[agent]['names']}
            off |= {agent for agent in path_agents if agent not in off and agent not in skill['assigned_agents']
                    and disabled_by_path(name, skill, agent)}
            user_disabled[name] = sorted(off)
            for agent in off:
                cells[name][agent] = catalog[agent]['name'] + ' 中已由你停用，原设置保持不变'
        # 看板上的中文名和分组只用于显示；没写的技能显示原名。
        groups = labels.read(home)
        display = {name: label for group in groups for name, label in group['skills'].items()}
        user_tags = tags.read(home)
        blank = {'title': '', 'summary': '', 'description': ''}
        rows = []
        for name, skill in sorted(registry['skills'].items()):
            path = home / '.skill-pilot/store' / name
            manifest = path / 'SKILL.md'
            info = metadata(manifest.read_text()) if manifest.is_file() else {}
            label = display.get(name, blank)
            try:
                source = normalize(skill['source'])
            except ValueError:
                source = {'kind': 'skip', 'label': '没查清楚'}
            rows.append({'name': name, 'title': label['title'], 'summary': label['summary'], 'description': info.get('description', ''),
                         'description_zh': label['description'], 'tags': user_tags.get(name, []),
                         'description_tokens': listing_tokens(name, info), 'source': skill['source'],
                         'source_label': source['label'], 'source_kind': source['kind'],
                         'assigned_agents': active[name], 'requires': skill.get('requires', []),
                         'withdrawn': bool(skill.get('withdrawn')), 'withdrawn_at': skill.get('withdrawn_at'),
                         'previous_agents': [a for a in skill.get('withdrawn_agents', []) if a in agents],
                         'update_watch': skill.get('update_watch') or 'all',
                         'local_modified': normalization.tree(path) != normalization.tree(home / '.skill-pilot/bases' / name),
                         'cell_notes': cells[name], 'plugin_notes': plugins.get(name, {}),
                         'user_disabled': user_disabled[name]})
        scanned_roots = {}
        actual = visibility(home, managed, digest=False, root_cache=scanned_roots)
        from .external import rows as external_rows
        for row in external_rows(home, registry, agents, actual, scanned_roots=scanned_roots):
            label = display.get(row['name'], blank)
            rows.append({'user_disabled': [], **row, 'title': label['title'], 'summary': label['summary'],
                         'description_zh': label['description'], 'tags': user_tags.get(row['name'], [])})
        external = external_skills(home, agents, registry, actual=actual, scanned_roots=scanned_roots)
        row_names = {s['name'] for s in rows}
        assignments = projects.assigned_map(home)
        for row in rows:
            row['assigned_projects'] = assignments.get(row['name'], [])
            row['in_use'] = projects.in_use(row['name'], row, assignments)
        project_rows = projects.views(home, registry['skills'], {r['name']: r['description_tokens'] for r in rows})
        return {'home': str(home), 'revision': revision(home, agents), 'write_allowed': write_allowed(home), 'skills': rows, 'projects': project_rows,
                'actual_assignments': {s['name']: [a for a in agents if s['name'] in actual[a]['available']] for s in rows},
                'agents': [{'id': a, 'name': catalog[a]['name'],
                            'activation': profiles.activation_note(catalog[a]),
                            'activation_mode': catalog[a]['activation'],
                            'activation_text': profiles.activation_text(catalog[a]),
                            'count': sum(a in s['assigned_agents'] for s in rows),
                            'description_tokens': sum(s['description_tokens'] for s in rows if a in s['assigned_agents'])}
                           for a in agents], 'notes': notes(home, agents),
                'new_skills': [s for s in external if not s['registered']],
                'changed_skills': [s for s in external if s['registered']],
                'groups': [{'name': group['name'], 'skills': [n for n in group['skills'] if n in row_names]}
                           for group in groups if any(n in row_names for n in group['skills'])],
                'labels_pending': sum(labels.needs_work(display.get(row['name'])) for row in rows if not row.get('read_only')),
                'llm_configured': labels.configured(home),
                'llm_key': bool(labels.settings(home).get('api_key'))}


def plugins(home):
    home = Path(home).resolve()
    registry = {'skills': {}}
    managed = []
    if (home / '.skill-pilot/registry.json').is_file():
        home, registry, agents = load(home)
        managed = profiles.managed(home, agents)
    active = effective_assignments(registry, home)
    local = {profile['id']: set() for profile in managed}
    if active:
        _, inventories = _scan_managed_roots(home, list(local), catalog=managed)
        targets = {name: (home / '.skill-pilot/store' / name).resolve() for name in active}
        for inventory in inventories:
            for skill in inventory['skills']:
                name = skill['name']
                if not skill['valid'] or skill['kind'] != 'link' or targets.get(name) != Path(skill['resolved_path']):
                    continue
                entry = Path(skill['path']).relative_to(home)
                for profile in managed:
                    agent = profile['id']
                    if agent in active[name] and profiles.reads(profile, entry.as_posix()):
                        local[agent].add(name)
    result = []
    for profile in managed:
        agent = profile['id']
        cards, about = [], {}
        for name, skills in sorted(plugin_skills.installed(home, profile, about).items()):
            rows = [{**skill, 'local_duplicate': skill_name in local[agent]}
                    for skill_name, skill in sorted(skills.items())]
            cards.append({'name': name, **about[name], 'skills': rows, 'skill_count': len(rows),
                          'description_tokens': sum(row['description_tokens'] for row in rows if not row['manual_only']),
                          'duplicate_count': sum(row['local_duplicate'] for row in rows)})
        result.append({'id': agent, 'name': profile['name'], 'plugins': cards,
                       'plugin_count': len(cards), 'skill_count': sum(card['skill_count'] for card in cards),
                       'duplicate_count': sum(card['duplicate_count'] for card in cards)})
    return {'agents': result, 'write_allowed': write_allowed(home)}


def history(home=None):
    home = target_home() if home is None else Path(home).resolve()
    directory = home / '.skill-pilot/logs'
    records = [json.loads(p.read_text()) for p in directory.glob('*.json')]
    undone = {r['undo_of'] for r in records if r.get('undo_of')}
    return [{**r, 'undone': r['id'] in undone} for r in sorted(records, key=lambda r: r['time'], reverse=True)]


def _user_path(raw, home):
    text = str(raw).strip()
    if text.startswith('~/'):
        return (home / text[2:]).resolve()
    path = Path(text)
    if not path.is_absolute():
        path = home / path
    return path.resolve()


def _entry_key(raw, home):
    text = str(raw).strip()
    if text.startswith('~/'):
        return text[2:]
    path = Path(text)
    if not path.is_absolute():
        return path.as_posix()
    try:
        return path.resolve().relative_to(home).as_posix()
    except ValueError:
        return None


def _home_file(raw, home):
    located = _user_path(raw, home)
    try:
        located.relative_to(home)
    except ValueError:
        return None
    return located if located.is_file() else None


def path_warnings(removed, home=None):
    # 只认当前用户主目录里真实存在的引用文件，不套用别人的目录。
    home = target_home() if home is None else Path(home).resolve()
    warnings = []

    def add(located, impacted):
        if impacted:
            warnings.append({'file': '~/' + located.relative_to(home).as_posix(), 'entries': impacted})

    companion = PROJECT / 'work/path-references.json'
    if companion.is_file():
        records = json.loads(companion.read_text())['records']
        for row in records:
            located = _home_file(row.get('file', ''), home)
            if located is None:
                continue
            references = [key for key in (_entry_key(raw, home) for raw in row.get('references', [])) if key]
            add(located, [e for e in removed if any(r == e or r.startswith(e + '/') for r in references)])
    else:
        for line in (PROJECT / 'docs/path-references.md').read_text().splitlines():
            cells = line.split('|')
            if len(cells) < 5:
                continue
            raw_file = cells[1].strip().strip('`')
            if not raw_file.startswith(('~/', '/')):
                continue
            located = _home_file(raw_file, home)
            if located is None:
                continue
            names = re.findall(r'`([^`]+)`', cells[2])
            add(located, [e for e in removed if Path(e).name in names])
    return warnings


def assignment_plan(registry, agents, changes, home=None, *, review_external=False):
    home = target_home() if home is None else Path(home).resolve()
    catalog = profiles.by_id(home)
    managed = [catalog[a] for a in agents]
    result = copy.deepcopy(registry)
    external = external_disable_rules(registry, home)
    releases = set()
    def require_enabled(name, agent, explicit=False):
        if (name, agent) in releases or not externally_disabled(
                name, result['skills'][name], agent, home, external, planned=True, catalog=catalog):
            return
        if review_external and explicit and agent == 'codex':
            releases.add((name, agent))
            return
        raise ValueError(f'{catalog[agent]["name"]} 的独立停用设置中，「{name}」已由你停用，原设置已保留。请先在该 Agent 中启用它，或取消给该 Agent 安装。')
    explicit_removals, changed, reasons, auto_added = set(), set(), [], []
    for change in changes:
        name, agent, enabled = change['skill'], change['agent'], change['enabled']
        if name not in result['skills'] or agent not in agents or type(enabled) is not bool:
            raise ValueError('请选择登记表里的技能和已接入的 Agent。')
        assigned = set(result['skills'][name]['assigned_agents'])
        if enabled:
            require_enabled(name, agent, explicit=True)
            assigned.add(agent)
            result['skills'][name].pop('withdrawn', None)
            result['skills'][name].pop('withdrawn_at', None)
        else:
            assigned.discard(agent)
            explicit_removals.add((name, agent))
        result['skills'][name]['assigned_agents'] = sorted(assigned)
    ext_visibility = None
    def include(name, agent, visiting):
        nonlocal ext_visibility
        if name in visiting:
            return
        for dependency in result['skills'][name].get('requires', []):
            if dependency in result.get('external_skills', {}):
                if ext_visibility is None:
                    ext_visibility = visibility(home, managed, digest=False)
                if dependency not in ext_visibility[agent]['available']:
                    raise ValueError(f'{name} 需要的 {dependency} 由外部工具维护，请先在 {catalog[agent]["name"]} 中启用它。')
                continue
            if dependency not in result['skills']:
                raise ValueError(f'{name} 需要的 {dependency} 还没有收进技能库，请先安装。')
            if (dependency, agent) in explicit_removals:
                continue
            require_enabled(dependency, agent)
            assigned = result['skills'][dependency]['assigned_agents']
            if agent not in assigned:
                assigned.append(agent); assigned.sort()
                reasons.append(f'因为 {name} 需要 {dependency}，已一起勾上给 {catalog[agent]["name"]}')
                auto_added.append({'skill': dependency, 'agent': agent, 'because': name})
            include(dependency, agent, visiting | {name})
    # Only new selections expand dependencies; withdrawing a dependency requires consent.
    for name, skill in result['skills'].items():
        for agent in set(skill['assigned_agents']) - set(registry['skills'][name]['assigned_agents']):
            include(name, agent, set())
    dependency_warnings = []
    for name, agent in sorted(explicit_removals):
        users = [n for n, s in result['skills'].items() if agent in s['assigned_agents'] and name in s.get('requires', [])]
        if users:
            dependency_warnings.append(f'{catalog[agent]["name"]} 的 {"、".join(users)} 仍需要 {name}，撤下后这些技能可能无法正常使用。')
    removed = []
    for name, skill in result['skills'].items():
        if skill['assigned_agents'] != registry['skills'][name]['assigned_agents']:
            changed.add(name)
            removed += sorted(set(skill.get('entries', [])) - set(assignment_entries(name, skill['assigned_agents'], home, managed)))
    summary = []
    for agent in agents:
        added = [n for n in changed if agent in result['skills'][n]['assigned_agents'] and agent not in registry['skills'][n]['assigned_agents']]
        withdrawn = [n for n in changed if agent not in result['skills'][n]['assigned_agents'] and agent in registry['skills'][n]['assigned_agents']]
        if added:
            summary.append(f'将给 {catalog[agent]["name"]} 加 {len(added)} 个')
        if withdrawn:
            summary.append(f'从 {catalog[agent]["name"]} 撤下 {len(withdrawn)} 个')
    release_warnings = []
    if releases:
        plugins = plugin_skills.matches(home, managed, {name for name, _ in releases})
        for name, agent in sorted(releases):
            message = f'「{name}」已在 Codex 中由你停用，确认后将解除停用并启用本地版。'
            plugin = plugins.get(name, {}).get(agent)
            if plugin:
                message += f'{plugin}，启用本地版可能与插件版重复加载。'
            release_warnings.append({'skill': name, 'agent': agent, 'message': message})
        summary.append(f'将解除 Codex 中 {len(releases)} 个技能的停用设置')
    return {'registry': result, 'changed': sorted(changed), 'reasons': reasons, 'auto_added': auto_added,
            'dependency_warnings': dependency_warnings, 'path_warnings': path_warnings(removed, home),
            'release_warnings': release_warnings,
            'message': '、'.join(summary) or '分配没有变化'}


def _stop_if_superseded(cancelled):
    if cancelled and cancelled():
        raise PreviewSuperseded()


def _assignment_skill_entries(home, agents, *, catalog=None, scanned_roots=None):
    """Separate independent copies from live entries pointing at the store."""
    _, inventories = _scan_managed_roots(home, agents, catalog=catalog, scanned_roots=scanned_roots)
    store_root = (home / '.skill-pilot/store').resolve()
    entries, links = {}, {}
    for inventory in inventories:
        for skill in inventory['skills']:
            if not skill['valid']:
                continue
            path = Path(skill['path'])
            resolved = Path(skill['resolved_path'])
            is_link = skill['kind'] == 'link'
            if is_link and resolved == store_root / skill['name']:
                links.setdefault(skill['name'], set()).add(path.relative_to(home).as_posix())
                continue
            if is_link or not path.is_dir():
                continue
            if not _SKILL_NAME_RE.fullmatch(skill['name']):
                raise ValueError('新装技能的名称不能安全用作文件夹名称，请先核对。')
            if resolved.is_relative_to(store_root):
                continue
            entries.setdefault(skill['name'], set()).add(path.relative_to(home).as_posix())
    return entries, links


def preview_assign(changes, home=None, recheck=False, cancelled=None, *, review_external=False):
    home, registry, agents = load(home)
    _stop_if_superseded(cancelled)
    if any('project' in c for c in changes):
        _, review, _, _ = _project_assignment(changes, home, registry, agents, review_external)
        return review
    if recheck or review_external:
        return _recheck_assignment(changes, home, registry, agents, cancelled, review_external)[0]
    with reuse_directory_lookups():
        plan = assignment_plan(registry, agents, changes, home)
        active = effective_assignments(plan['registry'], home)
        cost = {n: listing_tokens(n, metadata((home / '.skill-pilot/store' / n / 'SKILL.md').read_text()))
                for n in registry['skills']}
        return {k: v for k, v in plan.items() if k != 'registry'} | {
            'assignments': active,
            'cell_notes': cell_notes(plan['registry'], home, agents),
            'after': {a: {'count': sum(a in assigned for assigned in active.values()),
                          'description_tokens': sum(cost[n] for n, assigned in active.items() if a in assigned)}
                      for a in agents}}


def _recheck_assignment(changes, home, registry, agents, cancelled=None, review_external=False):
    """Reapply only explicit intent to observed assignments, without adopting files."""
    with reuse_directory_lookups():
        return _recheck_assignment_body(changes, home, registry, agents, cancelled, review_external)


def _recheck_assignment_body(changes, home, registry, agents, cancelled, review_external):
    _stop_if_superseded(cancelled)
    start = revision(home, agents)
    _stop_if_superseded(cancelled)
    catalog = profiles.managed(home, agents)
    scanned_roots = {}
    actual = visibility(home, catalog, digest=False, root_cache=scanned_roots)
    before = {a: actual[a]['available'] for a in agents}
    live = copy.deepcopy(registry)
    for name, skill in live['skills'].items():
        skill['assigned_agents'] = sorted(a for a in agents if name in before[a])
    base = {n: s['assigned_agents'] for n, s in live['skills'].items()}
    conflicts, valid = [], []
    def conflict(change, message):
        conflicts.append({'skill': change['skill'], 'agent': change['agent'], 'message': message})
    for change in changes:
        name, agent, enabled = change['skill'], change['agent'], change['enabled']
        if type(enabled) is not bool:
            raise ValueError('请选择要添加或撤下的技能。')
        if agent not in agents:
            conflict(change, '这个 Agent 已不再接入，无法应用这处选择。')
        elif name not in live['skills']:
            if enabled:
                conflict(change, '这个技能已经不在名单里，无法添加。')
        elif enabled and not (home / '.skill-pilot/store' / name / 'SKILL.md').is_file():
            conflict(change, '这个技能的文件已经不在，无法添加。')
        else:
            valid.append(change)
    try:
        plan = assignment_plan(live, agents, valid, home, review_external=review_external)
    except ValueError:
        # 一处走不通时逐项核对，只把真正走不通的那几处记为冲突，其余照常出计划，
        # 免得一批 24 处改动全部挂上同一句冲突、用户得自己找是哪一处。
        # 撤下的先核对：同一 Agent 显式撤下依赖时，启用依赖它的技能本来就该算通的，
        # 不能因为排在撤下之前就被误判。每轮先看这次核对是否已被更新的选择取代（不重新读盘），最后一次成功的计划直接沿用。
        accepted, plan = [], None
        for change in [c for c in valid if not c['enabled']] + [c for c in valid if c['enabled']]:
            _stop_if_superseded(cancelled)
            try:
                trial = assignment_plan(live, agents, accepted + [change], home, review_external=review_external)
            except ValueError as error:
                conflict(change, str(error))
            else:
                accepted.append(change)
                plan = trial
        valid = accepted
        if plan is None:
            plan = assignment_plan(live, agents, [], home, review_external=review_external)
    _stop_if_superseded(cancelled)
    # Any external replacement of a selected entry needs a source decision.
    foreign, live_entries = _assignment_skill_entries(home, agents, catalog=catalog, scanned_roots=scanned_roots)
    duplicate_removals = [c for c in valid if not c['enabled'] and c.get('local_duplicate') is True]
    readonly = [(home / root).resolve() for root in profiles.readonly_roots(home)] if duplicate_removals else []
    plugin_matches = (plugin_skills.matches(home, catalog, {c['skill'] for c in duplicate_removals})
                      if duplicate_removals else {})
    placements, preserved = {}, {}
    for name in plan['changed']:
        target = home / '.skill-pilot/store' / name
        info = metadata((target / 'SKILL.md').read_text()) if (target / 'SKILL.md').is_file() else {}
        affected = [c for c in valid if c['skill'] == name] or valid
        if plan['registry']['skills'][name]['assigned_agents'] and (
                info.get('name') != name or not info.get('description')):
            for change in affected:
                conflict(change, '「' + name + '」的技能文件已不完整或名称变了，无法安全添加。')
        assigned = set(plan['registry']['skills'][name]['assigned_agents'])
        kept, covered, changing_copy = set(), set(), False
        for entry in foreign.get(name, set()):
            readers = {p['id'] for p in catalog if profiles.reads(p, entry)}
            if (entry in registry['skills'][name].get('entries', []) or
                    any((name in before[a]) != (a in assigned) for a in readers)):
                changing_copy = True
            else:
                kept.add(entry)
                covered.update(readers & assigned)
        # An independent copy does not replace this reader's existing store version,
        # unless removing an unassigned non-disableable reader requires unlinking it.
        retained = set()
        for entry in live_entries.get(name, set()):
            readers = {p['id'] for p in catalog if profiles.reads(p, entry)}
            if readers & covered and not any(p['id'] in readers - assigned and not p['disable'] for p in catalog):
                retained.add(entry)
        covered.update(p['id'] for p in catalog if p['id'] in assigned and
                       any(profiles.reads(p, entry) for entry in retained))
        desired = sorted(set(assignment_entries(name, sorted(assigned - covered), home)) | retained)
        placements[name], preserved[name] = desired, kept
        for change in duplicate_removals:
            if change['skill'] != name:
                continue
            profile = next(p for p in catalog if p['id'] == change['agent'])
            existing = live_entries.get(name, set())
            removed = existing - set(desired)
            safe = (set(desired) <= existing and bool(removed) and
                    all(profiles.reads(profile, entry) for entry in removed) and
                    not any(profiles.reads(profile, entry) for entry in desired) and
                    all((home / entry).is_symlink() and readlink(home / entry) == str(target) for entry in desired) and
                    not any((home / entry).parent.resolve().is_relative_to(root)
                            for entry in removed for root in readonly))
            if change['agent'] not in plugin_matches.get(name, {}):
                conflict(change, '这个插件已没有同名技能，请刷新插件页后重新查看。')
            elif not safe:
                conflict(change, '这份本地技能与其他 Agent 共用，或位置已变化，无法单独撤下。')
        entries = (set(registry['skills'][name].get('entries', [])) | set(desired)) - kept
        replaced = changing_copy or any((p.exists() or p.is_symlink()) and
            (not p.is_symlink() or p.resolve() != target.resolve()) for p in (home / e for e in entries))
        if replaced:
            for change in affected:
                conflict(change, '「' + name + '」的位置被其他文件替换，请先在技能页的外部副本提醒里核对，或不改这处。')
    # Dry-run the same lossless config editor used by the write, before any backup or mutation.
    try:
        desired = disabled_lists(plan['registry'], home)
        for profile in profiles.managed(home, agents):
            if profile['disable']:
                adapter = profiles.adapter(profile)
                path = home / adapter.CONFIG_PATH
                original = path.read_bytes() if path.exists() else b''
                before_config = original
                ownership = plan['registry'].get(profile['disable'])
                if profile['id'] == 'codex' and plan['release_warnings']:
                    if path.resolve() != path or path.stat().st_nlink > 1:
                        for warning in plan['release_warnings']:
                            conflict(warning, 'Codex 的停用设置与其他文件共用，无法安全解除并撤销。')
                        continue

                    def matches(entry):
                        if ':' in entry.get('name', ''):
                            return False
                        rules = {'codex': disabled_rules([entry], path, home)}
                        return any(externally_disabled(w['skill'], plan['registry']['skills'][w['skill']],
                            'codex', home, rules, planned=True) for w in plan['release_warnings'])
                    original, ownership = codex_config.remove_external(original, ownership, matches)
                    plan['_released_config'] = original, ownership
                rendered, _ = adapter.render(original, ownership, desired[profile['id']])
                if rendered != before_config:
                    for change in duplicate_removals:
                        conflict(change, '这次应用需要调整 Agent 的设置，无法只撤下本地版。')
                disabled = read_disabled(path, home, text=rendered.decode('utf-8'))
                for name in plan['changed']:
                    if profile['id'] not in plan['registry']['skills'][name]['assigned_agents']:
                        continue
                    entries = assignment_entries(name, plan['registry']['skills'][name]['assigned_agents'], home)
                    readable = [entry for entry in entries if profiles.reads(profile, entry)]
                    if (profile['id'] == 'codex' and plan['release_warnings'] and
                            any(w['skill'] == name for w in plan['release_warnings']) and
                            externally_disabled(name, plan['registry']['skills'][name], 'codex', home,
                                                {'codex': disabled}, planned=True)) or (
                            readable and all(is_disabled({'name': name, 'path': str(home / entry)}, disabled)
                                             for entry in readable)):
                        for change in [c for c in valid if c['skill'] == name] or valid:
                            conflict(change, profile['name'] + ' 的独立停用设置仍关着「' + name + '」，无法应用这处选择。')
    except ValueError:
        for change in valid:
            conflict(change, 'Codex 的停用设置已被别处改过，无法安全合并，请先核对停用设置，或不改这处。')
    assignments = {n: s['assigned_agents'] for n, s in plan['registry']['skills'].items()}
    effects = [{'skill': n, 'agent': a, 'enabled': a in assignments[n]}
               for n in assignments for a in agents if (a in base[n]) != (a in assignments[n])]
    _stop_if_superseded(cancelled)
    result = {k: v for k, v in plan.items() if k != 'registry' and not k.startswith('_')} | {
        'revision': start, 'base_assignments': base, 'assignments': assignments, 'changes': effects,
        'conflicts': conflicts, 'cell_notes': cell_notes(plan['registry'], home, agents)}
    plan['_placements'], plan['_preserved_entries'] = placements, preserved
    return result, plan, before


def _snapshot(home, agents, checked, extra_paths=None, preserve_paths=None, *, registry=None, plan_id=None):
    roots = sorted({r for p in profiles.managed(home, agents) for r in p['skill_roots']})
    protected = set(preserve_paths or [])
    external = (load(home)[1] if registry is None else registry).get('external_skills', {})
    if external:
        from .external import entries
        protected.update(Path(s['path']).relative_to(home).as_posix()
                         for copies in entries(home, external, digest=False).values() for s in copies)
    return backup(home, {'roots': roots + profiles.config_paths(home, agents) + ['.skill-pilot/logs'] + (extra_paths or []),
                         'plan_id': revision(home, agents) if plan_id is None else plan_id,
                         'before_store_state': physical_state(home / '.skill-pilot/store'),
                         'before': visibility(home), 'protected': sorted(protected)}, checked,
                  kind='operation', in_progress=True)


def _has_unrestored_copies(directory):
    copies = directory / 'project_copies'
    if not copies.is_dir():
        return False
    for base, dirs, files in os.walk(copies, followlinks=False):
        if files:
            return True
        for name in dirs:
            if (Path(base) / name).is_symlink():
                return True
    return False


def _matches_pre_operation_state(home, manifest):
    before_revision = manifest.get('plan_id')
    before_store_state = manifest.get('before_store_state')
    if not isinstance(before_revision, str) or not before_revision:
        return False
    if not isinstance(before_store_state, str) or not before_store_state:
        return False
    try:
        _, _, current_agents = load(home)
        if revision(home, current_agents) != before_revision:
            return False
        if physical_state(home / '.skill-pilot/store') != before_store_state:
            return False
    except Exception:
        return False
    return True


def _reconcile_in_lock(home, checked):
    backups_root = home / '.skill-pilot/backups'
    if not backups_root.is_dir():
        return False
    pending = []
    for directory in sorted(backups_root.iterdir(), key=lambda p: p.name, reverse=True):
        if (not re.fullmatch(r'[0-9]{8}T[0-9]{12}', directory.name) or not directory.is_dir()
                or not (directory / 'manifest.json').is_file()):
            continue
        try:
            manifest = json.loads((directory / 'manifest.json').read_text())
        except Exception:
            continue
        if isinstance(manifest, dict) and manifest.get('in_progress') is True:
            pending.append((directory, manifest))
    if not pending:
        return False
    try:
        records = history(home)
    except Exception:
        logging.getLogger(__name__).warning('日志暂不可读，已保留进行中事务备份，待日志恢复后对账。')
        return False
    all_logged = {r['backup_id'] for r in records if r.get('backup_id')}
    changed = False
    for directory, manifest in pending:
        backup_id = directory.name
        if backup_id in all_logged:
            manifest.pop('in_progress', None)
            manifest.pop('preserve', None)
            manifest.pop('before_store_state', None)
            try:
                write_json_atomic(directory / 'manifest.json', manifest, checked)
            except (OSError, ValueError):
                logging.getLogger(__name__).warning('已提交备份 %s 的进行中标记没能清除。', backup_id)
            changed = True
            continue
        def _mark_preserved():
            manifest['preserve'] = True
            manifest.pop('in_progress', None)
            manifest.pop('before_store_state', None)
            try:
                write_json_atomic(directory / 'manifest.json', manifest, checked)
            except (OSError, ValueError):
                logging.getLogger(__name__).warning('中断备份 %s 没能写入保留标记，请先手动核对。', backup_id)
        try:
            outcome = projects.recover_interrupted(home, backup_id)
        except Exception:
            _mark_preserved()
            logging.getLogger(__name__).warning('上次中断的操作 %s 没能自动恢复，已保留原件备份。', backup_id)
            changed = True
            continue
        can_discard = (
            not _has_unrestored_copies(directory) and
            (outcome['clean'] if outcome['moved_copy'] else True) and
            _matches_pre_operation_state(home, manifest)
        )
        if can_discard:
            _discard_backup(directory, checked)
        else:
            _mark_preserved()
            if outcome['moved_copy']:
                logging.getLogger(__name__).warning('上次中断的操作 %s 已放回项目原件，其他改动未回退并已保留备份。', backup_id)
            else:
                logging.getLogger(__name__).warning('上次中断的操作 %s 未自动回退，已保留备份供核对。', backup_id)
        changed = True
    return changed


def reconcile_interrupted(home=None):
    home = target_home() if home is None else Path(home).resolve()
    if not write_allowed(home):
        return False
    backups_root = home / '.skill-pilot/backups'
    if not backups_root.is_dir():
        return False
    has_pending = False
    for directory in backups_root.iterdir():
        manifest_path = directory / 'manifest.json'
        if not re.fullmatch(r'[0-9]{8}T[0-9]{12}', directory.name) or not manifest_path.is_file():
            continue
        try:
            if json.loads(manifest_path.read_text()).get('in_progress') is True:
                has_pending = True
                break
        except Exception:
            continue
    if not has_pending:
        return False
    checked = lambda p: guard(p, home)
    checked(home / '.skill-pilot')
    with transaction(home) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return _reconcile_in_lock(home, checked)


def _discard_backup(directory, checked):
    try:
        remove(directory, checked)
    except (OSError, ValueError):
        logging.getLogger(__name__).warning('旧备份没能清理，将在下次操作后重试。')


def _prune_backups(home, checked):
    records = history(home)
    all_logged = {r['backup_id'] for r in records if r.get('backup_id')}
    groups, retained = set(), set()
    for record in records:
        if record['undone'] or record.get('undo_of'):
            continue
        group = ('batch', record['batch']) if record.get('batch') else ('operation', record['id'])
        if group in groups or len(groups) < 10:
            groups.add(group)
            retained.add(record['backup_id'])
    for directory in (home / '.skill-pilot/backups').iterdir():
        try:
            if (not re.fullmatch(r'[0-9]{8}T[0-9]{12}', directory.name) or not directory.is_dir()
                    or not (directory / 'manifest.json').is_file()):
                continue
            manifest = json.loads((directory / 'manifest.json').read_text())
            if not isinstance(manifest['paths'], list) or any(not isinstance(p, str) for p in manifest['paths']):
                raise ValueError()
            kind = backup_kind(manifest)
            if kind not in ('organize', 'operation', 'undo'):
                raise ValueError()
        except Exception:
            logging.getLogger(__name__).warning('备份 %s 的说明没能读出，已原样保留并跳过。', directory.name)
            continue
        unknown_modern = manifest.get('kind') == 'operation' and directory.name not in all_logged
        unrestored_copies = directory.name not in all_logged and (
            (directory / 'project_changes.json').is_file() or _has_unrestored_copies(directory)
        )
        if (directory.name not in retained and kind != 'organize' and not manifest.get('preserve') and
                not manifest.get('in_progress') and not unknown_modern and not unrestored_copies):
            _discard_backup(directory, checked)


def _validate(home, registry, agents, expected_visibility=None):
    current = visibility(home)
    active = effective_assignments(registry, home)
    managed = set(registry['skills'])
    for agent in agents:
        expected = {n for n, assigned in active.items() if agent in assigned}
        mismatch = (set(current[agent]['available']) != set(expected_visibility[agent]) if expected_visibility is not None
                    else set(current[agent]['available']) & managed != expected)
        if mismatch:
            raise ValueError(f'{profiles.by_id(home)[agent]["name"]} 的实际技能名单与勾选结果不一致，已经恢复原样。原有停用设置可能限制了这次分配。')
    return current


def _activated_agents(before_vis, after_vis, managed_agents):
    """Return managed agent IDs that gained a newly available skill or changed version."""
    affected = []
    for agent in managed_agents:
        after = after_vis.get(agent)
        if not after:
            continue
        before = before_vis.get(agent) or {'available': [], 'versions': {}}
        before_available = set(before.get('available', ()))
        before_versions = before.get('versions', {})
        after_versions = after.get('versions', {})
        if any(name not in before_available or after_versions.get(name) != before_versions.get(name)
               for name in after.get('available', ())):
            affected.append(agent)
    return affected


def _commit(home, registry, names, content_names, message, *, write_state=True):
    store = home / '.skill-pilot/store'
    present = [name for name in names if name in registry['skills']]
    if write_state:
        for name in present:
            write_json(store / '.skill-pilot-state' / (name + '.json'), registry['skills'][name], lambda p: guard(p, home))
    state_paths = ['.skill-pilot-state/' + n + '.json' for n in names]
    existing_state = [p for p in state_paths if (store / p).exists()]
    existing_content = [name for name in content_names if (store / name).exists()]
    paths = existing_state + existing_content
    if not (store / '.git').exists():
        github.git(store, 'init', '-q')
    deleted = [p for p in state_paths if not (store / p).exists()]
    deleted += [name for name in content_names if not (store / name).exists()]
    if deleted:
        paths += github.git(store, 'ls-files', '-z', '--', *deleted).split('\0')[:-1]
    if paths:
        github.git(store, 'add', '--', *paths)
    # Detached git housekeeping would still be changing files while the next operation backs them up.
    github.git(store, '-c', 'maintenance.autoDetach=false', '-c', 'gc.autoDetach=false',
               '-c', 'user.name=Skill Pilot', '-c', 'user.email=local@skill-pilot.invalid',
               '-c', 'commit.gpgsign=false', 'commit', '--allow-empty', '-qm', message,
               *(['--only', '--', *paths] if paths else []))
    return github.git(store, 'rev-parse', 'HEAD')


def _run(home, registry, agents, expected, message, mutation, undo_of=None, extra_paths=None, batch=None, preserve_paths=None):
    batch = batch or operation_batch.get()
    checked = lambda p: guard(p, home)
    checked(home / '.skill-pilot')
    with transaction(home) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        _reconcile_in_lock(home, checked)
        current_rev = None
        if callable(expected):
            registry = expected()
        else:
            current_rev = revision(home, agents)
            if current_rev != expected:
                raise ValueError('目录内容已经变了，请刷新后重新核对。')
        previous_disk = json.loads((home / '.skill-pilot/registry.json').read_text())
        # Selected writes still use guard/check_links. Unrelated app-owned
        # entries are excluded from the backup and preserved on rollback.
        snapshot = _snapshot(home, agents, checked, extra_paths, preserve_paths,
                             registry=previous_disk, plan_id=current_rev)
        project_file_before = physical_state(home / projects.FILE)
        project_roots_before = profiles.project_link_roots(home)
        token = projects.journal.set(snapshot['backup_id'])
        try:
            names, content, result = mutation(registry, checked)
            if project_roots_before != profiles.project_link_roots(home) and undo_of is None:
                rows = projects.load(home)
                if rows:
                    projects.reconcile_links(home, registry, rows, strict=False)
                    projects.save(home, rows)
            agents = [p['id'] for p in profiles.managed(home)]
            expected_visibility = result.pop('_expected_visibility', None)
            if expected_visibility is None and not result.get('_agents_changed'):
                # Unrelated external additions/removals are part of the starting
                # state, not changes this operation is authorized to undo.
                active = effective_assignments(registry, home)
                expected_visibility = {a: sorted(
                    (set(snapshot['before'][a]['available']) - set(names)) |
                    {n for n in names if a in active.get(n, [])}) for a in agents}
            before_vis = result.pop('_visibility_before', None) or snapshot['before']
            after_vis = _validate(home, registry, agents, expected_visibility)
            original_registry = result.pop('_registry_bytes', None)
            if original_registry is None:
                write_json(home / '.skill-pilot/registry.json', registry, checked)
            else:
                checked(home / '.skill-pilot/registry.json').write_bytes(original_registry)
            commit_write_state = result.pop('_commit_write_state', True)
            commit = result.pop('_commit', None) or _commit(home, registry, names, content, message,
                                                            write_state=commit_write_state)
            agents_changed = result.pop('_agents_changed', False)
            involved = sorted({a for n in names for a in registry['skills'].get(n, {}).get('assigned_agents', [])} |
                              {a for n in names for a in previous_disk['skills'].get(n, {}).get('assigned_agents', [])})
            if agents_changed:
                involved = sorted(set(involved) | set(result.get('agents', [])) |
                                  ({result['agent']} if result.get('agent') else set()))
            new_session = ([] if undo_of is not None else
                           profiles.new_session_agents(_activated_agents(before_vis, after_vis, agents), home))
            content_skills = sorted(set(content))
            record = {'id': commit, 'time': datetime.now(timezone.utc).isoformat(), 'message': message,
                      'agents': involved,
                      'new_session_agents': new_session,
                      'backup_id': snapshot['backup_id'], 'skills': names, 'undo_of': undo_of,
                      'content_skills': content_skills,
                      'after_content_state': {n: physical_state(home / '.skill-pilot/store' / n) for n in content_skills},
                      'after_revision': revision(home, agents),
                      'extra_paths': extra_paths or [],
                      'extra_state': {p: physical_state(home / p) for p in extra_paths or []},
                      'agents_changed': agents_changed,
                      }
            if (project_file_before != physical_state(home / projects.FILE) or
                    projects._journal_file(home, snapshot['backup_id']).exists()):
                record['projects_changed'] = True
            if result.get('_assignment_before') is not None:
                record['assignment_before'] = result.pop('_assignment_before')
            if batch is not None:
                record['batch'] = batch
            if result.get('released'):
                record['released'] = result['released']
            if result.get('_bundled_version'):
                record['bundled_version'] = result.pop('_bundled_version')
            write_json(home / '.skill-pilot/logs' / (commit + '.json'), record, checked)
            snapshot.pop('in_progress', None)
            snapshot.pop('preserve', None)
            snapshot.pop('before_store_state', None)
            try:
                write_json_atomic(home / '.skill-pilot/backups' / snapshot['backup_id'] / 'manifest.json', snapshot, checked)
            except (OSError, ValueError):
                logging.getLogger(__name__).warning('备份状态没能更新，将在下次操作时自动对账。')
        except Exception as error:
            backup_dir = home / '.skill-pilot/backups' / snapshot['backup_id']
            try:
                projects.reverse(home, snapshot['backup_id'], rollback=True)
                _restore(home, snapshot['backup_id'], checked)
                if _has_unrestored_copies(backup_dir):
                    raise ValueError('项目原件尚未复原，已保留备份。')
            except Exception as rollback:
                snapshot['preserve'] = True
                snapshot.pop('in_progress', None)
                snapshot.pop('before_store_state', None)
                try:
                    write_json_atomic(backup_dir / 'manifest.json', snapshot, checked)
                except (OSError, ValueError):
                    logging.getLogger(__name__).warning('恢复失败的备份没能写入保留标记，请先用备份还原。')
                raise RollbackError('这项操作没能完全恢复，后续更新已停止，请先用备份还原。') from rollback
            _discard_backup(backup_dir, checked)
            if isinstance(error, ValueError):
                raise
            raise ValueError('操作没能完成，已经自动恢复原样。') from error
        finally:
            projects.journal.reset(token)
        try:
            _prune_backups(home, checked)
        except Exception:
            logging.getLogger(__name__).warning('旧备份没能清理，将在下次操作后重试。')
        return {**result, 'id': commit, 'message': message, 'backup_id': snapshot['backup_id'],
                'new_session_agents': new_session}


def _project_assignment(changes, home, registry, agents, review_external):
    local = [change for change in changes if 'project' in change]
    rows, touched, names, project_review = projects.plan_assign(home, registry, local)
    global_changes = [change for change in changes if 'project' not in change]
    down = set()
    for change in local:
        if change.get('withdraw_global') is True:
            if change['enabled'] is not True:
                raise ValueError('请先选择要启用到项目的技能。')
            down.add(change['skill'])
            pending = [change['skill']]
            while pending:
                for dependency in registry['skills'][pending.pop()].get('requires', []):
                    if dependency not in down:
                        if dependency not in registry['skills']:
                            raise ValueError(f'「{dependency}」不由技能库管理，无法同时从全局撤下。')
                        down.add(dependency)
                        pending.append(dependency)
    global_changes += [{'skill': name, 'agent': agent, 'enabled': False}
                       for name in sorted(down) for agent in agents]
    review, plan, before = _recheck_assignment(global_changes, home, registry, agents, None, review_external)
    if down:
        project_review['reasons'].append('将同时撤下这些技能及其依赖的全局分配。')
    for key in ('reasons', 'conflicts', 'dependency_warnings'):
        review[key] += project_review[key]
    review['project_assignments'] = project_review['project_assignments']
    review['message'] = project_review['message'] if not plan['changed'] else project_review['message'] + plan['message']
    return (rows, touched, names), review, plan, before


def apply_assign(changes, expected=None, confirmed=False, home=None, recheck=False, review_check=None, *, confirm_external=False, review_external=False, _reconciled=False):
    auto_expected = not recheck and expected is None
    home, registry, agents = load(home)
    guard(home / '.skill-pilot', home)
    # CLI callers use the same observed starting state as dashboard jobs.
    if auto_expected:
        expected = revision(home, agents)
    project_plan = None
    if any('project' in c for c in changes):
        project_plan, review, plan, before = _project_assignment(changes, home, registry, agents,
                                                                 confirm_external or review_external)
    else:
        review, plan, before = _recheck_assignment(changes, home, registry, agents, None,
                                                    confirm_external or review_external)
    if expected != review['revision']:
        if recheck:
            raise AssignmentChanged('状态又有变化，正在重新核对；你的选择已保留。')
        raise ValueError('目录内容已经变了，请刷新后重新核对。')
    if review['conflicts']:
        if recheck:
            return {'needs_attention': True, **review}
        raise ValueError('；'.join(dict.fromkeys(c['message'] for c in review['conflicts'])))
    if review_check:
        attention = review_check(review)
        if attention:
            return attention
    if plan['release_warnings'] and not (confirmed and confirm_external):
        return {'needs_confirmation': True, **review}
    if (review['dependency_warnings'] or plan['path_warnings'] or
            (project_plan and any(c.get('withdraw_global') is True for c in changes))) and not confirmed:
        return {'needs_confirmation': True, **review}
    if not plan['changed'] and not (project_plan and project_plan[1]):
        return {'message': '这些改动已经完成，已与最新状态对齐。' if recheck else plan['message'],
                'reasons': plan['reasons'], 'new_session_agents': []}
    # 只按对账后的新状态重来一次：标记写不进去（磁盘满、没有权限）时，对账每次都会报有变化。
    if auto_expected and not _reconciled and reconcile_interrupted(home):
        return apply_assign(changes, None, confirmed, home, recheck, review_check,
                            confirm_external=confirm_external, review_external=review_external, _reconciled=True)
    had_drift = any((set(before[a]) & set(registry['skills'])) !=
        {n for n, s in registry['skills'].items() if a in s['assigned_agents']} for a in agents)
    def check_current():
        if revision(home, agents) != expected:
            raise AssignmentChanged('状态又有变化，请刷新后重新核对；你的选择已保留。')
        return registry
    def apply_latest(current, checked):
        working = plan['registry']
        if '_released_config' in plan:
            config, ownership = plan['_released_config']
            checked(home / codex_config.CONFIG_PATH).write_bytes(config)
            working['codex_config'] = ownership
        reconcile_assignments(working, home, checked, plan['changed'],
                              placements=plan['_placements'], preserved_entries=plan['_preserved_entries'])
        for name in plan['changed']:
            current['skills'][name] = working['skills'][name]
        if 'codex_config' in working:
            current['codex_config'] = working['codex_config']
        expected_visibility = {a: sorted((set(before[a]) - set(plan['changed'])) |
            {n for n in plan['changed'] if a in working['skills'][n]['assigned_agents']}) for a in agents}
        changed = set(plan['changed'])
        if project_plan:
            rows, touched, names = project_plan
            projects.apply_plan(home, current, rows, touched, names)
            changed.update(names)
        result = {'reasons': review['reasons'], '_expected_visibility': expected_visibility}
        if project_plan:
            result['project_assignments'] = review['project_assignments']
        if had_drift:
            result['_assignment_before'] = before
        return sorted(changed), [], result
    return _run(home, registry, agents, check_current, review['message'], apply_latest)


def decide_dependencies(decisions, expected=None, home=None):
    home, registry, agents = load(home)
    guard(home / '.skill-pilot', home)
    names, changes = set(), []
    actual_ext = None
    for d in decisions:
        name, dependency = d['skill'], d['requires']
        if name not in registry['skills'] or dependency not in registry['skills'].keys() | registry.get('external_skills', {}).keys() or name == dependency or type(d['confirmed']) is not bool:
            raise ValueError('请选择技能库里两个不同的技能。')
        skill = registry['skills'][name]
        skill.setdefault('dependency_decisions', {})[dependency] = 'confirmed' if d['confirmed'] else 'rejected'
        requires = set(skill.get('requires', []))
        (requires.add if d['confirmed'] else requires.discard)(dependency)
        skill['requires'] = sorted(requires)
        if d['confirmed'] and dependency in registry.get('external_skills', {}):
            if actual_ext is None:
                actual_ext = visibility(home, digest=False)
            if any(dependency not in actual_ext[a]['available'] for a in skill['assigned_agents']):
                raise ValueError('所需技能由外部工具维护，请先在使用它的 Agent 中启用。')
        elif d['confirmed']:
            changes += [{'skill': dependency, 'agent': a, 'enabled': True} for a in skill['assigned_agents']]
        names.add(name)
    plan = assignment_plan(registry, agents, changes, home)
    registry.update(plan['registry'])
    names.update(plan['changed'])
    def mutate(current, checked):
        reconcile_assignments(current, home, checked, sorted(names))
        return sorted(names), [], {}
    return _run(home, registry, agents, expected or revision(home, agents), f'修改了 {len(decisions)} 条需要的技能', mutate)


def _put(home, registry, item, assigned, entries, checked, normalize_content=True, source_for=None):
    """source_for(tree) names the source of the content that really reached the library."""
    name = item['name']
    if name in registry.get('external_skills', {}):
        raise ValueError(f'「{name}」已交由外部工具维护，不能重复安装进 Skill Pilot。')
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', name):
        raise ValueError('技能名称不能安全用作文件夹名称，请先核对。')
    source = Path(item['path'])
    github.safe_skill(source)
    destination = checked(home / '.skill-pilot/store' / name)
    if destination.exists():
        raise ValueError('技能库里已有这个名字的文件，请先核对两份内容。')
    copytree(source, destination, symlinks=True, ignore=shutil.ignore_patterns(*SKIP_CONTENT))
    origin = source_for(git_tree(destination)) if source_for else item['source']
    processing = normalization.apply(destination) if normalize_content else {}
    base = checked(home / '.skill-pilot/bases' / name)
    checked(base.parent).mkdir(parents=True, exist_ok=True)
    copytree(destination, base, symlinks=True)
    registry['skills'][name] = {'source': origin, 'base_digest': content_digest(destination),
                              'requires': [], 'assigned_agents': sorted(set(assigned)), 'entries': entries,
                              'installed_at': datetime.now(timezone.utc).isoformat(), 'installation_evidence': '本次安装或统一管理',
                              'normalization': processing}


def conflicts(items, registry, home):
    result = []
    for item in items:
        name = item['name']
        if name in registry['skills']:
            result.append({'name': name, 'same_content': normalization.tree(Path(item['path'])) == normalization.tree(home / '.skill-pilot/store' / name),
                           'existing': str(home / '.skill-pilot/store' / name), 'incoming': item['path'],
                           'message': '技能库里已有同名技能，请先对比；现有内容没有覆盖。'})
    return result


def install(review, names, assigned=None, expected=None, home=None, confirmed=True, *, project=None):
    home, registry, agents = load(home)
    if set(names) & registry.get('external_skills', {}).keys():
        raise ValueError('选中的技能已交由外部工具维护，不能重复安装进 Skill Pilot。')
    if confirmed:
        guard(home / '.skill-pilot', home)
    assigned = assigned or []
    if not set(assigned) <= set(agents) or not names:
        raise ValueError('请选择技能和已接入的 Agent。')
    items = [s for s in review['skills'] if s['name'] in names]
    if set(names) != {s['name'] for s in items}:
        raise ValueError('所选技能不在本次安装预览里。')
    for item in items:
        if content_digest(Path(item['path'])) != item['digest']:
            raise ValueError('下载的文件已经变了，请重新读取仓库。')
    project_changes = [{'skill': n, 'project': project, 'enabled': True} for n in names] if project is not None else []
    if project_changes:
        _, _, _, view = projects.plan_assign(home, registry, project_changes, incoming=names)
        if view['conflicts']:
            return {**view, 'message': '项目已有同名入口，请先核对副本。'}
    collisions = conflicts(items, registry, home)
    if collisions:
        return {'conflicts': collisions, 'message': '有同名技能需要先对比，文件没有改动。'}
    if not confirmed:
        return {'skills': [{k: s[k] for k in ('name', 'description', 'repository_path')} |
                           ({'branch': s['source']['branch']} if 'branch' in s['source'] else {}) for s in items],
                'agents': assigned, 'project': project, 'needs_confirmation': True,
                'message': f'将安装 {len(items)} 个技能：' + '、'.join(s['name'] for s in items) +
                           ('，并分配给 ' + '、'.join(assigned) if assigned else '') +
                           ('，并启用到项目 ' + project if project is not None else '') + '。'}
    def mutate(current, checked):
        for item in items:
            _put(home, current, item, [], [], checked)
        dependencies, _ = curated_dependencies()
        known = current['skills'].keys() | current.get('external_skills', {}).keys()
        for name in names:
            current['skills'][name]['requires'] = sorted(dependencies.get(name, set()) & known)
        changes = [{'skill': s['name'], 'agent': a, 'enabled': True} for s in items for a in assigned]
        plan = assignment_plan(current, agents, changes, home)
        current.update(plan['registry'])
        changed = sorted(set(names) | set(plan['changed']))
        reconcile_assignments(current, home, checked, changed)
        if project_changes:
            rows, touched, project_names, view = projects.plan_assign(home, current, project_changes)
            if view['conflicts']:
                raise ValueError(view['conflicts'][0]['message'])
            projects.apply_plan(home, current, rows, touched, project_names)
            changed = sorted(set(changed) | set(project_names))
            plan['reasons'] += view['reasons']
        return changed, sorted(names), {'reasons': plan['reasons'],
                                      'normalization': {n: current['skills'][n]['normalization'] for n in names}}
    return _run(home, registry, agents, expected or revision(home, agents), f'安装了 {len(items)} 个技能', mutate)

def inspect_local(folder, home=None):
    """Read skills from a local folder as self-made skills; never runs their files."""
    home = target_home() if home is None else Path(home).resolve()
    raw = Path(os.path.abspath(Path(folder).expanduser()))
    root = raw.resolve()
    if not root.is_dir():
        raise ValueError('找不到这个文件夹，请核对位置。')
    if any(path.is_relative_to((home / '.skill-pilot').resolve()) for path in (raw, root)):
        raise ValueError('这个文件夹已经在技能库里，不用再安装。')
    def inside(relative):
        directory = home / relative
        return any(path.is_relative_to(directory) or path.is_relative_to(directory.resolve()) for path in (raw, root))
    catalog = profiles.all_profiles(home)
    notes = []
    if any(inside(r) for r in profiles.readonly_roots(home)):
        # App-managed folders sit inside the skill roots, so they are checked first.
        # They are only read: the store gets a copy and absorbing never reaches them.
        owner = '、'.join(p['name'] for p in catalog if any(inside(r) for r, _ in p['readonly_roots'])) or '原应用'
        notes.append(f'这个文件夹由 {owner} 自己管理：只复制一份进技能库，原文件不动。'
                     f'如果再分配给 {owner}，它会同时看到两份同名技能。')
    elif any(inside(r) for p in catalog for r in p['skill_roots']):
        raise ValueError('这个文件夹在 Agent 自己的技能目录里，不能从这里安装；新放进去的技能请用「统一管理」。')
    skills = scan_root(root, user_root=False)
    if skills['errors']:
        raise ValueError('文件夹里的技能没有读完整，已停止安装。')
    found = []
    for skill in skills['skills']:
        if not skill['valid']:
            continue
        name = skill['name']
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', name):
            raise ValueError('技能名称不能安全用作文件夹名称，请先核对。')
        path = Path(skill['path'])
        github.safe_skill(path)
        found.append({'name': name, 'path': str(path), 'repository_path': path.relative_to(root).as_posix(),
                      'digest': content_digest(path), 'description': skill['description'],
                      'source': {'source': '自制', 'source_path': '本机维护', 'confidence': '高',
                                 'evidence': '从本机文件夹安装，未执行其中的程序'}})
    if not found:
        raise ValueError('这个文件夹里没有找到带名称和说明的 SKILL.md。')
    if len({s['name'] for s in found}) != len(found):
        raise ValueError('文件夹里有多个同名技能，请指定具体的技能文件夹。')
    return {'url': str(root), 'skills': found, 'notes': notes}


def reconcile_observed(agent, home=None):
    """Record existing external grants without moving files or changing disables."""
    home, registry, agents = load(home)
    if agent not in agents:
        raise ValueError('请选择已接入的 Agent。')
    expected = revision(home, agents)
    before = visibility(home)
    visible = set(before[agent]['available'])
    # Only adopt existing grants. Missing/disabled entries are not requests to
    # remove historical assignments or rewrite independent user preferences.
    names = [n for n, s in registry['skills'].items()
             if n in visible and agent not in s['assigned_agents']]
    if not names:
        return {'changed': [], 'message': '登记已与现有启用状态一致。'}
    def mutate(current, checked):
        for name in names:
            current['skills'][name]['assigned_agents'] = sorted(
                set(current['skills'][name]['assigned_agents']) | {agent})
        return names, [], {'changed': names, '_expected_visibility': {
            a: state['available'] for a, state in before.items()}}
    return _run(home, registry, agents, expected, f'补记了 {len(names)} 个已有的 {agent} 技能分配', mutate)


def bootstrap(home):  # 首次安装；撤销或撤下后不再自动安装。
    if not write_allowed(home) or not (home / '.skill-pilot/registry.json').is_file():
        return
    _, registry, agents = load(home)
    if 'skill-pilot' in registry['skills'] or any('skill-pilot' in r['skills'] for r in history(home)):
        return
    path = PROJECT / 'skill/skill-pilot'
    return install({'skills': [{'name': 'skill-pilot', 'path': str(path), 'digest': content_digest(path),
                               'source': {'source': '自制'}}]}, ['skill-pilot'], agents, home=home)


def sync_bundled_skill(home):
    """Follow the installed program without changing grants or replacing local edits."""
    home = Path(home)
    if not write_allowed(home) or not (home / '.skill-pilot/registry.json').is_file():
        return
    _, registry, agents = load(home)
    skill = registry['skills'].get('skill-pilot')
    if not skill or skill.get('withdrawn') or normalize(skill['source'])['kind'] != 'skip':
        return
    incoming = PROJECT / 'skill/skill-pilot'
    current = home / '.skill-pilot/store/skill-pilot'
    base = home / '.skill-pilot/bases/skill-pilot'
    if not all((path / 'SKILL.md').is_file() for path in (incoming, current, base)):
        return
    version, installed = normalization.tree(incoming), normalization.tree(current)
    if installed == version or installed != normalization.tree(base):
        return
    if any(row.get('bundled_version') == version and row['undone'] for row in history(home)):
        return
    return update_local('skill-pilot', incoming, expected=revision(home, agents), home=home,
                        confirmed=True, _bundled_version=version)


def _local_folder(name, folder, home, registry):
    if not isinstance(name, str) or name not in registry['skills']:
        raise ValueError('技能库里没有这个技能，请刷新后再选。')
    if normalize(registry['skills'][name]['source'])['kind'] != 'skip':
        raise ValueError('这个技能有上游来源，请用检查更新。这里只更新自制技能。')
    raw = Path(folder)
    incoming = raw.resolve() if raw.is_absolute() else (home / raw).resolve()
    if not incoming.is_dir() or not (incoming / 'SKILL.md').is_file():
        raise ValueError('请选择带有技能说明的文件夹。')
    if metadata((incoming / 'SKILL.md').read_text()).get('name') != name:
        raise ValueError('文件夹里的技能名称和要更新的不一致。')
    current = (home / '.skill-pilot/store' / name).resolve()
    if incoming == current or current in incoming.parents:
        raise ValueError('请另选一份文件，不能用正在使用的这一份来更新自己。')
    github.safe_skill(incoming)
    return incoming


def update_local(name, folder, expected=None, home=None, confirmed=False, _bundled_version=None):
    home, registry, agents = load(home)
    incoming = _local_folder(name, folder, home, registry)
    same = normalization.tree(incoming) == normalization.tree(home / '.skill-pilot/store' / name)
    if not confirmed:
        return {'name': name, 'changed': not same,
                'message': '内容和正在使用的一样，没有需要更新的。' if same else f'将用这份文件更新「{name}」。请核对后加 --yes 执行。'}
    if same:
        return {'name': name, 'changed': False, 'message': '内容和正在使用的一样，没有需要更新的。'}
    if _bundled_version and (registry['skills'][name].get('withdrawn') or
            normalization.tree(home / '.skill-pilot/store' / name) != normalization.tree(home / '.skill-pilot/bases' / name)):
        return
    guard(home / '.skill-pilot', home)
    def mutate(current, checked):
        destination = checked(home / '.skill-pilot/store' / name)
        if destination.exists():
            rmtree(destination)
        copytree(incoming, destination, symlinks=True, ignore=shutil.ignore_patterns(*SKIP_CONTENT))
        base = checked(home / '.skill-pilot/bases' / name)
        if base.exists():
            rmtree(base)
        base.parent.mkdir(parents=True, exist_ok=True)
        copytree(destination, base, symlinks=True)
        current['skills'][name]['base_digest'] = content_digest(destination)
        return [name], [name], {'_bundled_version': _bundled_version} if _bundled_version else {}
    message = '随程序同步了 Skill Pilot 技能说明' if _bundled_version else f'用本地文件更新了「{name}」'
    return _run(home, registry, agents, expected or revision(home, agents), message, mutate)


def _unknown_source(reason):
    return {'source': '来源不明', 'source_path': '', 'confidence': '低',
            'evidence': '统一管理时没能查到上游来源：' + reason}, False


def _find_source(home, path, name):
    """One failed lookup must not stop the others from being adopted: the skill works the same
    without a recorded source, and the reason stays in the record and the log."""
    try:
        source = github.verify_source(path, name)
        # Running out of the search budget is an answer without a source, so it is worth asking again.
        return source, source['source'] != '来源不明'
    except (ValueError, KeyError, OSError) as error:
        from . import diagnostics
        diagnostics.record(home, 'backend', '查询技能来源', error)
        return _unknown_source(str(error) if isinstance(error, ValueError) else '查询没有完成。')


def _look_up_sources(home, wanted, known=()):
    """Answers keyed by (name, tree). Each lookup reads a private copy, and the key is the tree of that
    same copy: a skill edited meanwhile, even if the edit is taken back, never gets the wrong answer."""
    with tempfile.TemporaryDirectory(prefix='skill-pilot-source-') as temporary:
        copies = {}
        for number, (name, path) in enumerate(wanted):
            copy = Path(temporary) / str(number) / path.name
            try:
                copytree(path, copy, symlinks=True, ignore=shutil.ignore_patterns(*SKIP_CONTENT))
                key = name, git_tree(copy)
            except (OSError, shutil.Error):
                continue   # It is changing or gone; absorb() records it as unknown or stops on the revision.
            if key not in known:
                copies.setdefault(key, copy)
        with ThreadPoolExecutor(max_workers=4) as pool:
            return dict(zip(copies, pool.map(lambda key: _find_source(home, copies[key], key[0]), copies)))


def _recorded_sources(home):
    path = home / '.agents/.skill-lock.json'
    return json.loads(path.read_text()).get('skills', {}) if path.exists() else {}


def absorb_sources(home=None, selected=None, known=()):
    """Look up where new copies came from. This only asks GitHub and changes nothing, so the dashboard
    runs it as a separate step before the write; absorb() then uses an answer only for the exact same
    content. Copies whose answer is already in known are not asked again."""
    if selected is not None and not isinstance(selected, list):
        raise ValueError('请指定要统一管理的副本位置。')
    answers = {}
    for _ in range(3):   # A copy edited during the lookup is asked again, but not forever.
        home, registry, agents = load(home)
        records = _recorded_sources(home)
        asked = _look_up_sources(home, [(item['name'], Path(item['path'])) for item in external_skills(home, agents, registry)
                                        if item['name'] not in registry['skills'] and item['name'] not in records
                                        and (selected is None or item['relative'] in selected)], {**dict(known), **answers})
        if not asked:
            break
        answers.update(asked)
    return answers


def absorb(all_skills=False, selected=None, expected=None, home=None, choices=None, preview=False, sources=None):
    """sources holds answers from absorb_sources(); when given, nothing is asked over the network here."""
    home, registry, agents = load(home)
    if not preview:
        guard(home / '.skill-pilot', home)
    choices = {} if choices is None else choices
    if not isinstance(choices, dict) or any(not isinstance(v, str) for v in choices.values()):
        raise ValueError('请为每个冲突技能选择要保留的版本。')
    if choices and not expected:
        raise ValueError('请先预览副本差异，再带上核对编号执行。')
    start = expected or revision(home, agents)
    candidates = external_skills(home, agents, registry)
    if selected is not None:
        if not isinstance(selected, list) or not selected or not all(isinstance(p, str) for p in selected):
            raise ValueError('请指定要统一管理的副本位置。')
        if set(selected) - {s['relative'] for s in candidates}:
            raise ValueError('所选副本已经变化，请刷新后重新核对。')
        candidates = [s for s in candidates if s['relative'] in selected]
    elif not all_skills:
        if len(candidates) != 1:
            return {'new_skills': [s for s in candidates if not s['registered']],
                    'changed_skills': [s for s in candidates if s['registered']],
                    'message': '请指定要统一管理的技能，或使用 --all 统一管理全部。'}
    if not candidates:
        if choices:
            raise ValueError('所选副本已经变化，请刷新后重新核对。')
        return {'message': '没有需要统一管理的技能或外部副本。', 'new_session_agents': []}
    grouped, copies_by_name, collisions = {}, {}, []
    for item in candidates:
        copies_by_name.setdefault(item['name'], []).append(item)
    if set(choices) - set(copies_by_name):
        raise ValueError('所选技能已不在这次统一管理的范围内，请刷新后重新核对。')
    for name, copies in copies_by_name.items():
        options = ([{'value': 'store', 'path': str(home / '.skill-pilot/store' / name),
                     'label': '技能库中的版本'}] if name in registry['skills'] else [])
        options += [{'value': s['relative'], 'path': s['path'], 'label': s['relative']} for s in copies]
        choice = choices.get(name)
        if choice is not None and choice not in {o['value'] for o in options}:
            raise ValueError('所选副本不属于这个技能，请刷新后重新核对。')
        different = len({normalization.tree(Path(o['path'])) for o in options}) > 1
        if different and (preview or choice is None):
            collisions.append({'name': name, 'existing': options[0]['path'], 'incoming': options[1]['path'],
                               'options': options, 'message': '请选择核对后要统一使用的版本。'})
        grouped[name] = next((s for s in copies if s['relative'] == choice), copies[0])
    if preview or collisions:
        return {'revision': start, 'skills': sorted(grouped), 'conflicts': collisions,
                'selected': [s['relative'] for s in candidates], 'needs_confirmation': True, 'message': '请核对副本差异和保留版本，文件没有改动。'}
    records = _recorded_sources(home)
    missing = {}
    for name, item in grouped.items():
        if name in registry['skills']:
            continue
        record = records.get(name)
        if record:
            item['source'] = {'source': record.get('sourceUrl', record.get('source', '安装来源记录')),
                              'source_path': record.get('skillPath', '.'), 'record': record,
                              'confidence': '高', 'evidence': '继承现有安装来源记录'}
        else:
            missing[name] = Path(item['path'])
    if sources is None:
        sources = _look_up_sources(home, missing.items())
    unknown = []

    def source_of(name):
        # Another program can still edit the copy after every check above. The answer is therefore chosen by
        # the content that was copied into the library. Stopping instead would roll that edit back.
        def choose(tree):
            source, found = sources.get((name, tree)) or _unknown_source('没有查到这份内容的来源。')
            if not found:
                unknown.append(name)
            return source
        return choose if name in missing else None

    def mutate(current, checked):
        names = sorted(grouped)
        content = [n for n in names if n not in current['skills']]
        actual = visibility(home, profiles.managed(home, agents))
        before = {a: actual[a]['available'] for a in agents}
        had_drift = any({a for a in agents if name in before[a]} !=
                        set(current['skills'][name]['assigned_agents'])
                        for name in names if name in current['skills'])
        for name in names:
            copies = [s for s in candidates if s['name'] == name]
            assigned = sorted({a for s in copies for a in s['assigned_agents']} |
                              {a for a in agents if name in before[a]} |
                              set(current['skills'].get(name, {}).get('assigned_agents', [])))
            if name not in current['skills']:
                _put(home, current, grouped[name], assigned, [], checked, source_for=source_of(name))
            else:
                current['skills'][name]['assigned_agents'] = assigned
                if choices.get(name) not in (None, 'store'):
                    incoming = Path(grouped[name]['path'])
                    github.safe_skill(incoming)
                    destination = checked(home / '.skill-pilot/store' / name)
                    rmtree(destination)
                    copytree(incoming, destination, symlinks=True, ignore=shutil.ignore_patterns(*SKIP_CONTENT))
                    current['skills'][name]['normalization'] = normalization.apply(destination)
                    # An external copy is a local choice, not a verified upstream release.
                    # Keep the source and original base so update checks can still compare it.
                    content.append(name)
            for item in copies:
                source = checked(Path(item['path']))
                # Move the full original aside in this operation's backup; never discard user files.
                moved = checked(home / '.skill-pilot/backups' / ('absorbed-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')))
                shutil.move(str(source), str(moved))
                current['skills'][name]['entries'].append(item['relative'])
                source.symlink_to(str(home / '.skill-pilot/store' / name), target_is_directory=True)
        reconcile_assignments(current, home, checked, names)
        return names, content, {'choices': choices, 'normalization': {n: current['skills'][n].get('normalization', {}) for n in names},
                                **({'_assignment_before': before} if had_drift else {})}
    result = _run(home, registry, agents, start, f'统一管理了 {len(grouped)} 个技能的独立副本', mutate)
    return {**result, 'unknown_sources': unknown} if unknown else result


def set_source(name, repository, folder, confirmed=False, home=None, branch=None):
    if not confirmed:
        raise ValueError('来源补登记需要确认，请核对后加 --yes 执行。')
    home, registry, agents = load(home)
    guard(home/'.skill-pilot', home)
    if name not in registry['skills'] or not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', repository):
        raise ValueError('请选择已有技能，并填写 owner/repo 形式的来源。')
    source = {'source':'https://github.com/'+repository,'repository':repository,'source_path':folder}
    if branch is not None:
        source['branch'] = branch
    normalized = normalize(source)
    expected = revision(home,agents)
    import tempfile
    from .sources.update_github import Reader
    with tempfile.TemporaryDirectory(prefix='skill-pilot-source-') as temporary:
        row = Reader(temporary).inspect(normalized,home/'.skill-pilot/store'/name)
        if metadata((Path(row['_base_path'])/'SKILL.md').read_text()).get('name') != name:
            raise ValueError('来源位置中的技能名称不一致，请先核对目录。')
        def mutate(current, checked):
            base = checked(home/'.skill-pilot/bases'/name)
            if base.exists():
                rmtree(base)
            copytree(row['_base_path'],base,symlinks=True)
            skill = current['skills'][name]
            skill['source'] = {**source,'source_path':normalized['path'],'commit':row['base_commit'],
                               'tree_sha':row['base_tree_sha'],'confidence':'高','evidence':'指定来源后按完整历史目录重新校准',
                               'similarity':row['similarity']}
            skill['base_digest'] = content_digest(base)
            skill['base_tree_sha'] = row['base_tree_sha']
            skill.pop('reviewed_tree_sha',None)
            return [name], [], {'source':skill['source'],'local_modified':row['local_modified']}
        return _run(home,registry,agents,expected,f'补登记了 {name} 的来源，并重新核对原始版本',mutate)


def _sha(value):
    return value if isinstance(value, str) and re.fullmatch(r'[0-9a-f]{40}', value) else ''


def _previous_source_note(old, skill, label):
    """Keep the old repository, folder, branch and version in the note. Never copy the raw address."""
    path = old.get('source_path', '') if isinstance(old, dict) else ''
    note = f'由用户从有上游来源改成自制，原来源：{label}（{path}）'
    commit = _sha(old.get('commit')) if isinstance(old, dict) else ''
    tree = _sha(old.get('tree_sha')) if isinstance(old, dict) else ''
    record = old.get('record') if isinstance(old, dict) and isinstance(old.get('record'), dict) else {}
    if not tree:
        tree = _sha(record.get('skillFolderHash'))
    if not tree:
        tree = _sha(skill.get('base_tree_sha'))
    if commit:
        note += f'，提交 {commit}'
    if tree:
        note += f'，目录版本 {tree}'
    return note


def mark_self_made(name, confirmed=False, home=None):
    """Stop following an upstream source: the skill becomes self-made, so update-local can take it over.
    Content and assignments stay as they are; the old source is kept in the evidence."""
    home, registry, agents = load(home)
    if name not in registry['skills']:
        raise ValueError('技能库里没有这个技能，请刷新后再选。')
    old = registry['skills'][name]['source']
    normalized = normalize(old)
    kind = normalized['kind']
    label = normalized.get('label') or (old.get('source', '') if isinstance(old, dict) else '')
    # Unsupported records are still a recorded source. Only a real local skill can stay as it is.
    if kind == 'skip' and normalized.get('skip_reason') != 'unsupported':
        return {'name': name, 'changed': False, 'message': f'「{name}」已经是自制或来源未记录，不检查外部更新，可以直接用 update-local 更新。'}
    if kind != 'github':
        # Team-store and Feishu skills keep their author record. Anything else is simply not a GitHub source.
        kept = '要保留原作者记录，不能改成自制。' if kind in {'team', 'lark'} else '不能改成自制。'
        raise ValueError(f'只有从 GitHub 装的技能能改成自制。「{name}」的来源是{label}，{kept}')
    if not confirmed:
        return {'name': name, 'needs_confirmation': True,
                'message': f'将把「{name}」的来源从「{label}」改成自制：以后不再检查它的外部更新，改用 update-local 从本机文件夹更新。'
                           '现在的内容和分配不变，可以撤销。请核对后加 --yes 执行。'}
    guard(home / '.skill-pilot', home)
    def expected():
        # Read again inside the lock, so a setting another operation saved meanwhile is not written over.
        current = load(home)[1]
        if name not in current['skills'] or current['skills'][name]['source'] != old:
            raise ValueError('这个技能的来源刚刚变了，请刷新后重新核对。')
        return current
    def mutate(current, checked):
        source = home / '.skill-pilot/store' / name
        # Refuse before replacing the baseline. A link copied in here cannot be undone,
        # because restoring refuses to touch anything that points outside the home.
        if source.is_symlink() or is_junction(source) or not source.is_dir():
            raise ValueError('技能库里的这份文件夹不能用，请先核对。文件没有改动。')
        guard(source, home)
        check_links(source, home)
        base = checked(home / '.skill-pilot/bases' / name)
        if base.exists():
            rmtree(base)
        copytree(source, base, symlinks=True)
        skill = current['skills'][name]
        skill['source'] = {'source': '自制', 'source_path': '本机维护', 'confidence': '高',
                           'evidence': _previous_source_note(old, skill, label)}
        skill['base_digest'] = content_digest(base)
        for key in ('base_tree_sha', 'reviewed_tree_sha'):
            skill.pop(key, None)
        return [name], [], {'source': skill['source']}
    return _run(home, registry, agents, expected, f'把 {name} 改成了自制，原来源是 {label}', mutate)


def _record_content_skills(store, record, before, current):
    if isinstance(record.get('content_skills'), list):
        return {n for n in record['content_skills'] if isinstance(n, str)}
    names = set(record.get('skills', []))
    if not names:
        return set()
    changed = {n for n in names if (n in before['skills']) != (n in current['skills'])}
    if (store / '.git').exists():
        try:
            diff_paths = github.git(store, 'diff-tree', '--no-commit-id', '--name-only', '-r', record['id']).splitlines()
        except ValueError:
            return set(names)
        for path in diff_paths:
            head = path.split('/', 1)[0]
            if head in names:
                changed.add(head)
    return changed


def undo(operation_id, expected=None, home=None):
    home, registry, agents = load(home)
    guard(home / '.skill-pilot', home)
    record = next((r for r in history(home) if r['id'] == operation_id), None)
    if record is None or record['undone'] or record.get('undo_of'):
        raise ValueError('这条记录不能再次撤销。')
    before_file = home / '.skill-pilot/backups' / record['backup_id'] / 'files.tar'
    if not before_file.is_file() or not (before_file.parent / 'manifest.json').is_file():
        raise ValueError('这次操作太早了，备份已经清掉，不能再撤销。')
    import tarfile

    def extract_prefix(relative):
        with tarfile.open(before_file) as source:
            members = [member for member in source.getmembers()
                       if member.name == relative or member.name.startswith(relative + '/')]
            # The data filter rejects every absolute link, including one whose
            # target stays inside this home. Check those targets first, then
            # recreate only the links that resolve inside the home.
            for member in members:
                if Path(member.name).is_absolute() or '..' in Path(member.name).parts:
                    raise ValueError('备份里有不安全的位置，已经停止还原。')
                destination = guard(home / member.name, home)
                if member.islnk() or member.isdev() or member.isfifo():
                    raise ValueError('备份里有不支持的文件，已经停止还原。')
                if member.issym():
                    target = Path(member.linkname)
                    guard(target if target.is_absolute() else destination.parent / target, home)
            for member in members:
                destination = home / member.name
                if member.issym() and Path(member.linkname).is_absolute():
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    if destination.is_symlink() or destination.exists():
                        destination.unlink()
                    target = Path(member.linkname)
                    absolute_target = target if target.is_absolute() else destination.parent / target
                    if os.name == 'nt' and member.pax_headers.get('skill-pilot.junction') == 'True':
                        import _winapi
                        _winapi.CreateJunction(str(absolute_target), str(destination))
                    else:
                        directory_link = member.pax_headers.get('skill-pilot.directory-link')
                        destination.symlink_to(target, target_is_directory=(
                            directory_link == 'True' if directory_link is not None else absolute_target.is_dir()))
                else:
                    source.extract(member, home, filter='data')
            # The data filter adjusts permissions; restore the user's original
            # modes after writing children so private directories remain usable.
            for member in reversed(members):
                if member.isfile() or member.isdir():
                    guard(home / member.name, home).chmod(member.mode)

    with tarfile.open(before_file) as archive:
        before_bytes = archive.extractfile('.skill-pilot/registry.json').read()
        before = json.loads(before_bytes)
        before_members = set(archive.getnames())
    def mutate(current, checked):
        store = home / '.skill-pilot/store'
        later = [r for r in history(home) if r['time'] > record['time'] and not r.get('undone') and not r.get('undo_of')]
        if later and record.get('projects_changed'):
            raise ValueError('请先撤销后来的操作，再撤销这次项目改动。')
        if later and record.get('released'):
            raise ValueError('请先撤销后来的操作，再撤销这次停止管理，现有入口保持不变。')
        if later and record.get('assignment_before'):
            raise ValueError('这次分配保留了已有的外部调整，请先撤销后来的操作，再撤销这次分配。')
        if later and (record.get('agents_changed') or any(r.get('agents_changed') for r in later)):
            raise ValueError('后来的操作涉及 Agent 接入或退出，请先撤销后来的操作。文件没有改动。')
        if later and record.get('extra_paths'):
            raise ValueError('请先撤销后来的操作，再撤销这次飞书工具更新。')
        if any(set(record['skills']) & set(r['skills']) for r in later):
            raise ValueError('后来的操作涉及同一个技能，请先撤销后来的操作。文件没有改动。')
        if any(physical_state(home / p) != state for p, state in record.get('extra_state', {}).items()):
            raise ValueError('本次操作涉及的目录又有变化，请先核对，再撤销。')
        if not later and record.get('after_revision') != revision(home, agents):
            raise ValueError('这次操作后出现了外部改动，请先核对这些变化，再撤销。文件没有改动。')
        names = record['skills']
        content_skills = _record_content_skills(store, record, before, current)
        after_content_state = record.get('after_content_state') if isinstance(record.get('after_content_state'), dict) else {}
        for name in sorted(content_skills):
            if name in after_content_state:
                if physical_state(store / name) != after_content_state[name]:
                    raise ValueError('这次操作后该技能的文件被手动改过，无法安全撤销。文件没有改动。')
            elif (store / '.git').exists():
                if github.git(store, 'status', '--porcelain', '--', name).strip():
                    raise ValueError('这次操作后该技能的文件被手动改过，无法安全撤销。文件没有改动。')
        # 只按操作实际改动范围恢复正文；只改分配的操作不回写技能目录。
        for name in sorted(content_skills):
            directory = checked(store / name)
            if name in before['skills']:
                if directory.exists():
                    rmtree(directory)
                extract_prefix('.skill-pilot/store/' + name)
            elif directory.exists():
                rmtree(directory)
        for name in names:
            rel_state = '.skill-pilot/store/.skill-pilot-state/' + name + '.json'
            state_file = checked(store / '.skill-pilot-state' / (name + '.json'))
            if rel_state in before_members:
                extract_prefix(rel_state)
            else:
                state_file.unlink(missing_ok=True)
        state_dir = store / '.skill-pilot-state'
        if state_dir.is_dir():
            try:
                state_dir.rmdir()
            except OSError:
                pass
        if not later:
            projects.reverse(home, record['backup_id'])
            # Exact root/config/base restoration, keeping the new reversal commit.
            snapshot = json.loads((home / '.skill-pilot/backups' / record['backup_id'] / 'manifest.json').read_text())
            original_paths = snapshot['paths']
            excluded = '.skill-pilot/store'
            filtered = {**snapshot, 'paths': [p for p in original_paths if p != excluded],
                        'existing': [p for p in snapshot['existing'] if p != excluded]}
            # Extract only the allowed members to a temporary backup, never rewrite the original.
            scratch_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')
            directory = checked(home / '.skill-pilot/backups' / scratch_id)
            directory.mkdir()
            filtered.update(backup_id=scratch_id, kind='undo')
            filtered['paths'] = [p for p in filtered['paths'] if p != '.skill-pilot/logs']
            filtered['existing'] = [p for p in filtered['existing'] if p != '.skill-pilot/logs']
            try:
                write_json(directory / 'manifest.json', filtered, checked)
                with tarfile.open(before_file) as source, tarfile.open(checked(directory / 'files.tar'), 'w') as target:
                    for member in source.getmembers():
                        if any(member.name == p or member.name.startswith(p + '/') for p in filtered['paths']):
                            target.addfile(member, source.extractfile(member) if member.isfile() else None)
                _restore(home, scratch_id, checked)
            finally:
                _discard_backup(directory, checked)
            current.clear(); current.update(before)
        else:
            for name in names:
                if name in before['skills']:
                    # A later independent operation must not leave an updated
                    # baseline behind when this skill's content is reverted.
                    base = checked(home / '.skill-pilot/bases' / name)
                    if base.exists():
                        rmtree(base)
                    extract_prefix('.skill-pilot/bases/' + name)
                    old_entries = current['skills'].get(name, {}).get('entries', [])
                    current['skills'][name] = copy.deepcopy(before['skills'][name])
                    current['skills'][name]['entries'] = sorted(set(old_entries) | set(current['skills'][name].get('entries', [])))
                else:
                    for entry in current['skills'][name].get('entries', []):
                        path = checked(home / entry)
                        if path.is_symlink():
                            path.unlink()
                    base = checked(home / '.skill-pilot/bases' / name)
                    if base.exists():
                        rmtree(base)
                    del current['skills'][name]
            reconcile_assignments(current, home, checked, [n for n in names if n in current['skills']],
                                  {n: before['skills'][n].get('entries', []) for n in names if n in before['skills']})
        return names, sorted(content_skills), {
            '_commit_write_state': False,
            **({'_expected_visibility': {a: state['available'] for a, state in snapshot['before'].items()}}
               if not later else ({'_expected_visibility': record['assignment_before']}
               if record.get('assignment_before') else {})),
            **({'_registry_bytes': before_bytes} if not later else {})}
    return _run(home, registry, agents, expected or revision(home, agents), '撤销：' + record['message'], mutate,
                operation_id, extra_paths=record.get('extra_paths'))
