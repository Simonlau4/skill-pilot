"""Dashboard backend for the authenticated team skill store."""
import base64
from .platform_support import copytree, fcntl, is_junction, rmtree
import copy
import fnmatch
import hashlib
import json
import os
import re
import secrets
import shutil
from datetime import datetime, timezone
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager, nullcontext
from http.client import HTTPException
from pathlib import Path, PurePosixPath

from . import projects
from . import blob_cache, blob_transport, cleanup, diagnostics, feedback, labels, normalization, operations, profiles, relations, sharing, skill_health as health, store, sync, tags, team_hub
from .scan import SKIP_CONTENT, metadata
from .sources import github, normalize
from .store import git_tree, guard

MAX_BODY = team_hub.MAX_BODY
TIMEOUT = 10
ACTIVITY_TIMEOUT = 3
HEALTH_SYNC_INTERVAL = 1800
HEALTH_ON_DEMAND_INTERVAL = 600
HEALTH_UNSUPPORTED_COOLDOWN = 3600
HEALTH_UNSUPPORTED = '分享站升级后可查看团队汇总。'
HEALTH_SYNC_WARNING = '本机技能健康数据未能同步，当前显示分享站已有的统计。请刷新重试。'
_FEEDBACK_RECEIPT_LOCK = threading.Lock()
FORMAT_ERROR = '分享站的技能格式不对，请联系管理员检查。'
PACKS_UNSUPPORTED = '分享站版本较旧，暂不能整理技能包，请联系管理员更新分享站。'
REPLACES_UNSUPPORTED = '分享站版本较旧，暂不支持标记替代旧技能，请联系管理员更新分享站。'
SUGGESTIONS_UNSUPPORTED = '分享站版本较旧，暂不支持提交改进建议，请联系管理员更新分享站。'
DOCS_UNSUPPORTED = '分享站版本较旧，暂不支持分享文档，请联系管理员更新分享站。'
DELIVERABLE_VERIFY_UNSUPPORTED = '分享站版本较旧，无法逐个核对成品文件，请联系管理员更新分享站。'
DISCUSSIONS_UNSUPPORTED = '分享站版本较旧，暂不支持讨论区，请联系管理员更新分享站。'
LOCAL_LABELS = {'mine': '我上架的', 'installed': '已装', 'update': '有新版', 'installable': '可以装',
                'lark': '要用飞书官方方式装', 'conflict': '本机有同名技能', 'blocked': '暂时装不了',
                'external': '由外部工具维护'}
SECRET_NAMES = ('.env', '.env.*', '*.pem', '*.key', '*.p12', 'id_rsa*', 'id_ed25519*',
                '.npmrc', '.pypirc', 'credentials*')
SECRET_CONTENT = re.compile(
    r'-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----|'
    r'(?:sk-|ghp_|github_pat_|AKIA|xoxb-)[A-Za-z0-9_-]{16,}|'
    r'(?:api[_-]?key|token|secret|password)[\"\']?\s*[:=]\s*[\"\']?[^\s\"\',;\x00-\x1f]{16,}', re.I)


class RequestError(ValueError):
    def __init__(self, status, message, body=None):
        super().__init__(message)
        self.status = status
        self.body = body or {}


def _settings(value):
    url, key = value.get('url'), value.get('key')
    if not isinstance(url, str) or not isinstance(key, str):
        raise ValueError('请填写分享站地址。')
    url, key = url.strip().rstrip('/'), key.strip()
    try:
        address = urllib.parse.urlsplit(url)
        port = address.port
        valid = (address.scheme in {'http', 'https'} and address.hostname and
                 address.username is None and address.password is None and
                 not any(char.isspace() or ord(char) < 32 for char in url) and
                 '?' not in url and '#' not in url and (port is None or port > 0))
    except ValueError:
        valid = False
    if not valid:
        raise ValueError('分享站地址只支持 http 或 https，不能带账号、密码或查询参数。')
    if key and not re.fullmatch(r'[A-Za-z0-9_-]+', key):
        raise ValueError('请粘贴管理员给你的完整口令。')
    return {'url': url, 'key': key}


def settings(home):
    path = Path(home) / '.skill-pilot/team.json'
    if not path.exists():
        return {}
    try:
        config = _settings(json.loads(path.read_text(encoding='utf-8')))
        if not config['key']:
            raise ValueError
        return config
    except (OSError, ValueError, AttributeError):
        raise ValueError('分享站设置没能读懂，请在设置里重新连接。') from None


def _redact(value, key):
    if not key:
        return value
    if isinstance(value, str):
        return value.replace(key, '[已隐藏]')
    if isinstance(value, list):
        return [_redact(item, key) for item in value]
    if isinstance(value, dict):
        return {_redact(k, key): _redact(v, key) for k, v in value.items()}
    return value


def _request(config, path, method='GET', data=None, *, headers=None, conditional=False):
    body = json.dumps(data, ensure_ascii=False).encode('utf-8') if data is not None else None
    limit = (team_hub.MAX_JOIN_BODY if path == '/api/join' else
             team_hub.MAX_ACTIVITY_BODY if path == '/api/activity' else
             team_hub.MAX_RATING_BODY if path == '/api/ratings' else
             team_hub.MAX_INSTALL_BODY if path == '/api/installs/me' else MAX_BODY)
    if path == '/api/skill-health/me':
        limit = health.MAX_SKILL_HEALTH_BODY
        body = json.dumps(data, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        if len(body) > limit:
            raise ValueError(f'技能健康上报超过 {limit // 1024} KB。')
    if path == '/api/packs/me':
        limit = team_hub.MAX_PACK_BODY
    suggestion_upload = path == '/api/suggestions' or (path.startswith('/api/suggestions/') and path.endswith('/merge'))
    if suggestion_upload:
        limit = team_hub.MAX_SUGGESTION_BODY
    if path.startswith('/api/docs/me/'):
        limit = team_hub.MAX_DOC_BODY
    if path == '/api/discussions':
        limit = team_hub.MAX_DISCUSSION_BODY
    if path in {'/api/feedback', '/api/feedback/with-attachments'}:
        has_attachments = isinstance(data, dict) and bool(data.get('attachments'))
        if has_attachments or path == '/api/feedback/with-attachments':
            text_only = {k: v for k, v in data.items() if k != 'attachments'}
            if len(json.dumps(text_only, ensure_ascii=False).encode('utf-8')) > feedback.MAX_BODY:
                raise ValueError('反馈文字内容超过 64 KB，请缩短后重试。')
            limit = feedback.MAX_UPLOAD_BODY
        else:
            limit = feedback.MAX_BODY
    if body is not None and len(body) > limit:
        raise ValueError('反馈内容及截图超过上传上限，请减少截图数量或缩小图片后重试。'
                         if path in {'/api/feedback', '/api/feedback/with-attachments'} and limit == feedback.MAX_UPLOAD_BODY else
                         '反馈内容超过 64 KB，请缩短后重试。' if path == '/api/feedback' else
                         '活跃上报内容超过 1024 字节。' if path == '/api/activity' else
                         '建议内容超过 1 MB，请减少文件数量。' if suggestion_upload else
                         '技能包内容超过 64 KB，请缩短后重试。' if path == '/api/packs/me' else
                         f'分享文档内容超过 {team_hub.MAX_DOC_BODY // 1024} KB，请精简正文或减少附件数量。' if path.startswith('/api/docs/me/') else
                         '上报内容超过 64 KB，请缩短后重试。' if path == '/api/installs/me' else
                         '上架内容超过 20 MB，请分批上架。' if limit == MAX_BODY else
                         '评价内容超过 64 KB。' if limit == team_hub.MAX_RATING_BODY else
                         '加入信息超过 4096 字节，请缩短后重试。')
    key = config.get('key', '')
    headers = {'Content-Type': 'application/json', team_hub.SKILL_FILE_HEADER: '1', **(headers or {})}
    if key:
        headers['Authorization'] = 'Bearer ' + key
    try:
        request = urllib.request.Request(config['url'] + path, data=body, method=method, headers=headers)
        request_timeout = (max(TIMEOUT, 30) if path in {'/api/feedback', '/api/feedback/with-attachments'} else
                           ACTIVITY_TIMEOUT if path == '/api/activity' else TIMEOUT)
        opened = (blob_transport.open_response(request, timeout=max(TIMEOUT, 60)) if conditional else
                  urllib.request.build_opener(labels.NoRedirect).open(request, timeout=request_timeout))
        with opened as response:
            raw = response.read(MAX_BODY + 1)
            tags = response.headers.get_all('ETag', []) if conditional else []
        if len(raw) > MAX_BODY:
            raise ValueError('分享站返回的内容超过 20 MB，请联系管理员检查。')
        def invalid_constant(value):
            raise ValueError
        try:
            result = json.loads(raw.decode('utf-8'), parse_constant=invalid_constant)
            if not isinstance(result, dict):
                raise ValueError
            result = _redact(result, key)
            return (result, tags) if conditional else result
        except (ValueError, UnicodeError, RecursionError):
            raise RequestError(502, FORMAT_ERROR) from None
    except urllib.error.HTTPError as error:
        status = error.code
        if conditional and status == 304:
            with error:
                return None, error.headers.get_all('ETag', [])
        try:
            # A batch can list more missing files than a single deliverable.
            limit = MAX_BODY if path == '/api/listings/me' else team_hub.MAX_MANIFEST_BODY
            payload = json.loads(error.read(limit).decode('utf-8'))
            detail = payload.get('error')
        except (ValueError, UnicodeError, AttributeError, HTTPException):
            payload, detail = {}, None
        finally:
            error.close()
        message = ('这个分享站需要管理员发的口令，请点「管理员给了口令？」填上。'
                   if path == '/api/join' and status == 403 else
                   '分享站没认出你（口令不对、已失效或已被移出），请到设置里重新连接。'
                   if status == 401 or (path == '/api/me' and status == 403) else
                   '分享站地址发生了跳转，请填写最终地址后重试。' if 300 <= status < 400 else
                   _redact(detail, key) if isinstance(detail, str) and detail else
                   '这个技能已经下架，请刷新商店。' if status == 404 else
                   '上架内容超过 20 MB，请分批上架。' if status == 413 else
                   '分享站暂时没能完成操作，请稍后重试。')
        raise RequestError(status, message, _redact(payload, key) if isinstance(payload, dict) else {}) from None
    except (OSError, HTTPException):
        raise ValueError('连不上分享站，请检查地址和网络，或请管理员确认分享站已开启。') from None


def _member(value):
    if (not isinstance(value, dict) or not isinstance(value.get('id'), str) or
            not re.fullmatch(r'[0-9a-f]{32}', value['id']) or
            not isinstance(value.get('name'), str) or not value['name'].strip()):
        raise RequestError(502, FORMAT_ERROR)
    return {key: value[key] for key in ('id', 'name')}


def _connection(home):
    config = settings(home)
    if not config:
        raise ValueError('请先在设置里填写分享站地址和自己的口令。')
    return config


def _connection_version(config):
    return hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()


def _me(config, capabilities=False):
    result = _request(config, '/api/me')
    if type(result.get('api')) is not int or result['api'] != 2:
        raise ValueError('分享站和你的 Skill Pilot 版本不匹配，请一起换成新版。')
    if result.get('service') != 'skill-pilot-team':
        raise ValueError('这个地址不是 Skill Pilot 分享站，请核对地址。')
    member = _member(result.get('member'))
    return ({'member': member, 'feedback_supported': result.get('feedback_supported') is True,
             'feedback_configured': result.get('feedback_configured') is True,
             'feedback_attachments_supported': result.get('feedback_attachments_supported') is True,
             'skill_file_upload': result.get('skill_file_upload') is True,
             'deliverable_file_manifest': result.get('deliverable_file_manifest') is True,
             'suggestions_supported': result.get('suggestions_supported') is True,
             'team_made_supported': result.get('team_made_supported') is True,
             'replaces_supported': result.get('replaces_supported') is True,
             'docs_supported': result.get('docs_supported') is True,
             'discussions_supported': result.get('discussions_supported') is True,
             'skill_health_supported': result.get('skill_health_supported') is True} if capabilities else member)


def status(home, config=None, strict=True):
    result = {'url': '', 'has_key': False, 'configured': False, 'member': None}
    try:
        config = settings(home) if config is None else config
        public_url = config.get('url', '').replace(config['key'], '[已隐藏]') if config else ''
        result.update(url=public_url, has_key=bool(config.get('key')), configured=bool(config))
        if config:
            info = _me(config, capabilities=True)
            result.update({k: info[k] for k in (
                'member', 'feedback_supported', 'feedback_configured', 'feedback_attachments_supported')})
    except (ValueError, OSError) as error:
        if strict:
            raise
        result['error'] = str(error) if isinstance(error, ValueError) else '没能读取团队商店，请稍后重试。'
        from .diagnostics import failure
        result.update(failure(home, 'backend', '连接分享站', error, result['error']))
    return result


def report_activity(home, config=None):
    """Send a lightweight authenticated dashboard-open ping when connected and writable."""
    if not store.write_allowed(home):
        return {'sent': False, 'reason': 'read_only'}
    if config is None:
        try:
            config = settings(home)
        except ValueError:
            return {'sent': False, 'reason': 'unconfigured'}
    if not config:
        return {'sent': False, 'reason': 'unconfigured'}
    try:
        result = _request(config, '/api/activity', 'POST', {})
    except RequestError as error:
        if error.status in {404, 405}:
            return {'sent': False, 'unsupported': True, 'reason': 'unsupported'}
        return {'sent': False, 'reason': 'error'}
    except (ValueError, OSError, HTTPException):
        return {'sent': False, 'reason': 'offline'}
    return {'sent': True, 'data': result}


def feedback_preview(home, error_id='', note='', attachments=None, *, prefer_running=False, pending_version=''):
    parsed = feedback.parse_attachments(attachments)
    report = diagnostics.bundle(home, error_id, note, prefer_running=prefer_running,
                                pending_version=pending_version)['report']
    if not error_id:
        report['errors'] = []  # A manual report must not silently include unrelated past failures.
    payload = feedback.envelope(report, attachments=parsed)
    if not error_id:
        import uuid
        payload.update(error_id=uuid.uuid4().hex, fingerprint='manual')
    public_attachments = [
        {'index': index, 'content_type': item['content_type'], 'label': item['label'],
         'size': item['size'], 'sha256': item['sha256'][:12]}
        for index, item in enumerate(parsed, 1)
    ]
    pending = report['environment'].get('pending_app_version', '')
    result = {
        'payload': payload, 'member': None, 'can_send': False, 'can_attach': False,
        'attach_reason': '', 'reason': '', 'submitted': False,
        'attachments': public_attachments,
        'attachment_limits': {
            'max_count': feedback.MAX_ATTACHMENTS,
            'max_bytes': feedback.MAX_ATTACHMENT_BYTES,
            'max_total_bytes': feedback.MAX_ATTACHMENTS_TOTAL_BYTES,
        },
        **({'pending_app_version': pending} if pending and pending != payload.get('app_version', '') else {}),
    }
    config = {}
    try:
        config = settings(home)
        if not store.write_allowed(home):
            result['reason'] = '只读模式不能发送反馈，请复制或导出诊断信息。'
            result['attach_reason'] = '只读模式暂不支持随反馈上传截图，请复制或导出纯文本诊断信息。'
        elif not config:
            result['reason'] = '尚未连接分享站，请复制或导出诊断信息。'
            result['attach_reason'] = '尚未连接团队分享站，暂不支持随反馈上传截图，可复制或导出纯文本诊断信息。'
        else:
            info = _me(config, capabilities=True)
            result['member'] = info['member']
            if not info['feedback_supported']:
                result['reason'] = '分享站版本较旧，暂不支持反馈，请联系管理员更新。'
                result['attach_reason'] = '当前分享站版本较旧，暂不支持随反馈上传截图，请联系管理员更新，或复制、导出纯文本诊断信息。'
            elif not info['feedback_configured']:
                result['reason'] = '管理员尚未启用飞书反馈接收，请复制或导出诊断信息。'
                result['attach_reason'] = '管理员尚未启用飞书反馈接收，暂不支持随反馈上传截图，可复制或导出纯文本诊断信息。'
            elif payload['action'] == '连接分享站':
                result['reason'] = '这次是分享站连接失败，请复制或导出诊断信息发给维护者。'
                result['attach_reason'] = '分享站连接失败时无法随反馈上传截图，可复制或导出纯文本诊断信息发给维护者。'
            elif not info['feedback_attachments_supported']:
                result['attach_reason'] = '当前分享站版本较旧，暂不支持随反馈上传截图；可直接发送纯文本反馈，或复制、导出诊断信息。'
                if parsed:
                    result['reason'] = '当前分享站版本较旧，暂不支持上传截图。请移除截图后发送纯文本反馈，或复制、导出诊断信息。'
                else:
                    result['can_send'] = True
            else:
                result['can_send'] = True
                result['can_attach'] = True
    except (ValueError, OSError):
        result['reason'] = '连不上分享站，请复制或导出诊断信息发给维护者。'
        result['attach_reason'] = '当前无法连接分享站，暂不支持随反馈上传截图，可复制或导出纯文本诊断信息发给维护者。'
    version = _connection_version(config)
    saved = diagnostics.read_json(Path(home) / '.skill-pilot/feedback.json').get('submitted', [])
    result['submitted'] = version + ':' + payload['error_id'] in saved
    if result['submitted']:
        result.update(can_send=False, can_attach=False, reason='这条反馈已提交。', attach_reason='')
    payload.update(status='待排查', reporter=(result['member'] or {}).get('name', '未连接'))
    result['_connection'] = version
    result['_attachments'] = parsed
    return result


def submit_feedback(home, prepared):
    if not store.write_allowed(home):
        raise ValueError('只读模式不能发送反馈，请复制或导出诊断信息。')
    if not prepared.get('can_send'):
        raise ValueError('当前不能发送反馈，请重新打开反馈窗口。')
    config = _connection(home)
    info = _me(config, capabilities=True)
    if (_connection_version(config) != prepared['_connection'] or info['member'] != prepared['member'] or
            not info['feedback_supported'] or not info['feedback_configured']):
        raise ValueError('分享站连接或署名已改变，请重新打开反馈窗口核对。')
    attachments = prepared.get('_attachments') or []
    if attachments and not info['feedback_attachments_supported']:
        raise ValueError('当前分享站暂不支持上传截图，请移除截图后重新打开反馈窗口核对。')
    body = prepared['payload']
    if attachments:
        body = {
            **prepared['payload'],
            'attachments': [
                {'content_type': item['content_type'],
                 'data': base64.b64encode(item['data']).decode('ascii')}
                for item in attachments
            ],
        }
    try:
        route = '/api/feedback/with-attachments' if attachments else '/api/feedback'
        result = _request(config, route, 'POST', body)
    except RequestError as error:
        if attachments and error.status == 404:
            raise ValueError('当前分享站版本较旧，暂不支持随反馈上传截图，本次未提交。请移除截图后重发，或复制、导出诊断信息。') from None
        raise ValueError(diagnostics.sanitize(str(error), home, 400)) from None
    except (ValueError, OSError) as error:
        raise ValueError(diagnostics.sanitize(str(error), home, 400)) from None
    if result.get('submitted') is not True:
        raise ValueError('分享站没有确认提交成功，请复制或导出诊断信息。')
    attachments_evicted = False
    if attachments:
        expected_ids = [item['sha256'] for item in attachments]
        returned = result.get('attachments')
        actual_ids = ([item.get('id') for item in returned if isinstance(item, dict)]
                      if isinstance(returned, list) else [])
        if len(actual_ids) != len(expected_ids) or actual_ids != expected_ids:
            raise ValueError('分享站未能确认收下本次截图，请核对分享站版本后重试，或复制、导出诊断信息发给维护者。')
        attachments_evicted = any(bool(item.get('evicted')) for item in returned if isinstance(item, dict))
    path = Path(home) / '.skill-pilot/feedback.json'
    key = prepared['_connection'] + ':' + prepared['payload']['error_id']
    with _FEEDBACK_RECEIPT_LOCK:
        saved = diagnostics.read_json(path).get('submitted', [])
        saved = saved if isinstance(saved, list) else []
        labels.atomic_write(home, 'feedback.json', json.dumps({'submitted': [*saved, key][-200:]}) + '\n', 0o600)
    outcome = {'submitted': True}
    if attachments_evicted:
        outcome['attachments_evicted'] = True
    return outcome


def save_settings(home, body, write_lock=None):
    guard(Path(home) / '.skill-pilot', home)
    config = _settings({'url': body.get('url'), 'key': body.get('key', '')})
    supplied_key = bool(config['key'])
    if not supplied_key:
        try:
            config['key'] = settings(home).get('key', '')
        except ValueError:
            config['key'] = ''
    result = None
    if config['key']:
        try:
            result = status(home, config)
        except RequestError as error:
            if supplied_key or error.status not in {401, 403} or not body.get('name'):
                raise
    if result is None:
        name = body.get('name', '')
        if isinstance(name, str) and not name.strip():
            raise ValueError('请填写你的名字，同事会看到它。')
        name = team_hub.member_name(name)
        joined = _request({'url': config['url']}, '/api/join', 'POST', {'name': name})
        if (joined.get('service') != 'skill-pilot-team' or type(joined.get('api')) is not int or
                joined['api'] != 2 or not isinstance(joined.get('token'), str) or
                not re.fullmatch(r'[A-Za-z0-9_-]+', joined['token'])):
            raise RequestError(502, FORMAT_ERROR)
        _member(joined.get('member'))
        config['key'] = joined['token']
        result = status(home, config)
    # Failed connections leave the previous working settings intact.
    from contextlib import nullcontext
    with write_lock if write_lock is not None else nullcontext():
        labels.atomic_write(home, 'team.json', json.dumps(config, ensure_ascii=False) + '\n', 0o600)
    return {**result, 'message': '分享站已连接，设置已保存。'}


RELEASE_FIELDS = ('team_made', 'published_at', 'releases', 'contributors')


def _catalog(config):
    data = _request(config, '/api/catalog')
    try:
        if not isinstance(data.get('cards'), list):
            raise ValueError
        has_installs = 'my_installs' in data
        if has_installs and (not isinstance(data['my_installs'], list) or
                            any(not isinstance(key, str) for key in data['my_installs'])):
            raise ValueError
        if 'my_all_installs' in data and (not has_installs or not isinstance(data['my_all_installs'], list) or
                                          any(not isinstance(key, str) for key in data['my_all_installs'])):
            raise ValueError
        result, seen = [], set()
        for card in data['cards']:
            if (not isinstance(card, dict) or not isinstance(card.get('key'), str) or card['key'] in seen or
                    not isinstance(card.get('listings'), list) or not card['listings'] or
                    not isinstance(card.get('ratings'), list)):
                raise ValueError
            if ('installs' in card) != has_installs or (has_installs and
                    (type(card['installs']) is not int or card['installs'] < 0)):
                raise ValueError
            rows, members, ratings, raters = [], set(), [], set()
            for row in card['listings']:
                member = _member(row.get('member'))
                identity = (member['id'], row.get('name'))
                if (not isinstance(row.get('updated_at'), str) or identity in members or
                        team_hub.listing_key(member['id'], team_hub.clean_listing(row, packaged=True)) != card['key']):
                    raise ValueError
                members.add(identity)
                rows.append({**team_hub.clean_listing(row, packaged=True), 'member': member, 'updated_at': row['updated_at']})
                if 'contributor_name' in row:
                    rows[-1]['contributor_name'] = team_hub.member_name(row['contributor_name'])
                if 'created_at' in row:
                    if not isinstance(row['created_at'], str):
                        raise ValueError
                    rows[-1]['created_at'] = row['created_at']
                if 'revision' in row:
                    if type(row['revision']) is not int or row['revision'] < 1:
                        raise ValueError
                    rows[-1]['revision'] = row['revision']
                if 'published_via' in row:
                    if not isinstance(row['published_via'], str):
                        raise ValueError
                    rows[-1]['published_via'] = row['published_via']
                if 'previous_versions' in row:
                    if (not isinstance(row['previous_versions'], list) or
                            any(not isinstance(v, str) for v in row['previous_versions'])):
                        raise ValueError
                    rows[-1]['previous_versions'] = list(row['previous_versions'])
                if team_hub.suggestions_open(rows[-1]):
                    if 'published_at' in row:
                        if not isinstance(row['published_at'], str):
                            raise ValueError
                        rows[-1]['published_at'] = row['published_at']
                    if 'releases' in row:
                        if not isinstance(row['releases'], list) or len(row['releases']) > 10:
                            raise ValueError
                        releases = []
                        for release in row['releases']:
                            revision, at = release['revision'], release['at']
                            if type(revision) is not int or revision < 1 or not isinstance(at, str):
                                raise ValueError
                            item = {'revision': revision, 'at': at, 'summary': team_hub.release_note_text(release['summary'])}
                            if 'contributor' in release:
                                item['contributor'] = team_hub.member_name(release['contributor'])
                            releases.append(item)
                        rows[-1]['releases'] = releases
                    if 'contributors' in row:
                        if not isinstance(row['contributors'], list):
                            raise ValueError
                        rows[-1]['contributors'] = list(dict.fromkeys(map(team_hub.member_name, row['contributors'])))
            for row in card['ratings']:
                member = _member(row.get('member'))
                if (type(row.get('stars')) is not int or not 1 <= row['stars'] <= 5 or
                        not isinstance(row.get('updated_at'), str) or member['id'] in raters):
                    raise ValueError
                rating = {'member': member, 'stars': row['stars'], 'updated_at': row['updated_at']}
                if 'text' in row:
                    rating['text'] = team_hub.short_text(row['text'], '评价')
                ratings.append(rating)
                raters.add(member['id'])
            result.append({'key': card['key'], 'listings': sorted(rows, key=lambda r: r['updated_at'], reverse=True),
                           'ratings': sorted(ratings, key=lambda r: r['updated_at'], reverse=True)})
            if has_installs:
                result[-1]['installs'] = card['installs']
            seen.add(card['key'])
        catalog = {'cards': sorted(result, key=lambda c: c['listings'][0]['updated_at'], reverse=True)}
        if 'skill_health_supported' in data:
            catalog['skill_health_supported'] = data['skill_health_supported'] is True
        if 'suggestions_summary' in data:
            summary = data['suggestions_summary']
            if (not isinstance(summary, dict) or not isinstance(summary.get('incoming_by_skill'), dict) or
                    any(type(n) is not int or n < 0 for n in (summary.get('incoming_total'), summary.get('outgoing_total'),
                                                              *summary['incoming_by_skill'].values()))):
                raise ValueError
            catalog['suggestions_summary'] = summary
        if has_installs:
            catalog['my_installs'] = data['my_installs']
        if 'my_all_installs' in data:
            catalog['my_all_installs'] = data['my_all_installs']
        if 'packs' in data:
            if not isinstance(data['packs'], list):
                raise ValueError
            packs, seen_packs = [], set()
            for row in data['packs']:
                pack = team_hub.clean_pack(row)
                member = _member(row.get('member'))
                key = 'pack:' + member['id'] + ':' + pack['id']
                if (row.get('key') != key or key in seen_packs or not isinstance(row.get('updated_at'), str) or
                        not isinstance(row.get('cards'), list) or
                        any(not isinstance(k, str) for k in row['cards'])):
                    raise ValueError
                owned = _owned(result, member['id'])
                owned_keys = {team_hub.listing_key(member['id'], owned[n]) for n in pack['skills'] if n in owned}
                for card_key in row['cards']:
                    if card_key in seen and card_key not in owned_keys:
                        raise ValueError
                packs.append({**pack, 'key': key, 'member': member, 'cards': row['cards'], 'updated_at': row['updated_at']})
                seen_packs.add(key)
            catalog['packs'] = sorted(packs, key=lambda p: p['updated_at'], reverse=True)
    except (ValueError, TypeError, KeyError, AttributeError):
        raise RequestError(502, FORMAT_ERROR) from None
    if 'github' in data:
        try:
            catalog['github'] = team_hub.clean_github(data['github'])
        except ValueError:
            pass
    if 'deliverables' in data:
        # A malformed deliverable list hides that row of the store; the skills still load.
        try:
            rows, keys = [], set()
            for row in data['deliverables']:
                member = _member(row.get('member'))
                identity = row.get('id')
                key = 'deliverable:' + member['id'] + ':' + str(identity)
                if (not isinstance(identity, str) or not re.fullmatch(team_hub.DELIVERABLE_ID, identity) or
                        row.get('key') != key or key in keys or not isinstance(row.get('updated_at'), str) or
                        type(row.get('file_count')) is not int or row['file_count'] < 1 or
                        type(row.get('size')) is not int or row['size'] < 0 or type(row.get('has_recipe')) is not bool or
                        type(row.get('has_teardown', False)) is not bool):
                    raise ValueError
                rows.append({'key': key, 'id': identity, 'member': member, **team_hub.deliverable_info(row),
                             **{k: row[k] for k in ('file_count', 'size', 'has_recipe', 'updated_at')},
                             'has_teardown': row.get('has_teardown', False)})
                keys.add(key)
            catalog['deliverables'] = sorted(rows, key=lambda r: r['updated_at'], reverse=True)
        except (ValueError, TypeError, KeyError, AttributeError):
            catalog['deliverables'] = []
    if 'docs' in data:
        # A malformed doc list hides that section; the rest of the store still loads.
        try:
            if not isinstance(data['docs'], list):
                raise ValueError
            rows, keys = [], set()
            for row in data['docs']:
                member = _member(row.get('member'))
                identity = row.get('id')
                key = 'doc:' + member['id'] + ':' + str(identity)
                if (not isinstance(identity, str) or not re.fullmatch(team_hub.DOC_ID, identity) or
                        row.get('key') != key or key in keys or
                        not isinstance(row.get('created_at'), str) or not isinstance(row.get('updated_at'), str) or
                        type(row.get('file_count')) is not int or row['file_count'] < 0 or
                        type(row.get('size')) is not int or row['size'] < 0):
                    raise ValueError
                rows.append({'key': key, 'id': identity, 'member': member, **team_hub.doc_info(row),
                             **{k: row[k] for k in ('file_count', 'size', 'created_at', 'updated_at')}})
                keys.add(key)
            catalog['docs'] = sorted(rows, key=lambda r: r['updated_at'], reverse=True)
        except (ValueError, TypeError, KeyError, AttributeError):
            catalog['docs'] = []
    if 'discussion_counts' in data:
        try:
            raw_counts = data['discussion_counts']
            if (not isinstance(raw_counts, dict) or
                    any(not isinstance(k, str) or type(v) is not int or v < 0 for k, v in raw_counts.items())):
                raise ValueError
            catalog['discussion_counts'] = dict(raw_counts)
        except (ValueError, TypeError):
            catalog['discussion_counts'] = {}
    return catalog


def _fetch(home, with_packs=False):
    config = _connection(home)
    member, data = _me(config), _catalog(config)
    return config, member, data if with_packs else data['cards']


def _owned(cards, member):
    return {row['name']: row for card in cards for row in card['listings'] if row['member']['id'] == member}


def _origin(skill):
    try:
        return normalize(skill.get('source', {}))
    except (ValueError, TypeError, AttributeError):
        return {'kind': 'skip'}


def _local(row, registry):
    name, source = row['name'], row['source']
    if name in registry.get('external_skills', {}):
        return 'external', name
    skills = registry['skills']
    if source['kind'] == 'github':
        for local_name, skill in skills.items():
            origin = _origin(skill)
            if (origin['kind'] == 'github' and origin['repository'].lower() == source['repository'].lower() and
                    PurePosixPath(origin['path']) == PurePosixPath(source['path'])):
                return 'installed', local_name
    if name not in skills:
        return ('lark' if source['kind'] == 'lark' else 'installable'), name
    origin = _origin(skills[name])
    if source['kind'] == 'lark':
        return 'installed', name
    if (source['kind'] == 'files' and origin['kind'] == 'team' and
            origin['member'] == row['member']['id'] and origin['name'] == name):
        return ('installed' if origin['version'] == source['version'] else 'update'), name
    return 'conflict', name


def _can_suggest(row, state, skill):
    return team_hub.suggestions_open(row) and state in {'installed', 'update'} and not skill.get('withdrawn')


def _health_package_version(root, executable_paths=None):
    return team_hub.package_version({
        relative: {**_file_fingerprint(path), 'executable': (
            bool(path.stat().st_mode & 0o111) if executable_paths is None else relative in executable_paths)}
        for relative, path in _publication_paths(root, [], skill=True)
    })


def _health_version_reader(config, row, raw_source, origin, mine):
    if os.name != 'nt' or not row['source'].get('version'):
        return _health_package_version
    recorded = raw_source.get('team', {}).get('executable_paths') if origin['kind'] == 'team' and not mine else None
    if isinstance(recorded, list) and all(isinstance(path, str) for path in recorded):
        executable_paths = set(recorded)
    else:
        version = origin['version'] if origin['kind'] == 'team' and not mine else row['source']['version']
        try:
            _, files = _skill_package(config, row['member']['id'], row['name'], version)
        except RequestError as error:
            if error.status not in {404, 409}:
                raise
            # An older installation may predate the saved modes and its pinned manifest may be gone.
            return lambda root: ''
        executable_paths = {name for name, f in team_hub.skill_manifest(files).items() if f['executable']}
    return lambda root: _health_package_version(root, executable_paths)


def _health_records(home, config, member, data, timestamp, cards):
    home = Path(home).resolve()
    path = home / '.skill-pilot/registry.json'
    if not health.within(path, home):
        return []
    try:
        registry = json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return []
    names = {name for name in registry['skills'] if health.matches(health.NAME, name)}
    totals = health.scan(home, names, data, timestamp)
    records = []
    for card in cards:
        own = next((r for r in card['listings'] if r['member']['id'] == member['id']), None)
        row = own or card['listings'][0]
        source = row['source']
        _, name = _local(row, registry)
        if name not in names:
            continue
        skill = registry['skills'][name]
        if skill.get('withdrawn'):
            continue
        origin = _origin(skill)
        if source['kind'] == 'files':
            matched_install = origin['kind'] == 'team' and origin['key'] == card['key']
            if not matched_install and (not own or origin['kind'] == 'team'):
                continue
        elif source['kind'] == 'github':
            if (origin['kind'] != 'github' or origin['repository'].lower() != source['repository'].lower() or
                    PurePosixPath(origin['path']) != PurePosixPath(source['path'])):
                continue
        elif origin['kind'] != 'lark':
            continue
        version_for = _health_version_reader(config, row, skill.get('source', {}), origin, own is not None)
        drift, version = health.local_drift(home, name, source, origin, own is not None, version_for)
        if source['kind'] == 'files' and own and not matched_install:
            if not version:
                continue
            published = {source['version'], *row.get('previous_versions', ())}
            if version not in published:
                base = home / '.skill-pilot/bases' / name
                try:
                    matches_base = (health.within(base, home) and base.is_dir() and not base.is_symlink() and
                                    version_for(base) in published)
                except (OSError, ValueError):
                    matches_base = False
                if not matches_base:
                    continue
        records.append({'card_key': card['key'], 'skill_name': row['name'], 'installed_version': version,
                        'drift': drift, 'buckets': totals.get(health.digest(name), {})})
    return records


def _health_connection(home):
    home = Path(home).resolve()
    if not health.within(home / '.skill-pilot/team.json', home):
        raise ValueError('分享站设置的位置不在主目录内。')
    return _connection(home)


def sync_skill_health(home, config=None, force=False, *, interval=HEALTH_ON_DEMAND_INTERVAL):
    if not store.write_allowed(home):
        return {'sent': False, 'reason': 'read_only'}
    home = Path(home).resolve()
    config = _health_connection(home) if config is None else config
    connection = _connection_version(config)
    # Serialize snapshots across CLI and dashboard processes, independently of installation writes.
    with store.transaction(home / 'skill-health') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        data = health.state(home)
        now = time.time()
        sync_state = data['sync']
        for key, value in list(sync_state.items()):
            if value.get('attempt', 0) < now - 86400:
                del sync_state[key]
        entry = sync_state.setdefault(connection, {})
        if now < entry.get('unsupported_until', 0):
            return {'sent': False, 'unsupported': True}
        if not force and 0 <= now - entry.get('attempt', 0) < interval:
            return {'sent': False, 'reason': 'recent', **({'warning': HEALTH_SYNC_WARNING} if entry.get('failed') else {})}
        entry['attempt'] = now
        try:
            info = _me(config, capabilities=True)
            if not info['skill_health_supported']:
                raise RequestError(404, HEALTH_UNSUPPORTED)
            catalog = _catalog(config)
            timestamp = datetime.now(timezone.utc)
            records = _health_records(home, config, info['member'], data, timestamp, catalog['cards'])
            payload = {'schema_version': 1, 'device_hash': health.digest(data['device_salt'] + connection)[:16],
                       'generated_at': timestamp.isoformat(), 'records': records}
            health.validate_report(payload, timestamp)
            # Persist the anonymous device identity before the first PUT so a retry replaces its snapshot.
            health.save(home, data)
            result = _request(config, '/api/skill-health/me', 'PUT', payload)
        except (ValueError, OSError) as error:
            if isinstance(error, RequestError) and error.status in {404, 405}:
                entry['unsupported_until'] = time.time() + HEALTH_UNSUPPORTED_COOLDOWN
                health.save(home, data)
                return {'sent': False, 'unsupported': True}
            entry['failed'] = True
            health.save(home, data)
            raise
        if entry.pop('failed', False):
            health.save(home, data)
        return {'sent': result.get('saved') is True}


def skill_health(home, days=7, sort='attention', sync=True, *, force=False):
    days, sort = health.health_query(days, sort)
    config = _health_connection(home)
    outcome = {}
    if sync and store.write_allowed(home):
        try:
            outcome = sync_skill_health(home, config, force=force)
        except (ValueError, OSError):
            if force:
                raise
            outcome['warning'] = HEALTH_SYNC_WARNING
    if not outcome.get('unsupported'):
        try:
            report = _request(config, f'/api/skill-health?days={days}&sort={sort}')
            if outcome.get('warning'):
                report['message'] = outcome['warning']
            return report
        except RequestError as error:
            if error.status not in {404, 405}:
                raise
    if force and not store.write_allowed(home):
        return {'skill_health_supported': False, 'message': HEALTH_UNSUPPORTED}
    info, catalog = _me(config, capabilities=True), _catalog(config)
    timestamp = datetime.now(timezone.utc)
    records = _health_records(home, config, info['member'], health.state(home), timestamp, catalog['cards'])
    by_card = {record['card_key']: record for record in records}
    cards = [card for card in catalog['cards'] if card['key'] in by_card]
    member = info['member']['id']
    reports = {health.digest(card['key']): [(member, any(row['member']['id'] == member for row in card['listings']),
                                            by_card[card['key']])] for card in cards}
    return {**health.ranking(cards, reports, timestamp, days, sort, {}), 'message': HEALTH_UNSUPPORTED,
            'skill_health_supported': False}


def _plan(card, cards, registry):
    root = card['listings'][0]
    rows = _owned(cards, root['member']['id'])
    install, reuse, errors = {}, set(), {}
    visiting = set()
    def visit(name, first=False):
        if name in visiting:
            return
        visiting.add(name)
        if not first and name in registry['skills']:
            reuse.add(name)
            return
        row = root if first else rows.get(name)
        if row is None:
            errors[name] = '作者没有上架这个所需技能。'
            return
        state, local_name = _local(row, registry)
        if state in {'installed', 'update'}:
            reuse.add(local_name)
            return
        if state in {'lark', 'conflict', 'external'}:
            errors[name] = LOCAL_LABELS[state] + '。'
            return
        install[name] = row
        for dependency in row['requires']:
            visit(dependency)
    visit(root['name'], True)
    if errors:
        reason = '所需技能装不了：' + '；'.join(n + '（' + r + '）' for n, r in sorted(errors.items()))
        errors.setdefault(root['name'], reason)
        return {}, set(), [{'name': n, 'reason': r} for n, r in sorted(errors.items())]
    return install, reuse, []


def _counted_local(card, row, state, local_name, registry):
    if state in {'installed', 'update'}:
        return not registry['skills'].get(local_name, {}).get('withdrawn')
    if state == 'external':
        return True
    if state != 'conflict':
        return False
    skill = registry['skills'].get(local_name, {})
    if skill.get('withdrawn'):
        return False
    origin = _origin(skill)
    source = row['source']
    if origin['kind'] == 'team' and source['kind'] == 'files' and origin['key'] != card['key']:
        return False
    if origin['kind'] == 'github' and source['kind'] == 'github':
        return (origin['repository'].lower() == source['repository'].lower() and
                PurePosixPath(origin['path']) == PurePosixPath(source['path']))
    return True


def parse_replaces(value, own_name=None):
    if isinstance(value, str):
        parts = [part for part in re.split(r'[,，、\s]+', value.strip()) if part]
        return team_hub.clean_replaces(parts, own_name=own_name)
    return team_hub.clean_replaces(value, own_name=own_name)


def listing_replaces(row):
    replaces = list(dict.fromkeys(row.get('replaces', []))) if isinstance(row, dict) else []
    note = row.get('replacement_note', '') if isinstance(row, dict) else ''
    return replaces, note


def _plan_replaces(rows, exclude=()):
    excluded = set(exclude)
    replaces, notes = [], []
    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        for old in row.get('replaces', []):
            if old not in excluded and old not in seen:
                seen.add(old)
                replaces.append(old)
        note = row.get('replacement_note', '')
        if note and note not in notes and any(old not in excluded for old in row.get('replaces', [])):
            notes.append(note)
    return replaces, '；'.join(notes)


def _local_visibility(home, agents):
    managed = profiles.managed(home, agents)
    agent_names = {p['id']: p['name'] for p in managed}
    try:
        actual = sync.visibility(home, managed)
    except (ValueError, OSError):
        actual = {}
    return agent_names, actual


def inspect_replaced_local(home, names, *, registry=None, agents=None, visibility_cache=None,
                           titles=None, irreplaceable_cache=None, include_revision=False):
    home = Path(home)
    if registry is None or agents is None:
        home, registry, agents = operations.load(home)
    names = list(dict.fromkeys(n for n in (names or []) if isinstance(n, str) and n))
    if not names:
        return ([], operations.revision(home, agents)) if include_revision else []
    agent_names, actual = visibility_cache if visibility_cache is not None else _local_visibility(home, agents)
    if titles is None:
        titles = {n: l['title'] for g in labels.read(home) for n, l in g['skills'].items()}
    write_ok = store.write_allowed(home)
    skills = registry['skills']
    project_map = projects.assigned_map(home)
    external = registry.get('external_skills', {})
    items = []
    for old_name in names:
        visible_agents = sorted(a for a, info in actual.items() if old_name in info['available'])
        if old_name in skills:
            skill = skills[old_name]
            assigned = [a for a in skill.get('assigned_agents', []) if a in agents]
            withdrawn = bool(skill.get('withdrawn'))
            in_use = projects.in_use(old_name, skill, project_map)
            title = titles.get(old_name, old_name)
            dependents = [
                {'name': other, 'title': titles.get(other, other),
                 'agents': [a for a in row.get('assigned_agents', []) if a in agents]}
                for other, row in sorted(skills.items())
                if other != old_name and projects.in_use(other, row, project_map) and old_name in row.get('requires', [])
            ]
            dep_text = '、'.join(d['title'] for d in dependents)
            if not write_ok:
                can_withdraw, withdraw_reason = False, '当前处于只读模式，不能撤下技能。'
                can_delete, delete_reason = False, '当前处于只读模式，不能删除技能。'
            elif dependents:
                can_withdraw = False
                withdraw_reason = f'「{dep_text}」正在使用且依赖「{title}」，不能撤下。'
                can_delete = False
                delete_reason = f'「{dep_text}」正在使用且依赖「{title}」，不能删除。'
            else:
                if withdrawn or not in_use:
                    can_withdraw, withdraw_reason = False, '当前未启用给任何 Agent，无需撤下。'
                else:
                    can_withdraw, withdraw_reason = True, ''
                if old_name == 'skill-pilot':
                    can_delete, delete_reason = False, 'Skill Pilot 自带的技能只能撤下，不能删除。'
                else:
                    can_delete, delete_reason = True, ''
            if irreplaceable_cache is not None and old_name in irreplaceable_cache:
                irreplaceable = irreplaceable_cache[old_name]
            else:
                try:
                    irreplaceable = (normalize(skill['source'])['kind'] == 'skip' or
                                     normalization.tree(home / '.skill-pilot/store' / old_name) !=
                                     normalization.tree(home / '.skill-pilot/bases' / old_name))
                except (ValueError, OSError):
                    irreplaceable = True
                if irreplaceable_cache is not None:
                    irreplaceable_cache[old_name] = irreplaceable
            status = 'active' if (in_use and not withdrawn) else ('withdrawn' if withdrawn else 'idle')
            blocked_reason = ('当前处于只读模式，不能撤下或删除技能。' if not write_ok else
                              f'「{dep_text}」正在使用且依赖「{title}」，为避免影响正常使用，已拦下撤下和删除。'
                              if dependents else '')
            items.append({
                'name': old_name, 'title': title, 'status': status,
                'agents': assigned, 'agent_names': [agent_names.get(a, a) for a in assigned],
                **({'projects': project_map[old_name]} if old_name in project_map else {}),
                'visible_agents': visible_agents, 'dependents': dependents,
                'can_withdraw': can_withdraw, 'withdraw_reason': withdraw_reason,
                'can_delete': can_delete, 'delete_reason': delete_reason,
                'irreplaceable': irreplaceable, 'blocked_reason': blocked_reason,
            })
        elif old_name in external:
            reason = '由外部工具维护，Skill Pilot 不会自动撤下或删除，请在原应用中处理。'
            items.append({
                'name': old_name, 'title': titles.get(old_name, old_name), 'status': 'external',
                'agents': visible_agents, 'agent_names': [agent_names.get(a, a) for a in visible_agents],
                'visible_agents': visible_agents, 'dependents': [],
                'can_withdraw': False, 'withdraw_reason': reason,
                'can_delete': False, 'delete_reason': reason,
                'irreplaceable': False, 'blocked_reason': reason,
            })
        elif visible_agents:
            where = '、'.join(agent_names.get(a, a) for a in visible_agents)
            reason = f'在 {where} 中发现未纳入统一管理的旧版，请先在技能页统一管理后再撤下或删除。'
            items.append({
                'name': old_name, 'title': titles.get(old_name, old_name), 'status': 'unmanaged',
                'agents': visible_agents, 'agent_names': [agent_names.get(a, a) for a in visible_agents],
                'visible_agents': visible_agents, 'dependents': [],
                'can_withdraw': False, 'withdraw_reason': reason,
                'can_delete': False, 'delete_reason': reason,
                'irreplaceable': False, 'blocked_reason': reason,
            })
    return (items, operations.revision(home, agents)) if include_revision else items


def preview_card_replace(home, card_key):
    if not isinstance(card_key, str) or not card_key.strip():
        raise ValueError('请选择要核对替代关系的商店技能。')
    home, registry, agents = operations.load(home)
    _, member, cards = _fetch(home)
    card = next((c for c in cards if c['key'] == card_key), None)
    if card is None:
        raise ValueError('这个技能已经下架，请刷新商店。')
    root = card['listings'][0]
    state, local_name = _local(root, registry)
    mine = any(r['member']['id'] == member['id'] for r in card['listings']) and root['name'] in registry['skills']
    if not mine and state == 'update':
        raise ValueError('本机仍是旧版，请先更新到新版后再清理被替代的旧技能。')
    if not (mine or state == 'installed'):
        raise ValueError('请先安装这个新版技能，再清理本机旧版。')
    installed_name = root['name'] if mine else local_name
    replaces, replacement_note = _plan_replaces([root], exclude={installed_name, root['name']})
    items, rev = inspect_replaced_local(home, replaces, registry=registry, agents=agents, include_revision=True)
    return {'items': items, 'revision': rev, 'installed': [installed_name],
            'allowed': [item['name'] for item in items],
            **({'replacement_note': replacement_note} if replacement_note else {})}


def _check_replace_live(home, registry, acting, *, allowed=None, required_present=None, titles=None):
    skills = registry['skills']
    if allowed is not None:
        allowed_set = set(allowed)
        disallowed = sorted(set(acting) - allowed_set)
        if disallowed:
            raise ValueError('以下技能不在本次已核对的替代清理名单中：' + '、'.join(disallowed) + '。')
    if required_present:
        store_dir = Path(home) / '.skill-pilot/store'
        missing_new = [n for n in required_present if n not in skills or n in acting or not (store_dir / n).is_dir()]
        if missing_new:
            raise ValueError('新版技能尚未独立保存在本机技能库中，已停止清理旧版以免误删唯一副本。')
    if titles is None:
        titles = {n: l['title'] for g in labels.read(home) for n, l in g['skills'].items()}
    project_map = projects.assigned_map(home)
    for name in sorted(acting):
        if name not in skills:
            raise ValueError(f'「{name}」已不在本机技能库中，请刷新后再试。')
        active_deps = [
            titles.get(other, other)
            for other, row in sorted(skills.items())
            if other not in acting and projects.in_use(other, row, project_map) and name in row.get('requires', [])
        ]
        if active_deps:
            raise ValueError(
                f'「{"、".join(active_deps)}」正在使用且依赖「{titles.get(name, name)}」，为避免影响正常使用，已拦下本次清理。')


def validate_replace_cleanup(home, actions, *, allowed=None, required_present=None):
    if not isinstance(actions, dict):
        raise ValueError('请为每个旧版技能选择保留、撤下或删除。')
    kept, withdraw_names, delete_names = [], [], []
    for name, action in sorted(actions.items()):
        if not isinstance(name, str) or not name.strip():
            raise ValueError('旧版技能名称不正确。')
        if action not in {'keep', 'withdraw', 'delete'}:
            raise ValueError(f'「{name}」的处理方式只能选保留（keep）、撤下（withdraw）或删除（delete）。')
        if action == 'keep':
            kept.append(name)
        elif action == 'withdraw':
            withdraw_names.append(name)
        else:
            delete_names.append(name)
    acting = set(withdraw_names) | set(delete_names)
    if allowed is not None:
        allowed_set = set(allowed)
        unknown = sorted(set(actions) - allowed_set)
        if unknown:
            raise ValueError('以下技能不在本次已核对的替代清理名单中：' + '、'.join(unknown) + '。')
    if not acting:
        return kept, [], []
    home, registry, agents = operations.load(home)
    guard(home / '.skill-pilot', home)
    titles = {n: l['title'] for g in labels.read(home) for n, l in g['skills'].items()}
    inspected = {item['name']: item for item in inspect_replaced_local(
        home, sorted(acting), registry=registry, agents=agents, titles=titles)}
    skills = registry['skills']
    for name in sorted(acting):
        if name not in skills:
            info = inspected.get(name)
            if info and info['blocked_reason']:
                raise ValueError(f'「{info["title"]}」{info["blocked_reason"]}')
            raise ValueError(f'「{name}」已不在本机技能库中，请刷新后再试。')
    _check_replace_live(home, registry, acting, allowed=allowed, required_present=required_present, titles=titles)
    if withdraw_names:
        cleanup.preview(withdraw_names, home)
    if delete_names:
        cleanup.delete_preview(delete_names, home)
    return kept, withdraw_names, delete_names


def cleanup_replaced(home, actions, confirmed=False, expected=None, *, allowed=None, required_present=None):
    kept, withdraw_names, delete_names = validate_replace_cleanup(
        home, actions, allowed=allowed, required_present=required_present)
    if not withdraw_names and not delete_names:
        return {'kept': kept, 'withdrawn': [], 'deleted': [], 'operations': [],
                'new_session_agents': [], 'message': '已保留本机旧版技能。'}
    home, _, agents = operations.load(home)
    guard(home / '.skill-pilot', home)
    if expected is not None and expected != operations.revision(home, agents):
        raise ValueError('本机技能状态已经变了，请重新核对后再清理旧版。')
    if confirmed is not True:
        parts = []
        if withdraw_names:
            parts.append(f'撤下 {len(withdraw_names)} 个')
        if delete_names:
            parts.append(f'删除 {len(delete_names)} 个')
        return {'needs_confirmation': True, 'kept': kept, 'withdraw': withdraw_names, 'delete': delete_names,
                'message': '将' + '、'.join(parts) + '旧版技能。'}
    acting = set(withdraw_names) | set(delete_names)
    op_ids, new_session_agents = [], []
    next_expected = expected
    if withdraw_names:
        def check_withdraw_live(current, _agents):
            _check_replace_live(home, current, acting, allowed=allowed, required_present=required_present)
        res = cleanup.apply(withdraw_names, confirmed=True, home=home, expected=next_expected,
                            locked_check=check_withdraw_live)
        if 'id' in res:
            op_ids.append(res['id'])
            log_path = home / '.skill-pilot/logs' / (res['id'] + '.json')
            if log_path.is_file():
                next_expected = json.loads(log_path.read_text(encoding='utf-8')).get('after_revision', next_expected)
        new_session_agents.extend(res.get('new_session_agents', []))
    if delete_names:
        def check_delete_live(current, _agents):
            _check_replace_live(home, current, set(delete_names), allowed=allowed, required_present=required_present)
        try:
            res = cleanup.delete(delete_names, confirmed=True, home=home, expected=next_expected,
                                 locked_check=check_delete_live)
        except ValueError as error:
            if op_ids:
                raise ValueError(
                    f'已先撤下 {len(withdraw_names)} 个旧版技能（可在操作记录中撤销，编号 {op_ids[0]}），'
                    f'但删除其余旧版未完成：{error}') from None
            raise
        if 'id' in res:
            op_ids.append(res['id'])
        new_session_agents.extend(res.get('new_session_agents', []))
    parts = []
    if withdraw_names:
        parts.append(f'撤下 {len(withdraw_names)} 个')
    if delete_names:
        parts.append(f'删除 {len(delete_names)} 个')
    return {'kept': kept, 'withdrawn': withdraw_names, 'deleted': delete_names,
            'operations': op_ids, 'new_session_agents': list(dict.fromkeys(new_session_agents)),
            'message': '已' + '、'.join(parts) + '旧版技能。'}


def catalog(home):
    config = _connection(home)
    info = _me(config, capabilities=True)
    member = info['member']
    data = _catalog(config)
    cards = data['cards']
    _, registry, agents = operations.load(home)
    has_all = 'my_all_installs' in data
    visibility_cache = _local_visibility(home, agents) if any(r.get('replaces') for c in cards for r in c['listings']) else None
    titles = ({n: l['title'] for g in labels.read(home) for n, l in g['skills'].items()}
              if visibility_cache is not None else None)
    irreplaceable_cache = {} if visibility_cache is not None else None
    result, current = [], set()
    for card in cards:
        row = card['listings'][0]
        state, local_name = _local(row, registry)
        mine = any(r['member']['id'] == member['id'] for r in card['listings'])
        counted = _counted_local(card, row, state, local_name, registry)
        reason = ''
        install_rows, reuse_rows = {}, set()
        if mine:
            state = 'mine'
        elif state == 'installable':
            install_rows, reuse_rows, skipped = _plan(card, cards, registry)
            if skipped:
                state = 'blocked'
                reason = next(r['reason'] for r in skipped if r['name'] == row['name'])
        if state in {'lark', 'conflict', 'external'}:
            reason = LOCAL_LABELS[state] + '。'
        if counted and (has_all or not mine):
            current.add(card['key'])
        local = {'status': state, 'label': LOCAL_LABELS[state], 'reason': reason,
                 'agents': registry['skills'].get(local_name, {}).get('assigned_agents', [])}
        details = {}
        for field in team_hub.TEXT_FIELDS[:-1]:
            value = next((r[field] for r in card['listings'] if field in r), None)
            if value is not None:
                details[field] = value
        my_rating = next(({k: r[k] for k in ('stars', 'text') if k in r} for r in card['ratings']
                          if r['member']['id'] == member['id']), None)
        reviews = card['ratings']
        needs = []
        if state not in {'mine', 'installed', 'update'}:
            plan_rows, _, skipped = _plan(card, cards, registry)
            errors = {r['name']: r['reason'] for r in skipped}
            owned = _owned(cards, row['member']['id'])
            for name in row['requires']:
                dependency = owned.get(name)
                have = name in registry['skills'] or (dependency is not None and
                        _local(dependency, registry)[0] in {'installed', 'update'})
                status = 'have' if have else 'with' if name in plan_rows else 'missing'
                needs.append({'name': name, 'title': dependency.get('title', name) if dependency else name,
                              'status': status, **({'reason': errors.get(name, errors.get(row['name'], '这个所需技能暂时装不了。'))}
                                                  if status == 'missing' else {})})
        if state == 'installable' and install_rows:
            replaces, replacement_note = _plan_replaces(install_rows.values(), exclude=set(install_rows) | set(reuse_rows))
        else:
            exclude = {local_name, row['name']} if state in {'installed', 'update', 'mine'} else {row['name']}
            replaces, replacement_note = _plan_replaces([row], exclude=exclude)
        replaces_local = (inspect_replaced_local(home, replaces, registry=registry, agents=agents,
                                                 visibility_cache=visibility_cache, titles=titles,
                                                 irreplaceable_cache=irreplaceable_cache)
                          if replaces else [])
        result.append({'key': card['key'], 'kind': row['source']['kind'], 'name': row['name'], **details,
            'requires': row['requires'], 'updated_at': row['updated_at'],
            **{k: row[k] for k in ('revision', 'created_at', *RELEASE_FIELDS) if k in row},
            'can_suggest': (info['suggestions_supported'] and info['team_made_supported'] and
                            _can_suggest(row, state, registry['skills'].get(local_name, {}))),
            'pending_suggestions_count': data.get('suggestions_summary', {}).get('incoming_by_skill', {}).get(row['name'], 0) if mine else 0,
            'replaces': replaces,
            **({'replacement_note': replacement_note} if replacement_note else {}),
            **({'replaces_local': replaces_local} if replaces_local else {}),
            'needs': needs, 'required_by': sorted(n for n, r in _owned(cards, row['member']['id']).items()
                                                 if row['name'] in r['requires']), 'packs': [],
            'listings': [{**{k: r[k] for k in ('member', 'note', 'replaces', 'replacement_note', 'updated_at',
                                               'created_at', 'revision', 'contributor_name', *RELEASE_FIELDS) if k in r},
                          **{k: r['source'][k] for k in ('version', 'file_count', 'size') if k in r['source']}}
                         for r in card['listings']],
            'rating': {'average': round(sum(r['stars'] for r in reviews) / len(reviews), 1) if reviews else None,
                       'count': len(reviews)}, 'reviews': reviews, 'my_rating': my_rating,
            'can_rate': not mine and state in {'installed', 'update'}, 'local': local,
            'tokens': operations.listing_tokens(row['name'], details)})
        if 'installs' in card:
            result[-1]['installs'] = card['installs']
    if 'my_installs' in data and store.write_allowed(home):
        previous = set(data['my_all_installs'] if has_all else data['my_installs'])
        if current != previous:
            payload = {'keys': sorted(current), **({'include_mine': True} if has_all else {})}
            try:
                _request(config, '/api/installs/me', 'PUT', payload)
            except (ValueError, OSError):
                pass
            else:
                for card in result:
                    key = card['key']
                    counted_before = key in previous and (has_all or card['local']['status'] != 'mine')
                    card['installs'] = max(0, card['installs'] - counted_before + (key in current))
    indexed = {c['key']: c for c in result}
    packs = []
    for pack in data.get('packs', []):
        keys = list(dict.fromkeys(k for k in pack['cards'] if k in indexed))
        if len(keys) < 2:
            continue
        for key in keys:
            indexed[key]['packs'].append(pack['key'])
        states = [indexed[k]['local']['status'] for k in keys]
        packs.append({**{k: v for k, v in pack.items() if k != 'skills'}, 'cards': keys,
                      'mine': pack['member']['id'] == member['id'],
                      'local': {'total': len(keys), 'installed': sum(s in {'installed', 'update'} for s in states),
                                'installable': states.count('installable'),
                                'blocked': sum(s in {'lark', 'conflict', 'blocked'} for s in states)},
                      'tokens': sum(indexed[k]['tokens'] for k in keys if indexed[k]['local']['status'] not in {'installed', 'update'})})
    catalog = {'member': member, 'cards': result, 'packs': packs, 'packs_supported': 'packs' in data,
               'suggestions_supported': info['suggestions_supported'],
               'suggestions_summary': data.get('suggestions_summary', {'incoming_total': 0, 'incoming_by_skill': {}, 'outgoing_total': 0}),
               'deliverables_supported': 'deliverables' in data, 'replaces_supported': info['replaces_supported'],
               'docs_supported': 'docs' in data or info['docs_supported'],
               'discussions_supported': 'discussion_counts' in data or info['discussions_supported'],
               'skill_health_supported': info['skill_health_supported'] or data.get('skill_health_supported', False),
               'discussion_counts': data.get('discussion_counts', {}),
               'connection_id': _connection_version(config)[:16]}
    local_names = registry['skills'].keys() | registry.get('external_skills', {}).keys()
    store_names = {listing['name'] for card in cards for listing in card['listings']}
    catalog['deliverables'] = [{**row, 'mine': row['member']['id'] == member['id'],
                                'skills': [{'name': n, 'installed': n in local_names, 'in_store': n in store_names}
                                           for n in row['skills']]}
                               for row in data.get('deliverables', [])]
    catalog['docs'] = [{**row, 'mine': row['member']['id'] == member['id']}
                       for row in data.get('docs', [])]
    if 'github' in data:
        listed = {r['source']['repository'].lower() for c in cards for r in c['listings']
                  if r['source']['kind'] == 'github'}
        installed = {origin['repository'].lower() for skill in registry['skills'].values()
                     if (origin := _origin(skill))['kind'] == 'github'}
        repos = []
        for row in data['github']['repos']:
            repository = row['repository']
            if repository.lower() in listed:
                continue
            state = 'installed' if repository.lower() in installed else 'installable'
            repos.append({**row, 'url': 'https://github.com/' + repository,
                          'local': {'status': state, 'label': LOCAL_LABELS[state]}})
        if repos:
            catalog['github'] = {'fetched_at': data['github']['fetched_at'], 'repos': repos}
    return catalog


TEXT_SUFFIXES = {'.html', '.htm', '.css', '.js', '.mjs', '.json', '.md', '.txt', '.csv', '.svg'}
EXTERNAL = re.compile(r'''(?:(?:src|href)\s*=\s*["']?|url\(\s*["']?|@import\s+["'])(?:https?:)?//([^/"'\s)>]+)''', re.I)


def _publication_paths(root, blocked, *, skill):
    """List file paths without following links outside the selected folder."""
    resolved_root = root.resolve()
    ignored = {name.lower() for name in (SKIP_CONTENT if skill else SKIP_CONTENT | {'__MACOSX'})}
    secret_names = (*SECRET_NAMES, 'team.json', 'settings.json')

    def sensitive(name):
        return any(fnmatch.fnmatch(name.lower(), pattern) for pattern in secret_names)

    def walk(folder, ancestors):
        for path in sorted(folder.iterdir()):
            relative = path.relative_to(root).as_posix()
            if path.name.lower() in ignored:
                continue
            if path.is_symlink() or is_junction(path):
                try:
                    resolved = path.resolve()
                except RuntimeError:  # Circular link on older Python versions.
                    resolved = None
                if not skill or resolved is None or not resolved.is_relative_to(resolved_root):
                    blocked.append({'path': relative, 'reason': '链接指向文件夹外、无法打开，或成品不支持链接。'})
                    continue
                if resolved in ancestors or not resolved.exists():
                    blocked.append({'path': relative, 'reason': '链接绕回原文件夹或找不到目标。'})
                    continue
                if any(part.lower() in ignored or sensitive(part) for part in resolved.relative_to(resolved_root).parts):
                    blocked.append({'path': relative, 'reason': '链接指向已排除的系统文件或疑似密钥文件。'})
                    continue
            if sensitive(path.name):
                blocked.append({'path': relative, 'reason': '文件名像账号或密钥文件，已拦下。'})
            elif not skill and path.name.startswith('.'):
                blocked.append({'path': relative, 'reason': '成品的隐藏文件或文件夹不会上传。'})
            elif path.is_dir():
                yield from walk(path, ancestors | {path.resolve()})
            elif path.is_file():
                yield relative, path
            else:
                blocked.append({'path': relative, 'reason': '无法读取为普通文件。'})

    yield from walk(root, {resolved_root})


def _file_fingerprint(path):
    digest, size = hashlib.sha256(), 0
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
            size += len(chunk)
    return {'sha256': digest.hexdigest(), 'size': size}


def _block_oversize(path, relative, blocked):
    if path.stat().st_size <= team_hub.MAX_BLOB:
        return False
    blocked.append({'path': relative, 'reason': f'超过单文件 {team_hub.MAX_BLOB // 1024 // 1024} MB 的上限。'})
    return True


def _deliverable_files(root):
    """Read a demo folder without opening any of its pages."""
    files, blocked, external = {}, [], set()
    for relative, path in _publication_paths(root, blocked, skill=False):
        if _block_oversize(path, relative, blocked):
            continue
        if path.suffix.lower() in TEXT_SUFFIXES:
            with path.open('rb') as stream:
                raw = stream.read(team_hub.MAX_BLOB + 1)
            if len(raw) > team_hub.MAX_BLOB:
                raise ValueError('本机成品文件已经变了，请重新核对后上架。')
            if team_hub.has_secret_content(raw):
                blocked.append({'path': relative, 'reason': '内容疑似含有密钥或密码，已拦下。'})
                continue
            external.update(m.lower() for m in EXTERNAL.findall(raw.decode('utf-8', errors='replace')))
            files[relative] = {'sha256': hashlib.sha256(raw).hexdigest(), 'size': len(raw)}
        else:
            files[relative] = _file_fingerprint(path)
    return files, blocked, sorted(external)


def _omission_code(scope, blocked):
    if not blocked:
        return ''
    return hashlib.sha256(json.dumps([scope, blocked], sort_keys=True).encode()).hexdigest()[:16]


def _file_comparison(local, remote, blocked=()):
    missing = sorted((local.keys() - remote.keys()) | {row['path'] for row in blocked if row['path'] not in remote})
    extra = sorted(remote.keys() - local.keys() - {row['path'] for row in blocked})
    changed = sorted(path for path in local.keys() & remote.keys() if local[path] != remote[path])
    unchecked = sorted({row['path'] for row in blocked if row['path'] in remote})
    matches = not (missing or extra or changed or unchecked)
    parts = [f'{label}：' + '、'.join(paths) for label, paths in
             (('分享站缺少', missing), ('分享站多出', extra), ('内容或执行权限不同', changed), ('未能核对', unchecked)) if paths]
    return {'matches': matches, 'file_count': len(remote), 'missing': missing, 'extra': extra,
            'changed': changed, 'unchecked': unchecked,
            'message': f'和本机一模一样（{len(remote)} 个文件）。' if matches else '。'.join(parts) + '。'}


def _readback(read_remote, local, blocked=()):
    try:
        return _file_comparison(local, read_remote(), blocked)
    except (ValueError, OSError) as error:
        return {'matches': False, 'error': str(error), 'message': '未能从分享站核对文件。' + str(error)}


def _deliverable_manifest(config, member_id, identity):
    row = _request(config, '/api/deliverables/' + member_id + '/' + identity)
    if 'files' not in row:
        raise ValueError(DELIVERABLE_VERIFY_UNSUPPORTED)
    try:
        return team_hub.clean_deliverable(row)['files']
    except ValueError:
        raise ValueError('分享站返回的成品文件清单有问题，请联系管理员检查。') from None


def _deliverable_files_one_by_one(config, member_id, identity, paths):
    """Older hubs list no files: fetch each path, and let the listed file count reveal files only the hub has."""
    row = _request(config, '/api/deliverables/' + member_id + '/' + identity)
    count = row.get('file_count')
    if type(count) is not int or count < 0:
        raise ValueError('分享站返回的成品信息有问题，请联系管理员检查。')
    remote = {}
    for relative in sorted(paths):
        try:
            with open_deliverable_file(config, member_id, identity, relative) as response:
                digest, size = hashlib.sha256(), 0
                for chunk in iter(lambda: response.read(1024 * 1024), b''):
                    digest.update(chunk)
                    size += len(chunk)
        except RequestError as error:
            if error.status == 404:
                continue
            raise ValueError(str(error)) from None
        except (OSError, HTTPException):
            raise ValueError('从分享站取回文件时连接中断，请稍后重新核对。') from None
        remote[relative] = {'sha256': digest.hexdigest(), 'size': size}
    return remote, max(count - len(remote), 0)


def _deliverable_readback(config, member_id, identity, local, blocked, manifest_supported):
    if manifest_supported:
        return _readback(lambda: _deliverable_manifest(config, member_id, identity), local, blocked)
    try:
        remote, unnamed = _deliverable_files_one_by_one(
            config, member_id, identity, set(local) | {row['path'] for row in blocked})
    except (ValueError, OSError) as error:
        return {'matches': False, 'error': str(error), 'message': '未能从分享站核对文件。' + str(error)}
    result = _file_comparison(local, remote, blocked)
    result['one_by_one'] = True
    if unnamed:
        note = f'分享站多出 {unnamed} 个文件（分享站是旧版，说不出是哪些）。'
        result.update(matches=False, extra_unnamed=unnamed, file_count=len(remote) + unnamed,
                      message=note if result['matches'] else result['message'] + note)
    if result['matches']:
        result['message'] = f'逐个取回核对，和本机一模一样（{len(remote)} 个文件）。'
    return result


def publish_deliverable(home, folder, identity, title, version='', summary='', skills=(), recipe='', confirmed=False,
                        *, allow_omissions=''):
    """Preview, upload missing contents, and read back the saved manifest."""
    home, root = Path(home), Path(folder).expanduser().resolve()
    if not root.is_dir():
        raise ValueError('找不到成品文件夹，请核对位置。')
    if not isinstance(identity, str) or not re.fullmatch(team_hub.DELIVERABLE_ID, identity):
        raise ValueError('成品编号只能用字母、数字、点、横线和下划线，最多 64 个字符。')
    files, blocked, external = _deliverable_files(root)
    manifest = {'title': title, 'version': version, 'summary': summary, 'skills': list(skills), 'recipe': recipe,
                'files': files}
    # File-count, total-size and required-entry limits stop the whole publish.
    if 'index.html' not in files:
        issue = next((row['reason'] for row in blocked if row['path'] == 'index.html'), '')
        raise ValueError('成品文件夹的首页必须叫 index.html，放在最外层。' + issue)
    checked = team_hub.clean_deliverable(manifest)
    if len(json.dumps(manifest, ensure_ascii=False).encode()) > team_hub.MAX_MANIFEST_BODY:
        raise ValueError('成品清单超过 1 MB，请减少文件数量或缩短文件名。')
    code = _omission_code([str(root), identity], blocked)
    result = {'id': identity, 'title': checked['title'], 'file_count': checked['file_count'], 'size': checked['size'],
              'blocked': blocked, 'external': external, 'omission_code': code}
    if not confirmed or allow_omissions != code:
        message = (f'将上架成品「{checked["title"]}」，共 {checked["file_count"]} 个文件，只限团队成员查看。')
        if code:
            message += '请先查看拦下的文件，确认可以省略再上架。'
        return {**result, 'needs_confirmation': True, 'message': message}
    guard(home / '.skill-pilot', home)
    config = _connection(home)
    capabilities = _me(config, capabilities=True)
    member_id = capabilities['member']['id']
    by_digest = {f['sha256']: (root, relative, f['size']) for relative, f in files.items()}
    saved, uploaded = _upload_missing(config, '/api/deliverables/me/' + identity, manifest, by_digest,
                                      read=_read_publication_file)
    # Older hubs keep no per-file list; their files are fetched back one by one instead.
    verification = _deliverable_readback(config, member_id, identity, files, blocked,
                                         capabilities['deliverable_file_manifest'])
    return {**result, 'key': saved['key'], 'uploaded': uploaded, 'verification': verification,
            'matches': verification['matches'], 'message': f'成品「{checked["title"]}」已提交。' + verification['message']}


def _transfer_blobs(items, transfer, max_workers=8):
    if len(items) <= 3 or max_workers == 1:
        try:
            for item in items:
                transfer(item)
        finally:
            blob_transport.close()
        return

    pending = iter(items)
    lock = threading.Lock()
    stopped = threading.Event()

    def worker():
        try:
            while True:
                with lock:
                    item = next(pending, None) if not stopped.is_set() else None
                if item is None:
                    return
                transfer(item)
        except BaseException:
            stopped.set()
            raise
        finally:
            blob_transport.close()

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        for result in as_completed([pool.submit(worker) for _ in range(min(max_workers, len(items)))]):
            result.result()


def _upload_missing(config, route, payload, by_digest, read=None, method='PUT'):
    def upload(digest):
        value = by_digest[digest]
        _upload_blob(config, digest, read(digest, *value) if read else value)

    uploaded = 0
    for attempt in range(3):
        try:
            return _request(config, route, method, payload), uploaded
        except RequestError as error:
            missing = error.body.get('missing') if error.status == 409 else None
            if error.status == 404 and route.startswith('/api/deliverables/'):
                raise ValueError('分享站版本较旧，暂不能上架成品，请联系管理员更新分享站。') from None
            if error.status == 404 and route.startswith('/api/docs/'):
                raise ValueError(DOCS_UNSUPPORTED) from None
            if not isinstance(missing, list) or not missing or any(
                    not isinstance(d, str) or d not in by_digest for d in missing):
                raise
            if attempt == 2:
                break
            unique = tuple(dict.fromkeys(missing))
            _transfer_blobs(unique, upload)
            uploaded += len(unique)
    raise ValueError('上传时有文件未能保存，请稍后重新上架。')


def _upload_blob(config, digest, data):
    from_file = isinstance(data, Path)
    size = data.stat().st_size if from_file else len(data)
    headers = {'Authorization': 'Bearer ' + config['key'], 'Content-Type': 'application/octet-stream',
               'Content-Length': str(size)}
    try:
        with (data.open('rb') if from_file else nullcontext(data)) as stream:
            request = urllib.request.Request(config['url'] + '/api/blobs/me/' + digest, data=stream,
                                             method='PUT', headers=headers)
            with blob_transport.open_response(request, timeout=max(TIMEOUT, 120)) as response:
                response.read(team_hub.MAX_PACK_BODY)
    except urllib.error.HTTPError as error:
        with error:
            try:
                detail = json.loads(error.read(team_hub.MAX_PACK_BODY).decode('utf-8')).get('error')
            except (ValueError, UnicodeError, AttributeError, HTTPException):
                detail = None
        raise RequestError(error.code, _redact(detail, config['key']) if isinstance(detail, str) and detail else
                           '文件没能上传，请稍后重试。') from None
    except (OSError, HTTPException):
        raise ValueError('上传文件时连不上分享站，请检查网络后重试。') from None


def deliverable_detail(home, member_id, identity):
    """The recipe text of one deliverable; files stay with the hub until a viewer asks for them."""
    row = _request(_connection(home), '/api/deliverables/' + member_id + '/' + identity)
    recipe = row.get('recipe', '')
    if not isinstance(recipe, str) or len(recipe.encode()) > team_hub.MAX_RECIPE:
        raise RequestError(502, FORMAT_ERROR)
    return {'recipe': recipe}


def deliverable_manifest(config, member_id, identity, cached=None):
    headers = {'If-None-Match': cached[0]} if cached is not None else {}
    row, tags = _request(config, '/api/deliverables/' + member_id + '/' + identity,
                         headers=headers, conditional=True)
    if row is None:
        if cached is not None and tags == [cached[0]]:
            return cached
        raise RequestError(502, '分享站没有确认成品文件清单的版本。')
    if 'files' not in row:
        return None  # Old hubs still stream their files through the existing route.
    tag = tags[0] if len(tags) == 1 and re.fullmatch(r'"[0-9a-f]{64}"', tags[0]) else None
    try:
        return tag, team_hub.clean_deliverable(row)['files']
    except (ValueError, TypeError, AttributeError):
        raise RequestError(502, '分享站的成品文件清单格式不正确。') from None


def remove_deliverable(home, identity, confirmed=False):
    if not confirmed:
        return {'needs_confirmation': True, 'message': f'将从分享站下架成品「{identity}」，同事就看不到了。'}
    guard(Path(home) / '.skill-pilot', home)
    _request(_connection(home), '/api/deliverables/me/' + urllib.parse.quote(identity, safe=''), 'DELETE')
    return {'message': f'已下架成品「{identity}」。'}


@contextmanager
def open_deliverable_file(config, member_id, identity, path, byte_range=None, *, digest=None):
    """Stream one demo file, optionally requiring the hub's current digest to match."""
    headers = {'Authorization': 'Bearer ' + config['key']}
    if byte_range:
        headers['Range'] = byte_range
    if digest:
        headers['If-Match'] = f'"{digest}"'
    address = (config['url'] + '/api/deliverables/' + member_id + '/' + identity + '/' +
               urllib.parse.quote(path, safe='/'))
    try:
        request = urllib.request.Request(address, headers=headers)
        with blob_transport.open_response(request, timeout=max(TIMEOUT, 60)) as response:
            yield response
    except urllib.error.HTTPError as error:
        error.close()
        raise RequestError(error.code, '成品里没有这个文件，或已经下架。' if error.code == 404 else
                           '请求的文件范围超出文件大小。' if error.code == 416 else
                           '成品已经更新，请重新打开。' if error.code == 412 else
                           '分享站没认出你，请到设置里重新连接。' if error.code == 401 else
                           '分享站暂时没能完成操作，请稍后重试。') from None
    except (OSError, HTTPException):
        raise ValueError('连不上分享站，请检查地址和网络。') from None


def _make_doc_id():
    return 'doc-' + datetime.now(timezone.utc).strftime('%Y%m%d') + '-' + secrets.token_hex(3)


def _infer_doc_title(content, fallback=''):
    for line in content.splitlines():
        stripped = line.strip()
        if stripped.startswith('#'):
            heading = stripped.lstrip('#').strip()
            if heading:
                return heading[:200]
    return fallback[:200]


def _is_link_path(path):
    return path.is_symlink() or is_junction(path)


DOC_SECRET_NAMES = (*SECRET_NAMES, 'team.json', 'settings.json')


def _looks_like_text_secret(raw, extra_secrets=()):
    if not raw or len(raw) > team_hub.MAX_DOC_ATTACHMENT:
        return False
    def matches(text):
        return bool(SECRET_CONTENT.search(text) or any(s and s in text for s in extra_secrets))
    if raw.startswith((b'\xff\xfe', b'\xfe\xff')):
        try:
            if matches(raw.decode('utf-16')):
                return True
        except UnicodeDecodeError:
            pass
    head = raw[:8192]
    if b'\x00' in head:
        if len(head) >= 4 and head.count(b'\x00') >= len(head) // 4:
            for enc in ('utf-16-le', 'utf-16-be'):
                try:
                    if matches(raw.decode(enc, errors='ignore')):
                        return True
                except UnicodeDecodeError:
                    pass
        return False
    return matches(raw.decode('utf-8', errors='replace'))


def _scan_doc_asset(path, relative, files, blocked, seen_folded, extra_secrets=()):
    if _is_link_path(path):
        raise ValueError(f'文档附件「{relative}」是链接，请换成真实文件再上传。')
    if any(fnmatch.fnmatch(path.name.lower(), pattern) for pattern in DOC_SECRET_NAMES):
        blocked.append({'path': relative, 'reason': '文件名像账号或密钥文件，已拦下。'})
        return
    if not path.is_file():
        raise ValueError(f'文档附件「{relative}」无法读取，请核对。')
    size = path.stat().st_size
    if size > team_hub.MAX_DOC_ATTACHMENT:
        raise ValueError(f'文档附件「{relative}」超过 {team_hub.MAX_DOC_ATTACHMENT // 1024 // 1024} MB，请先压缩。')
    raw = path.read_bytes()
    digest = hashlib.sha256(raw)
    if _looks_like_text_secret(raw, extra_secrets):
        blocked.append({'path': relative, 'reason': '内容疑似含有密钥或密码，已拦下。'})
        return
    team_hub.doc_path(relative)
    folded = relative.casefold()
    if folded in seen_folded:
        raise ValueError(f'文档附件「{relative}」与其他附件位置重复，请先整理后再上传。')
    seen_folded.add(folded)
    files[relative] = (digest.hexdigest(), size, raw)


def _read_doc_source(source, assets=(), extra_secrets=()):
    files, blocked, seen_folded = {}, [], set()
    source_title = ''
    content = None
    source_base = None
    if source is not None:
        root = Path(source).expanduser().absolute()
        if _is_link_path(root):
            raise ValueError('文档路径是链接，请直接指定真实的文档文件或文件夹。')
        if root.is_file():
            if any(fnmatch.fnmatch(root.name.lower(), pattern) for pattern in DOC_SECRET_NAMES):
                raise ValueError(f'「{root.name}」文件名像账号或密钥文件，已拦下。')
            if root.stat().st_size > team_hub.MAX_DOC_CONTENT:
                raise ValueError(f'文档正文不能超过 {team_hub.MAX_DOC_CONTENT // 1024} KB。')
            try:
                content = root.read_text(encoding='utf-8')
            except UnicodeError:
                raise ValueError('分享文档正文须为 UTF-8 文本或 Markdown 文件。') from None
            source_title = root.stem
            source_base = root.parent.resolve()
        elif root.is_dir():
            resolved_root = root.resolve()
            source_base = resolved_root
            md_files = sorted(p for p in root.iterdir()
                              if not p.name.startswith('.') and p.suffix.lower() in {'.md', '.markdown'})
            main = next((p for p in md_files if p.name.lower() in {'readme.md', 'index.md'}),
                        md_files[0] if len(md_files) == 1 else None)
            if main is None:
                raise ValueError('文档文件夹里需要有 README.md、index.md，或只放一篇 Markdown 文件作为正文。')
            if _is_link_path(main) or not main.resolve().is_relative_to(resolved_root):
                raise ValueError('正文文档不能是链接或指向文件夹外，请换成真实文件。')
            if any(fnmatch.fnmatch(main.name.lower(), pattern) for pattern in DOC_SECRET_NAMES):
                raise ValueError(f'「{main.name}」文件名像账号或密钥文件，已拦下。')
            if main.stat().st_size > team_hub.MAX_DOC_CONTENT:
                raise ValueError(f'文档正文不能超过 {team_hub.MAX_DOC_CONTENT // 1024} KB。')
            try:
                content = main.read_text(encoding='utf-8')
            except UnicodeError:
                raise ValueError('分享文档正文须为 UTF-8 文本或 Markdown 文件。') from None
            source_title = root.name if main.name.lower() in {'readme.md', 'index.md'} else main.stem
            def walk(folder):
                for entry in sorted(folder.iterdir()):
                    if entry == main:
                        continue
                    relative = entry.relative_to(root).as_posix()
                    if _is_link_path(entry) or not entry.resolve().is_relative_to(resolved_root):
                        raise ValueError(f'文档文件夹里的「{relative}」是链接或指向文件夹外，请换成真实文件再上传。')
                    if any(fnmatch.fnmatch(entry.name.lower(), pattern) for pattern in DOC_SECRET_NAMES):
                        blocked.append({'path': relative, 'reason': '文件名像账号或密钥文件，已拦下。'})
                        continue
                    if entry.name.startswith('.') or entry.name in SKIP_CONTENT | {'__MACOSX'}:
                        continue
                    if entry.is_dir():
                        walk(entry)
                        continue
                    _scan_doc_asset(entry, relative, files, blocked, seen_folded, extra_secrets)
            walk(root)
        else:
            raise ValueError('找不到指定的分享文档文件或文件夹，请核对位置。')
    for item in assets or ():
        if isinstance(item, dict):
            relative = item.get('path', '')
            raw = item.get('bytes')
            if not isinstance(relative, str) or not isinstance(raw, (bytes, bytearray)):
                raise ValueError('文档附件格式不正确。')
            raw = bytes(raw)
            name = Path(relative).name
            if any(fnmatch.fnmatch(name.lower(), pattern) for pattern in DOC_SECRET_NAMES):
                blocked.append({'path': relative, 'reason': '文件名像账号或密钥文件，已拦下。'})
                continue
            if len(raw) > team_hub.MAX_DOC_ATTACHMENT:
                raise ValueError(f'文档附件「{relative}」超过 {team_hub.MAX_DOC_ATTACHMENT // 1024 // 1024} MB，请先压缩。')
            if _looks_like_text_secret(raw, extra_secrets):
                blocked.append({'path': relative, 'reason': '内容疑似含有密钥或密码，已拦下。'})
                continue
            team_hub.doc_path(relative)
            folded = relative.casefold()
            if folded in seen_folded:
                raise ValueError(f'文档附件「{relative}」与其他附件位置重复，请先整理后再上传。')
            seen_folded.add(folded)
            files[relative] = (hashlib.sha256(raw).hexdigest(), len(raw), raw)
        else:
            asset = Path(item).expanduser().absolute()
            if _is_link_path(asset):
                raise ValueError(f'文档附件「{asset.name}」是链接，请换成真实文件再上传。')
            resolved_asset = asset.resolve()
            if source_base is not None and resolved_asset.is_relative_to(source_base):
                relative = resolved_asset.relative_to(source_base).as_posix()
            else:
                relative = asset.name
            _scan_doc_asset(asset, relative, files, blocked, seen_folded, extra_secrets)
    return content, source_title, files, blocked


def _active_doc_secrets(home):
    secrets_list = []
    try:
        cfg = settings(home)
        if cfg and isinstance(cfg.get('key'), str) and len(cfg['key']) >= 12:
            secrets_list.append(cfg['key'])
    except (ValueError, OSError):
        pass
    return tuple(secrets_list)


def publish_doc(home, source=None, identity='', title='', category=None, summary=None, content=None,
                assets=(), confirmed=False, preserve_files=False, merge_files=False,
                expected_connection='', expected_updated_at='', create_only=False):
    """Preview, then publish or update one shared Markdown doc and optional static assets."""
    home = Path(home)
    auto_id = not bool(identity)
    if identity:
        identity = team_hub.clean_doc_id(identity)
    else:
        identity = _make_doc_id()
    extra_secrets = _active_doc_secrets(home)
    read_content, source_title, files, blocked = _read_doc_source(source, assets, extra_secrets)
    body = content if content is not None else read_content
    if body is None:
        raise ValueError('请提供文档正文内容，或指定本地 Markdown 文件。')
    if not isinstance(body, str):
        raise ValueError('文档正文须是文字。')
    final_title = (title or '').strip() or _infer_doc_title(body, source_title)
    manifest = {
        'title': final_title,
        'content': body,
    }
    if category is not None:
        manifest['category'] = category
    if summary is not None:
        manifest['summary'] = summary
    if files or (not preserve_files and not merge_files):
        manifest['files'] = {p: {'sha256': d, 'size': s} for p, (d, s, _) in files.items()}
        if merge_files and files:
            manifest['merge_files'] = True
    if expected_updated_at:
        manifest['expected_updated_at'] = expected_updated_at
    if create_only or auto_id:
        manifest['create_only'] = True
    checked = team_hub.clean_doc(manifest)
    warnings = []
    if any(SECRET_CONTENT.search(checked[field]) or any(s in checked[field] for s in extra_secrets)
           for field in ('title', 'category', 'summary', 'content')):
        warnings.append('文档标题、摘要或正文疑似包含密钥、口令或凭证，请确认已脱敏后再上传。')
    content_bytes = len(checked['content'].encode('utf-8'))
    result = {
        'id': identity,
        'title': checked['title'],
        'category': checked['category'],
        'summary': checked['summary'],
        'content_bytes': content_bytes,
        'file_count': checked['file_count'],
        'size': checked['size'],
        'blocked': blocked,
        'warnings': warnings,
        'preserve_files': bool(preserve_files and not files),
    }
    if not confirmed:
        extra = (f'，附带 {checked["file_count"]} 个附件' + ('（追加到已有附件）' if merge_files else '') if checked['file_count'] else
                 '，保留已有附件' if preserve_files else '')
        return {**result, 'needs_confirmation': True,
                'message': f'将上传分享文档「{checked["title"]}」（正文 {content_bytes / 1024:.1f} KB{extra}）。只限团队成员查看。'}
    guard(home / '.skill-pilot', home)
    config = _connection(home)
    if expected_connection and _connection_version(config)[:16] != expected_connection:
        raise ValueError('分享站连接已经切换，请刷新页面后核对再保存。')
    info = _me(config, capabilities=True)
    if not info['docs_supported']:
        raise ValueError(DOCS_UNSUPPORTED)
    by_digest = {d: data for d, _, data in files.values()}
    attempts = 3 if auto_id else 1
    for attempt in range(attempts):
        try:
            saved, uploaded = _upload_missing(config, '/api/docs/me/' + identity, manifest, by_digest)
            result['id'] = identity
            break
        except RequestError as error:
            if auto_id and error.status == 409 and attempt + 1 < attempts:
                identity = _make_doc_id()
                continue
            raise
    return {**result, 'key': saved['key'], 'created_at': saved['created_at'], 'updated_at': saved['updated_at'],
            'uploaded': uploaded,
            'message': f'已发布分享文档「{checked["title"]}」，同事在团队页「分享文档」里可以查看。'}


def list_docs(home):
    """List shared docs directly from the hub without requiring local skill migration."""
    config = _connection(home)
    info = _me(config, capabilities=True)
    member = info['member']
    data = _catalog(config)
    supported = 'docs' in data or info['docs_supported']
    docs = [{**row, 'mine': row['member']['id'] == member['id']} for row in data.get('docs', [])]
    return {'docs_supported': supported, 'docs': docs}


def doc_detail(home, member_id, identity):
    if not re.fullmatch(r'[0-9a-f]{32}', str(member_id)) or not re.fullmatch(team_hub.DOC_ID, str(identity)):
        raise ValueError('文档地址不正确，请从团队页重新打开。')
    row = _request(_connection(home), '/api/docs/' + member_id + '/' + identity)
    try:
        member = _member(row.get('member'))
        info = team_hub.doc_info(row)
        content = row.get('content')
        if not isinstance(content, str) or len(content.encode('utf-8')) > team_hub.MAX_DOC_CONTENT:
            raise ValueError
        raw_files = row.get('files', [])
        if not isinstance(raw_files, list) or len(raw_files) > team_hub.MAX_DOC_FILES:
            raise ValueError
        files = []
        for entry in raw_files:
            if (not isinstance(entry, dict) or not isinstance(entry.get('path'), str) or
                    type(entry.get('size')) is not int or entry['size'] < 0 or
                    type(entry.get('is_image')) is not bool):
                raise ValueError
            team_hub.doc_path(entry['path'])
            files.append({'path': entry['path'], 'size': entry['size'], 'is_image': entry['is_image']})
        if not isinstance(row.get('created_at'), str) or not isinstance(row.get('updated_at'), str):
            raise ValueError
    except (ValueError, TypeError, KeyError, AttributeError):
        raise RequestError(502, FORMAT_ERROR) from None
    return {'key': 'doc:' + member_id + ':' + identity, 'id': identity, 'member': member,
            **info, 'content': content, 'files': files, 'file_count': len(files),
            'size': row.get('size', len(content.encode('utf-8'))),
            'created_at': row['created_at'], 'updated_at': row['updated_at']}


def remove_doc(home, identity, confirmed=False, expected_connection='', expected_updated_at=''):
    identity = team_hub.clean_doc_id(identity)
    if not confirmed:
        return {'id': identity, 'needs_confirmation': True,
                'message': f'将从分享站删除分享文档「{identity}」，同事将无法继续查看。'}
    guard(Path(home) / '.skill-pilot', home)
    config = _connection(home)
    if expected_connection and _connection_version(config)[:16] != expected_connection:
        raise ValueError('分享站连接已经切换，请刷新页面后核对再删除。')
    info = _me(config, capabilities=True)
    if not info['docs_supported']:
        raise ValueError(DOCS_UNSUPPORTED)
    route = '/api/docs/me/' + urllib.parse.quote(identity, safe='')
    if expected_updated_at:
        route += '?expected_updated_at=' + urllib.parse.quote(expected_updated_at, safe='')
    _request(config, route, 'DELETE')
    return {'id': identity, 'message': f'已删除分享文档「{identity}」。'}


def open_doc_file(home, member_id, identity, path):
    if not re.fullmatch(r'[0-9a-f]{32}', str(member_id)):
        raise RequestError(404, '文档里没有这个附件。')
    try:
        identity = team_hub.clean_doc_id(identity)
        team_hub.doc_path(path)
    except ValueError:
        raise RequestError(404, '文档里没有这个附件。') from None
    config = _connection(home)
    headers = {'Authorization': 'Bearer ' + config['key']}
    address = (config['url'] + '/api/docs/' + member_id + '/' + identity + '/' +
               urllib.parse.quote(path, safe='/'))
    try:
        return urllib.request.build_opener(labels.NoRedirect).open(
            urllib.request.Request(address, headers=headers), timeout=max(TIMEOUT, 60))
    except urllib.error.HTTPError as error:
        error.close()
        raise RequestError(error.code, '文档里没有这个附件，或文档已经删除。' if error.code == 404 else
                           '分享站没认出你，请到设置里重新连接。' if error.code == 401 else
                           '分享站暂时没能完成操作，请稍后重试。') from None
    except (OSError, HTTPException):
        raise ValueError('连不上分享站，请检查地址和网络。') from None


def _clean_discussion_row(row):
    if (not isinstance(row, dict) or not isinstance(row.get('id'), str) or
            not re.fullmatch(r'[0-9a-f]{32}', row['id']) or
            row.get('target_type') not in team_hub.DISCUSSION_TYPES or
            not isinstance(row.get('target_key'), str) or not isinstance(row.get('body'), str) or
            not isinstance(row.get('created_at'), str) or type(row.get('can_delete')) is not bool):
        raise ValueError
    author = _member(row.get('author'))
    reply_id = row.get('reply_to_id', '')
    reply_author = row.get('reply_to_author', '')
    reply_excerpt = row.get('reply_to_excerpt', '')
    reply_deleted = row.get('reply_to_deleted', False)
    if (not isinstance(reply_id, str) or not isinstance(reply_author, str) or
            not isinstance(reply_excerpt, str) or type(reply_deleted) is not bool):
        raise ValueError
    return {
        'id': row['id'],
        'target_type': row['target_type'],
        'target_key': row['target_key'],
        'author': author,
        'body': row['body'],
        'reply_to_id': reply_id,
        'reply_to_author': reply_author,
        'reply_to_excerpt': reply_excerpt,
        'reply_to_deleted': reply_deleted,
        'created_at': row['created_at'],
        'can_delete': row['can_delete'],
    }


def discussions_list(home, target_type, target_key, expected_connection=''):
    if target_type not in team_hub.DISCUSSION_TYPES or not isinstance(target_key, str) or not target_key.strip():
        raise ValueError('请从团队页打开具体的技能、成品或分享文档。')
    config = _connection(home)
    if expected_connection and _connection_version(config)[:16] != expected_connection:
        raise RequestError(409, '分享站连接已经切换，请刷新页面后再查看讨论区。')
    info = _me(config, capabilities=True)
    if not info['discussions_supported']:
        return {'discussions_supported': False, 'target_type': target_type, 'target_key': target_key,
                'comments': [], 'count': 0}
    query = urllib.parse.urlencode({'target_type': target_type, 'target_key': target_key})
    data = _request(config, '/api/discussions?' + query)
    try:
        if not isinstance(data, dict) or not isinstance(data.get('comments'), list):
            raise ValueError
        comments = [_clean_discussion_row(row) for row in data['comments']]
        if any(row['target_type'] != target_type or row['target_key'] != target_key for row in comments):
            raise ValueError
    except (ValueError, TypeError, KeyError, AttributeError):
        raise RequestError(502, FORMAT_ERROR) from None
    return {'discussions_supported': True, 'target_type': target_type, 'target_key': target_key,
            'comments': comments, 'count': len(comments)}


def discussion_post(home, target_type, target_key, body, reply_to_id='', expected_connection=''):
    if target_type not in team_hub.DISCUSSION_TYPES or not isinstance(target_key, str) or not target_key.strip():
        raise ValueError('请从团队页打开具体的技能、成品或分享文档后再留言。')
    text = team_hub.clean_discussion_body(body)
    if reply_to_id is None:
        reply_to_id = ''
    if not isinstance(reply_to_id, str) or (reply_to_id and not re.fullmatch(r'[0-9a-f]{32}', reply_to_id)):
        raise ValueError('要回复的留言编号不正确。')
    guard(Path(home) / '.skill-pilot', home)
    config = _connection(home)
    if expected_connection and _connection_version(config)[:16] != expected_connection:
        raise ValueError('分享站连接已经切换，请刷新页面后再留言。')
    info = _me(config, capabilities=True)
    if not info['discussions_supported']:
        raise ValueError(DISCUSSIONS_UNSUPPORTED)
    payload = {'target_type': target_type, 'target_key': target_key, 'body': text}
    if reply_to_id:
        payload['reply_to_id'] = reply_to_id
    data = _request(config, '/api/discussions', 'POST', payload)
    try:
        comment = _clean_discussion_row(data.get('comment'))
        count = data.get('count')
        if type(count) is not int or count < 0:
            raise ValueError
    except (ValueError, TypeError, KeyError, AttributeError):
        raise RequestError(502, FORMAT_ERROR) from None
    return {'comment': comment, 'count': count, 'message': '留言已发布。'}


def discussion_delete(home, comment_id, expected_connection='', confirmed=True):
    if not isinstance(comment_id, str) or not re.fullmatch(r'[0-9a-f]{32}', comment_id):
        raise ValueError('留言编号不正确。')
    if not confirmed:
        return {'id': comment_id, 'needs_confirmation': True, 'message': f'将删除留言 {comment_id}，删除后无法恢复。'}
    guard(Path(home) / '.skill-pilot', home)
    config = _connection(home)
    if expected_connection and _connection_version(config)[:16] != expected_connection:
        raise ValueError('分享站连接已经切换，请刷新页面后再删除。')
    info = _me(config, capabilities=True)
    if not info['discussions_supported']:
        raise ValueError(DISCUSSIONS_UNSUPPORTED)
    data = _request(config, '/api/discussions/' + comment_id, 'DELETE')
    return {'deleted': True, 'id': comment_id, 'count': data.get('count', 0), 'message': '已删除留言。'}


DISCUSSION_LABELS = {'skill': '技能', 'deliverable': '成品', 'doc': '分享文档'}


def discussion_target(home, target_type, name, author=None):
    """Resolve the skill name or title, deliverable id or doc id typed on the command line to its discussion."""
    if target_type not in team_hub.DISCUSSION_TYPES:
        raise ValueError('留言对象只能是 skill（技能）、deliverable（成品）或 doc（分享文档）。')
    data = _catalog(_connection(home))
    if target_type == 'skill':
        card = _resolve_card(data['cards'], name, author)
        title = next((r['title'] for r in card['listings'] if r.get('title')), card['listings'][0]['name'])
        return {'target_type': 'skill', 'target_key': card['key'], 'title': title}
    label = DISCUSSION_LABELS[target_type]
    rows = [r for r in data.get('deliverables' if target_type == 'deliverable' else 'docs', [])
            if name in {r['id'], r['key'], r['title']} and (author is None or r['member']['name'] == author)]
    if not rows:
        command = 'deliverable-list' if target_type == 'deliverable' else 'doc-list'
        raise ValueError(f'分享站里没有找到{label}「{name}」，可以先运行 skill-pilot team {command} 查看。')
    if len(rows) > 1:
        authors = '、'.join(sorted({r['member']['name'] for r in rows}))
        raise ValueError(f'分享站里有多个{label}「{name}」（发布人：{authors}），请用 --author 指定发布人。')
    row = rows[0]
    return {'target_type': target_type, 'target_key': row['key'], 'title': row['title'],
            'id': row['id'], 'member': row['member']}


def discussion_overview(home):
    """Every skill, deliverable and doc that has comments, busiest first."""
    config = _connection(home)
    if not _me(config, capabilities=True)['discussions_supported']:
        return {'discussions_supported': False, 'targets': []}
    data = _catalog(config)
    counts = data.get('discussion_counts', {})
    targets = []
    for card in data['cards']:
        if counts.get(card['key']):
            row = card['listings'][0]
            targets.append({'target_type': 'skill', 'target_key': card['key'], 'name': row['name'],
                            'title': next((r['title'] for r in card['listings'] if r.get('title')), row['name']),
                            'count': counts[card['key']]})
    for target_type, field in (('deliverable', 'deliverables'), ('doc', 'docs')):
        for row in data.get(field, []):
            if counts.get(row['key']):
                targets.append({'target_type': target_type, 'target_key': row['key'], 'name': row['id'],
                                'title': row['title'], 'author': row['member']['name'], 'count': counts[row['key']]})
    targets.sort(key=lambda t: -t['count'])
    return {'discussions_supported': True, 'targets': targets}


def list_deliverables(home):
    config = _connection(home)
    member = _me(config)
    return {'deliverables': [{**row, 'mine': row['member']['id'] == member['id']}
                             for row in _catalog(config).get('deliverables', [])]}


def verify(home, name, folder, kind=None, author=None):
    """Compare an arbitrary local folder with a current team listing without writing."""
    root = Path(folder).expanduser().resolve()
    if not root.is_dir():
        raise ValueError('找不到本机文件夹，请核对位置。')
    config = _connection(home)
    data = _catalog(config)
    matches = []
    if kind in (None, 'skill'):
        matches += [('skill', row['member'], row['name']) for card in data['cards'] for row in card['listings']
                    if name in {card['key'], row['name'], row.get('title')}]
    if kind in (None, 'deliverable'):
        matches += [('deliverable', row['member'], row['id']) for row in data.get('deliverables', [])
                    if name in {row['key'], row['id']}]
    matches = [row for row in matches if author is None or row[1]['name'] == author]
    if not matches:
        raise ValueError(f'分享站里没有找到「{name}」，请核对名称、成品编号或上架人。')
    if len(matches) != 1:
        authors = '、'.join(sorted({row[1]['name'] for row in matches}))
        raise ValueError(f'分享站里有多个「{name}」（上架人：{authors}），请用 --type 或 --author 指定要核对的版本。')
    kind, member, identity = matches[0]
    skill = kind == 'skill'
    if not skill and not _me(config, capabilities=True)['deliverable_file_manifest']:
        blocked, local = [], {}
        for relative, path in _publication_paths(root, blocked, skill=False):
            local[relative] = _file_fingerprint(path)
        result = _deliverable_readback(config, member['id'], identity, local, blocked, False)
        if 'error' in result:
            raise ValueError(result['error'])
        return {'type': kind, 'name': identity, 'author': member['name'], 'blocked': blocked, **result}
    read_manifest = _skill_manifest if skill else _deliverable_manifest
    remote = read_manifest(config, member['id'], identity)
    blocked, local = [], {}
    for relative, path in _publication_paths(root, blocked, skill=skill):
        entry = _file_fingerprint(path)
        if skill:
            entry['executable'] = (remote[relative]['executable'] if os.name == 'nt' and relative in remote else
                                   bool(path.stat().st_mode & 0o111))
        local[relative] = entry
    return {'type': kind, 'name': identity, 'author': member['name'], 'blocked': blocked,
            **_file_comparison(local, remote, blocked)}


def tag_pack(home, names, title):
    warnings = []
    try:
        skills = operations.load(home)[1]['skills']
        for name in names:
            if name not in skills:
                continue
            try:
                tags.update(home, {'skills': [name], 'add': title})
            except (ValueError, OSError) as error:
                message = str(error) if isinstance(error, ValueError) else '标签文件没能保存。'
                if message not in warnings:
                    warnings.append(message)
    except (ValueError, OSError):
        warnings.append('本机技能名单没能读取。')
    return '没能加上标签：' + '；'.join(warnings) if warnings else ''


def read_blob(response, digest, size, integrity_error, *, digest_error_status=502):
    if (response.status != 200 or response.headers.get('Transfer-Encoding') or
            response.headers.get_all('Content-Length') != [str(size)]):
        raise RequestError(502, FORMAT_ERROR)
    raw = response.read(size)
    if len(raw) != size:
        raise RequestError(502, integrity_error)
    if hashlib.sha256(raw).hexdigest() != digest:
        raise RequestError(digest_error_status, integrity_error)
    return raw


def _download_skill_file(config, route, version, row, path, cache):
    url = config['url'] + route + '/' + row['sha256'] + '?version=' + version
    headers = {'Authorization': 'Bearer ' + config['key']}
    request = urllib.request.Request(url, headers=headers)
    digest, size = row['sha256'], row['size']
    try:
        raw = cache.get(digest, size) if cache is not None else None
        if raw is None:
            with blob_transport.open_response(request, timeout=max(TIMEOUT, 120)) as response:
                raw = read_blob(response, digest, size, '技能有文件没有通过完整性核对，请重新安装。')
            if cache is not None:
                cache.put(digest, raw)
        path.write_bytes(raw)
    except urllib.error.HTTPError as error:
        with error:
            if error.code in {404, 409}:
                raise ValueError('技能已下架或作者发布了新版，请刷新商店后再试。') from None
            if error.code == 401:
                raise ValueError('分享站没认出你，请到设置里重新连接。') from None
            raise ValueError('分享站没能提供这个技能文件，请稍后重试。') from None
    except (OSError, HTTPException):
        raise ValueError('技能文件没能完整下载，请检查网络后重试。') from None


def _skill_package(config, member, name, version=None, *, route=None):
    published = route is None
    route = route or '/api/packages/' + member + '/' + name
    data = _request(config, route + ('?version=' + version if published and version else ''))
    try:
        files = data.get('files')
        files = team_hub.clean_skill_manifest(files) if isinstance(files, dict) else team_hub.clean_files(files)
        actual_version = data.get('version')
        if (data.get('name') != name or (version and actual_version != version) or
                team_hub.package_version(files) != actual_version):
            raise ValueError
    except (ValueError, TypeError):
        raise RequestError(502, FORMAT_ERROR) from None
    return route, files


def _skill_manifest(config, member, name):
    _, files = _skill_package(config, member, name)
    return team_hub.skill_manifest(files)


def package(config, member, name, version, destination, manifest_out=None, *, home=None, route=None):
    route, files = _skill_package(config, member, name, version, route=route)
    manifest = isinstance(files, dict)
    destination = Path(destination)
    destination.mkdir(parents=True)
    if manifest:
        cache = blob_cache.for_home(Path(home).resolve()) if home is not None else None
        downloads, copies = {}, []
        for relative, row in files.items():
            path = destination / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            digest = row['sha256']
            if digest in downloads:
                copies.append((downloads[digest][0], path, row))
            else:
                downloads[digest] = (path, row)

        def download(item):
            path, row = item
            _download_skill_file(config, route, version, row, path, cache)
            path.chmod(0o755 if row['executable'] else 0o644)

        _transfer_blobs(tuple(downloads.values()), download)
        for original, path, row in copies:
            shutil.copyfile(original, path)
            path.chmod(0o755 if row['executable'] else 0o644)
    else:
        for row in files:
            path = destination / row['path']
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(base64.b64decode(row['content']))
            path.chmod(0o755 if row['executable'] else 0o644)
    github.safe_skill(destination)
    if metadata((destination / 'SKILL.md').read_text(encoding='utf-8')).get('name') != name:
        raise ValueError('技能文件里的名称和上架的名称不一致，请联系作者。')
    if manifest_out is not None:
        manifest_out.update(team_hub.skill_manifest(files))
    return destination


def install(home, key, member_id=None):
    home, registry, agents = operations.load(home)
    guard(home / '.skill-pilot', home)
    config, _, cards = _fetch(home)
    card = next((c for c in cards if c['key'] == key), None)
    if card is None:
        raise ValueError('这个技能已经下架。')
    if member_id is not None:
        root = next((r for r in card['listings'] if r['member']['id'] == member_id), None)
        if root is None:
            raise ValueError('这位上架人的技能已经下架。')
        card = {**card, 'listings': [root, *(r for r in card['listings'] if r is not root)]}
    else:
        root = card['listings'][0]
    existing = {'installed': [], 'reuse': [], 'message': '本机已经有了。'}
    if _local(root, registry)[0] in {'installed', 'update'}:
        return existing
    rows, _, skipped = _plan(card, cards, registry)
    if skipped:
        raise ValueError(next(r['reason'] for r in skipped if r['name'] == root['name']))
    title = next((r['title'] for r in card['listings'] if 'title' in r), root['name'])
    with tempfile.TemporaryDirectory(prefix='skill-pilot-team-install-') as temporary:
        items = {}
        for name, row in sorted(rows.items()):
            source = row['source']
            path = Path(temporary) / name
            if source['kind'] == 'files' or 'version' in source:
                manifest = {} if source['kind'] == 'files' and os.name == 'nt' else None
                package(config, row['member']['id'], name, source['version'], path, manifest, home=home)
                if source['kind'] == 'files':
                    origin = {'source': '团队商店', 'team': {'member': row['member']['id'],
                        'member_name': row['member']['name'], 'name': name, 'version': source['version'],
                        'key': team_hub.listing_key(row['member']['id'], row)}}
                    if manifest is not None:
                        origin['team']['executable_paths'] = sorted(relative for relative, f in manifest.items()
                                                                    if f['executable'])
                else:
                    origin = {'source': 'https://github.com/' + source['repository'] + '.git',
                        'repository': source['repository'], 'source_path': source['path'],
                        'commit': source.get('commit', ''), 'confidence': '高',
                        'evidence': '从团队商店读取 GitHub 来源的文件，未执行其中的程序'}
                    if 'tree_sha' in source:
                        origin['tree_sha'] = source['tree_sha']
                items[name] = {'name': name, 'path': str(path), 'source': origin}
            else:
                suffix = source.get('commit')
                if not suffix:
                    remote, _, _ = github.parse_url('https://github.com/' + source['repository'])
                    suffix = github.git(Path(temporary), 'ls-remote', '--exit-code', remote, 'HEAD').split()[0]
                if source['path'] != '.':
                    suffix += '/' + source['path']
                url = 'https://github.com/' + source['repository'] + '/tree/' + urllib.parse.quote(suffix, safe='/')
                download = github.inspect(url)
                try:
                    found = next((s for s in download['skills'] if s['name'] == name and
                                  PurePosixPath(s['repository_path']) == PurePosixPath(source['path'])), None)
                    if found is None:
                        raise ValueError(name + ' 的来源里没有找到指定的技能，请联系上架的同事。')
                    github.safe_skill(Path(found['path']))
                    copytree(found['path'], path, symlinks=True, ignore=shutil.ignore_patterns(*SKIP_CONTENT))
                    items[name] = {**found, 'path': str(path)}
                finally:
                    rmtree(download['temporary'], ignore_errors=True)

        class AlreadyInstalled(ValueError):
            pass

        pending = {}
        def expected():
            current = operations.load(home)[1]
            if _local(root, current)[0] in {'installed', 'update'}:
                raise AlreadyInstalled
            current_rows, reuse, skipped = _plan(card, cards, current)
            if skipped:
                raise ValueError(next(r['reason'] for r in skipped if r['name'] == root['name']))
            if set(current_rows) - items.keys():
                raise ValueError('本机所需技能已经变了，请重试安装。')
            pending.update(rows=current_rows, reuse=sorted(reuse))
            return current

        def mutate(current, checked):
            names = sorted(pending['rows'])
            for name in names:
                item = items[name]
                operations._put(home, current, item, [], [], checked)
                skill = current['skills'][name]
                skill['requires'] = rows[name]['requires']
                if _origin(skill)['kind'] == 'github' and item['source'].get('tree_sha'):
                    skill['base_tree_sha'] = item['source']['tree_sha']
                    skill['base_normalized_tree_sha'] = git_tree(home / '.skill-pilot/bases' / name)
            return names, names, {'installed': names, 'reuse': pending['reuse']}
        try:
            outcome = operations._run(home, registry, agents, expected, '从团队商店安装了「' + title + '」', mutate)
        except AlreadyInstalled:
            return existing
        installed_rows = [rows[n] for n in sorted(pending['rows']) if n in rows]
        replaces, replacement_note = _plan_replaces(
            installed_rows, exclude=set(pending['rows']) | set(pending['reuse']))
        if replaces:
            replaced_local, replace_revision = inspect_replaced_local(home, replaces, include_revision=True)
            if replaced_local:
                outcome['replaced_local'] = replaced_local
                outcome['replace_revision'] = replace_revision
                if replacement_note:
                    outcome['replacement_note'] = replacement_note
        return outcome


def _files(root):
    root = Path(root)
    files, blocked, size = {}, [], 0
    for relative, path in _publication_paths(root, blocked, skill=True):
        if _block_oversize(path, relative, blocked):
            continue
        with path.open('rb') as stream:
            raw = stream.read(team_hub.MAX_BLOB + 1)
        if len(raw) > team_hub.MAX_BLOB:
            raise ValueError('本机技能文件已经变了，请重新预览后再上架。')
        if team_hub.has_secret_content(raw):
            blocked.append({'path': relative, 'reason': '内容疑似含有密钥或密码，已拦下。'})
            continue
        files[relative] = {'sha256': hashlib.sha256(raw).hexdigest(), 'size': len(raw),
                           'executable': bool(path.stat().st_mode & 0o111)}
        size += len(raw)
        if size > team_hub.MAX_SIZE:
            raise ValueError(f'单个技能的文件合计不能超过 {team_hub.MAX_SIZE // 1024 // 1024} MB。')
        if len(files) > team_hub.MAX_FILES:
            raise ValueError(f'单个技能不能超过 {team_hub.MAX_FILES} 个文件。')
    if 'SKILL.md' not in files:
        issue = next((row['reason'] for row in blocked if row['path'] == 'SKILL.md'), '')
        raise ValueError('SKILL.md 缺失或已被拦下，整个技能不能上架。' + issue)
    checked = team_hub.clean_skill_manifest(files)
    return checked, {'count': len(files), 'size': size, 'blocked': blocked}


def _candidates(home, registry, member, cards):
    shared = _owned(cards, member['id'])
    result = {}
    project_map = projects.assigned_map(home)
    config = (sharing._export_config(home, translated_description=True, additional=project_map) if project_map else
              sharing.export_config(home, translated_description=True))
    for row in config['skills']:
        name = row['name']
        skill = registry['skills'][name]
        origin = _origin(skill)
        kind = ('github' if origin['kind'] == 'github' and row['source']['kind'] == 'github' and not row['local_modified'] else
                'lark' if origin['kind'] == 'lark' else 'files')
        unavailable, version = '', None
        if origin['kind'] == 'team' and origin['member'] != member['id']:
            unavailable = '从团队商店装的别人的技能，不能作为自己的技能上架。'
        library = home / '.skill-pilot/store'
        root = library / name
        if not root.resolve().is_relative_to(library.resolve()):
            unavailable = '这个技能位于技能库文件夹外，不能上架。'
        elif not (root / 'SKILL.md').resolve().is_relative_to(root.resolve()):
            unavailable = 'SKILL.md 指向技能文件夹外，不能上架。'
        listed = shared.get(name)
        eligible = (kind == 'files' and not unavailable and origin.get('skip_reason') == 'self_made'
                    and name not in registry.get('external_skills', {}))
        own_open_copy = (not unavailable and name not in registry.get('external_skills', {}) and listed and
                         team_hub.suggestions_open(listed) and origin['kind'] == 'team' and
                         origin['key'] == team_hub.listing_key(member['id'], listed))
        if kind in {'files', 'github'} and not unavailable and listed:
            try:
                files, info = _files(home / '.skill-pilot/store' / name)
                if kind == 'files' or not info['blocked']:
                    version = team_hub.package_version(files)
            except (ValueError, OSError):
                version = ''
        source = dict(row['source'])
        if kind == 'github':
            recorded = skill.get('source', {})
            recorded = recorded if isinstance(recorded, dict) else {}
            tree = (skill.get('base_tree_sha') or recorded.get('tree_sha') or
                    recorded.get('record', {}).get('skillFolderHash'))
            if isinstance(tree, str) and re.fullmatch(r'[0-9a-f]{40}', tree):
                source['tree_sha'] = tree
        previous_versions = set(listed.get('previous_versions') or ()) if listed else set()
        behind_store = bool(listed and listed.get('published_via') == 'suggestion' and
                            version and listed['source'].get('version') and version != listed['source']['version'] and
                            (not row['local_modified'] or version in previous_versions))
        result[name] = {**{k: row[k] for k in ('name', 'title', 'summary', 'group', 'description', 'requires') if k in row},
            'kind': kind, 'listed': bool(listed), 'note': listed.get('note', '') if listed else '',
            'replaces': list(listed.get('replaces', [])) if listed else [],
            'replacement_note': listed.get('replacement_note', '') if listed else '',
            'team_made_editable': bool(eligible or own_open_copy),
            'team_made': (listed.get('team_made', True) if eligible and listed else True if eligible
                          else bool(own_open_copy)),
            'behind_store': behind_store,
            'changed': bool(listed and not behind_store and kind in {'files', 'github'} and (kind != 'github' or version) and
                            (not listed['source'].get('version') or version != listed['source']['version'])),
            'unavailable': unavailable, '_source': source}
    return result


def listing_candidates(home):
    config = _connection(home)
    info = _me(config, capabilities=True)
    member = info['member']
    data = _catalog(config)
    cards = data['cards']
    _, registry, _ = operations.load(home)
    rows = _candidates(home, registry, member, cards)
    shared = _owned(cards, member['id'])
    detected = relations.detect_requires(home, registry, shared)
    for name, row in rows.items():
        row['missing_requires'] = sorted(r['requires'] for r in detected.get(name, [])
                                         if r['requires'] not in shared.get(name, {}).get('requires', []))
    packs = [p for p in data.get('packs', []) if p['member']['id'] == member['id']]
    project_map = projects.assigned_map(home)
    return {'skills': [{k: v for k, v in row.items() if not k.startswith('_')} for name, row in rows.items()
                       if projects.in_use(name, registry['skills'][name], project_map)], 'packs': packs,
            'pack_suggestions': relations.suggest_packs(home, registry, shared, packs) if 'packs' in data else [],
            'packs_supported': 'packs' in data, 'replaces_supported': info['replaces_supported'],
            'team_made_supported': info['team_made_supported']}


def listings_preview(home, skills, rejected=None, packs=None):
    home, registry, agents = operations.load(home)
    revision = operations.revision(home, agents)
    config = _connection(home)
    info = _me(config, capabilities=True)
    member = info['member']
    data = _catalog(config)
    cards = data['cards']
    candidates = _candidates(home, registry, member, cards)
    project_map = projects.assigned_map(home)
    if (not isinstance(skills, list) or not skills or
            any(not isinstance(s, dict) or not isinstance(s.get('name'), str) or s['name'] not in candidates or
                not projects.in_use(s['name'], registry['skills'][s['name']], project_map) for s in skills) or
            len({s['name'] for s in skills}) != len(skills)):
        raise ValueError('请从本机在用的技能里选择要上架的技能。')
    notes = {s['name']: team_hub.short_text(s.get('note', ''), '推荐语') for s in skills}
    team_made = {s['name']: s['team_made'] for s in skills if 'team_made' in s}
    for name, enabled in team_made.items():
        if type(enabled) is not bool or not candidates[name]['team_made_editable']:
            raise ValueError('只有本机标为自制的技能，或从商店装回的本人已开放技能，可以设置是否开放改进建议。')
    if team_made and not info['team_made_supported']:
        raise ValueError('请联系管理员更新分享站后再设置是否开放改进建议。')
    shared = _owned(cards, member['id'])
    replaces_map, rnotes_map, explicit_clear, replaces_explicit = {}, {}, set(), set()
    for s in skills:
        name = s['name']
        if 'replaces' in s or 'replacement_note' in s:
            replaces_explicit.add(name)
        if 'replaces' in s:
            replaces_map[name] = parse_replaces(s['replaces'], own_name=name)
            if not replaces_map[name]:
                explicit_clear.add(name)
        elif name in shared:
            replaces_map[name] = list(shared[name].get('replaces', []))
        else:
            replaces_map[name] = []
        if 'replacement_note' in s:
            rnote = team_hub.short_text(s['replacement_note'], '替代说明').strip()
            if rnote and not replaces_map[name]:
                raise ValueError('填写替代说明前，请先填写替代的旧技能名称。')
            rnotes_map[name] = rnote
        elif 'replaces' not in s and name in shared and replaces_map[name]:
            rnotes_map[name] = shared[name].get('replacement_note', '')
        else:
            rnotes_map[name] = ''
    if any(replaces_map.values()) and not info['replaces_supported']:
        raise ValueError(REPLACES_UNSUPPORTED)
    rejected = [] if rejected is None else rejected
    if (not isinstance(rejected, list) or any(not isinstance(pair, list) or len(pair) != 2 or
            any(not isinstance(n, str) for n in pair) for pair in rejected)):
        raise ValueError('取消的前置依赖须逐对填写技能名称。')
    rejected = {tuple(pair) for pair in rejected}
    detected, requires = {}, {}
    detection_registry = {'skills': dict(registry['skills'])}
    auto = {}
    selected = set(notes)
    pending = list(sorted(selected))
    while pending:
        detected.update(relations.detect_requires(home, detection_registry, pending))
        batch, pending = pending, []
        for parent in batch:
            skill = registry['skills'].get(parent, {})
            requires[parent] = sorted(set(skill.get('requires', [])) | {r['requires'] for r in detected.get(parent, [])
                                                                      if (parent, r['requires']) not in rejected})
            if parent in registry['skills']:
                detection_registry['skills'][parent] = {**skill, 'requires': requires[parent]}
            for dependency in requires[parent]:
                if dependency in shared and dependency not in selected:
                    continue
                auto.setdefault(dependency, set()).add(parent)
                if dependency not in selected:
                    selected.add(dependency)
                    pending.append(dependency)
    payload, public, errors = {}, {}, {}
    for name in sorted(selected):
        row = candidates.get(name)
        if row is None:
            errors[name] = '本机缺少这个所需技能。'
            continue
        if row['unavailable']:
            errors[name] = row['unavailable']
            continue
        listing = {k: row[k] for k in ('name', 'title', 'summary', 'group', 'description', 'requires') if k in row}
        listing['requires'] = requires[name]
        listing['note'] = notes.get(name, '')
        if info['team_made_supported']:
            listing['team_made'] = team_made.get(name, row['team_made'])
        if name in replaces_map:
            if replaces_map[name]:
                listing['replaces'] = replaces_map[name]
            if rnotes_map.get(name):
                listing['replacement_note'] = rnotes_map[name]
        elif name in shared and shared[name].get('replaces'):
            listing['replaces'] = list(shared[name]['replaces'])
            if shared[name].get('replacement_note'):
                listing['replacement_note'] = shared[name]['replacement_note']
        files_info = {'count': 0, 'size': 0, 'blocked': []}
        version = None
        download_note = ''
        compare_preserved = None
        try:
            if row['kind'] == 'files':
                local_files, local_info = _files(home / '.skill-pilot/store' / name)
                local_version = team_hub.package_version(local_files)
                same_as_online = bool(name in shared and shared[name]['source'].get('kind') == 'files' and
                                      shared[name]['source'].get('version') == local_version)
                if info['suggestions_supported'] and name in shared and (row.get('behind_store') or same_as_online):
                    listing['source'] = {'kind': 'files', 'preserve_files': True}
                    if row.get('behind_store') and 'description' in shared[name]:
                        listing['description'] = shared[name]['description']
                    version = shared[name]['source'].get('version')
                    if same_as_online and not row.get('behind_store'):
                        compare_preserved = local_files
                    files_info = {'count': shared[name]['source'].get('file_count', 0),
                                  'size': shared[name]['source'].get('size', 0), 'blocked': local_info['blocked']}
                else:
                    files, files_info = local_files, local_info
                    listing['source'] = {'kind': 'files', 'files': files}
                    version = local_version
            else:
                listing['source'] = dict(row['_source']) if row['kind'] == 'github' else {'kind': 'lark'}
                if row['kind'] == 'github':
                    try:
                        files, files_info = _files(home / '.skill-pilot/store' / name)
                        if not files_info['blocked']:
                            listing['source']['files'] = files
                            version = team_hub.package_version(files)
                    except (ValueError, OSError) as error:
                        files_info['blocked'].append({'path': '整个技能文件夹', 'reason': (
                            str(error) if isinstance(error, ValueError) else '技能文件没能完整读取。')})
                    if version is None:
                        download_note = '同事装的时候从 GitHub 下载。'
            listing = team_hub.clean_listing(listing)
            if name in replaces_explicit:
                payload[name] = ({**listing, 'replaces': []}
                                 if (name in explicit_clear and info['replaces_supported']) else listing)
            else:
                # Omit replaces/replacement_note when not edited so the hub preserves latest server values.
                payload[name] = {k: v for k, v in listing.items() if k not in {'replaces', 'replacement_note'}}
            if (info['suggestions_supported'] and row['kind'] == 'files' and name in shared and
                    not payload[name]['source'].get('preserve_files') and shared[name]['source'].get('version')):
                payload[name]['expected_version'] = shared[name]['source']['version']
            public[name] = {**{k: v for k, v in listing.items() if k != 'source'},
                            'title': listing.get('title', name), 'kind': row['kind'],
                            'auto': sorted(auto.get(name, set())), 'files': files_info, 'version': version,
                            **({'download_note': download_note} if download_note else {}),
                            '_compare_preserved': compare_preserved}
        except (ValueError, OSError) as error:
            errors[name] = str(error) if isinstance(error, ValueError) else '技能文件没能完整读取，请检查后重试。'
    while True:
        before = len(errors)
        for name in selected - errors.keys():
            missing = set(requires.get(name, [])) & errors.keys()
            if missing:
                errors[name] = '所需技能不能上架：' + '、'.join(sorted(missing))
        if len(errors) == before:
            break
    valid = sorted(selected - errors.keys())
    saved = {'listings': [payload[n] for n in valid], 'revision': revision, 'connection': _connection_version(config)}
    result = {'listings': [public[n] for n in valid], 'errors': [{'name': n, 'reason': r} for n, r in sorted(errors.items())],
              'detected': [{'skill': n, **r, 'adopted': (n, r['requires']) not in rejected}
                           for n in sorted(selected) for r in detected.get(n, [])],
              'packs': [], 'packs_supported': 'packs' in data, 'replaces_supported': info['replaces_supported'],
              'message': f'可上架 {len(valid)} 个，不能上架 {len(errors)} 个。'}
    omitted = {n: public[n]['files']['blocked'] for n in valid if public[n]['files']['blocked']}
    saved['omitted'] = omitted
    saved['compare_preserved'] = {n: local for n, row in public.items()
                                  if (local := row.pop('_compare_preserved')) is not None and n in valid}
    result['omission_code'] = _omission_code([saved['connection'], valid], omitted)
    if 'packs' in data:
        existing = [p for p in data['packs'] if p['member']['id'] == member['id']]
        if packs is None:
            proposed = [*existing, *relations.suggest_packs(home, registry, set(valid) | shared.keys(), existing)]
        else:
            proposed = team_hub.clean_packs(packs)
            involved = selected | {n for p in proposed for n in p['skills']}
            identities = {p['id'] for p in proposed}
            proposed = [{**p, 'skills': [n for n in p['skills'] if n not in errors]} for p in proposed]
            proposed = [p for p in proposed if len(p['skills']) >= 2]
            proposed += [p for p in existing if p['id'] not in identities and not involved.intersection(p['skills'])]
        checked = team_hub.clean_packs(proposed, {**shared, **{n: payload[n] for n in valid}})
        saved['packs'] = checked
        result['packs'] = [{**p, **({'why': original['why']} if 'why' in original else {}),
                            'existing': any(old['id'] == p['id'] for old in existing)}
                           for p, original in zip(checked, proposed)]
    return saved, result


def _read_publication_file(digest, root, relative, size):
    try:
        path = (root / relative).resolve()
        if path.is_relative_to(root.resolve()) and path.is_file():
            with path.open('rb') as stream:
                raw = stream.read(size + 1)
            if len(raw) == size and hashlib.sha256(raw).hexdigest() == digest:
                return raw
    except (OSError, RuntimeError):
        pass
    raise ValueError('本机文件已经变了或没能读取，请重新预览后再上架。')


def listings_apply(home, review, *, allow_omissions=False):
    home, _, agents = operations.load(home)
    guard(home / '.skill-pilot', home)
    if operations.revision(home, agents) != review['revision']:
        raise ValueError('本机技能文件已经变了，请重新预览后再上架。')
    config = _connection(home)
    if _connection_version(config) != review['connection']:
        raise ValueError('分享站设置已经变了，请重新预览。')
    if not review['listings']:
        raise ValueError('没有可以上架的技能，请先处理预览里的原因。')
    omitted = review.get('omitted', {})
    if omitted and allow_omissions is not True:
        raise ValueError('有文件已被拦下，请先确认可以省略这些文件再上架。')
    capabilities = _me(config, capabilities=True)
    payload = copy.deepcopy({k: review[k] for k in ('listings', 'packs') if k in review})
    # The manifest is larger than the inline file metadata, so this budget is conservative.
    wire_size = len(json.dumps(payload, ensure_ascii=False).encode('utf-8'))
    by_digest = {}
    for row in payload['listings']:
        files = row['source'].get('files')
        if files is None:
            continue
        root = home / '.skill-pilot/store' / row['name']
        size = sum(f['size'] for f in files.values())
        encoded_size = sum(4 * ((f['size'] + 2) // 3) for f in files.values())
        if (len(files) <= team_hub.INLINE_MAX_FILES and size <= team_hub.INLINE_MAX_SIZE and
                wire_size + encoded_size <= MAX_BODY):
            # A small skill stays visible on older dashboards even when published with a large one.
            row['source']['files'] = [
                {'path': path, 'content': base64.b64encode(
                    _read_publication_file(f['sha256'], root, path, f['size'])).decode('ascii'),
                 'executable': f['executable']} for path, f in files.items()]
            wire_size += encoded_size
        else:
            for relative, f in files.items():
                by_digest[f['sha256']] = (root, relative, f['size'])
    route = '/api/listings/me'
    if by_digest:
        if not capabilities['skill_file_upload']:
            raise ValueError('这次上架的技能文件较多或较大，请联系管理员更新分享站后重试。')
        result, _ = _upload_missing(config, route, payload, by_digest, read=_read_publication_file)
    else:
        result = _request(config, route, 'PUT', payload)
    member_id = capabilities['member']['id']
    verification = []
    for row in review['listings']:
        name, source = row['name'], row['source']
        local = source.get('files', review.get('compare_preserved', {}).get(name))
        if local is not None:
            checked = _readback(lambda: _skill_manifest(config, member_id, name), local, omitted.get(name, ()))
            verification.append({'name': name, **checked})
        elif omitted.get(name):
            paths = [f['path'] for f in omitted[name]]
            verification.append({'name': name, 'matches': False, 'unchecked': paths,
                                 'message': '只提交了上架说明，未能核对：' + '、'.join(paths) + '。'})
    message = f'已提交 {len(payload["listings"])} 个技能。'
    if len(verification) < len(payload['listings']):
        message += '只提交了上架说明的技能未核对文件。'
    if len(verification) == 1 and verification[0]['matches'] and len(payload['listings']) == 1:
        message += verification[0]['message']
    else:
        message += ' '.join(f'{row["name"]}：{row["message"]}' for row in verification)
    return {**result, 'verification': verification, 'matches': all(row['matches'] for row in verification),
            'message': message}


def update_listing(home, name, connection):
    """Refresh one owned listing without changing its note or pack membership."""
    guard(Path(home) / '.skill-pilot', home)
    if _connection_version(_connection(home)) != connection:
        raise ValueError('分享站连接已经变了，请回到我的上架重新更新。')
    _, member, cards = _fetch(home)
    owned = _owned(cards, member['id'])
    if name not in owned:
        raise ValueError('这个技能已不在我的上架中，请刷新列表。')
    saved, result = listings_preview(home, [{'name': name, 'note': owned[name].get('note', '')}], packs=[])
    if saved['connection'] != connection:
        raise ValueError('分享站连接已经变了，请回到我的上架重新更新。')
    if result['errors']:
        raise ValueError('；'.join(row['name'] + '：' + row['reason'] for row in result['errors']))
    if len(result['listings']) != 1 or result['listings'][0]['name'] != name:
        raise ValueError('有新增的前置依赖需要核对，请单独点击这个技能的「上架新版」。')
    row = result['listings'][0]
    if row['files']['blocked'] or not row['version']:
        raise ValueError('技能文件不能完整上传，请单独点击「上架新版」查看原因。')
    # Omitting packs preserves the hub's current packs, including concurrent edits.
    saved.pop('packs', None)
    if owned[name]['source'].get('version') == row['version']:
        if name in saved['compare_preserved']:
            config = _connection(home)
            if _connection_version(config) != connection:
                raise ValueError('分享站连接已经变了，请回到我的上架重新更新。')
            check = _readback(lambda: _skill_manifest(config, member['id'], name), saved['compare_preserved'][name])
            if not check['matches']:
                raise ValueError(check['message'])
        return
    applied = listings_apply(home, saved)
    if not applied['matches']:
        raise ValueError(applied['message'])


def packs_apply(home, packs):
    guard(Path(home) / '.skill-pilot', home)
    config, member, data = _fetch(home, with_packs=True)
    if 'packs' not in data:
        raise ValueError(PACKS_UNSUPPORTED)
    checked = team_hub.clean_packs(packs, _owned(data['cards'], member['id']))
    result = _request(config, '/api/packs/me', 'PUT', {'packs': checked})
    return {**result, 'message': '技能包已保存。'}


def listings_remove(home, names, confirmed=True, replaced_by=None, replacement_note=None):
    if confirmed:
        guard(Path(home) / '.skill-pilot', home)
    config = _connection(home)
    info = _me(config, capabilities=True)
    member = info['member']
    cards = _catalog(config)['cards']
    rows = _owned(cards, member['id'])
    if (not isinstance(names, list) or not names or
            any(not isinstance(n, str) or n not in rows for n in names)):
        raise ValueError('请从自己上架的技能里选择要下架的技能。')
    pending, order = set(names), []
    parents = [n for n, row in rows.items() if n not in pending and set(row['requires']) & pending]
    if parents:
        raise ValueError('这些上架的技能仍需要它们：' + '、'.join(sorted(parents)))
    if replaced_by is not None and not isinstance(replaced_by, str):
        raise ValueError('推荐替代的新技能名称格式不正确。')
    if replacement_note is not None and not isinstance(replacement_note, str):
        raise ValueError('替代说明须是文字。')
    replaced_by = (replaced_by or '').strip()
    replacement_note = team_hub.short_text(replacement_note, '替代说明').strip() if (replacement_note or '').strip() else ''
    existing_links = sorted(
        n for n, row in rows.items()
        if n not in pending and set(row.get('replaces', [])) & pending
    )
    if replaced_by or replacement_note:
        if not info['replaces_supported']:
            raise ValueError(REPLACES_UNSUPPORTED)
        if replaced_by:
            if replaced_by not in rows or replaced_by in pending:
                raise ValueError('请选择你已上架且本次不下架的另一个技能作为推荐替代技能。')
            # Pre-validate combined replaces cap before deleting any listing in a batch.
            team_hub.clean_replaces([*rows[replaced_by].get('replaces', []), *sorted(pending)], own_name=replaced_by)
        elif not existing_links:
            raise ValueError('填写替代说明时，请同时指定推荐替代的新技能。')
    if not confirmed:
        message = f'将从分享站下架 {len(names)} 个技能：' + '、'.join(sorted(names)) + '。同事已经安装的不受影响。'
        if replaced_by:
            target_title = rows[replaced_by].get('title', replaced_by)
            message += f'同时关联推荐替代技能「{target_title}」' + (f'（{replacement_note}）' if replacement_note else '') + '。'
        elif existing_links:
            linked_titles = '、'.join(rows[n].get('title', n) for n in existing_links)
            message += f'已关联的新技能（{linked_titles}）会继续保留替代提示' + (f'，并更新说明为「{replacement_note}」' if replacement_note else '') + '。'
        return {'names': sorted(names), 'needs_confirmation': True,
                **({'replaced_by': replaced_by} if replaced_by else {}),
                **({'replacement_note': replacement_note} if replacement_note else {}),
                **({'existing_replacements': existing_links} if existing_links else {}),
                'message': message}
    while pending:
        ready = sorted(n for n in pending if not any(n in rows[p]['requires'] for p in pending - {n}))
        if not ready:
            # The hub deletes one listing at a time. Break only the internal
            # edges of a cycle whose entire membership is being removed.
            replacements = []
            for name in sorted(pending):
                row = copy.deepcopy(rows[name])
                row['requires'] = [n for n in row['requires'] if n not in pending]
                if 'version' in row['source']:
                    data = _request(config, '/api/packages/' + member['id'] + '/' + name + '?version=' + row['source']['version'])
                    files = team_hub.clean_files(data.get('files'))
                    if team_hub.package_version(files) != row['source']['version']:
                        raise RequestError(502, FORMAT_ERROR)
                    row['source'] = {k: v for k, v in row['source'].items() if k not in {'version', 'file_count', 'size'}}
                    row['source']['files'] = files
                replacements.append(team_hub.clean_listing(row))
            _request(config, '/api/listings/me', 'PUT', {'listings': replacements})
            order.extend(sorted(pending))
            break
        order.extend(ready)
        pending.difference_update(ready)
    for name in order:
        body = None
        if replaced_by:
            body = {'replaced_by': replaced_by, **({'replacement_note': replacement_note} if replacement_note else {})}
        elif replacement_note and any(name in rows[other].get('replaces', []) for other in existing_links):
            body = {'replacement_note': replacement_note}
        _request(config, '/api/listings/me/' + name, 'DELETE', body)
    return {'message': '技能已下架。', **({'replaced_by': replaced_by} if replaced_by else {})}


def publish(home, names, notes=None, rejected=None, skip_packs=(), confirmed=False, pack=None,
            replaces=None, clear_replaces=(), replacement_notes=None, *, allow_omissions=''):
    """Command-line publishing: the dashboard preview, then upload and read back."""
    notes = notes or {}
    replaces = replaces or {}
    clear_replaces = set(clear_replaces or ())
    replacement_notes = replacement_notes or {}
    if set(notes) - set(names):
        raise ValueError('推荐语只能写给这次要上架的技能。')
    if set(replaces) - set(names):
        raise ValueError('替代的旧技能只能标记给这次要上架的技能。')
    if clear_replaces - set(names):
        raise ValueError('清除替代标记只能用于这次要上架的技能。')
    if set(replacement_notes) - set(names):
        raise ValueError('替代说明只能写给这次要上架的技能。')
    if clear_replaces & set(replaces):
        raise ValueError('同一个技能不能同时设置和清除替代旧技能。')
    skills = []
    for n in names:
        item = {'name': n, **({'note': notes[n]} if notes.get(n) else {})}
        if n in clear_replaces:
            item['replaces'] = []
            item['replacement_note'] = ''
        elif n in replaces:
            item['replaces'] = parse_replaces(replaces[n], own_name=n)
        if n in replacement_notes:
            item['replacement_note'] = replacement_notes[n]
        skills.append(item)
    saved, result = listings_preview(home, skills, rejected)
    if skip_packs or pack is not None:
        unknown = set(skip_packs) - {p['id'] for p in result['packs']}
        if unknown:
            raise ValueError('预览里没有这些技能包：' + '、'.join(sorted(unknown)))
        packs = [{k: p[k] for k in ('id', 'title', 'note', 'skills') if k in p}
                 for p in result['packs'] if p['id'] not in skip_packs]
        if pack is not None:
            if not result['packs_supported']:
                raise ValueError('分享站版本较旧，暂不能整理技能包，请联系管理员更新分享站。')
            title = tags.clean_tag(pack)
            # The same title means the same pack: named skills join it, nothing leaves it.
            mine = next((p for p in packs if p['title'] == title), None) or {
                'id': 'pack-' + hashlib.sha256(title.encode()).hexdigest()[:10], 'title': title, 'skills': []}
            mine['skills'] = list(dict.fromkeys([*mine['skills'], *names]))
            if len(mine['skills']) < 2:
                raise ValueError('技能包至少要有 2 个技能，请多列一个再试。')
            # A skill sits in one pack only, so the named ones leave any other pack.
            others = [{**p, 'skills': [n for n in p['skills'] if n not in names]} for p in packs if p is not mine]
            packs = [p for p in others if len(p['skills']) >= 2] + [mine]
        saved, result = listings_preview(home, skills, rejected, packs)
        if pack is not None:
            failed = set(names) & {row['name'] for row in result['errors']}
            if failed and confirmed:
                raise ValueError('技能包里的这些技能不能上架，这次没有上传：' + '、'.join(sorted(failed)) + '。请先看预览里的原因。')
            for row in result['packs']:
                row['requested'] = row['id'] == mine['id']
    code = result['omission_code']
    if not confirmed or allow_omissions != code:
        return {**result, 'needs_confirmation': bool(result['listings'])}
    applied = listings_apply(home, saved, allow_omissions=True) if code else listings_apply(home, saved)
    _, member, cards = _fetch(home)
    shared = _owned(cards, member['id'])
    missing = [row['name'] for row in result['listings'] if row['name'] not in shared or
               (row['version'] and shared[row['name']]['source'].get('version') != row['version']) or
               ((row['name'] in replaces or row['name'] in clear_replaces) and
                shared[row['name']].get('replaces', []) != row.get('replaces', []))]
    if missing and applied['matches']:
        raise ValueError('上架后分享站没有读到这些技能的新版本：' + '、'.join(missing) + '，请稍后重试。')
    return {**result, 'published': [row['name'] for row in result['listings']],
            **{k: applied[k] for k in ('verification', 'matches', 'message')}}


def unpublish(home, names, confirmed=False, replaced_by=None, replacement_note=None):
    result = listings_remove(home, names, confirmed, replaced_by=replaced_by, replacement_note=replacement_note)
    if not confirmed:
        return result
    _, member, cards = _fetch(home)
    owned = _owned(cards, member['id'])
    left = sorted(set(names) & owned.keys())
    if left:
        raise ValueError('分享站上还能看到这些技能：' + '、'.join(left) + '，请稍后重试。')
    message = f'已下架 {len(names)} 个技能，分享站上已经看不到了。'
    if replaced_by and replaced_by in owned:
        message += f'已将替代提示关联到「{owned[replaced_by].get("title", replaced_by)}」。'
    return {'names': sorted(names), **({'replaced_by': replaced_by} if replaced_by else {}), 'message': message}


def _resolve_card(cards, name, author=None):
    matches = [c for c in cards if c['key'] == name or any(name in {r['name'], r.get('title')} for r in c['listings'])]
    if author is not None:
        matches = [c for c in matches if any(r['member']['name'] == author for r in c['listings'])]
    if not matches:
        raise ValueError(f'团队商店里没有找到「{name}」，可以先运行 skill-pilot team list 查看。')
    if len(matches) > 1:
        authors = '、'.join(sorted({c['listings'][0]['member']['name'] for c in matches}))
        raise ValueError(f'团队商店里有多个「{name}」（上架人：{authors}），请用 --author 指定上架人。')
    return matches[0]


def _suggestion_connection(home: Path, *, needs_team_made=False) -> tuple[dict, dict]:
    config = _connection(home)
    info = _me(config, capabilities=True)
    if not info['suggestions_supported']:
        raise ValueError(SUGGESTIONS_UNSUPPORTED)
    if needs_team_made and not info['team_made_supported']:
        raise ValueError('请联系管理员更新分享站，再使用团队自制技能的改进功能。')
    return config, info['member']


def _preserve_windows_modes(files, baseline):
    # Windows cannot represent the Unix execute bits of a downloaded script.
    if os.name == 'nt':
        for path in files.keys() & baseline.keys():
            files[path]['executable'] = baseline[path]['executable']


def _suggestion_root(home, name):
    folder = home / '.skill-pilot/store'
    root = folder / name
    if not root.resolve().is_relative_to(folder):
        raise ValueError('这个技能位于技能库之外，无法提交改动。')
    return root


def suggestion_preview(home: Path, card_key: str, message: str = '', *, author: str | None = None) -> tuple[dict, dict]:
    config, member = _suggestion_connection(home, needs_team_made=True)
    card = _resolve_card(_catalog(config)['cards'], card_key, author)
    row = card['listings'][0]
    target, name = row['member']['id'], row['name']
    if row['source']['kind'] != 'files':
        raise ValueError(team_hub.FILES_ONLY)
    if member['id'] == target:
        raise ValueError(team_hub.OWN_SKILL)
    if not team_hub.suggestions_open(row):
        raise ValueError('原作者未开放这个技能的改进建议。')
    home, registry, agents = operations.load(home)
    state, local_name = _local(row, registry)
    root = _suggestion_root(home, local_name)
    if not _can_suggest(row, state, registry['skills'].get(local_name, {})) or not root.is_dir():
        raise ValueError('请先安装并保留这位作者上架的技能，再提交本机的改动。')
    revision = operations.revision(home, agents)
    github.safe_skill(root)
    files, info = _files(root)
    manifest = files['SKILL.md']
    try:
        text = _read_publication_file(manifest['sha256'], root, 'SKILL.md', manifest['size']).decode('utf-8')
    except UnicodeDecodeError:
        raise ValueError('SKILL.md 的文字编码不正确，请保存为 UTF-8 后重试。') from None
    if metadata(text).get('name') != name:
        raise ValueError('技能文件里的名称和上架的名称不一致。')
    published_version = row['source']['version']
    installed_origin = _origin(registry['skills'][local_name])
    installed_version = (installed_origin.get('version')
                         if installed_origin.get('kind') == 'team' and installed_origin.get('member') == target
                         and installed_origin.get('name') == name else '')
    base = installed_version if isinstance(installed_version, str) and re.fullmatch(r'[0-9a-f]{64}', installed_version) else published_version
    old = {}
    with tempfile.TemporaryDirectory(prefix='skill pilot suggestion ') as tmp:
        published = package(config, target, name, published_version, Path(tmp) / 'published', manifest_out=old, home=home)
        _preserve_windows_modes(files, old)
        blocked_existing = sorted(item['path'] for item in info['blocked'] if item['path'] in old)
        if blocked_existing:
            raise ValueError('这些本机文件疑似包含密钥或密码已被拦下，为避免误删线上已有文件，请先清理敏感内容后再提交：' +
                             '、'.join(blocked_existing))
        version = team_hub.package_version(files)
        if version == base:
            if base != published_version:
                raise ValueError('本机还没有修改这个技能的内容；原作者已发布新版，请先更新后再修改并提交。')
            raise ValueError(team_hub.NO_CHANGES)
        if version == published_version:
            raise ValueError(team_hub.NO_CHANGES)
        comparison = team_hub.suggestion_diff(
            old, files, lambda path: (published / path).read_bytes(),
            lambda path: _read_publication_file(files[path]['sha256'], root, path, files[path]['size']))
    base_revision = row.get('revision') if base == published_version else None
    saved = {'target_member_id': target, 'skill_name': name, 'card_key': card['key'], 'base_version': base,
             'version': version, 'files': files, 'local_name': local_name, 'revision': revision,
             'connection': _connection_version(config), 'blocked': info['blocked']}
    result = {'skill_name': name, 'title': row.get('title', name), 'target_member_name': row['member']['name'],
              'base_version': base, 'base_revision': base_revision, 'current_version': published_version,
              'stale': base != published_version, 'file_count': len(files), 'size': info['size'],
              'blocked': info['blocked'], **comparison, 'needs_confirmation': True,
              'message': team_hub.suggestion_text(message) if message else '请核对文件改动，确认后提交给原作者。'}
    return saved, result


def suggestion_submit(home: Path, saved: dict, message: str) -> dict:
    guard(home / '.skill-pilot', home)
    message = team_hub.suggestion_text(message)
    home, registry, agents = operations.load(home)
    config = _connection(home)
    if _connection_version(config) != saved['connection']:
        raise ValueError('分享站设置已经变了，请重新预览。')
    if operations.revision(home, agents) != saved['revision']:
        raise ValueError('本机技能文件已经变了，请重新预览后再提交。')
    name = saved['local_name']
    if name not in registry['skills'] or name != saved['skill_name'] or not re.fullmatch(team_hub.NAME, name):
        raise ValueError('技能名称已经变了，请重新预览。')
    skill = registry['skills'][name]
    origin = _origin(skill)
    if (skill.get('withdrawn') or origin['kind'] != 'team' or origin['member'] != saved['target_member_id'] or
            origin['name'] != name):
        raise ValueError('本机技能与原作者的上架记录不一致，请重新预览。')
    root = _suggestion_root(home, name)
    files, _ = _files(root)
    _preserve_windows_modes(files, saved['files'])
    if files != saved['files']:
        raise ValueError('本机技能文件已经变了，请重新预览后再提交。')
    by_digest = {f['sha256']: (root, path, f['size']) for path, f in files.items()}
    payload = {k: saved[k] for k in ('target_member_id', 'skill_name', 'base_version')}
    created, _ = _upload_missing(config, '/api/suggestions', {**payload, 'message': message, 'files': files},
                                 by_digest, read=_read_publication_file, method='POST')
    return {**created, 'message': '改进建议已提交，等待原作者审核。'}


def suggestions_list(home: Path, role: str = 'all', status: str = 'pending', skill: str = '') -> dict:
    config = _connection(home)
    if not _me(config, capabilities=True)['suggestions_supported']:
        return {'supported': False, 'suggestions': []}
    query = urllib.parse.urlencode({'role': role, 'status': status, **({'skill': skill} if skill else {})})
    return {**_request(config, '/api/suggestions?' + query), 'supported': True}


def _suggestion_route(suggestion_id: str) -> str:
    if not isinstance(suggestion_id, str) or not re.fullmatch('[0-9a-f]{32}', suggestion_id):
        raise ValueError('建议编号不正确。')
    return '/api/suggestions/' + suggestion_id


def suggestion_detail(home: Path, suggestion_id: str) -> dict:
    config, _ = _suggestion_connection(home)
    return _request(config, _suggestion_route(suggestion_id))


def suggestion_export(home: Path, suggestion_id: str) -> dict:
    config = _connection(home)
    if not _me(config, capabilities=True)['team_made_supported']:
        raise ValueError('请联系管理员更新分享站，再导出完整文件。')
    route = _suggestion_route(suggestion_id)
    detail = _request(config, route)
    name, member, current, proposed = (detail.get(k, '') for k in
                                      ('skill_name', 'target_member_id', 'current_version', 'version'))
    if (not re.fullmatch(team_hub.NAME, name) or not re.fullmatch(r'[0-9a-f]{32}', member) or
            not all(re.fullmatch(r'[0-9a-f]{64}', v) for v in (current, proposed))):
        raise ValueError('找不到当前上架的完整文件，无法导出两份技能。')
    root = Path(tempfile.mkdtemp(prefix='skill-pilot-review-'))
    try:
        package(config, member, name, proposed, root / 'proposed', route=route + '/package')
        package(config, member, name, current, root / 'current')
    except BaseException:
        rmtree(root)
        raise
    return {**detail, 'export': {'root': str(root), 'current': str(root / 'current'),
                                  'proposed': str(root / 'proposed')}}


def suggestion_accept(home: Path, suggestion_id: str, review_note: str = '', allow_stale: bool = False,
                      expected_current_version: str = '', *, release_note: str = '') -> dict:
    guard(home / '.skill-pilot', home)
    config, _ = _suggestion_connection(home, needs_team_made=True)
    payload = {'review_note': review_note, 'allow_stale': allow_stale}
    if expected_current_version:
        payload['expected_current_version'] = expected_current_version
    if release_note != '':
        payload['release_note'] = release_note
    return _request(config, _suggestion_route(suggestion_id) + '/accept', 'POST', payload)


def suggestion_merge(home: Path, suggestion_id: str, folder: str, expected_current_version: str, *,
                     review_note: str = '', release_note: str = '', confirmed: bool = False) -> dict:
    if not isinstance(expected_current_version, str) or not re.fullmatch(r'[0-9a-f]{64}', expected_current_version):
        raise ValueError('请用 --expected-version 填写核对过的完整线上版本编号。')
    if confirmed:
        guard(home / '.skill-pilot', home)
    route = _suggestion_route(suggestion_id)
    config, member = _suggestion_connection(home, needs_team_made=True)
    release_note = team_hub.release_note_text(release_note)
    detail = _request(config, route)
    if detail['target_member_id'] != member['id']:
        raise RequestError(403, '只有原作者能融合发布。')
    if detail['status'] != 'pending':
        raise RequestError(409, '这条建议已经处理过了。')
    current, name = detail['current_version'], detail['skill_name']
    if current != expected_current_version:
        raise RequestError(409, '线上已经变版，请保留融合目录，重新导出并核对当前版本。',
                           {'stale': True, 'current_version': current})
    if not re.fullmatch(team_hub.NAME, name):
        raise RequestError(502, FORMAT_ERROR)
    if not detail.get('team_made'):
        raise RequestError(409, '这个技能已关闭改进建议，可以退回。')

    root = Path(folder).expanduser().resolve()
    if not folder or not root.is_dir():
        raise ValueError('请选择包含 SKILL.md 的融合目录。')
    files, info = _files(root)
    team_hub.check_nested_skill_collision(files)

    def read_new(path):
        row = files[path]
        return _read_publication_file(row['sha256'], root, path, row['size'])

    try:
        if metadata(read_new('SKILL.md').decode('utf-8')).get('name') != name:
            raise ValueError('技能文件里的名称和上架的名称不一致。')
    except UnicodeDecodeError:
        raise ValueError('SKILL.md 的文字编码不正确，请保存为 UTF-8 后重试。') from None
    blocked = info['blocked']
    if not confirmed:
        old = {}
        with tempfile.TemporaryDirectory(prefix='skill pilot merge ') as tmp:
            published = package(config, member['id'], name, current, Path(tmp) / 'current', manifest_out=old)
            _preserve_windows_modes(files, old)
            comparison = team_hub.suggestion_diff(old, files, lambda path: (published / path).read_bytes(), read_new)
        return {**comparison, 'blocked': blocked, 'current_version': current, 'version': team_hub.package_version(files),
                'needs_confirmation': True,
                **({'release_note': release_note} if release_note else {}),
                'message': '有文件被拦下，请清理后重新预览。' if blocked else '请核对融合改动，确认后发布新版。'}

    if blocked:
        raise ValueError('融合目录有文件被拦下，请清理后重新预览。')
    if os.name == 'nt':
        _, baseline = _skill_package(config, member['id'], name, current)
        _preserve_windows_modes(files, team_hub.skill_manifest(baseline))
    version = team_hub.package_version(files)
    if version == current:
        raise RequestError(409, '融合目录与线上当前版本完全一致。')
    by_digest = {f['sha256']: (root, path, f['size']) for path, f in files.items()}
    payload = {'expected_current_version': current, 'files': files, 'review_note': review_note,
               'release_note': release_note}
    try:
        result, _ = _upload_missing(config, route + '/merge', payload, by_digest, read=_read_publication_file, method='POST')
    except RequestError as error:
        if error.status == 404 and error.body.get('error') in (None, '没有这个分享站地址，请核对后重试。'):
            raise ValueError('分享站暂不支持融合发布，请联系管理员更新分享站。') from None
        raise
    suggestion = result.get('suggestion')
    if (not isinstance(suggestion, dict) or suggestion.get('status') != 'accepted' or
            suggestion.get('published_version') != version or result.get('version') != version):
        raise RequestError(502, '分享站回执未能确认融合结果，请重新查看这条建议。')
    return result


def suggestion_reject(home: Path, suggestion_id: str, review_note: str = '') -> dict:
    guard(home / '.skill-pilot', home)
    config, _ = _suggestion_connection(home)
    return _request(config, _suggestion_route(suggestion_id) + '/reject', 'POST', {'review_note': review_note})


def suggestion_withdraw(home: Path, suggestion_id: str) -> dict:
    guard(home / '.skill-pilot', home)
    config, _ = _suggestion_connection(home)
    return _request(config, _suggestion_route(suggestion_id), 'DELETE')


def find(home, name, author=None):
    """Resolve a store card by skill name or Chinese title for command-line installs."""
    home, registry, agents = operations.load(home)
    _, member, cards = _fetch(home)
    card = _resolve_card(cards, name, author)
    root = (next((r for r in card['listings'] if r['member']['name'] == author), card['listings'][0])
            if author is not None else card['listings'][0])
    title = next((r['title'] for r in card['listings'] if 'title' in r), root['name'])
    state, local_name = _local(root, registry)
    mine = any(r['member']['id'] == member['id'] for r in card['listings']) and root['name'] in registry['skills']
    base_result = {'key': card['key'], 'name': local_name, 'title': title,
                   'author': root['member']['name'], 'author_id': root['member']['id']}
    if mine or state in {'installed', 'update'}:
        installed_name = root['name'] if mine else local_name
        if mine or state == 'installed':
            replaces, replacement_note = _plan_replaces([root], exclude={installed_name, root['name']})
            replaced_local = inspect_replaced_local(home, replaces, registry=registry, agents=agents) if replaces else []
        else:
            replaces, replacement_note, replaced_local = [], '', []
        return {**base_result, 'installed': [], 'reuse': [local_name],
                **({'replaces': replaces} if replaces else {}),
                **({'replacement_note': replacement_note} if replacement_note else {}),
                **({'replaced_local': replaced_local} if replaced_local else {}),
                'message': f'本机已经有「{title}」了。'}
    selected_card = {**card, 'listings': [root, *(r for r in card['listings'] if r is not root)]}
    rows, reuse, skipped = _plan(selected_card, cards, registry)
    if skipped:
        raise ValueError(next(r['reason'] for r in skipped if r['name'] == root['name']))
    extra = sorted(set(rows) - {root['name']})
    replaces, replacement_note = _plan_replaces(rows.values(), exclude=set(rows) | set(reuse))
    replaced_local = inspect_replaced_local(home, replaces, registry=registry, agents=agents) if replaces else []
    return {**base_result, 'installed': sorted(rows), 'reuse': sorted(reuse),
            **({'replaces': replaces} if replaces else {}),
            **({'replacement_note': replacement_note} if replacement_note else {}),
            **({'replaced_local': replaced_local} if replaced_local else {}),
            'message': f'将从团队商店安装「{title}」（{base_result["author"]} 上架）' +
                       ('，一起安装它需要的 ' + '、'.join(extra) if extra else '') + '。'}


def _resolve_replace_actions(replaced_local, raw_actions):
    known = [item['name'] for item in replaced_local]
    actions = {name: 'keep' for name in known}
    if not raw_actions:
        return actions
    if isinstance(raw_actions, dict):
        for name, act in raw_actions.items():
            if name not in actions:
                raise ValueError(f'「{name}」不在本次检测到的本机旧版技能中。')
            if act not in {'keep', 'withdraw', 'delete'}:
                raise ValueError(f'「{name}」的处理方式只能选 keep（保留）、withdraw（撤下）或 delete（删除）。')
            actions[name] = act
        return actions
    if isinstance(raw_actions, (list, tuple)):
        for entry in raw_actions:
            if not isinstance(entry, str) or not entry.strip():
                raise ValueError('--replace-action 请写成 keep / withdraw / delete，或 旧技能=动作。')
            if '=' in entry:
                target, _, act = entry.partition('=')
                target, act = target.strip(), act.strip()
                if target not in actions:
                    raise ValueError(f'「{target}」不在本次检测到的本机旧版技能中。')
                if act not in {'keep', 'withdraw', 'delete'}:
                    raise ValueError(f'「{target}」的处理方式只能选 keep（保留）、withdraw（撤下）或 delete（删除）。')
                actions[target] = act
            else:
                act = entry.strip()
                if act not in {'keep', 'withdraw', 'delete'}:
                    raise ValueError('--replace-action 请写成 keep（保留）、withdraw（撤下）或 delete（删除）。')
                for name in known:
                    actions[name] = act
        return actions
    raise ValueError('旧版技能处理方式格式不正确。')


def install_named(home, name, author=None, agents=(), confirmed=False, replace_actions=None):
    agents = list(dict.fromkeys(agents))
    if not set(agents) <= set(operations.load(home)[2]):
        raise ValueError('请选择已接入的 Agent，可以先运行 skill-pilot status 查看编号。')
    plan = find(home, name, author)
    plan['agents'] = agents
    replaced_local = plan.get('replaced_local', [])
    resolved_actions = _resolve_replace_actions(replaced_local, replace_actions) if (replaced_local or replace_actions) else {}
    has_cleanup = any(act in {'withdraw', 'delete'} for act in resolved_actions.values())
    allowed_replaces = [item['name'] for item in replaced_local]
    if has_cleanup:
        validate_replace_cleanup(home, resolved_actions, allowed=allowed_replaces,
                                 required_present=None if plan['installed'] else [plan['name']])
    if resolved_actions:
        plan['replace_actions'] = resolved_actions
    if agents:
        plan['message'] += '然后分配给 ' + '、'.join(agents) + '，会一起带上它需要的技能。'
    elif plan['installed']:
        plan['message'] += '只装进技能库，暂不分配给 Agent；要直接用，加 --agent <编号>。'
    if replaced_local:
        old_titles = '、'.join(item['title'] for item in replaced_local)
        plan['message'] += f'本机已装有被替代的旧版：{old_titles}。'
        if has_cleanup:
            labels_map = {'keep': '保留', 'withdraw': '撤下', 'delete': '删除'}
            summary = '、'.join(f'{n}（{labels_map[act]}）' for n, act in resolved_actions.items())
            plan['message'] += f'确认后将按以下方式处理旧版：{summary}。'
        else:
            plan['message'] += '默认保留旧版，不会自动删除；如需撤下或删除，可加 --replace-action withdraw / delete。'
    if not confirmed:
        return {**plan, 'needs_confirmation': bool(plan['installed'] or agents or has_cleanup)}
    guard(Path(home) / '.skill-pilot', home)
    result = {**plan, 'operations': [], 'message': f'本机已经有「{plan["title"]}」了'}
    if plan['installed']:
        installed = install(home, plan['key'], member_id=plan.get('author_id'))
        result.update(installed=installed['installed'], reuse=installed['reuse'], message=installed['message'])
        if 'id' in installed:
            result['operations'].append(installed['id'])
        if installed['installed']:
            try:
                catalog(home)
            except (ValueError, OSError):
                pass
    if agents:
        assigned = operations.apply_assign([{'skill': plan['name'], 'agent': a, 'enabled': True} for a in agents],
                                           confirmed=True, home=home)
        result['message'] += '；' + assigned['message']
        result['new_session_agents'] = assigned.get('new_session_agents', [])
        if 'id' in assigned:
            result['operations'].append(assigned['id'])
    else:
        result['new_session_agents'] = []
    if has_cleanup:
        required = sorted(set(result.get('installed') or []) | {plan['name']})
        post_rev = operations.revision(home, operations.load(home)[2])
        cleaned = cleanup_replaced(home, resolved_actions, confirmed=True, expected=post_rev,
                                   allowed=allowed_replaces, required_present=required)
        result['replaced_cleanup'] = cleaned
        result['operations'].extend(cleaned.get('operations', []))
        result['new_session_agents'] = list(dict.fromkeys([
            *result['new_session_agents'], *cleaned.get('new_session_agents', [])]))
        result['message'] += '；' + cleaned['message']
        try:
            catalog(home)
        except (ValueError, OSError):
            pass
    return result


def rate(home, body, remove=False):
    guard(Path(home) / '.skill-pilot', home)
    card = next((c for c in catalog(home)['cards'] if c['key'] == body.get('key')), None)
    if card is None:
        raise ValueError('这个技能已经下架，请刷新商店。')
    if card['local']['status'] == 'mine':
        raise ValueError('自己上架的不能评价。')
    if not card['can_rate']:
        raise ValueError('装过才能评价。')
    data = {'key': card['key']}
    if not remove:
        data.update({k: body[k] for k in ('stars', 'text') if k in body})
    result = _request(_connection(home), '/api/ratings', 'DELETE' if remove else 'PUT', data)
    return {**result, 'message': '评价已删除。' if remove else '评价已保存。'}
