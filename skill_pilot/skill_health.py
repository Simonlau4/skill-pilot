"""Incremental, local-only session parsing and the numeric health protocol."""
import hashlib
import json
import os
import re
import secrets
import shlex
import stat
import unicodedata
from datetime import date, datetime, timedelta, timezone
from pathlib import Path, PureWindowsPath

from .platform_support import is_junction

MAX_SKILL_HEALTH_BODY = 256 * 1024
SKILL_HEALTH_RETENTION_DAYS = 90
SKILL_HEALTH_MAX_BYTES = 2 * 1024 * 1024
LOCAL_DAYS = 14
WINDOW = 8
SORTS = ('attention', 'rework', 'errors', 'drift', 'usage')
SIGNALS = ('abort', 'correction', 'thrash', 'patch')
COUNTS = ('invocations', 'error_invocations', 'script_errors', 'rework_invocations',
          *(signal + '_count' for signal in SIGNALS))
DRIFT = dict(drifted=False, skill_md_modified=False, scripts_modified=False,
             changed_file_count=0, added_lines=0, removed_lines=0)
NAME = r'[A-Za-z0-9][A-Za-z0-9_.-]*'
VERSION = r'(?:[0-9a-f]{40,64})?'
CORRECTION = re.compile(
    r'不对|不是这样|错了|搞错|重来|重新做|重新跑|别用|停一下|撤回|回退|还是不行|没生效|报错了|翻车|'
    r'\b(?:not right|not what i|wrong|undo|revert|redo|try again|still broken)\b', re.I)
FAILURE = re.compile(r'(?:Process|Command) exited with code\s+-?[1-9]\d*|"exit_code"\s*:\s*-?[1-9]\d*')
SKILL_PATH = re.compile(r'(?:^|/)(' + NAME + r')/SKILL\.md$')
PATH_ATTRIBUTION_VERSION = 1
DIRECTORY = re.compile(r'(?<![A-Za-z0-9_.-])(' + NAME + r')(?=/)')
WRITE_COMMAND = re.compile(r'>|\b(?:tee|cp|mv)\b')
EDIT_TOOLS = {'write', 'edit', 'multiedit', 'write_file', 'edit_file', 'apply_patch',
              'replace_file_content', 'multi_replace_file_content'}
READ_TOOLS = {'read_file', 'view_file', 'read', 'bash', 'run_command'}


def digest(value):
    return hashlib.sha256(value.encode('utf-8', errors='surrogatepass')).hexdigest()


def utc_time(value):
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError('时间须包含时区。')
    return parsed.astimezone(timezone.utc)


def bounds(today, days):
    return (today - timedelta(days=days - 1)).isoformat(), today.isoformat()


def health_query(days=7, sort='attention'):
    if isinstance(days, str) and re.fullmatch(r'[0-9]{1,3}', days):
        days = int(days)
    if type(days) is not int or not 1 <= days <= SKILL_HEALTH_RETENTION_DAYS:
        raise ValueError('统计天数须为 1 到 90 之间的整数。')
    if sort not in SORTS:
        raise ValueError('请选择支持的健康排行排序方式。')
    return days, sort


def query_params(query):
    if query.keys() - {'days', 'sort'} or any(len(v) != 1 for v in query.values()):
        raise ValueError('健康排行查询参数不正确。')
    return health_query(query.get('days', [7])[0], query.get('sort', ['attention'])[0])


def matches(pattern, value):
    return isinstance(value, str) and re.fullmatch(pattern, value) is not None


def keys(value, expected):
    return isinstance(value, dict) and value.keys() == set(expected)


def count(value):
    return type(value) is int and 0 <= value <= 100000


def valid_day(day):
    if not matches(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', day):
        return False
    try:
        date.fromisoformat(day)
        return True
    except ValueError:
        return False


def valid_counts(bucket):
    return (keys(bucket, COUNTS) and all(count(v) for v in bucket.values()) and
            max(bucket['error_invocations'], bucket['rework_invocations']) <= bucket['invocations'])


def valid_drift(drift):
    return keys(drift, DRIFT) and all(
        type(drift[k]) is bool if type(default) is bool else count(drift[k])
        for k, default in DRIFT.items())


def validate_report(payload, timestamp):
    """Validate every field before comparing records against the live catalog."""
    error = '技能健康上报格式不正确。'
    if (not keys(payload, ('schema_version', 'device_hash', 'generated_at', 'records')) or
            type(payload['schema_version']) is not int or payload['schema_version'] != 1 or
            not matches(r'[0-9a-f]{16}', payload['device_hash']) or
            not matches(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}'
                        r'(?:\.[0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-9]{2})', payload['generated_at']) or
            not isinstance(payload['records'], list)):
        raise ValueError(error)
    utc_time(payload['generated_at'])
    low, high = bounds(timestamp.date(), LOCAL_DAYS)
    seen = set()
    for record in payload['records']:
        if (not keys(record, ('card_key', 'skill_name', 'installed_version', 'drift', 'buckets')) or
                not matches(r'(?:team:[0-9a-f]{32}:' + NAME + r'|lark:' + NAME +
                            r'|github:[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+:[^\x00-\x1f\x7f]+)', record['card_key']) or
                record['card_key'] in seen or not matches(NAME, record['skill_name']) or
                not matches(VERSION, record['installed_version']) or not valid_drift(record['drift']) or
                not isinstance(record['buckets'], dict) or any(
                    not valid_day(day) or not low <= day <= high or not valid_counts(bucket)
                    for day, bucket in record['buckets'].items())):
            raise ValueError(error)
        seen.add(record['card_key'])
    return payload


def within(path, home):
    try:
        return path.resolve().is_relative_to(home)
    except (OSError, RuntimeError):
        return False


def session_files(home):
    roots = [('codex', home / '.codex/sessions', '*.jsonl'),
             ('claude', home / '.claude/projects', '*.jsonl')]
    for location in ('Library/Application Support', 'AppData/Roaming', '.config'):
        roots.append(('codex', home / location / 'CindyGlobal/codex-home/sessions', '*.jsonl'))
    for agent in ('antigravity-cli', 'antigravity'):
        roots.append(('agy', home / '.gemini' / agent / 'brain',
                      '*/.system_generated/logs/transcript.jsonl'))
    seen = set()
    for engine, root, pattern in roots:
        if not within(root, home):
            continue
        paths = root.glob(pattern) if engine == 'agy' else walk_sessions(root)
        for path in paths:
            try:
                if not within(path, home) or path.is_symlink() or not stat.S_ISREG(path.lstat().st_mode):
                    continue
                resolved = path.resolve()
                if resolved not in seen:
                    seen.add(resolved)
                    yield engine, path
            except OSError:
                continue


def walk_sessions(root):
    for base, dirs, names in os.walk(root):
        folder = Path(base)
        dirs[:] = [name for name in dirs if not (folder / name).is_symlink() and not is_junction(folder / name)]
        yield from (folder / name for name in names if name.endswith('.jsonl'))


def text(value):
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False).replace('\\\\', '\\')


def blocks(content):
    if isinstance(content, list):
        return [row for row in content if isinstance(row, dict)]
    return [{'type': 'text', 'text': content}] if isinstance(content, str) else []


def calls(value):
    return (item for item in value if isinstance(item, dict)) if isinstance(value, list) else ()


def log_events(engine, row):
    """Yield transient events. No message, tool ID, or argument is persisted verbatim."""
    kind = row.get('type')
    if engine == 'codex':
        p = row.get('payload')
        if not isinstance(p, dict):
            return
        ptype = p.get('type')
        if kind == 'event_msg' and ptype == 'turn_aborted':
            yield 'abort', None
        elif kind == 'event_msg' and ptype == 'turn_started':
            yield 'boundary', None
        elif kind == 'response_item':
            if ptype == 'message':
                if p.get('role') == 'assistant':
                    yield 'turn', p.get('id')
                    yield 'boundary', None
                elif p.get('role') == 'user':
                    yield 'user', blocks(p.get('content'))
            elif ptype in {'custom_tool_call', 'function_call'}:
                yield 'turn', None
                yield 'call', (p.get('name'), p.get('arguments', p.get('input')), p.get('call_id'))
            elif ptype in {'custom_tool_call_output', 'function_call_output'}:
                output = p.get('output')
                output_text = text(output)
                failed = (output_text.lstrip().startswith('Script failed') or bool(FAILURE.search(output_text)) or
                          any(text(b.get('text')).lstrip().startswith('Script failed') for b in blocks(output)))
                yield 'result', (failed, p.get('call_id'))
    elif engine == 'claude' and kind in {'assistant', 'user'}:
        msg = row.get('message')
        msg = msg if isinstance(msg, dict) else {}
        content = blocks(msg.get('content'))
        if kind == 'assistant':
            yield 'turn', msg.get('id') or row.get('uuid')
            for b in content:
                if b.get('type') == 'tool_use':
                    yield 'call', (b.get('name'), b.get('input'), b.get('id'))
        else:
            outcome = row.get('toolUseResult')
            if ((isinstance(outcome, dict) and outcome.get('interrupted') is True) or
                    any(text(b.get('text')).startswith('[Request interrupted by user') for b in content)):
                yield 'abort', None
            for b in content:
                if b.get('type') == 'tool_result':
                    yield 'result', (b.get('is_error') is True, b.get('tool_use_id'))
            if not any(b.get('type') == 'tool_result' for b in content):
                yield 'user', content
    elif engine == 'agy':
        if kind == 'PLANNER_RESPONSE':
            yield 'turn', row.get('id')
            for call in calls(row.get('tool_calls')):
                function = call.get('function', call)
                if isinstance(function, dict):
                    yield 'call', (function.get('name', function.get('tool_name')),
                                   function.get('arguments', function.get('parameters', function.get('args', function.get('input')))),
                                   call.get('id', call.get('tool_call_id')))
            yield 'boundary', None
        elif kind == 'USER_INPUT':
            yield 'user', blocks(row.get('content'))
        elif kind == 'GENERIC':
            output = text(row.get('content'))
            if output.lstrip().startswith('Encountered error in tool execution:') or FAILURE.search(output):
                yield 'result', (True, row.get('tool_call_id', row.get('call_id')))


def mark(window, bucket, signal):
    if signal not in window['signals']:
        if not window['signals']:
            bucket['rework_invocations'] += 1
        bucket[signal + '_count'] += 1
        window['signals'].append(signal)


def correction(content):
    message = '\n'.join(b['text'] for b in content if b.get('type') in {'text', 'input_text'}
                        and isinstance(b.get('text'), str)).strip()
    system_prefixes = ('<turn_aborted>', '<system', '[消息来源]', '# Maker Memory',
                       '[Request interrupted by user', '<environment_context>', '# AGENTS.md')
    if message.startswith(system_prefixes):
        return None
    wrapped = re.search(r'<USER_REQUEST>(.*?)</USER_REQUEST>', message, re.S)
    if wrapped:
        message = wrapped[1].strip()
    if message.startswith(system_prefixes):
        return None
    return len(message) <= 400 and bool(CORRECTION.search(message[:160])) if message else None


def session_cwd(row):
    payload = row.get('payload') if row.get('type') in {'session_meta', 'turn_context', 'event_msg'} else None
    for fields in (row, payload):
        if isinstance(fields, dict) and isinstance(fields.get('cwd'), str) and fields['cwd']:
            return fields['cwd']
    return None


def call_paths(args, cwd):
    if isinstance(args, str):
        args = {'command': args}
    if not isinstance(args, dict):
        return
    fields = {re.sub(r'[_-]', '', key.lower()): value for key, value in args.items()}
    cwd = next((fields[key] for key in ('workdir', 'workingdirectory', 'cwd')
                if isinstance(fields.get(key), str) and fields[key]), cwd)
    for key in ('path', 'paths', 'file', 'filepath', 'filename', 'absolutepath', 'targetfile'):
        values = fields.get(key)
        for value in values if isinstance(values, list) else [values]:
            if isinstance(value, str):
                yield value, cwd
    for key in ('cmd', 'command', 'commandline'):
        command = fields.get(key)
        if not isinstance(command, str):
            continue
        # Preserve shell-escaped spaces while accepting Windows path separators.
        command = re.sub(r"""\\(?![ 	"'])""", '/', command)
        parser = shlex.shlex(command, posix=True, punctuation_chars=True)
        parser.whitespace_split = True
        try:
            tokens = list(parser)
        except ValueError:
            continue
        start = True
        index = 0
        while index < len(tokens):
            token = tokens[index]
            if start and token == 'cd' and index + 1 < len(tokens):
                cwd = str(Path(cwd or '.') / tokens[index + 1])
                index += 2
                start = False
                continue
            if token in {'&&', '||', ';', '|'}:
                start = True
            else:
                yield token, cwd
                start = False
            index += 1


def managed_read(home, skill, raw, cwd):
    if not raw or '\0' in raw:
        return False
    raw = raw.replace('\\', '/')
    if os.name != 'nt' and PureWindowsPath(raw).drive:
        return False
    prefix, separator, remainder = raw.partition('/')
    if prefix in {'~', '$HOME', '${HOME}', '$env:USERPROFILE'} and separator:
        path = home / remainder
    elif '$' in raw:
        return False
    else:
        path = Path(raw)
    if not path.is_absolute():
        directory = Path(cwd.replace('\\', '/')) if cwd else home
        if os.name != 'nt' and cwd and PureWindowsPath(cwd).drive:
            return False
        path = home / directory / path
    # Check the lexical boundary before resolving any links, then check the actual target.
    if not Path(os.path.abspath(path)).is_relative_to(home):
        return False
    try:
        resolved = path.resolve()
        if not resolved.is_relative_to(home):
            return False
        managed = (home / '.skill-pilot/store' / skill).resolve()
        return resolved.parent == managed
    except (OSError, RuntimeError, ValueError):
        return False


def attribute(cursor, engine, row, day, skills, home, cwd):
    active = cursor['active_window']
    for event, value in log_events(engine, row):
        if event == 'turn':
            identity = digest(value) if isinstance(value, str) else ''
            if cursor['open_turn'] and cursor['turn_id'] == identity:
                continue
            cursor.update(open_turn=True, turn_id=identity, round=cursor['round'] + 1)
            for skill in list(active):
                if cursor['round'] - active[skill]['round'] >= WINDOW:
                    del active[skill]
            cursor['pending'] = {k: v for k, v in cursor['pending'].items()
                                 if cursor['round'] - v[0] < WINDOW}
            continue
        if event == 'boundary':
            cursor['open_turn'] = False
            continue
        if event == 'call':
            name, args, call_id = value
            if not isinstance(name, str):
                continue
            name = name.lower()
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except (ValueError, RecursionError):
                    pass
            if name in EDIT_TOOLS:
                if isinstance(args, dict):
                    args = {k: v for k, v in args.items() if k.lower() in
                            {'path', 'file_path', 'filename', 'targetfile', 'target_file', 'file', 'patch'}}
                if isinstance(args, str) and name == 'apply_patch':
                    args = '\n'.join(re.findall(r'^\*\*\* (?:Add|Delete|Update) File: (.+)$', args, re.M))
            argument = re.sub(r'/+', '/', text(args).replace('\\', '/'))
            targets = list(dict.fromkeys(skills[n] for n in DIRECTORY.findall(argument) if n in skills))
            invoked = set()
            rejected = set()
            if name == 'skill' and isinstance(args, dict) and isinstance(args.get('skill'), str):
                invoked.update([skills[args['skill']]] if args['skill'] in skills else [])
            elif (name in READ_TOOLS or name.startswith(('exec', 'shell'))) and not WRITE_COMMAND.search(argument):
                for raw, workdir in call_paths(args, cwd):
                    match = SKILL_PATH.search(raw.replace('\\', '/'))
                    if not match or match[1] not in skills:
                        continue
                    skill = skills[match[1]]
                    (invoked if managed_read(home, match[1], raw, workdir) else rejected).add(skill)
            targets = [skill for skill in targets if skill not in rejected or skill in invoked]
            if isinstance(call_id, str) and (targets or rejected):
                cursor['pending'][digest(call_id)] = [cursor['round'], targets or None]
            for skill in sorted(invoked):
                previous = active.get(skill)
                if previous and previous['round'] == cursor['round']:
                    continue
                if previous:
                    previous['reread'] = True
                    if previous['errors']:
                        mark(previous, cursor['buckets'][skill][previous['day']], 'thrash')
                bucket = cursor['buckets'].setdefault(skill, {}).setdefault(day, dict.fromkeys(COUNTS, 0))
                bucket['invocations'] += 1
                active[skill] = {'round': cursor['round'], 'day': day, 'errors': 0, 'signals': [],
                                 'reread': bool(previous), 'awaiting_user': True}
            if name not in EDIT_TOOLS:
                continue
            selected = [n for n in targets if n in active]
            signal = 'patch'
        elif event == 'result':
            failed, call_id = value
            targets = cursor['pending'].pop(digest(call_id), [0, []])[1] if isinstance(call_id, str) else []
            if engine == 'codex':
                cursor['open_turn'] = False
            if not failed or targets is None:
                continue
            latest = max((w['round'] for w in active.values()), default=0)
            selected = targets[:1] if targets else [n for n, w in active.items() if w['round'] == latest]
            signal = 'error'
        elif event == 'user':
            cursor['open_turn'] = False
            corrected = correction(value)
            if corrected is None:
                continue
            selected = [n for n, w in active.items() if w.pop('awaiting_user', False) and corrected]
            signal = 'correction'
        else:
            cursor['open_turn'] = False
            selected = list(active)
            signal = 'abort'
        for skill in selected:
            if skill not in active:
                continue
            window = active[skill]
            bucket = cursor['buckets'][skill][window['day']]
            if signal == 'error':
                bucket['error_invocations'] += window['errors'] == 0
                bucket['script_errors'] += 1
                window['errors'] += 1
                if window['errors'] >= 2 or window['reread']:
                    mark(window, bucket, 'thrash')
            else:
                mark(window, bucket, signal)


def scan_file(path, engine, previous, info, skills, today, home):
    fallback = datetime.fromtimestamp(info.st_mtime, timezone.utc)
    low, high = bounds(today, LOCAL_DAYS)
    stable = all(previous.get(k) == v for k, v in
                 (('mtime_ns', info.st_mtime_ns), ('size', info.st_size), ('inode', info.st_ino),
                  ('ctime_ns', info.st_ctime_ns)))
    if stable and previous.get('pruned_on') == high:
        return previous
    with path.open('rb') as stream:
        first = stream.readline()
        signature = hashlib.sha256(first).hexdigest()
        offset = previous.get('offset', 0)
        stream.seek(max(0, offset - 512))
        tail = hashlib.sha256(stream.read(min(512, offset))).hexdigest()
        unchanged_prefix = (previous.get('first') == signature and previous.get('tail') == tail and
                            info.st_ino == previous.get('inode') and
                            (stable or info.st_size > previous.get('size', 0)))
        if unchanged_prefix:
            cursor = previous
        else:
            offset = 0
            cursor = {'buckets': {}, 'active_window': {}, 'pending': {}, 'round': 0,
                      'turn_id': '', 'open_turn': False}
        cwd = None
        if 'cwd_offset' in cursor:
            stream.seek(cursor['cwd_offset'])
            try:
                cwd = session_cwd(json.loads(stream.readline()))
            except (ValueError, UnicodeError, RecursionError, AttributeError):
                pass
        stream.seek(offset)
        for line in stream:
            if not line.endswith(b'\n'):
                break
            line_offset = offset
            offset += len(line)
            try:
                row = json.loads(line)
                if not isinstance(row, dict):
                    continue
            except (ValueError, UnicodeError, RecursionError):
                continue
            if directory := session_cwd(row):
                cwd = directory
                cursor['cwd_offset'] = line_offset
            stamp = row.get('timestamp', row.get('time', row.get('created_at')))
            try:
                if isinstance(stamp, str):
                    event_time = utc_time(stamp)
                elif type(stamp) in (int, float):
                    event_time = datetime.fromtimestamp(stamp / 1000 if stamp >= 10**12 else stamp, timezone.utc)
                else:
                    event_time = fallback
            except (ValueError, OSError, OverflowError):
                event_time = fallback
            day = event_time.date().isoformat()
            if low <= day <= high:
                attribute(cursor, engine, row, day, skills, home, cwd)
        stream.seek(max(0, offset - 512))
        cursor.update(mtime_ns=info.st_mtime_ns, ctime_ns=info.st_ctime_ns, inode=info.st_ino,
                      device=info.st_dev, size=info.st_size, offset=offset, first=signature, pruned_on=high,
                      tail=hashlib.sha256(stream.read(min(512, offset))).hexdigest())
    for skill, days in list(cursor['buckets'].items()):
        kept = {day: counts for day, counts in days.items() if low <= day <= high}
        if kept and skill in skills.values():
            cursor['buckets'][skill] = kept
        else:
            del cursor['buckets'][skill]
        if cursor['active_window'].get(skill, {}).get('day') not in kept or skill not in skills.values():
            cursor['active_window'].pop(skill, None)
    return cursor


def state(home):
    home = Path(home).resolve()
    path = home / '.skill-pilot/skill-health.json'
    if within(path, home):
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
            if data.get('version') == 1 and matches(r'[0-9a-f]{64}', data.get('device_salt')):
                return data
        except (OSError, ValueError, AttributeError, RecursionError):
            pass
    return {'version': 1, 'device_salt': secrets.token_hex(32), 'files': {}, 'sync': {}}


def save(home, data):
    from . import labels, store
    if store.write_allowed(home):
        labels.atomic_write(home, 'skill-health.json', json.dumps(data, ensure_ascii=True) + '\n', 0o600)


def scan(home, names, data, timestamp):
    home = Path(home).resolve()
    skills = {name: digest(name) for name in names}
    managed = digest('\0'.join(sorted(skills)))
    old_managed = data.get('managed')
    old_files = data['files'] if data.get('paths_version') == PATH_ATTRIBUTION_VERSION else {}
    prior_locations = {(cursor.get('device'), cursor['inode']): key for key, cursor in old_files.items()
                       if cursor.get('inode')}
    cutoff = timestamp.timestamp() - LOCAL_DAYS * 86400
    files, totals, visited = {}, {}, set()
    for engine, path in session_files(home):
        key = digest(path.relative_to(home).as_posix())
        try:
            info = path.stat()
            prior = prior_locations.get((info.st_dev, info.st_ino), key)
            visited.update((key, prior))
            if info.st_mtime < cutoff:
                continue
            previous = old_files.get(key, old_files.get(prior, {}))
            if previous.get('managed', old_managed) != managed:
                previous = {}
            cursor = scan_file(path, engine, previous, info, skills, timestamp.date(), home)
            cursor['managed'] = managed
        except (OSError, ValueError, KeyError, TypeError):
            continue
        files[key] = cursor
    # Rotated or compressed logs stop being scan candidates. Keep their already counted days.
    low, high = bounds(timestamp.date(), LOCAL_DAYS)
    skill_ids = set(skills.values())
    for key, cursor in old_files.items():
        if key in visited or cursor.get('mtime_ns', 0) < cutoff * 10**9:
            continue
        if cursor.get('managed', old_managed) != managed:
            # A restored file must be rescanned even if the registry later returns to its old set.
            cursor['managed'] = None
        cursor['buckets'] = {skill: {day: bucket for day, bucket in days.items() if low <= day <= high}
                             for skill, days in cursor['buckets'].items() if skill in skill_ids}
        cursor['active_window'] = {skill: window for skill, window in cursor['active_window'].items()
                                   if cursor['buckets'].get(skill, {}).get(window['day'])}
        files[key] = cursor
    for cursor in files.values():
        for skill, days in cursor['buckets'].items():
            for day, counts in days.items():
                if not low <= day <= high:
                    continue
                bucket = totals.setdefault(skill, {}).setdefault(day, dict.fromkeys(COUNTS, 0))
                for field in COUNTS:
                    bucket[field] = min(100000, bucket[field] + counts[field])
    data.update(files=files, managed=managed, paths_version=PATH_ATTRIBUTION_VERSION)
    return totals


def local_drift(home, name, source, origin, mine, version_for):
    from . import normalization, updates
    home = Path(home).resolve()
    current = home / '.skill-pilot/store' / name
    base = home / '.skill-pilot/bases' / name
    drift, version = dict(DRIFT), ''
    try:
        if not all(within(p, home) and p.is_dir() and not p.is_symlink() and not is_junction(p)
                   for p in (current, base)):
            return drift, version
        for root in (current, base):
            for folder, dirs, filenames in os.walk(root):
                for filename in (*dirs, *filenames):
                    path = Path(folder) / filename
                    if is_junction(path) or (not path.is_symlink() and
                            not (stat.S_ISREG(path.lstat().st_mode) or path.is_dir())):
                        return drift, version
        if normalization.tree(current) != normalization.tree(base):
            cmp = updates.comparison(base, current)
            drift.update(drifted=True, skill_md_modified='SKILL.md' in cmp['changed_files'],
                         scripts_modified=bool(cmp['script_files']), changed_file_count=min(100000, cmp['file_count']),
                         added_lines=min(100000, cmp['added_lines']), removed_lines=min(100000, cmp['removed_lines']))
        if source['kind'] == 'files' or source.get('version'):
            version = version_for(current)
            installed = origin.get('version') if origin['kind'] == 'team' else None
            if mine and version:
                if version == source['version']:
                    drift = dict(DRIFT)
                else:
                    drift['drifted'] = True
            elif installed and version and version not in {installed, source['version']}:
                drift['drifted'] = True
        elif origin['kind'] == 'github':
            version = origin.get('commit', '')
    except (OSError, ValueError):
        pass
    return drift, version if matches(VERSION, version) else ''


def ranking(cards, reports, timestamp, days, sort, pending):
    """Join anonymous counts to current catalog metadata for display."""
    today = timestamp.date()
    low, high = bounds(today, days)
    previous_low = max(bounds(today, SKILL_HEALTH_RETENTION_DAYS)[0], bounds(today, days * 2)[0])
    items = []
    for card in cards:
        row = card['listings'][0]
        totals = dict.fromkeys(COUNTS, 0)
        active, drifted, md, scripts = set(), set(), set(), set()
        previous = changed_lines = max_files = 0
        draft = False
        for member, author, record in reports.get(digest(card['key']), ()):
            for day, bucket in record['buckets'].items():
                if low <= day <= high:
                    for field in COUNTS:
                        totals[field] += bucket[field]
                    if bucket['invocations']:
                        active.add(member)
                elif previous_low <= day < low:
                    previous += bucket['invocations']
            drift = record['drift']
            if not drift['drifted']:
                continue
            if author:
                draft = True
                continue
            drifted.add(member)
            if drift['skill_md_modified']:
                md.add(member)
            if drift['scripts_modified']:
                scripts.add(member)
            changed_lines += drift['added_lines'] + drift['removed_lines']
            max_files = max(max_files, drift['changed_file_count'])
        n = totals['invocations']
        items.append(dict(card_key=card['key'], name=row['name'],
                          title=next((r['title'] for r in card['listings'] if r.get('title')), row['name']),
                          author_name=row['member']['name'], kind=row['source']['kind'],
                          installs=card.get('installs', 0), pending_suggestions_count=pending.get(card['key'], 0),
                          active_members=len(active), invocations=n, prev_invocations=previous,
                          invocation_delta=n - previous, error_invocations=totals['error_invocations'],
                          script_errors=totals['script_errors'], rework_invocations=totals['rework_invocations'],
                          error_rate=totals['error_invocations'] / n if n else 0,
                          rework_rate=totals['rework_invocations'] / n if n else 0,
                          rework_breakdown={signal: totals[signal + '_count'] for signal in SIGNALS},
                          drifted_members=len(drifted), author_unpushed_draft=draft,
                          drift_summary=dict(skill_md_members=len(md), scripts_members=len(scripts),
                                             max_changed_files=max_files, total_changed_lines=changed_lines)))
    order = {
        'attention': lambda r: (3 * r['rework_invocations'] + 2 * r['error_invocations'] + 4 * r['drifted_members'],
                                r['rework_rate'], r['error_rate'], r['invocations']),
        'rework': lambda r: (r['rework_rate'], r['rework_invocations']),
        'errors': lambda r: (r['error_rate'], r['error_invocations']),
        'drift': lambda r: (r['drifted_members'], r['drift_summary']['total_changed_lines']),
        'usage': lambda r: (r['invocations'], r['invocation_delta']),
    }
    items.sort(key=lambda r: r['card_key'])
    items.sort(key=order[sort], reverse=True)
    for item in items:
        item['error_rate'] = round(item['error_rate'], 4)
        item['rework_rate'] = round(item['rework_rate'], 4)
    return {'generated_at': timestamp.isoformat(), 'window_days': days, 'items': items,
            'summary': dict(tracked_cards=len(items), active_cards=sum(r['invocations'] > 0 for r in items),
                            total_invocations=sum(r['invocations'] for r in items),
                            rework_cards=sum(r['rework_invocations'] > 0 for r in items),
                            drifted_cards=sum(r['drifted_members'] > 0 for r in items))}


def print_ranking(report, as_json):
    if as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return
    if report.get('message'):
        print(report['message'])
    print(f'近 {report["window_days"]} 天技能健康排行')
    if not report['items']:
        print('还没有可统计的团队技能。')
        return
    rows = [('技能', '调用', '环比', '返工率', '报错率', '私改人数')]
    rows += [(r['title'], str(r['invocations']), f'{r["invocation_delta"]:+d}',
              f'{r["rework_rate"]:.1%}', f'{r["error_rate"]:.1%}', str(r['drifted_members']))
             for r in report['items']]

    def width(value):
        return sum(2 if unicodedata.east_asian_width(c) in 'FW' else not unicodedata.combining(c) for c in value)

    widths = [max(map(width, column)) for column in zip(*rows)]
    for row in rows:
        print('  '.join((value + ' ' * (size - width(value)) if column == 0 else
                        ' ' * (size - width(value)) + value)
                       for column, (value, size) in enumerate(zip(row, widths))))
