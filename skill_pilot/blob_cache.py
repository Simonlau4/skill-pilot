"""A disposable, content-addressed cache shared by team downloads and demos."""
from collections import OrderedDict
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
import hashlib
import os
import re
import stat
import tempfile
import threading

from . import store
from .platform_support import fcntl, is_junction

DISK_LIMIT = 500 * 1024 * 1024
MEMORY_LIMIT = 64 * 1024 * 1024
_DIGEST = re.compile(r'[a-f0-9]{64}')


class BlobCache:
    def __init__(self, home, disk_limit=DISK_LIMIT, memory_limit=MEMORY_LIMIT):
        self.home = Path(home)
        self.root = self.home / '.skill-pilot' / 'cache' / 'blobs'
        self.disk_limit = disk_limit
        self.memory_limit = memory_limit
        self.memory = OrderedDict()
        self.memory_size = 0
        self.lock = threading.Lock()
        self.disk_stamp = None
        self.disk_size = 0

    def _path(self, digest):
        if not _DIGEST.fullmatch(digest):
            raise ValueError('文件的内容编号不正确。')
        return self.root / digest[:2] / digest

    def _writable(self):
        return self.disk_limit > 0 and store.write_allowed(self.home)

    def _guard_entry(self, path):
        store.guard(path, self.home)
        if (path.parent.is_symlink() or is_junction(path.parent) or
                not path.resolve().is_relative_to(self.root.resolve())):
            raise ValueError('文件不在缓存文件夹里。')

    @contextmanager
    def _locked(self):
        path = self.root / '.lock'
        self._guard_entry(path)
        if path.is_symlink():
            raise ValueError('缓存的锁文件指向了其他位置。')
        with path.open('a+b') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def get(self, digest, size):
        path = self._path(digest)
        with self.lock:
            raw = self.memory.get(digest)
            if raw is not None and len(raw) == size:
                self.memory.move_to_end(digest)
                return raw
        if not self._writable():
            return None
        try:
            self._guard_entry(path)
            with path.open('rb') as source:
                raw = source.read(size + 1)
                checked = os.fstat(source.fileno())
        except (OSError, ValueError):
            return None
        valid = len(raw) == size and hashlib.sha256(raw).hexdigest() == digest
        try:
            with self.lock:
                if valid:
                    if path.stat() == checked:
                        os.utime(path, None)
                else:
                    # The shared lock and stat check protect a concurrent replacement.
                    with self._locked():
                        self._guard_entry(path)
                        if path.stat() == checked:
                            path.unlink()
                            os.utime(self.root, None)
                            self.disk_stamp = None
        except (OSError, ValueError):
            pass
        return raw if valid else None

    def _entries(self):
        for shard in self.root.glob('[0-9a-f][0-9a-f]'):
            if shard.is_symlink() or is_junction(shard) or not shard.is_dir():
                continue
            try:
                for path in shard.iterdir():
                    if _DIGEST.fullmatch(path.name) and shard.name == path.name[:2]:
                        try:
                            info = path.lstat()
                        except FileNotFoundError:
                            continue
                        if stat.S_ISREG(info.st_mode):
                            yield path, info
            except FileNotFoundError:
                continue

    def _put_disk(self, path, raw):
        self._guard_entry(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._locked():
            # Other Skill Pilot processes may share this cache. Reads touch only the blob,
            # while inserts and removals also touch the root to invalidate the size tally.
            stamp = self.root.stat().st_mtime_ns
            if self.disk_stamp != stamp:
                self.disk_size = sum(info.st_size for _, info in self._entries())
                self.disk_stamp = stamp
            previous_size = path.stat().st_size if path.exists() else 0
            fd, temporary = tempfile.mkstemp(prefix='.blob-', dir=path.parent)
            try:
                with os.fdopen(fd, 'wb') as output:
                    output.write(raw)
                os.replace(temporary, path)
            finally:
                Path(temporary).unlink(missing_ok=True)
            self.disk_size += len(raw) - previous_size
            try:
                if self.disk_size > self.disk_limit:
                    for entry, info in sorted(self._entries(), key=lambda item: item[1].st_mtime_ns):
                        self._guard_entry(entry)
                        entry.unlink()
                        self.disk_size -= info.st_size
                        if self.disk_size <= self.disk_limit:
                            break
            finally:
                os.utime(self.root, None)
                self.disk_stamp = self.root.stat().st_mtime_ns

    def put(self, digest, raw):
        path = self._path(digest)
        if hashlib.sha256(raw).hexdigest() != digest:
            return
        with self.lock:
            if self._writable() and len(raw) <= self.disk_limit:
                try:
                    self._put_disk(path, raw)
                    return
                except (OSError, ValueError):
                    self.disk_stamp = None
            # Count a byte even for empty blobs so the number of entries is bounded.
            cost = max(1, len(raw))
            if cost > self.memory_limit:
                return
            previous = self.memory.pop(digest, None)
            if previous is not None:
                self.memory_size -= max(1, len(previous))
            self.memory[digest] = raw
            self.memory_size += cost
            while self.memory_size > self.memory_limit:
                _, evicted = self.memory.popitem(last=False)
                self.memory_size -= max(1, len(evicted))


@lru_cache(maxsize=4)
def for_home(home):
    try:
        limit = max(0, int(os.environ.get('SKILL_PILOT_BLOB_CACHE_BYTES', DISK_LIMIT)))
    except ValueError:
        limit = DISK_LIMIT
    return BlobCache(home, disk_limit=limit)
