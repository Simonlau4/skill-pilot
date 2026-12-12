"""Small feedback envelope and validated screenshot helpers shared by dashboard and team hub."""
import base64
import binascii
import hashlib
import ipaddress
import json
import struct
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import zlib
from http.client import HTTPException

MAX_BODY = 64 * 1024
MAX_ATTACHMENTS = 3
MAX_ATTACHMENT_BYTES = 2 * 1024 * 1024
MAX_ATTACHMENTS_TOTAL_BYTES = 5 * 1024 * 1024
MAX_UPLOAD_BODY = 8 * 1024 * 1024
MAX_RECORDS = 200
MAX_BYTES = 1024 * 1024
MAX_ATTACHMENT_STORE_BYTES = 50 * 1024 * 1024
MAX_IMAGE_DIMENSION = 8192
MAX_IMAGE_PIXELS = 16_000_000
MAX_PNG_DECOMPRESSED_BYTES = 64 * 1024 * 1024
COOLDOWN = 300
IMAGE_TYPES = {
    'image/png': {'ext': 'png', 'label': 'PNG'},
    'image/jpeg': {'ext': 'jpg', 'label': 'JPEG'},
}
PNG_KEEP_CHUNKS = {b'IHDR', b'PLTE', b'tRNS', b'IDAT', b'IEND', b'sRGB'}
PNG_DEPTHS = {0: {1, 2, 4, 8, 16}, 2: {8, 16}, 3: {1, 2, 4, 8}, 4: {8, 16}, 6: {8, 16}}
PNG_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
JPEG_SOF_MARKERS = {0xc0, 0xc1, 0xc2}
LIMITS = {'error_id': 64, 'fingerprint': 64, 'occurred_at': 64,
          'app_version': 64, 'install_mode': 40, 'os': 160, 'python_version': 40,
          'tools_summary': 500, 'agents_summary': 500, 'source': 80, 'action': 160,
          'user_message': 400, 'error_type': 80, 'detail': 6000, 'user_note': 1500,
          'attachment_count': 16, 'attachments_summary': 1000}


class AttachmentError(ValueError):
    """Validation failure for optional feedback screenshots."""


class AttachmentTooLargeError(AttachmentError):
    """Size limit violation for optional feedback screenshots."""


_IMG_CORRUPT = '图片内容已损坏，请重新截图或选择有效图片。'
_IMG_INCOMPLETE = '图片内容不完整，请重新截图或选择有效图片。'
_IMG_UNSUPPORTED = '图片格式不受支持或已损坏，请重新截图后再试。'
_IMG_ABNORMAL = '图片内容异常，请重新截图或选择有效图片。'


def _require_image(condition, message=_IMG_CORRUPT):
    if not condition:
        raise AttachmentError(message)


def format_size(size):
    size = max(0, int(size))
    if size < 1024:
        return f'{size} B'
    if size < 1024 * 1024:
        return f'{size // 1024} KB' if size % 1024 == 0 else f'{size / 1024:.1f} KB'
    return f'{size // (1024 * 1024)} MB' if size % (1024 * 1024) == 0 else f'{size / (1024 * 1024):.1f} MB'


def _check_dimensions(width, height):
    if not (1 <= width <= MAX_IMAGE_DIMENSION and 1 <= height <= MAX_IMAGE_DIMENSION and
            width * height <= MAX_IMAGE_PIXELS):
        raise AttachmentError('图片分辨率超出支持范围，请裁剪或缩小后再试。')


def detect_image(raw):
    if not isinstance(raw, (bytes, bytearray)):
        return None
    if len(raw) >= 24 and raw[:8] == b'\x89PNG\r\n\x1a\n' and raw[12:16] == b'IHDR':
        return 'image/png'
    if len(raw) >= 16 and raw[:3] == b'\xff\xd8\xff':
        return 'image/jpeg'
    return None


def _sanitize_png(raw):
    _require_image(len(raw) >= 33 and raw[:8] == b'\x89PNG\r\n\x1a\n', _IMG_INCOMPLETE)
    pos, kept, idat_parts = 8, [], []
    ihdr = None
    plte_entries = 0
    has_trns = has_srgb = seen_idat = ended_idat = has_iend = False
    while pos < len(raw):
        _require_image(pos + 12 <= len(raw), _IMG_INCOMPLETE)
        length = struct.unpack('>I', raw[pos:pos + 4])[0]
        kind = raw[pos + 4:pos + 8]
        _require_image(all(65 <= b <= 90 or 97 <= b <= 122 for b in kind))
        end = pos + 12 + length
        _require_image(end <= len(raw), _IMG_INCOMPLETE)
        data = raw[pos + 8:pos + 8 + length]
        crc = struct.unpack('>I', raw[pos + 8 + length:end])[0]
        _require_image((zlib.crc32(kind + data) & 0xffffffff) == crc)
        if ihdr is None:
            _require_image(kind == b'IHDR' and length == 13)
            width, height, depth, color, comp, filt, interlace = struct.unpack('>IIBBBBB', data)
            _check_dimensions(width, height)
            _require_image(color in PNG_DEPTHS and depth in PNG_DEPTHS[color] and comp == 0 and filt == 0 and interlace in (0, 1), _IMG_UNSUPPORTED)
            ihdr = (width, height, depth, color, interlace)
        else:
            _require_image(kind != b'IHDR')
        if kind != b'IDAT' and seen_idat:
            ended_idat = True
        if kind == b'PLTE':
            _require_image(not seen_idat and not plte_entries and ihdr[3] not in {0, 4} and 0 < length <= 768 and length % 3 == 0)
            plte_entries = length // 3
        elif kind == b'tRNS':
            _require_image(not seen_idat and not has_trns and ihdr[3] not in {4, 6})
            _require_image(not ((ihdr[3] == 0 and length != 2) or (ihdr[3] == 2 and length != 6) or (
                ihdr[3] == 3 and (not plte_entries or not 1 <= length <= plte_entries))))
            has_trns = True
        elif kind == b'sRGB':
            _require_image(not seen_idat and not plte_entries and not has_srgb and length == 1 and data[0] <= 3)
            has_srgb = True
        elif kind == b'IDAT':
            _require_image(not ended_idat)
            seen_idat = True
            idat_parts.append(data)
        elif kind == b'IEND':
            _require_image(length == 0 and end == len(raw), _IMG_ABNORMAL)
            kept.append(raw[pos:end])
            has_iend = True
            break
        elif kind != b'IHDR' and (kind[0] & 0x20) == 0:
            raise AttachmentError(_IMG_UNSUPPORTED)
        if kind in PNG_KEEP_CHUNKS:
            kept.append(raw[pos:end])
        pos = end
    _require_image(ihdr is not None and has_iend and bool(idat_parts) and not (ihdr[3] == 3 and not plte_entries), _IMG_INCOMPLETE)
    width, height, depth, color, interlace = ihdr
    bpp = PNG_CHANNELS[color] * depth
    passes = [(height, 1 + (width * bpp + 7) // 8)] if interlace == 0 else [
        (ph, 1 + (pw * bpp + 7) // 8)
        for x0, y0, dx, dy in ((0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4), (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2))
        if (pw := (width - x0 + dx - 1) // dx if width > x0 else 0) and (ph := (height - y0 + dy - 1) // dy if height > y0 else 0)
    ]
    expected = sum(ph * stride for ph, stride in passes)
    _require_image(0 < expected <= MAX_PNG_DECOMPRESSED_BYTES, '图片分辨率或内容超出支持范围，请裁剪或缩小后再试。')
    try:
        decompressor = zlib.decompressobj()
        # Strict upper bound: never call unbounded flush() on untrusted IDAT streams.
        unpacked = decompressor.decompress(b''.join(idat_parts), expected + 1)
    except zlib.error:
        raise AttachmentError(_IMG_CORRUPT) from None
    _require_image(len(unpacked) == expected and decompressor.eof and not decompressor.unconsumed_tail and not decompressor.unused_data)
    offset = 0
    for ph, stride in passes:
        _require_image(not any(b > 4 for b in unpacked[offset:offset + ph * stride:stride]))
        offset += ph * stride
    return b'\x89PNG\r\n\x1a\n' + b''.join(kept)


def _check_jpeg_dqt(seg_data):
    pos, table_ids = 0, set()
    _require_image(bool(seg_data))
    while pos < len(seg_data):
        pq, tq = seg_data[pos] >> 4, seg_data[pos] & 0x0f
        _require_image(pq in (0, 1) and tq <= 3)
        size = 1 + (64 if pq == 0 else 128)
        _require_image(pos + size <= len(seg_data), _IMG_INCOMPLETE)
        table_ids.add(tq)
        pos += size
    return table_ids


def _check_jpeg_dht(seg_data):
    pos, dc_ids, ac_ids = 0, set(), set()
    _require_image(bool(seg_data))
    while pos < len(seg_data):
        _require_image(pos + 17 <= len(seg_data), _IMG_INCOMPLETE)
        tc, th = seg_data[pos] >> 4, seg_data[pos] & 0x0f
        _require_image(tc in (0, 1) and th <= 3)
        counts = seg_data[pos + 1:pos + 17]
        count = sum(counts)
        kraft = sum(c * (1 << (16 - i)) for i, c in enumerate(counts, 1))
        _require_image(count <= 256 and kraft < (1 << 16) and pos + 17 + count <= len(seg_data))
        (dc_ids if tc == 0 else ac_ids).add(th)
        pos += 17 + count
    return dc_ids, ac_ids


def _sanitize_jpeg(raw):
    _require_image(len(raw) >= 16 and raw[:2] == b'\xff\xd8', _IMG_INCOMPLETE)
    out, pos = [b'\xff\xd8'], 2
    sof = sof_marker = None
    sof_components, dqt_ids, dc_dht_ids, ac_dht_ids = {}, set(), set(), set()
    has_sos = has_eoi = False
    while pos < len(raw):
        _require_image(raw[pos] == 0xff)
        while pos < len(raw) and raw[pos] == 0xff:
            pos += 1
        _require_image(pos < len(raw), _IMG_INCOMPLETE)
        marker = raw[pos]
        pos += 1
        _require_image(marker != 0x00)
        if marker == 0xd9:
            _require_image(pos == len(raw), _IMG_ABNORMAL)
            out.append(b'\xff\xd9')
            has_eoi = True
            break
        if marker == 0x01 or 0xd0 <= marker <= 0xd7:
            out.append(bytes([0xff, marker]))
            continue
        _require_image(pos + 2 <= len(raw), _IMG_INCOMPLETE)
        seg_len = struct.unpack('>H', raw[pos:pos + 2])[0]
        _require_image(seg_len >= 2 and pos + seg_len <= len(raw), _IMG_INCOMPLETE)
        seg_data = raw[pos + 2:pos + seg_len]
        segment = bytes([0xff, marker]) + raw[pos:pos + seg_len]
        pos += seg_len
        if marker in JPEG_SOF_MARKERS:
            _require_image(sof is None and len(seg_data) >= 6)
            precision, height, width, components = struct.unpack('>BHHB', seg_data[:6])
            _check_dimensions(width, height)
            _require_image(precision == 8 and components in {1, 3, 4} and len(seg_data) == 6 + 3 * components, _IMG_UNSUPPORTED)
            for idx in range(components):
                comp_id, sampling, tq = seg_data[6 + 3 * idx:6 + 3 * idx + 3]
                h_samp, v_samp = sampling >> 4, sampling & 0x0f
                _require_image(1 <= h_samp <= 4 and 1 <= v_samp <= 4 and tq <= 3 and comp_id not in sof_components)
                sof_components[comp_id] = tq
            sof, sof_marker = (width, height, components), marker
            out.append(segment)
        elif marker == 0xdb:
            dqt_ids.update(_check_jpeg_dqt(seg_data))
            out.append(segment)
        elif marker == 0xc4:
            dc_ids, ac_ids = _check_jpeg_dht(seg_data)
            dc_dht_ids.update(dc_ids)
            ac_dht_ids.update(ac_ids)
            out.append(segment)
        elif marker == 0xdd:
            _require_image(len(seg_data) == 2)
            out.append(segment)
        elif marker == 0xe0:
            # Keep only a clean 14-byte JFIF header without embedded thumbnails.
            if seg_data.startswith(b'JFIF\x00') and len(seg_data) >= 14 and seg_data[12] == 0 and seg_data[13] == 0:
                out.append(b'\xff\xe0' + struct.pack('>H', 16) + seg_data[:14])
        elif marker == 0xee:
            if seg_data.startswith(b'Adobe') and len(seg_data) == 12:
                out.append(segment)
        elif 0xe1 <= marker <= 0xef or marker == 0xfe:
            # Strip EXIF, XMP, IPTC, ICC profiles and comments.
            continue
        elif marker == 0xda:
            _require_image(sof is not None and bool(dqt_ids) and bool(dc_dht_ids or ac_dht_ids) and len(seg_data) >= 4)
            ns = seg_data[0]
            _require_image(1 <= ns <= sof[2] and len(seg_data) == 1 + 2 * ns + 3)
            ss, se, ah_al = seg_data[1 + 2 * ns:1 + 2 * ns + 3]
            ah, al = ah_al >> 4, ah_al & 0x0f
            if sof_marker in {0xc0, 0xc1}:
                _require_image(ss == 0 and se == 63 and ah == 0 and al == 0)
            else:
                _require_image(not (ss > se or se > 63 or ah > 13 or al > 13 or (ss == 0 and se != 0) or (ss > 0 and ns != 1)))
            seen_cs = set()
            for idx in range(ns):
                cs, td_ta = seg_data[1 + 2 * idx], seg_data[2 + 2 * idx]
                td, ta = td_ta >> 4, td_ta & 0x0f
                _require_image(cs in sof_components and cs not in seen_cs and sof_components[cs] in dqt_ids and td <= 3 and ta <= 3)
                if sof_marker in {0xc0, 0xc1}:
                    _require_image(td in dc_dht_ids and ta in ac_dht_ids)
                else:
                    _require_image(not (ss == 0 and ah == 0 and td not in dc_dht_ids))
                    _require_image(not (se > 0 and ta not in ac_dht_ids))
                seen_cs.add(cs)
            has_sos = True
            out.append(segment)
            scan_start, found_next = pos, False
            while pos < len(raw):
                ff = raw.find(b'\xff', pos)
                _require_image(ff != -1, _IMG_INCOMPLETE)
                next_pos = ff + 1
                while next_pos < len(raw) and raw[next_pos] == 0xff:
                    next_pos += 1
                _require_image(next_pos < len(raw), _IMG_INCOMPLETE)
                nxt = raw[next_pos]
                if nxt == 0x00 or 0xd0 <= nxt <= 0xd7:
                    pos = next_pos + 1
                    continue
                _require_image(ff > scan_start, _IMG_INCOMPLETE)
                out.append(raw[scan_start:ff])
                pos, found_next = ff, True
                break
            _require_image(found_next, _IMG_INCOMPLETE)
        else:
            raise AttachmentError('图片格式不受支持或已损坏，请重新截图或转为 PNG 后再试。')
    _require_image(sof is not None and bool(dqt_ids) and bool(dc_dht_ids or ac_dht_ids) and has_sos and has_eoi and
                   not any(tq not in dqt_ids for tq in sof_components.values()), _IMG_INCOMPLETE)
    return b''.join(out)


def sanitize_image(raw, content_type):
    if content_type == 'image/png':
        return _sanitize_png(raw)
    if content_type == 'image/jpeg':
        return _sanitize_jpeg(raw)
    raise AttachmentError('仅支持 PNG、JPEG 格式的截图图片。')


def parse_attachments(items):
    if items is None:
        return []
    if not isinstance(items, list):
        raise AttachmentError('截图附件格式不正确，请重新选择图片。')
    if len(items) > MAX_ATTACHMENTS:
        raise AttachmentError(f'最多只能附带 {MAX_ATTACHMENTS} 张截图，请移除多余图片后再试。')
    parsed = []
    total = 0
    max_b64 = ((MAX_ATTACHMENT_BYTES + 2) // 3) * 4
    for item in items:
        if not isinstance(item, dict):
            raise AttachmentError('截图附件格式不正确，请重新选择图片。')
        encoded = item.get('data')
        declared = item.get('content_type', '')
        if not isinstance(encoded, str) or not encoded:
            raise AttachmentError('截图内容缺失，请重新选择图片。')
        if not isinstance(declared, str):
            raise AttachmentError('截图格式信息不正确，请重新选择图片。')
        if len(encoded) > max_b64:
            raise AttachmentTooLargeError(f'单张截图不能超过 {format_size(MAX_ATTACHMENT_BYTES)}，请压缩或裁剪后再试。')
        try:
            raw = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError):
            raise AttachmentError('截图内容已损坏或格式不正确，请重新选择图片。') from None
        if not raw:
            raise AttachmentError('截图文件为空，请重新选择有效图片。')
        if len(raw) > MAX_ATTACHMENT_BYTES:
            raise AttachmentTooLargeError(f'单张截图不能超过 {format_size(MAX_ATTACHMENT_BYTES)}，请压缩或裁剪后再试。')
        if (len(raw) >= 12 and raw[:4] == b'RIFF' and raw[8:12] == b'WEBP') or declared == 'image/webp':
            raise AttachmentError('暂不直接接收未转换的 WebP 图片，请通过看板选择或粘贴自动转换，或先转为 PNG、JPEG 后再试。')
        detected = detect_image(raw)
        if not detected:
            raise AttachmentError('仅支持 PNG、JPEG 格式的截图上传；如需附带 WebP 图片，请通过看板选择或粘贴。')
        if declared and declared != detected:
            raise AttachmentError('截图格式与文件内容不一致，仅支持 PNG、JPEG 图片。')
        clean_raw = sanitize_image(raw, detected)
        if len(clean_raw) > MAX_ATTACHMENT_BYTES:
            raise AttachmentTooLargeError(f'单张截图不能超过 {format_size(MAX_ATTACHMENT_BYTES)}，请压缩或裁剪后再试。')
        total += len(clean_raw)
        if total > MAX_ATTACHMENTS_TOTAL_BYTES:
            raise AttachmentTooLargeError(f'截图总大小不能超过 {format_size(MAX_ATTACHMENTS_TOTAL_BYTES)}，请减少截图数量或缩小图片。')
        spec = IMAGE_TYPES[detected]
        parsed.append({'data': clean_raw, 'content_type': detected, 'ext': spec['ext'],
                       'label': spec['label'], 'size': len(clean_raw),
                       'sha256': hashlib.sha256(clean_raw).hexdigest()})
    return parsed


def summarize_attachments(attachments, row_id=''):
    if not attachments:
        return ''
    header = (f'已附 {len(attachments)} 张截图（留底编号 {row_id}，位于分享站 feedback-attachments/）：'
              if row_id else f'已附 {len(attachments)} 张截图（已清除隐藏的拍摄和文件信息，不含本机路径）：')
    lines = [header]
    for index, item in enumerate(attachments, 1):
        filename = item.get('file') or f"{item['sha256']}.{item['ext']}"
        extra = f"，接口 /api/feedback/{row_id}/attachments/{item['sha256']}" if row_id else ''
        lines.append(f"{index}. {filename}（{item['label']}，{format_size(item['size'])}{extra}）")
    return text('\n'.join(lines), LIMITS['attachments_summary'])


def text(value, limit):
    if not isinstance(value, str):
        return ''
    return ''.join(c for c in value if c in '\n\t' or
                   not unicodedata.category(c).startswith('C'))[:limit].strip()


def clean(data):
    return {key: text(data.get(key), limit) for key, limit in LIMITS.items()}


def envelope(report, attachments=()):
    env = report['environment']
    row = next(iter(report['errors']), {})
    snapshot = row.get('environment', {})
    runtime = {**env, **snapshot}
    pending = env.get('pending_app_version', '')
    pending = pending.strip() if isinstance(pending, str) else ''
    has_pending = bool(pending and pending != runtime.get('app_version', ''))
    timing = ('系统、Python 和程序版本采集于出错时。' if snapshot else
              '此记录未保存出错时的版本信息，版本取自本次反馈。') if row else '主动反馈，环境取自本次反馈。'
    if has_pending:
        timing += f' 已安装待刷新生效版本：{pending}。'
    timing += ' 工具与 Agent 摘要采集于本次反馈：' + report.get('environment_captured_at', '未记录时间')
    detail = (timing + '\n\n' + row.get('detail', '') if row
              else f'主动反馈，当前运行版本：{runtime.get("app_version", "")}；已安装待刷新生效版本：{pending}。' if has_pending else '')
    return clean({**row, 'occurred_at': row.get('time', ''),
                  **{k: runtime.get(k, '') for k in ('app_version', 'install_mode', 'os', 'python_version')},
                  'detail': detail,
                  'tools_summary': '; '.join(f"{name}: {tool['version'] if tool['available'] else '未安装'}"
                                            for name, tool in env['tools'].items()),
                  'agents_summary': ', '.join(env['agent_types']) + f"；技能数：{env['skill_count']}",
                  'source': row.get('source', 'manual'), 'action': row.get('action', '主动反馈'),
                  'user_note': report['note'],
                  'attachment_count': str(len(attachments)),
                  'attachments_summary': summarize_attachments(attachments)})


def webhook_url(value):
    if not value:
        return ''
    try:
        url = urllib.parse.urlsplit(value)
        if (url.scheme != 'https' or not url.hostname or url.username or url.password or
                url.fragment or any(c.isspace() or ord(c) < 32 for c in value) or
                url.hostname.lower() == 'localhost' or url.hostname.lower().endswith('.localhost')):
            raise ValueError
        url.port  # Validate the port without printing the supplied address.
        try:
            address = ipaddress.ip_address(url.hostname)
        except ValueError:
            address = None
        if address and not address.is_global:
            raise ValueError
    except ValueError:
        raise ValueError('反馈接收地址必须是有效的公网 HTTPS 地址，不能带账号或密码。') from None
    return value


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def forward(url, payload):
    request = urllib.request.Request(webhook_url(url),
        data=json.dumps(payload, ensure_ascii=False).encode(),
        headers={'Content-Type': 'application/json'}, method='POST')
    try:
        with urllib.request.build_opener(NoRedirect).open(request, timeout=10) as response:
            raw = response.read(MAX_BODY + 1)
            if not 200 <= response.status < 300 or len(raw) > MAX_BODY:
                raise ValueError
        if raw:
            result = json.loads(raw)
            if not isinstance(result, dict) or any(result.get(key, 0) != 0 for key in ('code', 'StatusCode', 'errcode')):
                raise ValueError
    except (OSError, HTTPException, ValueError) as error:
        if isinstance(error, urllib.error.HTTPError):
            error.close()
        # The receiver may echo its secret URL or the submitted report. Never return it.
        raise ValueError('飞书暂时没能接收，分享站已保留备份。请复制或导出诊断信息发给维护者。') from None
