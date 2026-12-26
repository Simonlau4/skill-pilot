"""Registered project assignments and reversible changes to skill entries."""

from collections import defaultdict
from contextvars import ContextVar
from datetime import datetime, timezone
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
import unicodedata
from uuid import uuid4

from . import normalization, profiles, store
from .platform_support import copytree, is_junction, readlink, user_home

FILE = '.skill-pilot/projects.json'
ROOTS = ('.agents/skills', '.claude/skills')
NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]*')
journal = ContextVar('project_journal', default=None)


def _path(raw):
    value = os.fspath(raw)
    if value.startswith('\\\\?\\UNC\\'):
        value = '\\\\' + value[8:]
    return Path(value.removeprefix('\\\\?\\'))


def root_for(raw, home):
    if not isinstance(raw, str) or not raw.strip() or '\0' in raw:
        raise ValueError('请填写项目文件夹的位置。')
    if raw == '~':
        return home
    if raw.startswith('~/'):
        return Path(os.path.abspath(home / raw[2:]))
    return Path(os.path.abspath(_path(raw)))


def _path_key(path):
    # macOS can address the same directory using a different case or Unicode form.
    if sys.platform == 'darwin':
        return Path(unicodedata.normalize('NFC', str(path)).casefold())
    return path


def display_path(root, home):
    if root.is_relative_to(home):
        return '~/' + root.relative_to(home).as_posix()
    if _path_key(root).is_relative_to(_path_key(home)):
        prefix = Path(*root.parts[:len(home.parts)])
        if prefix.is_dir() and prefix.samefile(home):
            return '~/' + Path(*root.parts[len(home.parts):]).as_posix()
    return str(root)


def validate_project_root(raw, home, *, stored=False):
    path = root_for(raw, home)
    try:
        root = path.resolve()
    except (OSError, RuntimeError) as error:
        raise ValueError('项目文件夹的位置无法读取。') from error
    temporary = Path(tempfile.gettempdir()).resolve()
    key, temp_key = _path_key(root), _path_key(temporary)
    in_temporary = key != temp_key and key.is_relative_to(temp_key)
    if home != user_home() and not in_temporary:
        raise ValueError('测试项目只能位于系统临时目录内。')
    anchor = Path(root.anchor)
    systems = ('System', 'Library', 'Applications', 'usr', 'etc', 'bin', 'sbin', 'lib', 'lib64', 'var',
               'private', 'dev', 'proc', 'sys', 'boot', 'opt', 'run', 'root', 'Windows', 'ProgramData',
               'Program Files', 'Program Files (x86)', 'System Volume Information', '$Recycle.Bin')
    catalog = profiles.all_profiles(home)
    agent_roots = {r for p in catalog for r in p['skill_roots']}
    agent_roots.update(r for p in catalog for r, _ in p['readonly_roots'])
    agent_roots.update(r for r, _ in profiles.CATALOG['classified_roots'])
    protected = {home / r for r in agent_roots | {'.skill-pilot'}}
    protected.update(p.resolve() for p in tuple(protected))
    protected_keys = {_path_key(p) for p in protected}
    if (_path_key(home).is_relative_to(key) or key in {_path_key(p) for p in (anchor, temporary, user_home())} or
            any(key.is_relative_to(p) or p.is_relative_to(key) for p in protected_keys) or
            (not in_temporary and any(key.is_relative_to(_path_key((anchor / s).resolve())) for s in systems))):
        raise ValueError('这个位置属于系统、主目录或 Agent 的全局目录，请选择业务项目文件夹。')
    if stored and path != root:
        raise ValueError('项目文件夹的位置已被链接替换，请重新核对。')
    return root


def load(home):
    path = Path(home).resolve() / FILE
    if path.is_symlink() or is_junction(path) or path.resolve() != path:
        raise ValueError('项目登记文件的位置不安全。')
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return []
    if not isinstance(data, dict) or data.get('schema_version') != 1 or not isinstance(data.get('projects'), list):
        raise ValueError('项目登记文件格式不正确。')
    for row in data['projects']:
        if (not isinstance(row, dict) or any(not isinstance(row.get(k), str) for k in ('id', 'path', 'name')) or
                not NAME.fullmatch(row['id']) or not isinstance(row.get('assigned_skills'), list) or
                not isinstance(row.get('entries'), dict)):
            raise ValueError('项目登记内容不正确。')
        for name in row['assigned_skills'] + list(row['entries']):
            if not isinstance(name, str) or not NAME.fullmatch(name):
                raise ValueError('项目登记的技能名称不正确。')
        for name, entries in row['entries'].items():
            if not isinstance(entries, list) or any(p not in {f'{r}/{name}' for r in ROOTS} for p in entries):
                raise ValueError('项目登记的技能入口不正确。')
    return data['projects']


def _write_json(home, path, value):
    checked = store.guard(path, home)
    scratch = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=checked.parent, delete=False) as stream:
            scratch = Path(stream.name)
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write('\n')
        scratch.replace(checked)
    finally:
        if scratch is not None:
            scratch.unlink(missing_ok=True)


def save(home, rows):
    _write_json(home, home / FILE, {'schema_version': 1, 'projects': rows})


def find(rows, key):
    matches = [r for r in rows if r['id'] == key or r['name'] == key]
    if len(matches) != 1:
        raise ValueError('请选择唯一已登记的项目。')
    return matches[0]


def assigned_map(home, rows=None):
    result = defaultdict(list)
    for row in load(home) if rows is None else rows:
        for name in row['assigned_skills']:
            result[name].append(row['id'])
    return dict(result)


def in_use(name, skill, assignments):
    return bool(skill.get('assigned_agents') or assignments.get(name))


def _stat(path):
    try:
        return path.lstat()
    except FileNotFoundError:
        return None


def _link(path, info):
    return info is not None and (stat.S_ISLNK(info.st_mode) or is_junction(path))


def _slot(path, root):
    relative = path.relative_to(root).as_posix()
    if (relative not in {f'{base}/{path.name}' for base in ROOTS} or not NAME.fullmatch(path.name) or
            (os.name == 'nt' and (path.is_reserved() or path.name.endswith('.')))):
        raise ValueError('只能操作项目内的单个技能入口。')
    for parent in (root, path.parent.parent, path.parent):
        info = _stat(parent)
        if info is not None and (_link(parent, info) or not stat.S_ISDIR(info.st_mode)):
            raise ValueError('项目的技能入口经过链接或普通文件，请先核对文件夹。')
    return path


def guard_project(path, project_root, home, *, recorded_root=False):
    if not store.write_allowed(home):
        raise ValueError('当前处于只读模式，文件没有改动。')
    root = validate_project_root(str(project_root), home, stored=True)
    if not recorded_root and not any(root_for(r['path'], home) == root for r in load(home)):
        raise ValueError('请先添加项目文件夹。')
    return _slot(Path(path), root)


def _target(home, name):
    target = home / '.skill-pilot/store' / name
    if target.resolve() != target:
        raise ValueError('技能库入口的位置不安全。')
    return target


def _managed(path, home, info):
    if not _link(path, info):
        return False
    # Compare the link's destination even if the target no longer exists.
    target = _path(readlink(path))
    return Path(os.path.abspath(path.parent / target)) == home / '.skill-pilot/store' / path.name


def _make_link(path, target, junction=False):
    if junction:
        import _winapi
        _winapi.CreateJunction(str(target), str(path))
    else:
        path.symlink_to(target, target_is_directory=True)


def _unlink(path):
    if is_junction(path):
        path.rmdir()
    else:
        path.unlink()


def _journal_file(home, backup_id):
    if not re.fullmatch(r'[0-9T]+', backup_id):
        raise ValueError('没有找到这份项目备份。')
    return home / '.skill-pilot/backups' / backup_id / 'project_changes.json'


def _record(home, change):
    backup_id = journal.get()
    if not backup_id:
        raise ValueError('项目改动必须在可撤销的操作中完成。')
    path = _journal_file(home, backup_id)
    changes = json.loads(path.read_text(encoding='utf-8')) if path.exists() else []
    changes.append(change)
    _write_json(home, path, changes)


def _link_value(path):
    return {'target': readlink(path), 'junction': is_junction(path)}


def _change_link(home, root, path, enabled, *, previous=None, restoring=False):
    guard_project(path, root, home, recorded_root=restoring)
    info = _stat(path)
    if (enabled and info is not None) or (not enabled and not _managed(path, home, info)):
        raise ValueError('项目技能入口已变化，请重新核对。')
    link = (previous or {'target': str(_target(home, path.name)), 'junction': False}) if enabled else _link_value(path)
    _record(home, {'root': str(root), 'entry': path.relative_to(root).as_posix(),
                   'kind': 'link', 'created': enabled, 'link': link})
    if enabled:
        path.parent.mkdir(parents=True, exist_ok=True)
        guard_project(path, root, home, recorded_root=restoring)
        _make_link(path, _path(link['target']), link['junction'])
    else:
        _unlink(path)


def _copy_location(home, backup_id, identity, entry):
    if not NAME.fullmatch(identity):
        raise ValueError('项目备份编号不正确。')
    return store.guard(_journal_file(home, backup_id).parent / 'project_copies' / identity / entry, home)


def _move_copy(home, root, path, backup_id, identity, *, into_backup, restoring=False):
    guard_project(path, root, home, recorded_root=restoring)
    entry = path.relative_to(root).as_posix()
    backup = _copy_location(home, backup_id, identity, entry)
    source, dest = (path, backup) if into_backup else (backup, path)
    info = _stat(source)
    if info is None or _link(source, info) or not stat.S_ISDIR(info.st_mode) or _stat(dest) is not None:
        raise ValueError('项目副本或备份已变化，请先核对。')
    _record(home, {'root': str(root), 'entry': entry, 'kind': 'copy', 'backup': backup_id,
                   'project': identity, 'saved': into_backup})
    dest.parent.mkdir(parents=True, exist_ok=True)
    _transfer_copy(source, dest)


def _discard_staged_copy(path):
    # This directory is a staged copy of one explicitly selected skill, or its
    # original after the verified copy is in place. Never recurse through links.
    for base, dirs, files in os.walk(path, topdown=False, followlinks=False):
        for name in files + dirs:
            item = Path(base) / name
            info = item.lstat()
            if stat.S_ISDIR(info.st_mode) and not _link(item, info):
                item.rmdir()
            else:
                _unlink(item)
    path.rmdir()


def _transfer_copy(source, dest):
    try:
        source.rename(dest)
        return
    except OSError as error:
        if error.errno != errno.EXDEV and getattr(error, 'winerror', None) != 17:
            raise
    # A different disk cannot rename the original into the backup. Publish a
    # verified copy first and only then move the original out of its slot: a
    # forced quit at any point leaves one complete copy at a recorded location.
    stage = Path(tempfile.mkdtemp(prefix='.skill-pilot-', dir=dest.parent))
    holding = None
    try:
        copied = stage / 'copy'
        before = store.physical_state(source)
        copytree(source, copied, symlinks=True)
        if store.physical_state(copied) != before or store.physical_state(source) != before:
            raise ValueError('跨磁盘备份没能核对一致，原件已保留。')
        if _stat(dest) is not None:
            raise ValueError('备份或项目位置已有文件，原件已保留。')
        holding = Path(tempfile.mkdtemp(prefix='.skill-pilot-', dir=source.parent))
        original = holding / 'original'
        copied.rename(dest)
        try:
            source.rename(original)
        except Exception:
            dest.rename(copied)
            raise
        _discard_staged_copy(original)
    finally:
        if (stage / 'copy').exists():
            _discard_staged_copy(stage / 'copy')
        stage.rmdir()
        if holding is not None and not (holding / 'original').exists():
            holding.rmdir()


def reverse(home, backup_id, *, rollback=False):
    log = _journal_file(home, backup_id)
    if not log.is_file():
        return
    for change in reversed(json.loads(log.read_text(encoding='utf-8'))):
        if change.get('kind') == 'project_skill':
            continue
        root = Path(change['root'])
        path = guard_project(root / change['entry'], root, home, recorded_root=True)
        if not root.is_dir():
            raise ValueError('找不到原来的项目文件夹，请先恢复位置再撤销。')
        info = _stat(path)
        if change['kind'] == 'copy':
            backup = _copy_location(home, change['backup'], change['project'], change['entry'])
            if rollback and ((_stat(backup) is None) if change['saved'] else info is None):
                continue
            if rollback:
                source, destination = (backup, path) if change['saved'] else (path, backup)
                if _stat(destination) is not None:
                    if store.physical_state(destination) == store.physical_state(source):
                        # 跨盘搬到一半被打断，两边都是完整的同一份：留下该在的那份。
                        _discard_staged_copy(source)
                        continue
                    raise ValueError('无法恢复项目副本，原位置已有文件。')
                _transfer_copy(source, destination)
            else:
                _move_copy(home, root, path, change['backup'], change['project'],
                           into_backup=not change['saved'], restoring=True)
            continue
        link = change['link']
        if change['created']:
            if rollback and info is None:
                continue
            if not _managed(path, home, info) or _link_value(path) != link:
                raise ValueError('项目技能入口已被替换，请先核对再撤销。')
            if rollback:
                _unlink(path)
            else:
                _change_link(home, root, path, False, restoring=True)
        else:
            if rollback and _managed(path, home, info) and _link_value(path) == link:
                continue
            if info is not None:
                raise ValueError('项目技能入口已有文件，请先核对再撤销。')
            if rollback:
                _make_link(path, _path(link['target']), link['junction'])
            else:
                _change_link(home, root, path, True, previous=link, restoring=True)


def recover_interrupted(home, backup_id):
    """中断恢复时只退回那次操作自己挪走的项目原件，并精准清理该项目技能的半写登记；其他操作一概不动。"""
    log = _journal_file(home, backup_id)
    if not log.is_file():
        return {'moved_copy': False, 'clean': False}
    changes = json.loads(log.read_text(encoding='utf-8'))
    if not isinstance(changes, list) or not any(
        isinstance(c, dict) and c.get('kind') == 'copy' and c.get('saved') is True for c in changes
    ):
        return {'moved_copy': False, 'clean': False}
    reverse(home, backup_id, rollback=True)
    clean = True
    skill_records = [c for c in changes if isinstance(c, dict) and c.get('kind') == 'project_skill']
    if skill_records:
        rows = load(home)
        modified = False
        for change in skill_records:
            matches = [r for r in rows if r['id'] == change.get('project')]
            if len(matches) != 1:
                clean = False
                continue
            row = matches[0]
            skill = change.get('skill')
            if not isinstance(skill, str) or not NAME.fullmatch(skill):
                clean = False
                continue
            before_entries = set(change.get('before_entries') or [])
            created_entries = {
                c['entry'] for c in changes
                if isinstance(c, dict) and c.get('kind') == 'link' and c.get('created') is True
                and c.get('root') == change.get('root') and Path(c['entry']).name == skill
            }
            current_entries = set(row['entries'].get(skill, []))
            if current_entries - (before_entries | created_entries):
                clean = False
                continue
            restored_entries = sorted(current_entries & before_entries)
            if restored_entries:
                if row['entries'].get(skill) != restored_entries:
                    row['entries'][skill] = restored_entries
                    modified = True
            elif skill in row['entries']:
                row['entries'].pop(skill, None)
                modified = True
            if not change.get('was_assigned') and not restored_entries and skill in row['assigned_skills']:
                row['assigned_skills'] = [s for s in row['assigned_skills'] if s != skill]
                modified = True
        if modified:
            save(home, rows)
    return {'moved_copy': True, 'clean': clean}


def reconcile_links(home, registry, rows, *, selected=None, skills=None, strict=True):
    desired_roots = profiles.project_link_roots(home)
    for row in rows:
        if selected is not None and row['id'] not in selected:
            continue
        root = root_for(row['path'], home)
        if not root.is_dir():
            continue
        assigned = set(row['assigned_skills'])
        names = assigned | row['entries'].keys()
        for name in sorted(names if skills is None else names & set(skills)):
            wanted = {f'{base}/{name}' for base in desired_roots} if name in assigned else set()
            previous = set(row['entries'].get(name, []))
            retained = set()
            for relative in sorted(previous | wanted):
                try:
                    path = _slot(root / relative, validate_project_root(row['path'], home, stored=True))
                except ValueError:
                    if strict:
                        raise
                    retained.update(previous)
                    break
                info = _stat(path)
                managed = _managed(path, home, info)
                if relative not in wanted:
                    if managed:
                        _change_link(home, root, path, False)
                elif managed:
                    retained.add(relative)
                elif info is None and name in registry['skills'] and (_target(home, name) / 'SKILL.md').is_file():
                    _change_link(home, root, path, True)
                    retained.add(relative)
                elif strict:
                    raise ValueError(f'项目里的「{name}」入口已有文件或技能库缺少文件，请先核对。')
            if retained:
                row['entries'][name] = sorted(retained)
            else:
                row['entries'].pop(name, None)


def revision_state(home):
    result = {}
    for row in load(home):
        root = root_for(row['path'], home)
        state = {}
        try:
            validate_project_root(row['path'], home, stored=True)
            for relative in {p for entries in row['entries'].values() for p in entries} | {
                    f'{base}/{name}' for base in ROOTS for name in row['assigned_skills']}:
                path = _slot(root / relative, root)
                info = _stat(path)
                state[relative] = (_link_value(path) if _link(path, info) else
                                   None if info is None else [info.st_ino, info.st_mode, info.st_mtime_ns])
        except (OSError, ValueError):
            state['blocked'] = True
        result[row['id']] = [root.is_dir(), state]
    return result


def has_link(home, name):
    for row in load(home):
        if name in row['assigned_skills'] or name in row['entries']:
            return True
        root = root_for(row['path'], home)
        if not root.is_dir():
            continue
        validate_project_root(row['path'], home, stored=True)
        for base in ROOTS:
            try:
                path = _slot(root / base / name, root)
                if _managed(path, home, _stat(path)):
                    return True
            except ValueError:
                continue
    return False


def _entry_rows(home, root, skills):
    result = []
    for base in ROOTS:
        directory = _slot(root / base / 'probe', root).parent
        if not directory.is_dir():
            continue
        for path in sorted(directory.iterdir()):
            if not NAME.fullmatch(path.name):
                continue
            info = _stat(path)
            if _managed(path, home, info):
                state = 'managed'
            elif info and not _link(path, info) and stat.S_ISDIR(info.st_mode):
                try:
                    _validate_copy(path)
                except (ValueError, OSError):
                    continue
                state = ('project_only' if path.name not in skills else 'identical'
                         if normalization.tree(path) == normalization.tree(_target(home, path.name)) else 'different')
            else:
                continue
            result.append({'entry': path.relative_to(root).as_posix(), 'skill': path.name, 'state': state})
    return result


def _git_warning(root):
    from .sources import github
    if (root / '.git').exists():
        for base in sorted(ROOTS):
            try:
                github.git(root, 'check-ignore', '-q', '--', base + '/', timeout=2)
            except ValueError:
                return ['项目技能入口可能出现在版本管理的变更列表中。']
    return []


def views(home, skills, costs=None):
    result = []
    for row in sorted(load(home), key=lambda r: (r['name'], r['id'])):
        root = root_for(row['path'], home)
        entries, warnings, blocked = [], [], False
        missing = not root.is_dir()
        if not missing:
            try:
                validate_project_root(row['path'], home, stored=True)
                entries = _entry_rows(home, root, skills)
                warnings = _git_warning(root)
            except (OSError, ValueError):
                blocked = True
        assigned = row['assigned_skills']
        result.append({**row, 'missing': missing, 'blocked': blocked, 'count': len(assigned), 'copies': entries, 'warnings': warnings,
                       'description_tokens': sum((costs or {}).get(n, 0) for n in assigned)})
    return result


def manage(action, home, *, project=None, path=None, name=None, confirmed=False, expected=None):
    from . import operations
    home, registry, agents = operations.load(home)
    revision = operations.revision(home, agents)
    rows = load(home)
    old = find(rows, project) if action in {'remove', 'move'} else None
    warnings = []
    if action == 'remove':
        root = root_for(old['path'], home)
        candidate, entries = old, []
    elif action in {'add', 'move'}:
        root = validate_project_root(path, home)
        if not root.is_dir():
            raise ValueError('没有找到项目文件夹，请核对位置。')
        title = name if name is not None else old['name'] if old else root.name
        if not isinstance(title, str) or not title.strip() or any(ord(c) < 32 for c in title):
            raise ValueError('请填写有效的项目名称。')
        for row in rows:
            if row is old:
                continue
            other = root_for(row['path'], home)
            other_key, root_key = _path_key(other), _path_key(root)
            if other_key == root_key or row['name'].casefold() == title.strip().casefold():
                raise ValueError('这个文件夹或名称已经添加过了。')
            if other_key.is_relative_to(root_key) or root_key.is_relative_to(other_key):
                warnings.append(f'与「{row["name"]}」是父子目录，有些 Agent 会同时读取上级项目的技能。')
        entries = _entry_rows(home, root, registry['skills'])
        adopted = defaultdict(list)
        for entry in entries:
            if entry['state'] == 'managed' and entry['skill'] in registry['skills']:
                adopted[entry['skill']].append(entry['entry'])
        candidate = {**(old or {}), 'id': old['id'] if old else 'project-' + uuid4().hex[:12],
                     'name': title.strip(), 'path': display_path(root, home),
                     'assigned_skills': sorted(set(old['assigned_skills'] if old else []) | adopted.keys()),
                     'entries': dict(adopted),
                     'created_at': old['created_at'] if old else datetime.now(timezone.utc).isoformat()}
    else:
        raise ValueError('请选择添加、移动或移除项目。')
    if action != 'remove':
        warnings.extend(_git_warning(root))
    if old and not root_for(old['path'], home).is_dir():
        warnings.append('原项目文件夹未找到，无法清理原位置的入口。')
    message = {'add': '添加项目', 'move': '更改项目位置', 'remove': '移除项目'}[action] + f"「{candidate['name']}」"
    evidence = hashlib.sha256(json.dumps([revision, action, str(root), candidate['name'], entries],
                                          ensure_ascii=False).encode()).hexdigest()
    view = {'project': candidate, 'copies': entries, 'warnings': warnings, 'revision': evidence, 'message': message}
    if confirmed is not True:
        return {**view, 'needs_confirmation': True}

    if expected is not None and expected != evidence:
        raise ValueError('项目位置或技能入口已变化，请重新核对。')

    def mutate(current, checked):
        if action != 'remove' and entries != _entry_rows(home, validate_project_root(str(root), home, stored=True),
                                                        current['skills']):
            raise ValueError('项目里的技能入口已变化，请重新核对。')
        if old and (action == 'remove' or root_for(old['path'], home) != root):
            old['assigned_skills'] = []
            reconcile_links(home, current, rows, selected={old['id']})
        if old:
            rows.remove(old)
        if action != 'remove':
            rows.append(candidate)
        save(home, rows)
        if action == 'move':
            reconcile_links(home, current, rows, selected={candidate['id']})
            save(home, rows)
        return [], [], view

    return operations._run(home, registry, agents, revision, message, mutate)


def plan_assign(home, registry, changes, *, incoming=()):
    rows = load(home)
    skills = registry['skills']
    touched, changed, warnings, reasons, conflicts = set(), set(), [], [], []
    removals = set()
    for change in changes:
        row = find(rows, change['project'])
        name, enabled = change['skill'], change['enabled']
        if not isinstance(name, str) or name not in skills and name not in incoming or type(enabled) is not bool:
            raise ValueError('请选择库内技能和要添加或撤下的项目。')
        if not enabled:
            removals.add((row['id'], name))
            if name in row['assigned_skills']:
                row['assigned_skills'].remove(name)
                touched.add(row['id'])
                changed.add(name)

    for change in changes:
        if not change['enabled']:
            continue
        row = find(rows, change['project'])
        name = change['skill']
        root = validate_project_root(row['path'], home, stored=True)
        if not root.is_dir():
            raise ValueError('项目文件夹未找到，请先更改位置。')
        touched.add(row['id'])
        pending = [(name, None)]
        visited = set()
        while pending:
            skill, parent = pending.pop()
            if skill in visited or (row['id'], skill) in removals and parent:
                continue
            visited.add(skill)
            if skill not in skills and skill not in incoming:
                raise ValueError(f'「{parent}」需要的「{skill}」尚未收进技能库，请先安装。')
            if skill not in row['assigned_skills']:
                row['assigned_skills'].append(skill)
                changed.add(skill)
                if parent:
                    reasons.append(f'「{parent}」需要「{skill}」，将一起启用到「{row["name"]}」。')
            for base in sorted(profiles.project_link_roots(home)):
                path = _slot(root / base / skill, root)
                info = _stat(path)
                if info is not None and not _managed(path, home, info):
                    conflicts.append({'skill': skill, 'project': row['id'], 'entry': path.relative_to(root).as_posix(),
                                      'message': f'「{row["name"]}」已有「{skill}」的独立入口，请先核对副本。'})
            pending.extend((dependency, skill) for dependency in skills.get(skill, {}).get('requires', []))
        changed.update(visited)
        row['assigned_skills'].sort()
    for identity, name in sorted(removals):
        row = find(rows, identity)
        users = [n for n in row['assigned_skills'] if name in skills.get(n, {}).get('requires', [])]
        if users:
            warnings.append(f'「{row["name"]}」的 {"、".join(users)} 还需要「{name}」。')
    assignments = assigned_map(home, rows)
    return rows, touched, sorted(changed), {'project_assignments': assignments, 'conflicts': conflicts,
            'dependency_warnings': warnings, 'reasons': reasons, 'message': '将更新项目技能分配。'}


def apply_plan(home, registry, rows, touched, names, *, strict=True):
    for name in names:
        if any(name in r['assigned_skills'] for r in rows):
            registry['skills'][name].pop('withdrawn', None)
            registry['skills'][name].pop('withdrawn_at', None)
    reconcile_links(home, registry, rows, selected=touched, skills=names, strict=strict)
    if touched:
        save(home, rows)


def withdraw(home, registry, names):
    rows = load(home)
    touched = set()
    for row in rows:
        assigned = set(row['assigned_skills'])
        if assigned.intersection(names):
            touched.add(row['id'])
            row['assigned_skills'] = sorted(assigned.difference(names))
    if touched:
        reconcile_links(home, registry, rows, selected=touched, skills=names)
        save(home, rows)


def _validate_copy(path):
    from .scan import metadata
    from .sources.github import safe_skill
    info = _stat(path)
    if not info or _link(path, info) or not stat.S_ISDIR(info.st_mode):
        raise ValueError('请选择项目里的独立技能文件夹。')
    for base, dirs, files in os.walk(path, followlinks=False):
        for name in dirs + files:
            child = Path(base) / name
            info = child.lstat()
            if is_junction(child) or not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode)):
                raise ValueError('技能副本里有无法安全备份的文件。')
            if child.is_symlink() and Path(readlink(child)).is_absolute():
                raise ValueError('技能副本里有固定位置的链接，无法安全替换。')
    safe_skill(path)
    document = path / 'SKILL.md'
    if not document.is_file():
        raise ValueError('项目技能缺少 SKILL.md。')
    info = metadata(document.read_text(encoding='utf-8'))
    if info.get('name') != path.name or not info.get('description'):
        raise ValueError('项目技能的名称或说明不完整。')


def resolve_copy(home, project, entry, *, choice='keep', confirmed=False, expected=None, batch=None, expected_state=None):
    from . import operations
    from .scan import SKIP_CONTENT, content_digest
    from .web.server import compare_files

    if confirmed is True and choice != 'keep':
        operations.reconcile_interrupted(home)
    home, registry, agents = operations.load(home)
    rows = load(home)
    row = find(rows, project)
    root = validate_project_root(row['path'], home, stored=True)
    if not isinstance(entry, str) or Path(entry).is_absolute() or '..' in Path(entry).parts:
        raise ValueError('请选择项目里的独立技能入口。')
    path = _slot(root / entry, root)
    _validate_copy(path)
    name = path.name
    local = _target(home, name)
    exists = name in registry['skills']
    if choice not in {'keep', 'store', 'project'} or choice == 'store' and not exists:
        raise ValueError('请选择适用于这个副本的处理方式。')
    if name in registry.get('external_skills', {}) and choice != 'keep':
        raise ValueError('同名技能由外部工具维护，不能收进技能库。')
    revision = operations.revision(home, agents)
    state = store.physical_state(path)
    if expected_state is not None and state != expected_state:
        raise ValueError('项目副本已变化，请重新对比后确认。')
    evidence = hashlib.sha256(json.dumps([revision, row['id'], entry, state], ensure_ascii=False).encode()).hexdigest()
    view = {'project': row['id'], 'entry': entry, 'skill': name, 'choice': choice, 'revision': evidence,
            'state': ('project_only' if not exists else 'identical' if normalization.tree(path) ==
                      normalization.tree(local) else 'different'),
            'comparison': compare_files(local, path) if exists else '',
            'affected_projects': assigned_map(home, rows).get(name, []),
            'affected_agents': registry['skills'].get(name, {}).get('assigned_agents', []),
            'warnings': ['外部工具重新安装时可能覆盖项目入口。'] if (root / 'skills-lock.json').is_file() else [],
            'message': '已保留项目原文件。' if choice == 'keep' else '将备份项目原件并使用技能库入口。'}
    if choice == 'keep':
        return view
    if confirmed is not True:
        return {**view, 'needs_confirmation': True}
    if expected != evidence:
        raise ValueError('项目副本已变化，请重新对比后确认。')

    def mutate(current, checked):
        if store.physical_state(path) != state:
            raise ValueError('项目副本已变化，请重新对比后确认。')
        _validate_copy(path)
        content = []
        if choice == 'project':
            if exists:
                # Keep the upstream baseline so future reviews still show local edits.
                store.remove(local, checked)
                copytree(path, local, symlinks=True, ignore=shutil.ignore_patterns(*SKIP_CONTENT))
            else:
                operations._put(home, current, {'name': name, 'path': str(path), 'digest': content_digest(path),
                                                'source': {'source': '自制', 'source_path': '本机维护'}},
                                [], [], checked)
            content.append(name)
        _move_copy(home, root, path, journal.get(), row['id'], into_backup=True)
        _change_link(home, root, path, True)
        _record(home, {
            'kind': 'project_skill',
            'root': str(root),
            'project': row['id'],
            'skill': name,
            'was_assigned': name in row['assigned_skills'],
            'before_entries': list(row['entries'].get(name, [])),
        })
        if name not in row['assigned_skills']:
            row['assigned_skills'].append(name)
            row['assigned_skills'].sort()
        relative = path.relative_to(root).as_posix()
        row['entries'][name] = sorted(set(row['entries'].get(name, [])) | {relative})
        apply_plan(home, current, rows, {row['id']}, [name], strict=False)
        return [name], content, {**view, 'message': '已备份原件并切换为技能库入口。'}

    return operations._run(home, registry, agents, revision, '处理项目技能副本', mutate, batch=batch)


def resolve_copies(home, project, items, *, confirmed=False):
    from . import operations

    if confirmed is not True:
        raise ValueError('请先核对并确认这次项目操作。')
    if not isinstance(items, list) or not items:
        raise ValueError('请选择要处理的项目技能副本。')
    operations.reconcile_interrupted(home)
    home, registry, agents = operations.load(home)
    rows = load(home)
    row = find(rows, project)
    root = validate_project_root(row['path'], home, stored=True)
    initial_revision = operations.revision(home, agents)
    selected, seen_entries = [], set()
    for item in items:
        if not isinstance(item, dict):
            raise ValueError('请提供有效的项目副本处理项。')
        entry = item.get('entry')
        choice = item.get('choice', 'keep')
        expected = item.get('revision')
        if not isinstance(entry, str) or Path(entry).is_absolute() or '..' in Path(entry).parts:
            raise ValueError('请选择项目里的独立技能入口。')
        if entry in seen_entries:
            raise ValueError('同一批里不能重复处理同一个项目副本。')
        seen_entries.add(entry)
        if choice not in {'keep', 'store', 'project'}:
            raise ValueError('请选择适用于这个副本的处理方式。')
        if choice == 'keep':
            continue
        if not isinstance(expected, str) or not expected:
            raise ValueError('请先核对并确认这次项目操作。')
        path = _slot(root / entry, root)
        _validate_copy(path)
        state = store.physical_state(path)
        evidence = hashlib.sha256(
            json.dumps([initial_revision, row['id'], entry, state], ensure_ascii=False).encode()
        ).hexdigest()
        if expected != evidence:
            raise ValueError('项目副本已变化，请重新对比后确认。')
        selected.append({'entry': entry, 'choice': choice, 'skill': path.name, 'state': state})
    if not selected:
        return {'complete': True, 'batch': None, 'operations': [], 'failed': [], 'message': '已保留项目原文件。'}

    batch = 'project-copy-' + uuid4().hex
    completed, failed = [], []
    token = operations.operation_batch.set(batch)
    try:
        for index, item in enumerate(selected):
            try:
                fresh = resolve_copy(home, row['id'], item['entry'], choice=item['choice'])
                applied = resolve_copy(
                    home,
                    row['id'],
                    item['entry'],
                    choice=item['choice'],
                    confirmed=True,
                    expected=fresh['revision'],
                    batch=batch,
                    expected_state=item['state'],
                )
                completed.append(applied)
            except operations.RollbackError as error:
                error.operations = completed
                raise
            except (ValueError, OSError) as error:
                reason = str(error) if isinstance(error, ValueError) else '处理项目副本时文件没能读写，请重试。'
                if not completed:
                    if isinstance(error, ValueError):
                        raise
                    raise ValueError(reason) from error
                for pending in selected[index:]:
                    failed.append({
                        'entry': pending['entry'],
                        'skill': pending['skill'],
                        'error': reason if pending is item else '因前一项失败，未继续处理。',
                    })
                return {
                    'complete': False,
                    'batch': batch,
                    'operations': completed,
                    'failed': failed,
                    'message': f'前 {len(completed)} 个已处理，其余没有动：{reason}',
                }
    finally:
        operations.operation_batch.reset(token)
    return {
        'complete': True,
        'batch': batch,
        'operations': completed,
        'failed': [],
        'message': f'已处理 {len(completed)} 个项目技能副本。',
    }
