from . import diagnostics
from .platform_support import copytree
from .platform_support import rmtree, create_links
"""M4 read-only reviews, confirmed batches, and preview-only Codex merging."""
import hashlib
import json
import os
import re
import shutil
import tempfile
import time
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from . import operations, research, normalization, profiles, projects
from .scan import SKIP_CONTENT, metadata, is_disabled
from .sources import normalize, lark
from .sources.update_github import Reader, files
from .store import git_tree, guard, physical_state
from .sync import reconcile_assignments

SCRIPT_SUFFIXES = {'.sh', '.bash', '.zsh', '.py', '.js', '.ts', '.mjs', '.cjs', '.rb', '.pl', '.ps1', '.fish'}
RISK_WORDS = re.compile(r'\b(curl|wget|fetch|requests|urllib|https?://|rm|rmdir|unlink|rmtree|remove|subprocess|exec|eval|os\.system|spawn|pip|npm|npx|brew|apt|uv\s+(pip|tool))\b', re.I)


def comparison(left, right):
    import difflib
    one, two = files(Path(left)), files(Path(right))
    changed, added, removed, scripts, details, risks = [], 0, 0, [], [], []
    for name in sorted(one.keys() | two.keys()):
        a, am = one.get(name, (b'', 0)); b, bm = two.get(name, (b'', 0))
        if a == b and am == bm:
            continue
        changed.append(name)
        if 'scripts' in Path(name).parts or Path(name).suffix.lower() in SCRIPT_SUFFIXES or am & 0o111 or bm & 0o111 or a.startswith(b'#!') or b.startswith(b'#!'):
            scripts.append(name)
            if bm & 0o111 or b.startswith(b'#!'): risks.append({'file': name, 'line': '新版中新增或改动了可执行文件'})
            risks.extend({'file': name, 'line': line} for line in b.decode(errors='replace').splitlines()
                         if RISK_WORDS.search(line))
        details.append('文件：' + name)
        if am != bm:
            details.append('执行权限或文件类型有变化')
        try:
            al, bl = a.decode().splitlines(), b.decode().splitlines()
            matcher = difflib.SequenceMatcher(None, al, bl)
            for tag, i, j, k, n in matcher.get_opcodes():
                if tag != 'equal':
                    removed += j - i; added += n - k
            details.extend(difflib.unified_diff(al, bl, fromfile='原来', tofile='现在', lineterm=''))
        except UnicodeError:
            details.append('这不是文本文件，内容有变化。')
    return {'file_count': len(changed), 'added_lines': added, 'removed_lines': removed,
            'changed_files': changed, 'script_files': scripts, 'risk_hits': risks, 'comparison': '\n'.join(details)}


REPOSITORY_TIMEOUT = 120
DOWNLOAD_TIMEOUT = 180


def skill_state(home, name, skill):
    local = home / '.skill-pilot/store' / name
    disabled = profiles.disabled(home)
    state = [skill, projects.assigned_map(home).get(name, []), git_tree(local), physical_state(home / '.skill-pilot/bases' / name),
             {a: [data['error'], is_disabled({'name': name, 'path': str(local)}, data)] for a, data in disabled.items()},
             {p: physical_state(home / p) for p in skill.get('entries', [])}]
    return hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()


UNCHECKED_REASONS = {
    'self_made': ('自制技能', '来源已标为「自制」，由你自行维护，不检查外部更新。如有外部原版，需先核对来源。'),
    'local': ('本机维护', '来源是本机源码或本机文档，需从本机原稿维护，不检查外部更新。'),
    'unknown': ('来源未记录', '没有记录可用于检查更新的来源；需先找到原作者的来源并补记。'),
    'unsupported': ('暂不支持检查', '已记录来源，但当前不支持从该来源检查更新；需到原来源核对版本。'),
    'unused': ('未启用', '目前没有任何 Agent 启用，本次跳过。需要使用时，可在详情中启用后重新检查。'),
}


def _unchecked(registry, project_map):
    groups = {}
    for name, skill in sorted(registry.items()):
        if not projects.in_use(name, skill, project_map):
            reason = 'unused'
        else:
            try:
                source = normalize(skill['source'])
            except ValueError:
                continue  # 来源写错的仍要尝试检查，并单独报告失败。
            if source['kind'] != 'skip':
                continue
            reason = source['skip_reason']
        groups.setdefault(reason, []).append(name)
    return [{'code': code, 'reason': reason, 'description': description,
             'count': len(groups[code]), 'names': groups[code]}
            for code, (reason, description) in UNCHECKED_REASONS.items() if code in groups]


def create(home=None):
    home, registry, _ = operations.load(home)
    temporary = tempfile.mkdtemp(prefix='skill-pilot-updates-')
    result = {'id': Path(temporary).name, 'temporary': temporary, 'home': str(home),
              'checked_at': datetime.now(timezone.utc).isoformat(), 'write_allowed': operations.write_allowed(home),
              'skills': [], 'errors': [], 'lark': None, 'running': True, 'done': 0, 'current': [],
              'update_count': 0, 'latest_count': 0, 'api_calls': 0, '_groups': {}}
    project_map = projects.assigned_map(home)
    # 记录跳过的原因和名单，不扩大检查范围。
    for name, skill in sorted(registry['skills'].items()):
        if not projects.in_use(name, skill, project_map):
            continue  # 没有 agent 在用的不查
        try:
            source = normalize(skill['source'])
            if source['kind'] == 'skip':
                continue  # 没有可检查来源的只列入跳过清单。
        except ValueError as error:
            source = {'kind': 'skip', 'label': '没查清楚', 'error': str(error)}
        group = source.get('repository', source['kind'])
        result['_groups'].setdefault(group, []).append((name, skill, source))
    result['unchecked'] = _unchecked(registry['skills'], project_map)
    result['total'] = sum(map(len, result['_groups'].values()))
    result['remaining'] = result['total']
    result['repositories'] = sum(g not in {'skip', 'lark', 'team'} for g in result['_groups'])
    return result


class UpdateStageError(ValueError):
    def __init__(self, stage, message):
        super().__init__(message)
        self.stage = stage


def _download_failed(row, home, error):
    captured = diagnostics.failure(home, 'backend', '下载技能更新', error)
    reason = diagnostics.sanitize(str(error), home, 450) if isinstance(error, ValueError) else '文件未能完整下载，请检查网络后重试。'
    row.update(download_error=reason, status='下载失败', **captured)
    return UpdateStageError('download', reason)


def _describe_download(row, home, skill, package):
    local = home / '.skill-pilot/store' / row['name']
    incoming = Path(package['_upstream_path'])
    raw = {**row, **package}
    raw.update(comparison(raw['_base_path'], incoming), your_changes=comparison(raw['_base_path'], local))
    if raw.get('baseline_uncertain') and normalization.tree(local) == raw['normalized_tree_sha']:
        raw.update(has_update=False, status='已是最新')
    else:
        raw['status'] = '有更新'
    if raw['has_update']:
        from .sources.github import safe_skill
        try:
            safe_skill(incoming)
        except ValueError:
            raw.update(blocked_reason='新版引用了技能文件夹外的文件，已停止安装；请先核对来源位置。',
                       status='有更新，需先核对来源')
    raw.pop('download_error', None)
    _apply_watch(raw, skill, home)
    was_failed = 'download_error' in row
    row.update(raw)
    row.pop('download_error', None)
    if was_failed:
        row.pop('error_id', None)


def _seed_paths(home, names):
    return [p for name in names
            for p in (home / '.skill-pilot/bases' / name, home / '.skill-pilot/store' / name)
            if p.is_dir()]


def _fetch_update(row, home, temporary, reader=None, team_config=None):
    source = row['source']
    if source['kind'] == 'team':
        from . import team
        config = team_config if team_config is not None else team._fetch(home)[0]
        manifest = {}
        incoming = team.package(config, source['member'], source['name'], row['version'], temporary / 'package', manifest, home=home)
        processing = normalization.apply(incoming)
        digest = git_tree(incoming)
        return {'_upstream_path': str(incoming), 'tree_sha': digest,
                'normalized_tree_sha': digest, 'normalization': processing,
                '_team_executable_paths': sorted(name for name, entry in manifest.items() if entry['executable'])}
    if reader is None:
        reader = Reader(temporary, time.monotonic() + DOWNLOAD_TIMEOUT, seed_paths=_seed_paths(home, [row['name']]))
    return reader.current(source, row['commit'], row['tree_sha'])


def prepare_download(review, name, folder=None):
    home, registry, _ = operations.load(review['home'])
    guard(home / '.skill-pilot', home)
    if review['running']:
        raise ValueError('请等这次检查完成后再操作。')
    row = selected_row(review, name)
    skill = registry['skills'][name]
    if skill_state(home, name, skill) != row['_state']:
        raise ValueError('这个技能的内容或分配已经变了，请重新检查更新。')
    if folder is None and row.get('_upstream_path'):
        return row
    if row['source']['kind'] not in {'github', 'team'} or not row.get('_base_path'):
        raise ValueError('此技能需要通过原来源获取更新，请查看更新提示。')
    temporary = Path(tempfile.mkdtemp(prefix='download-', dir=review['temporary']))
    try:
        if folder is None:
            package = _fetch_update(row, home, temporary)
        else:
            if row['source']['kind'] != 'github' or not row.get('download_error'):
                raise ValueError('只能为下载失败的 GitHub 技能选择已下载的上游文件夹。')
            if not isinstance(folder, str) or not folder.strip():
                raise ValueError('请粘贴已下载的技能文件夹路径。')
            incoming = Path(os.path.expanduser(folder.strip()))
            if not incoming.is_absolute() or not incoming.is_dir():
                raise ValueError('请填写包含技能说明文件的完整文件夹路径。')
            incoming = incoming.resolve()
            _validate_name(incoming, home / '.skill-pilot/store' / name)
            staged = temporary / 'package'
            copytree(incoming, staged, symlinks=True, ignore=shutil.ignore_patterns(*SKIP_CONTENT))
            _validate_name(staged, home / '.skill-pilot/store' / name)
            if git_tree(staged) != row['tree_sha']:
                raise ValueError('文件夹内容与已查到的上游版本不同，请选择同一版本的完整技能文件夹。')
            processing = normalization.apply(staged)
            package = {'_upstream_path': str(staged), 'normalized_tree_sha': git_tree(staged),
                       'normalization': processing}
        _describe_download(row, home, skill, package)
    except (ValueError, OSError) as error:
        rmtree(temporary, ignore_errors=True)
        if folder is not None:
            raise
        raise _download_failed(row, home, error) from error
    if row['has_update'] and (folder is not None or row['local_modified'] is not False):
        row['needs_review'] = True
    review['update_count'] = sum(r['has_update'] for r in review['skills'])
    return row


def _prepare_lark(review, items, deadline):
    version = review['lark']['latest_version']
    packages = review.setdefault('_lark_packages', {})
    indexes = review.setdefault('_lark_indexes', {})
    found = lark.prepare({name: source for name, _, source in items}, review['temporary'], version,
                         deadline, cache=packages, indexes=indexes)
    packages.update(found)
    return packages


def _describe_lark(row, home, package):
    local = home / '.skill-pilot/store' / row['name']
    base = home / '.skill-pilot/bases' / row['name']
    incoming = package['path']
    row.update(_base_path=str(base), _upstream_path=incoming, package=package,
               tree_sha=git_tree(Path(incoming)), local_modified=normalization.tree(local) != normalization.tree(base),
               **comparison(base, incoming), your_changes=comparison(base, local))
    row.pop('download_error', None)


def check(home=None, review=None, lock=None):
    result = review if review is not None else create(home)
    home, temporary = Path(result['home']), result['temporary']
    lock = lock or threading.Lock()
    def publish(row):
        with lock:
            result['skills'].append(row)
            result['done'] += 1; result['remaining'] -= 1
            result['update_count'] = sum(r['has_update'] for r in result['skills'])
            result['latest_count'] = sum(r['status'] == '已是最新' for r in result['skills'])
            if row.get('error'): result['errors'].append({'name': row['name'], 'error': row['error'], **({'error_id': row['error_id']} if row.get('error_id') else {})})
    def scan_group(group, items):
        with lock: result['current'].append('飞书工具' if group == 'lark' else group)
        seeds = _seed_paths(home, [name for name, _, _ in items]) if group not in {'skip', 'lark', 'team'} else ()
        reader = Reader(Path(temporary) / hashlib.sha256(group.encode()).hexdigest()[:16],
                        time.monotonic() + REPOSITORY_TIMEOUT, seed_paths=seeds)
        packages, failure, failure_id = {}, None, {}
        download_failure = None
        if group == 'lark':
            try:
                result['lark'] = {**lark.check(timeout=reader.remaining(), home=home), 'skill_count': len(items)}
            except (ValueError, OSError, KeyError, TypeError) as error:
                failure_id = diagnostics.failure(home, 'backend', '检查飞书更新', error)
                failure = str(error); result['lark'] = {'available': False, 'message': '飞书更新没查清楚', 'error': failure}
            if result['lark']['available'] and os.name != 'nt':
                try:
                    packages = _prepare_lark(result, items, reader.deadline)
                except (ValueError, OSError, KeyError, TypeError) as error:
                    packages = result.get('_lark_packages', {})
                    download_failure = error
        if group == 'team':
            from . import team
            try:
                team_config, _, cards = team._fetch(home)
                listings = {(r['member']['id'], r['name']): r for card in cards for r in card['listings']}
            except (ValueError, OSError) as error:
                failure_id = diagnostics.failure(home, 'backend', '检查团队更新', error)
                failure = str(error)
        for name, skill, source in items:
            row = {'name': name, 'source': source, 'has_update': False, 'local_modified': False, 'status': '已是最新'}
            try:
                if source['kind'] == 'skip':
                    row['status'] = source['label']
                    if source.get('error'): raise ValueError(source['error'])
                else:
                    local, base = home / '.skill-pilot/store' / name, home / '.skill-pilot/bases' / name
                    row['_state'] = skill_state(home, name, skill)
                    row['local_tree_sha'] = git_tree(local)
                    if group == 'lark':
                        if failure: raise ValueError(failure)
                        if result['lark']['available']:
                            row.update(has_update=True, status=result['lark']['message'])
                            if os.name == 'nt':
                                row.update(blocked_reason=lark.MANUAL_UPDATE_REASON, status='需手动升级飞书工具')
                            elif name in packages:
                                _describe_lark(row, home, packages[name])
                            elif download_failure is not None:
                                _download_failed(row, home, download_failure)
                    elif group == 'team':
                        if failure: raise ValueError(failure)
                        listing = listings.get((source['member'], source['name']))
                        if not listing or listing['source']['kind'] != 'files':
                            row['status'] = '作者已下架'
                        else:
                            version = listing['source']['version']
                            row.update(version=version, has_update=version != source['version'],
                                       status='有更新' if version != source['version'] else '已是最新')
                            if row['has_update']:
                                row.update(_base_path=str(base), local_modified=normalization.tree(local) != normalization.tree(base))
                                try:
                                    package = _fetch_update(row, home, Path(temporary) / 'team' / name, team_config=team_config)
                                    _describe_download(row, home, skill, package)
                                except (ValueError, OSError) as error:
                                    _download_failed(row, home, error)
                    else:
                        reader.remaining()
                        record = skill['source'].get('record', skill['source'])
                        baseline = skill.get('base_tree_sha') or skill['source'].get('tree_sha') or record.get('skillFolderHash')
                        reliable = bool(baseline and git_tree(base) == skill.get('base_normalized_tree_sha', baseline))
                        commit, tree = reader.latest(source)
                        row.update(commit=commit, tree_sha=tree, base_tree_sha=baseline, baseline_uncertain=not reliable,
                                   local_modified=normalization.tree(local) != normalization.tree(base) if reliable else None,
                                   _base_path=str(base if reliable else local))
                        row['has_update'] = not reliable or tree != baseline and tree != skill.get('reviewed_tree_sha')
                        if row['has_update']:
                            try:
                                _describe_download(row, home, skill, _fetch_update(row, home, Path(temporary), reader))
                            except (ValueError, OSError) as error:
                                _download_failed(row, home, error)
                        elif reliable and tree == skill.get('reviewed_tree_sha') and skill.get('last_update_choice') == 'keep':
                            row['status'] = '这一版已看过'
                _apply_watch(row, skill, home)
            except Exception as error:
                row.update(status='没查清楚', error=str(error), has_update=False)
                row.update(failure_id or diagnostics.failure(home, 'backend', '检查技能更新', error))
            publish(row)
        with lock:
            result['api_calls'] += reader.api_calls
            result['current'].remove('飞书工具' if group == 'lark' else group)
    try:
        if 'skip' in result['_groups']:
            scan_group('skip', result['_groups']['skip'])
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda item: scan_group(*item), ((g, items) for g, items in result['_groups'].items() if g != 'skip')))
    except Exception as error:
        captured = diagnostics.failure(home, 'backend', '检查技能更新', error)
        with lock:
            result.update(error='更新检查没有完成，请重新检查。', **captured)
    finally:
        with lock:
            result['running'] = False
            result['current'] = []
    return result


def _skill_bytes(path):
    file = Path(path) / 'SKILL.md'
    return file.read_bytes() if file.is_file() else None


def _apply_watch(row, skill, home):
    mode = skill.get('update_watch') or 'all'
    if mode == 'all' or row.get('error'):
        return
    if mode == 'off':
        row['has_update'] = False
        row['status'] = '不提醒'
        return
    if mode != 'description' or not row.get('has_update') or not row.get('_upstream_path'):
        return
    local = home / '.skill-pilot/store' / row['name']
    if _skill_bytes(local) == _skill_bytes(row['_upstream_path']):
        row['has_update'] = False
        row['status'] = '说明没变'


WATCH_MODES = {'all': '照常提醒', 'description': '只看说明有没有变', 'off': '先不提醒'}


def set_watch(name, mode, expected=None, home=None, confirmed=False):
    if not confirmed:
        raise ValueError('请先确认这个技能以后怎么提醒更新。')
    if mode not in WATCH_MODES:
        raise ValueError('请选择照常提醒、只看说明，或先不提醒。')
    home, registry, agents = operations.load(home)
    if not isinstance(name, str) or name not in registry['skills']:
        raise ValueError('技能库里没有这个技能，请刷新后再选。')
    def mutate(current, checked):
        skill = current['skills'][name]
        if mode == 'all':
            skill.pop('update_watch', None)
        else:
            skill['update_watch'] = mode
        return [name], [], {'update_watch': mode}
    return operations._run(home, registry, agents, expected or operations.revision(home, agents),
                           f'「{name}」的更新提醒改为{WATCH_MODES[mode]}', mutate)


def public(review):
    result = {k: ([{key: value for key, value in row.copy().items() if not key.startswith('_') and key != 'package'}
                 for row in list(v)] if k == 'skills' else list(v) if isinstance(v, list) else v)
            for k, v in review.copy().items() if not k.startswith('_') and k not in {'temporary', 'home'}}
    if 'home' not in review:
        return result
    registry = operations.load(review['home'])[1]['skills']
    result['skills'] = [row for row in result['skills'] if row['name'] in registry]
    result['errors'] = [row for row in result['errors'] if row['name'] in registry]
    groups = {key: [n for n, _, _ in items if n in registry] for key, items in review['_groups'].items()}
    result.update(total=sum(map(len, groups.values())), done=len(result['skills']),
                  update_count=sum(bool(row['has_update']) for row in result['skills']),
                  latest_count=sum(row['status'] == '已是最新' for row in result['skills']),
                  repositories=sum(bool(names) and key not in {'skip', 'lark', 'team'} for key, names in groups.items()))
    result['remaining'] = result['total'] - result['done']
    result['unchecked'] = _unchecked(registry, projects.assigned_map(Path(review['home'])))
    return result


def selected_row(review, name):
    if name not in operations.load(review['home'])[1]['skills']:
        raise ValueError('这个技能已经删除，请刷新后重新检查。')
    row = next((r for r in review['skills'] if r['name'] == name and r['has_update']), None)
    if row is None:
        raise ValueError('这个技能没有可更新的已核对版本，请重新检查。')
    return row


def explain(review, name):
    row = selected_row(review, name)
    if not row.get('_upstream_path'):
        raise ValueError('请先下载技能内容。')
    return {'explanation': research.explain({'upstream': row['comparison'],
                                            'your_changes': row['your_changes']['comparison'],
                                            'scripts': row['script_files']})}


def calibrate(review, name):
    row, home = selected_row(review, name), Path(review['home'])
    if not row.get('_upstream_path'):
        raise ValueError('请先下载技能内容。')
    if skill_state(home, name, operations.load(home)[1]['skills'][name]) != row['_state']:
        raise ValueError('这个技能的内容或分配已经变了，请重新检查更新。')
    if row.get('baseline_uncertain'):
        found = Reader(tempfile.mkdtemp(prefix='calibration-', dir=review['temporary']),
                       time.monotonic() + 300, seed_paths=_seed_paths(home, [name])).inspect(
            row['source'], home / '.skill-pilot/store' / name)
        if found['tree_sha'] != row['tree_sha']:
            raise ValueError('上游又有新变化，请重新检查后再选择。')
        row.update(found, baseline_uncertain=False, **comparison(found['_base_path'], found['_upstream_path']))
        row['your_changes'] = comparison(row['_base_path'], home / '.skill-pilot/store' / name)
    return row['your_changes']


def prepare_merge(review, name):
    calibrate(review, name)
    row, home = selected_row(review, name), Path(review['home'])
    material, preserved = {}, {}
    for label, path in [('base', row['_base_path']), ('local', home / '.skill-pilot/store' / name),
                        ('upstream', row['_upstream_path'])]:
        material[label] = []
        for filename, (data, mode) in files(Path(path)).items():
            try:
                if mode == 0o120000:
                    raise UnicodeError()
                content = data.decode()
                material[label].append({'path': filename, 'content': content, 'executable': bool(mode & 0o111)})
            except UnicodeError:
                versions = [files(Path(p)).get(filename) for p in (row['_base_path'], home / '.skill-pilot/store' / name, row['_upstream_path'])]
                if not versions[0] == versions[1] == versions[2]:
                    raise ValueError('这次包含非文本文件或特殊入口的变化，请选择保留我的或用上游的。')
                preserved[filename] = (data, mode)
    merged = research.merge(material)
    root = Path(review['temporary']) / ('merged-' + name)
    if root.exists():
        rmtree(root)
    root.mkdir()
    seen = set()
    for item in merged['files']:
        path = Path(item['path'])
        if path.is_absolute() or '..' in path.parts or not path.parts or any(p in SKIP_CONTENT for p in path.parts) or str(path) in seen:
            raise ValueError('合并结果包含不安全或重复的位置，文件没有改动。')
        seen.add(str(path)); destination = root / path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(item['content']); destination.chmod(0o755 if item['executable'] else 0o644)
    links = []
    for filename, (data, mode) in preserved.items():
        path = root / filename
        if filename in seen:
            raise ValueError('合并结果改变了非文本文件，文件没有改动。')
        path.parent.mkdir(parents=True, exist_ok=True)
        if mode == 0o120000:
            links.append((path, data.decode()))
        else:
            path.write_bytes(data); path.chmod(0o755 if mode & 0o111 else 0o644)
    create_links(links)
    normalization.apply(root)
    _validate_name(root, home / '.skill-pilot/store' / name)
    row['_merge'] = {'path': str(root), 'tree_sha': git_tree(root), 'explanation': merged['explanation']}
    return {'name': name, 'explanation': merged['explanation'], **comparison(home / '.skill-pilot/store' / name, root),
            'merge_id': hashlib.sha256((review['id'] + name + row['_merge']['tree_sha']).encode()).hexdigest()}


def _validate_name(incoming, local):
    from .sources.github import safe_skill
    safe_skill(incoming)
    if not (incoming / 'SKILL.md').is_file() or metadata((incoming / 'SKILL.md').read_text()).get('name') != metadata((local / 'SKILL.md').read_text()).get('name'):
        raise ValueError('新版技能的名称与本机不同，请先核对。')


def apply(review, names, choices=None, confirmed=False, merge_ids=None, confirm_lark=False, progress=None, reviewed=None):
    if not confirmed:
        raise ValueError('请先核对选中的更新，再确认执行。')
    home, registry, _ = operations.load(review['home'])
    # Check before any preparation or CLI subprocess can write.
    guard(home / '.skill-pilot', home)
    names = sorted(set(names) & registry['skills'].keys()); choices, merge_ids = choices or {}, merge_ids or {}
    if not names:
        raise ValueError('请先勾选要更新的技能。')
    by_name = {row['name']: row for row in review['skills']}
    lark_names = {name for name in names if by_name.get(name, {}).get('source', {}).get('kind') == 'lark'}
    if lark_names:
        all_lark = {n for n, _, _ in review['_groups']['lark'] if n in registry['skills']}
        if lark_names != all_lark or not confirm_lark:
            raise ValueError('飞书技能需要一起更新，并单独确认同时升级 lark-cli。')
    # Each independent update keeps its own backup and undo record. A failed
    # group is restored by _run before the next group starts.
    groups = [[name] for name in names if name not in lark_names]
    if lark_names:
        groups.append(sorted(lark_names))
    completed, failed, updated, unchanged, normalization_results = [], [], [], [], {}
    batch = uuid.uuid4().hex
    def _attach_completed(error):
        error.operations = completed
        error.updated = updated
        error.new_session_agents = [a for item in completed for a in item.get('new_session_agents', [])]
        error.operation_new_session_agents = {
            item['id']: list(item.get('new_session_agents') or []) for item in completed if item.get('id')
        }
    for index, group in enumerate(groups):
        try:
            if group[0] in lark_names and any(
                    not by_name[name].get('_upstream_path') and not by_name[name].get('blocked_reason') for name in group):
                try:
                    packages = _prepare_lark(review, review['_groups']['lark'], time.monotonic() + REPOSITORY_TIMEOUT)
                except (ValueError, OSError, KeyError, TypeError) as error:
                    for name in group:
                        if not by_name[name].get('_upstream_path'):
                            failure = _download_failed(by_name[name], home, error)
                    raise failure from error
                for name in group:
                    row = by_name[name]
                    if not row.get('_upstream_path') and not row.get('blocked_reason'):
                        _describe_lark(row, home, packages[name])
                        if row['local_modified'] is not False:
                            row['needs_review'] = True
            for name in group:
                row = selected_row(review, name)
                if row.get('blocked_reason'):
                    raise ValueError(name + '：' + row['blocked_reason'])
                if row.get('download_error') and not row.get('_upstream_path'):
                    row = prepare_download(review, name)
                if not row['has_update']:
                    unchanged.append(name)
                    break
                if row.get('needs_review') and (reviewed or {}).get(name) != row.get('normalized_tree_sha', row['tree_sha']):
                    raise UpdateStageError('review', '请打开技能详情，核对已下载的内容后再更新。')
            else:
                result = _apply_group(review, group, choices, merge_ids, batch)
            if group[-1] in unchanged:
                continue
        except operations.RollbackError as error:
            _attach_completed(error)
            raise
        except (ValueError, OSError) as error:
            if len(names) == 1 and progress is None:
                raise
            stage = error.stage if isinstance(error, UpdateStageError) else 'install'
            reason = str(error) if isinstance(error, ValueError) else '这项更新的文件没能读写，请重新检查更新后再试。'
            captured = diagnostics.failure(review['home'], 'job', '更新技能', error) if stage == 'install' else {}
            for name in group:
                error_id = captured.get('error_id') or by_name.get(name, {}).get('error_id')
                failed.append({'name': name, 'stage': stage, 'error': reason,
                               **({'error_id': error_id} if error_id else {})})
                if name in by_name and stage == 'install':
                    by_name[name].update(update_error=reason, update_stage='install', status='安装失败', **captured)
        except Exception as error:
            unexecuted = [name for pending_group in groups[index:] for name in pending_group]
            if completed or unexecuted:
                _attach_completed(error)
                error.failed = failed + [{'name': name, 'error': '更新没能完成，请稍后重试。'} for name in unexecuted]
                error.remaining = [row['name'] for row in error.failed]
            raise
        else:
            completed.append({**result, 'skills': group})
            updated.extend(group)
            normalization_results.update(result['normalization'])
            if progress is not None:
                agents_for_op = list(result.get('new_session_agents') or [])
                progress['operations'].append(result['id'])
                progress['updated'].extend(group)
                progress['new_session'].extend(agents_for_op)
                progress['by_op'][result['id']] = agents_for_op
    new_session = profiles.new_session_agents(
        [a['id'] for item in completed for a in item.get('new_session_agents', [])],
        review['home'],
    )
    message = f'已更新 {len(updated)} 个技能' + (f'，{len(failed)} 个没更新，请查看原因。' if failed else '。')
    return {**(completed[0] if len(completed) == 1 else {}),
            'updated': updated, 'unchanged': unchanged, 'failed': failed, 'operations': completed, 'complete': not failed,
            'new_session_agents': new_session,
            'normalization': normalization_results, 'message': message}


def _apply_group(review, names, choices, merge_ids, batch):
    home, registry, agents = operations.load(review['home'])
    rows = [selected_row(review, name) for name in names]
    lark_rows = [r for r in rows if r['source']['kind'] == 'lark']
    content = []
    for row in rows:
        if row.get('blocked_reason'):
            raise ValueError(row['name'] + '：' + row['blocked_reason'])
        name = row['name']; choice = choices.get(name, 'upstream')
        if choice not in {'keep', 'upstream', 'merge'}:
            raise ValueError(name + '：你改过，请选择保留我的、用上游的或交给 Codex 合并。')
        row['_choice'] = choice
        if choice == 'keep': calibrate(review, name)
        try:
            if git_tree(Path(row['_upstream_path'])) != row.get('normalized_tree_sha', row['tree_sha']):
                raise ValueError('下载内容已经变了，请重新下载。')
        except (ValueError, OSError) as error:
            if row['source']['kind'] in {'github', 'team'}:
                row.pop('_upstream_path', None)
                raise _download_failed(row, home, error) from error
            raise
        incoming = Path(row['_upstream_path'])
        if choice == 'merge':
            merge = row.get('_merge')
            if not merge:
                raise ValueError('请先生成合并结果，核对后再确认更新。')
            actual_id = hashlib.sha256((review['id'] + name + merge['tree_sha']).encode()).hexdigest()
            if merge_ids.get(name) != actual_id or git_tree(Path(merge['path'])) != merge['tree_sha']:
                raise ValueError('合并结果还未确认或已经变了，请重新核对。')
            incoming = Path(merge['path'])
        if choice != 'keep':
            _validate_name(incoming, home / '.skill-pilot/store' / name)
            content.append(name)
    if lark_rows and not review.get('_prepared_lark_cli'):
        folder = Path(tempfile.mkdtemp(prefix='lark-cli-', dir=review['temporary']))
        try:
            package = lark.prepare_cli(home, review['lark']['latest_version'], folder)
            review['_prepared_lark_cli'] = str(package)
        except (OSError, ValueError, KeyError) as error:
            rmtree(folder, ignore_errors=True)
            captured = diagnostics.failure(home, 'backend', '准备飞书工具更新', error)
            reason = diagnostics.sanitize(str(error), home, 450) if isinstance(error, ValueError) else '飞书工具未准备完成，请重试。'
            # Skill files remain available. Retrying only prepares the missing CLI.
            for row in lark_rows:
                row.update(update_error=reason, update_stage='download', status='飞书工具准备失败', **captured)
            failure = UpdateStageError('download', reason)
            raise failure from error

    def mutate(current, checked):
        if lark_rows:
            lark.install_cli(home, review['lark']['latest_version'], checked, prepared=review['_prepared_lark_cli'])
        for row in rows:
            name = row['name']; skill = current['skills'][name]
            incoming = Path(row['_merge']['path']) if row['_choice'] == 'merge' else Path(row['_upstream_path'])
            if row['_choice'] != 'keep':
                destination = checked(home / '.skill-pilot/store' / name)
                rmtree(destination); copytree(incoming, destination, symlinks=True)
                skill['normalization'] = row.get('normalization', normalization.apply(destination))
            base = checked(home / '.skill-pilot/bases' / name)
            if base.exists():
                rmtree(base)
            base.parent.mkdir(parents=True, exist_ok=True)
            copytree(row['_upstream_path'], base, symlinks=True)
            normalization.apply(base)
            skill['base_digest'] = operations.content_digest(base)
            skill['base_tree_sha'] = row['tree_sha']
            skill['base_normalized_tree_sha'] = git_tree(base)
            skill['reviewed_tree_sha'] = row['tree_sha']
            skill['source'].update(tree_sha=row['tree_sha'])
            if row['source']['kind'] == 'github':
                skill['source'].update(repository=row['source']['repository'], commit=row['commit'], source_path=row['source']['path'])
            elif row['source']['kind'] == 'team':
                skill['source']['team'].update(version=row['version'], executable_paths=row['_team_executable_paths'])
            else:
                skill['source'].update(cli_version=review['lark']['latest_version'], digest=row['package']['digest'])
            skill['last_update_choice'] = row['_choice']
        reconcile_assignments(current, home, checked, names,
                              {name: list(current['skills'][name]['entries']) for name in names})
        return names, content, {'normalization': {n: current['skills'][n].get('normalization', {}) for n in names}}
    def current_registry():
        current = operations.load(home)[1]
        if any(row['name'] not in current['skills'] or
               skill_state(home, row['name'], current['skills'][row['name']]) != row['_state'] for row in rows):
            raise ValueError('这个技能的内容或分配已经变了，请刷新后重新检查更新。')
        return current
    result = operations._run(home, registry, agents, current_registry, f'核对并更新了 {len(names)} 个技能', mutate,
                             extra_paths=lark.CLI_PATHS if lark_rows else None, batch=batch)
    for row in rows:
        row.pop('update_error', None)
        row.pop('update_stage', None)
        row.pop('needs_review', None)
        row['_arrow'] = {'has_update': row.get('has_update'), 'status': row.get('status'),
                         'operation_id': result['id']}
        row.update(has_update=False, status='已保留我的' if row['_choice'] == 'keep' else '已更新')
    review['update_count'] = sum(r['has_update'] for r in review['skills'])
    return result


def restore_arrows(review, skills, operation_id):
    """只有撤销记下标记的那次更新时，才把「有新版」放回同一次检查结果。"""
    if not review:
        return
    wanted = set(skills or [])
    for row in review.get('skills', []):
        saved = row.get('_arrow')
        if row.get('name') in wanted and saved and saved.get('operation_id') == operation_id:
            row['has_update'] = saved['has_update']
            row['status'] = saved['status']
            row.pop('_arrow', None)
    review['update_count'] = sum(bool(row.get('has_update')) for row in review.get('skills', []))
