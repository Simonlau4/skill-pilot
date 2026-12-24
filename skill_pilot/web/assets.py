"""Validated representations for the dashboard and the isolated demo listener."""
from collections import OrderedDict
from concurrent.futures import Future
from contextlib import contextmanager
import gzip
import hashlib
import io
from pathlib import Path
import threading

from .. import blob_cache, team

STATIC_TYPES = {
    '/': ('index.html', 'text/html'),
    '/app.js': ('app.js', 'text/javascript'),
    '/diagnostics.js': ('diagnostics.js', 'text/javascript'),
    '/pixel.js': ('pixel.js', 'text/javascript'),
    '/pixel.css': ('pixel.css', 'text/css'),
    '/pixel-digits.ttf': ('pixel-digits.ttf', 'font/ttf'),
    '/app.css': ('app.css', 'text/css'),
    '/favicon.svg': ('favicon.svg', 'image/svg+xml'),
    '/vendor/gsap.min.js': ('vendor/gsap.min.js', 'text/javascript'),
}
DEMO_CACHE_CONTROL = 'private, no-cache'
_FILE_HEADERS = ('Content-Type', 'Content-Length', 'Content-Range', 'Accept-Ranges')


def etag(raw):
    return '"' + hashlib.sha256(raw).hexdigest() + '"'


def etag_matches(values, tag):
    return bool(tag and any(value.strip().removeprefix('W/') in (tag, '*')
                            for line in values for value in line.split(',')))


def accepts_gzip(values):
    qualities = {}
    for line in values:
        for item in line.split(','):
            coding, _, parameters = item.strip().partition(';')
            weight = 1.0
            if parameters:
                name, _, value = parameters.strip().partition('=')
                try:
                    weight = float(value) if name.strip().lower() == 'q' else 0.0
                except ValueError:
                    weight = 0.0
            if 0 <= weight <= 1:
                qualities[coding.strip().lower()] = weight
    return qualities.get('gzip', qualities.get('*', 0)) > 0


class StaticAssets:
    def __init__(self):
        self.lock = threading.Lock()
        self.entries = {}

    def get(self, file, token, compressed, look=None):
        look = look or {}
        with self.lock:
            info = file.stat()
            signature = (file, info.st_mtime_ns, info.st_size, token, *look.values())
            cached = self.entries.get(file)
            if cached is None or cached[0] != signature:
                raw = file.read_bytes().replace(b'__SESSION_TOKEN__', token.encode())
                for name, value in look.items():
                    raw = raw.replace(f'__{name.upper()}__'.encode(), value.encode())
                zipped = gzip.compress(raw, compresslevel=6, mtime=0)
                cached = (signature, (raw, etag(raw)), (zipped, etag(zipped)))
                self.entries[file] = cached
            return cached[2 if compressed else 1]


class DemoAssets:
    def __init__(self, home):
        self.home = home
        self.cache = blob_cache.for_home(Path(home).resolve())
        self.lock = threading.Lock()
        self.manifests = OrderedDict()
        self.inflight = {}

    def invalidate(self):
        with self.lock:
            self.manifests.clear()
            self.inflight.clear()

    def _manifest(self, config, member, identity):
        key = (team._connection_version(config), member, identity)
        with self.lock:
            flight = self.inflight.get(key)
            leader = flight is None
            if leader:
                flight = self.inflight[key] = Future()
                cached = self.manifests.get(key)
        if not leader:
            return flight.result()
        try:
            manifest = team.deliverable_manifest(config, member, identity, cached)
            files = manifest[1] if manifest is not None else None
        except BaseException as error:
            with self.lock:
                if self.inflight.get(key) is flight:
                    del self.inflight[key]
                    self.manifests.pop(key, None)
                flight.set_exception(error)
            raise
        with self.lock:
            if self.inflight.get(key) is flight:
                del self.inflight[key]
                if manifest is not None and manifest[0] is not None:
                    self.manifests[key] = manifest
                    self.manifests.move_to_end(key)
                    if len(self.manifests) > 16:
                        self.manifests.popitem(last=False)
                else:
                    self.manifests.pop(key, None)
            flight.set_result(files)
        return files

    def _fetch(self, config, member, identity, path, digest, size):
        with team.open_deliverable_file(config, member, identity, path, None, digest=digest) as response:
            raw = team.read_blob(response, digest, size, '成品文件没有通过完整性核对，请重新打开。',
                                 digest_error_status=412)
        self.cache.put(digest, raw)
        return raw

    def _first_fetch(self, config, member, identity, path):
        """Download a file not kept here yet without asking for the file list again.

        The hub checks the viewer, the item and this exact content while answering, so a list
        read a moment ago is enough. Any refusal goes back to asking for the current list.
        """
        with self.lock:
            known = self.manifests.get((team._connection_version(config), member, identity))
        entry = known[1].get(path) if known else None
        if entry is None:
            return None, None, None
        digest, size = entry['sha256'], entry['size']
        raw = self.cache.get(digest, size)
        if raw is not None:
            return None, digest, raw
        try:
            return known[1], digest, self._fetch(config, member, identity, path, digest, size)
        except team.RequestError:
            return None, None, None

    @contextmanager
    def open(self, member, identity, path, request_headers, navigation):
        config = team._connection(self.home)
        byte_range = request_headers.get('Range')
        files = held = raw = None
        if not byte_range and request_headers.get('If-None-Match') is None:
            files, held, raw = self._first_fetch(config, member, identity, path)
        if files is None:
            files = self._manifest(config, member, identity)
        if files is None:
            if request_headers.get('If-Range') is not None:
                byte_range = None
            with team.open_deliverable_file(config, member, identity, path, byte_range) as response:
                headers = {name: response.headers[name] for name in _FILE_HEADERS if name in response.headers}
                headers['Cache-Control'] = 'no-store'
                base_type = headers.get('Content-Type', '').split(';')[0].strip().lower()
                if navigation and base_type == 'text/html' and not byte_range and response.status == 200:
                    raw = response.read() + navigation
                    headers['Content-Length'] = str(len(raw))
                    yield 200, headers, io.BytesIO(raw)
                else:
                    yield response.status, headers, response
            return

        entry = files.get(path)
        if entry is None:
            raise team.RequestError(404, '成品里没有这个文件，或已经下架。')
        digest, size = entry['sha256'], entry['size']
        kind = team.team_hub.DELIVERABLE_TYPES.get(Path(path).suffix.lower(), 'application/octet-stream')
        suffix = navigation if kind.split(';')[0] == 'text/html' else b''
        tag = etag(bytes.fromhex(digest) + suffix) if suffix else f'"{digest}"'
        headers = {'ETag': tag, 'Cache-Control': DEMO_CACHE_CONTROL}
        if etag_matches(request_headers.get_all('If-None-Match', []), tag):
            yield 304, headers, None
            return
        if suffix or request_headers.get('If-Range') not in (None, tag):
            byte_range = None
        try:
            span = team.team_hub.byte_range(byte_range, size)
        except team.team_hub.HubError as error:
            raise team.RequestError(error.status, str(error)) from None
        headers.update({'Content-Type': kind, 'Accept-Ranges': 'none' if suffix else 'bytes'})
        if raw is None or held != digest:
            raw = self.cache.get(digest, size)
        try:
            if span:
                start, end = span
                headers.update({'Content-Range': f'bytes {start}-{end}/{size}',
                                'Content-Length': str(end - start + 1)})
                if raw is None:
                    with team.open_deliverable_file(config, member, identity, path, byte_range, digest=digest) as response:
                        if (response.status == 206 and not response.headers.get_all('Transfer-Encoding') and
                                response.headers.get_all('ETag') == [tag] and
                                all(response.headers.get_all(name) == [headers[name]]
                                    for name in ('Content-Length', 'Content-Range'))):
                            yield 206, headers, response
                            return
            if raw is None:
                raw = self._fetch(config, member, identity, path, digest, size)
        except team.RequestError as error:
            if error.status in (401, 404, 412):
                self.invalidate()
            raise
        if span:
            yield 206, headers, io.BytesIO(raw[start:end + 1])
            return
        headers['Content-Length'] = str(size + len(suffix))
        yield 200, headers, io.BytesIO(raw + suffix)
