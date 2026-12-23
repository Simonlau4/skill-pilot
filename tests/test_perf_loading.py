"""Loading regressions exercised against synthetic homes and loopback servers."""
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import closing, nullcontext
import gzip
import http.client
import os
import re
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.request import Request

from skill_pilot import blob_cache, blob_transport, team, team_hub
from skill_pilot.web import assets as web_assets, server
from tests import set_up_home
from tests import test_deliverables as demos, test_team, test_team_hub


class BlobCacheTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='skill pilot blob cache ')
        self.addCleanup(temporary.cleanup)
        set_up_home(self, temporary.name)

    def test_disk_lru_and_corruption(self):
        cache = blob_cache.BlobCache(self.home, disk_limit=9)
        first, second, third = (b'aaa', b'bbb', b'ccccc')
        for raw in (first, second):
            cache.put(demos.sha(raw), raw)
        older = 1_700_000_000
        for raw in (first, second):
            os.utime(cache._path(demos.sha(raw)), (older, older))
        self.assertEqual(cache.get(demos.sha(first), len(first)), first)
        cache.put(demos.sha(third), third)
        self.assertIsNone(cache.get(demos.sha(second), len(second)))
        self.assertEqual(cache.get(demos.sha(first), len(first)), first)
        self.assertEqual(cache.get(demos.sha(third), len(third)), third)
        path = cache._path(demos.sha(third))
        path.write_bytes(b'wrong')
        self.assertIsNone(cache.get(demos.sha(third), len(third)))
        self.assertFalse(path.exists())
        self.assertFalse(list(cache.root.glob('*/*/.blob-*')))

    def test_read_only_memory_limit_and_unwritable_cache(self):
        cache = blob_cache.BlobCache(self.home, memory_limit=3)
        with patch.dict(os.environ, {'SKILL_PILOT_READ_ONLY': '1'}):
            for raw in (b'a1', b'b2'):
                cache.put(demos.sha(raw), raw)
            self.assertEqual(cache.get(demos.sha(b'b2'), 2), b'b2')
            self.assertIsNone(cache.get(demos.sha(b'a1'), 2))
            self.assertEqual(list(self.home.iterdir()), [])
        self.assertEqual(cache.get(demos.sha(b'b2'), 2), b'b2')
        with patch.object(cache, '_put_disk', side_effect=PermissionError):
            cache.put(demos.sha(b'e3'), b'e3')
        self.assertEqual(cache.get(demos.sha(b'e3'), 2), b'e3')

    def test_disk_read_and_hash_do_not_hold_the_cache_lock(self):
        cache = blob_cache.BlobCache(self.home)
        video = b'v' * 7_600_000
        digest = demos.sha(video)
        cache.put(digest, video)
        cache.put(demos.sha(b'image'), b'image')
        opened, path = Path.open, cache._path(digest)
        hash_started, release = threading.Event(), threading.Event()
        sha256 = blob_cache.hashlib.sha256

        def open_file(file, *args, **kwargs):
            if file == path:
                self.assertFalse(cache.lock.locked())
            return opened(file, *args, **kwargs)

        def hash_file(raw=b''):
            if len(raw) == len(video):
                hash_started.set()
                self.assertTrue(release.wait(5))
            return sha256(raw)

        with patch.object(Path, 'open', open_file), patch.object(blob_cache.hashlib, 'sha256', hash_file), \
                ThreadPoolExecutor(2) as pool:
            loading_video = pool.submit(cache.get, digest, len(video))
            try:
                self.assertTrue(hash_started.wait(5))
                loading_image = pool.submit(cache.get, demos.sha(b'image'), 5)
                self.assertEqual(loading_image.result(timeout=2), b'image')
            finally:
                release.set()
            self.assertEqual(loading_video.result(timeout=2), video)

    @unittest.skipIf(os.name == 'nt', 'POSIX symlink')
    def test_a_linked_lock_file_is_refused_and_memory_is_used(self):
        cache = blob_cache.BlobCache(self.home)
        cache.root.mkdir(parents=True)
        outside = self.home / 'outside'
        (cache.root / '.lock').symlink_to(outside)
        raw = b'demo'
        cache.put(demos.sha(raw), raw)
        self.assertFalse(outside.exists())
        self.assertFalse(cache._path(demos.sha(raw)).exists())
        self.assertEqual(cache.get(demos.sha(raw), len(raw)), raw)

    def test_eviction_skips_directory_links_and_guards_deletion(self):
        cache = blob_cache.BlobCache(self.home, disk_limit=5)
        cache.root.mkdir(parents=True)
        outside = self.home / 'Other files'
        outside.mkdir()
        unowned = outside / ('ab' + '0' * 62)
        unowned.write_bytes(b'do not delete')
        symlink = cache.root / 'ab'
        if os.name != 'nt':
            symlink.symlink_to(outside, target_is_directory=True)
        junction = cache.root / 'cd'
        junction.mkdir()
        linked = junction / ('cd' + '0' * 62)
        linked.write_bytes(b'do not delete either')
        old, new = b'old', b'newer'
        with patch.object(blob_cache, 'is_junction', side_effect=lambda path: path == junction), \
                patch.object(blob_cache.store, 'guard', wraps=blob_cache.store.guard) as guard:
            self.assertEqual(list(cache._entries()), [])
            cache.put(demos.sha(old), old)
            os.utime(cache._path(demos.sha(old)), (1_700_000_000, 1_700_000_000))
            guard.reset_mock()
            cache.put(demos.sha(new), new)
            guard.assert_any_call(cache._path(demos.sha(old)), self.home)
        self.assertFalse(cache._path(demos.sha(old)).exists())
        self.assertEqual(cache.get(demos.sha(new), len(new)), new)
        self.assertEqual(unowned.read_bytes(), b'do not delete')
        self.assertEqual(linked.read_bytes(), b'do not delete either')


class LoadingTests(unittest.TestCase):
    Team = test_team.TeamTests
    setUp, start, skill, make_home, registry = Team.setUp, Team.start, Team.skill, Team.make_home, Team.registry
    request, ok, configure = Team.request, Team.ok, Team.configure
    folder, publish = demos.DeliverableDashboardTests.folder, demos.DeliverableDashboardTests.publish

    def test_cold_warm_and_read_only_demo(self):
        self.configure()
        folder = self.folder()
        video = b'v' * 7_600_000
        (folder / 'assets/v.mp4').write_bytes(video)
        self.publish(folder)
        base = self.ok(self.b, '/api/team/catalog')['deliverables'][0]['open_url'] + 'f/'
        demo = self.b.demo_files
        host = demo.deliverable_origin(*base.split('/')[3:5]).removeprefix('http://')
        headers = {'Host': host, 'Sec-Fetch-Dest': 'iframe'}
        config_secret = self.second['token']
        assets = {'index.html': demos.PAGE + server.DEMO_NAVIGATION, 'assets/a.png': demos.IMAGE, 'assets/v.mp4': video}

        def fetch_all(connection, tags=None):
            received = {}
            for path, expected in assets.items():
                request_headers = headers if tags is None else headers | {'If-None-Match': tags[path]}
                connection.request('GET', base + path, headers=request_headers)
                with connection.getresponse() as response:
                    self.assertEqual(response.getheader('Cache-Control'), 'private, no-cache')
                    received[path] = response.getheader('ETag')
                    body = response.read()
                    if tags is None:
                        self.assertEqual((response.status, body), (200, expected))
                        self.assertNotIn(config_secret.encode(), body)
                    else:
                        self.assertEqual((response.status, body, received[path]), (304, b'', tags[path]))
            return received

        serve = team_hub.Handler._serve_deliverable
        connections = []
        def record(handler, *args):
            connections.append(handler.client_address)
            time.sleep(.003)
            return serve(handler, *args)

        manifest_replies = []
        send_response = team_hub.Handler.send_response

        def record_status(handler, status, message=None):
            if re.fullmatch(r'/api/deliverables/[0-9a-f]{32}/[^/]+', handler.path):
                manifest_replies.append((status, handler.client_address))
            return send_response(handler, status, message)

        cache_file = self.b.demo_assets.cache._path(demos.sha(demos.IMAGE))
        with patch.object(team_hub.Handler, '_serve_deliverable', record), \
                patch.object(team_hub.Handler, 'send_response', record_status):
            start = time.perf_counter()
            with closing(http.client.HTTPConnection(*demo.server_address, timeout=10)) as connection:
                tags = fetch_all(connection)
            cold = time.perf_counter() - start
            self.assertEqual(len(connections), 3)
            self.assertEqual(len(set(connections)), 1)
            peer = connections[0]
            self.assertEqual(manifest_replies, [(200, peer)])
            start = time.perf_counter()
            with closing(http.client.HTTPConnection(*demo.server_address, timeout=10)) as connection:
                fetch_all(connection)
            warm = time.perf_counter() - start
            start = time.perf_counter()
            with closing(http.client.HTTPConnection(*demo.server_address, timeout=10)) as connection:
                fetch_all(connection, tags)
            browser_warm = time.perf_counter() - start
            self.assertEqual(len(connections), 3)
            self.assertEqual([status for status, _ in manifest_replies], [200] + [304] * 6)
            self.assertEqual(len({address for _, address in manifest_replies[1:4]}), 1)
            self.assertEqual(len({address for _, address in manifest_replies[4:]}), 1)
            self.assertEqual(cache_file.read_bytes(), demos.IMAGE)
            cache_file.write_bytes(b'!' * len(demos.IMAGE))
            self.assertEqual(demos.get(demo, base + 'assets/a.png', headers)[2], demos.IMAGE)
            self.assertEqual(cache_file.read_bytes(), demos.IMAGE)
            self.assertEqual(len(connections), 4)
            print(f'\nDemo (3 files, 7.6 MB video): cold {cold * 1e3:.1f} ms (3 blobs, 1 manifest), '
                  f'warm disk {warm * 1e3:.1f} ms, warm browser {browser_warm * 1e3:.1f} ms '
                  '(each 3 × manifest 304, 0 file requests)')

            readonly = self.a.demo_assets.cache
            before = {p.relative_to(self.home): p.stat().st_mtime_ns for p in self.home.rglob('*')}
            with patch.dict(os.environ, {'SKILL_PILOT_READ_ONLY': '1'}):
                own_base = self.ok(self.a, '/api/team/catalog')['deliverables'][0]['open_url'] + 'f/'
                own_demo = self.a.demo_files
                own_headers = {'Host': own_demo.deliverable_origin(*own_base.split('/')[3:5]).removeprefix('http://')}
                for _ in range(2):
                    self.assertEqual(demos.get(own_demo, own_base + 'assets/a.png', own_headers)[2], demos.IMAGE)
            self.assertFalse(readonly.root.exists())
            self.assertEqual(len(connections), 5)
            self.assertEqual(before, {p.relative_to(self.home): p.stat().st_mtime_ns for p in self.home.rglob('*')})

    def test_demo_manifest_does_not_authorize_another_connection(self):
        self.configure()
        self.publish(self.folder())
        base = self.ok(self.b, '/api/team/catalog')['deliverables'][0]['open_url'] + 'f/'
        self.assertEqual(demos.get(self.b, base + 'index.html')[0], 200)
        (self.other / '.skill-pilot/team.json').write_text('{"url": "' + self.url + '", "key": "wrong"}')
        self.assertEqual(demos.get(self.b, base + 'index.html', {'If-None-Match': '*'})[0], 401)

    def _warm_demo_viewers(self, folder):
        self.configure()
        self.publish(folder, version='v1')
        # Each viewer's first request after the change starts with its own warm manifest.
        other_viewer = self.start(server.Dashboard({'home': str(self.other)}))
        for viewer, conditional in [(self.b, True), (other_viewer, False)]:
            path = self.ok(viewer, '/api/team/catalog')['deliverables'][0]['open_url'] + 'f/index.html'
            request_headers = {'Sec-Fetch-Dest': 'iframe'}
            status, headers, raw = demos.get(viewer, path, request_headers)
            self.assertEqual((status, raw), (200, demos.PAGE))
            if conditional:
                request_headers['If-None-Match'] = headers['ETag']
            yield viewer, path, request_headers, headers['ETag']

    def test_hot_demo_rejects_revoked_token_on_next_request(self):
        viewers = list(self._warm_demo_viewers(self.folder()))
        self.hub.store.remove_member(self.second['id'])
        for viewer, path, headers, _ in viewers:
            self.assertEqual(demos.get(viewer, path, headers)[0], 401)
            self.assertFalse(viewer.demo_assets.manifests)

    def test_hot_demo_rejects_unpublished_item_on_next_request(self):
        viewers = list(self._warm_demo_viewers(self.folder()))
        team.remove_deliverable(self.home, 'demo-one', confirmed=True)
        for viewer, path, headers, _ in viewers:
            self.assertEqual(demos.get(viewer, path, headers)[0], 404)
            self.assertFalse(viewer.demo_assets.manifests)

    def test_hot_demo_serves_new_version_on_next_request(self):
        folder = self.folder()
        viewers = list(self._warm_demo_viewers(folder))
        new_page = demos.PAGE.replace(b'img', b'IMG')
        self.assertNotEqual(new_page, demos.PAGE)
        (folder / 'index.html').write_bytes(new_page)
        self.publish(folder, version='v2')
        for viewer, path, request_headers, old_tag in viewers:
            status, headers, body = demos.get(viewer, path, request_headers)
            self.assertEqual((status, body), (200, new_page))
            self.assertNotEqual(headers['ETag'], old_tag)

    def test_a_file_not_opened_before_follows_the_hub_even_when_the_list_is_old(self):
        for change, expected in (('update', 200), ('remove', 404), ('revoke', 401)):
            with self.subTest(change=change):
                self.setUp()
                folder = self.folder()
                viewers = [(viewer, path.replace('index.html', 'assets/a.png'))
                           for viewer, path, _, _ in self._warm_demo_viewers(folder)]
                if change == 'update':
                    (folder / 'assets/a.png').write_bytes(demos.IMAGE + b'new')
                    self.publish(folder, version='v2')
                elif change == 'remove':
                    team.remove_deliverable(self.home, 'demo-one', confirmed=True)
                else:
                    self.hub.store.remove_member(self.second['id'])
                for viewer, path in viewers:
                    status, _, body = demos.get(viewer, path)
                    self.assertEqual(status, expected)
                    if change == 'update':
                        self.assertEqual(body, demos.IMAGE + b'new')
                    self.assertNotEqual(body, demos.IMAGE)

    def test_manifest_condition_checks_version_before_sending_bodyless_304(self):
        self.configure()
        folder = self.folder()
        self.publish(folder, version='v1')
        route = f'/api/deliverables/{self.first["id"]}/demo-one'
        headers = {'Authorization': 'Bearer ' + self.second['token']}
        with closing(http.client.HTTPConnection(*self.hub.server_address, timeout=5)) as connection:
            connection.request('GET', route, headers=headers)
            with connection.getresponse() as response:
                self.assertEqual(response.status, 200)
                raw = response.read()
                tag = response.getheader('ETag')
                self.assertEqual(tag, f'"{demos.sha(raw)}"')
            peer = connection.sock
            headers['If-None-Match'] = tag
            connection.request('GET', route, headers=headers)
            with connection.getresponse() as response:
                self.assertEqual((response.status, response.read(), response.getheader('ETag')), (304, b'', tag))
            self.assertIs(connection.sock, peer)
            self.publish(folder, version='v2')
            connection.request('GET', route, headers=headers)
            with connection.getresponse() as response:
                self.assertEqual(response.status, 200)
                self.assertNotEqual(response.getheader('ETag'), tag)
                self.assertIn(b'"version": "v2"', response.read())
            self.assertIs(connection.sock, peer)

    def test_fifty_overlapping_requests_share_one_manifest_check(self):
        self.configure()
        self.publish(self.folder())
        demo = self.b.demo_assets
        config = team._connection(self.other)
        args = (config, self.first['id'], 'demo-one')
        try:
            self.assertIn('index.html', demo._manifest(*args))
        finally:
            blob_transport.close()
        called = threading.Event()
        waiters = 0
        counter = threading.Lock()

        class ObservedFuture(Future):
            def result(self, timeout=None):
                nonlocal waiters
                with counter:
                    waiters += 1
                    if waiters == 49:
                        called.set()
                return super().result(timeout=timeout)

        manifest = team.deliverable_manifest

        def check(*args):
            self.assertTrue(called.wait(5))
            self.assertIsNotNone(args[-1])
            try:
                return manifest(*args)
            finally:
                blob_transport.close()

        with patch.object(web_assets, 'Future', ObservedFuture), \
                patch.object(team, 'deliverable_manifest', side_effect=check) as checks, \
                ThreadPoolExecutor(50) as pool:
            pending = [pool.submit(demo._manifest, *args) for _ in range(50)]
            for future in pending:
                self.assertIn('index.html', future.result(timeout=6))
            self.assertEqual(checks.call_count, 1)
            self.assertIn('index.html', demo._manifest(*args))
            self.assertEqual(checks.call_count, 2)

    def test_legacy_range_cannot_label_new_bytes_with_old_digest(self):
        self.configure()
        folder = self.folder()
        self.publish(folder, version='v1')
        path = self.ok(self.b, '/api/team/catalog')['deliverables'][0]['open_url'] + 'f/assets/v.mp4'
        new_video = b'z' * len(demos.VIDEO)
        requests = []
        json_reply = team_hub.Handler._json

        def legacy_json(handler, status, data, **kwargs):
            return json_reply(handler, status, data)  # Files are advertised without a manifest ETag.

        def legacy_file(handler, member, identity, path):
            byte_range = handler.headers.get('Range')
            requests.append(byte_range)
            if len(requests) == 1:
                # The manifest has already been returned. Update before the first file response.
                (folder / 'assets/v.mp4').write_bytes(new_video)
                self.publish(folder, version='v2')
            with self.hub.store.locked():
                stream, size, kind, _ = self.hub.store._deliverable_file(member, identity, path)
            handler._send_file(stream, size, kind, byte_range)

        with patch.object(team_hub.Handler, '_json', legacy_json), \
                patch.object(team_hub.Handler, '_serve_deliverable', legacy_file):
            status, headers, body = demos.get(self.b, path, {'Range': 'bytes=0-9'})
            self.assertEqual((status, body, headers['ETag']), (206, new_video[:10], f'"{demos.sha(new_video)}"'))
            self.assertEqual(requests, ['bytes=0-9', None, 'bytes=0-9', None])
            self.assertFalse(self.b.demo_assets.manifests)

    def test_demo_without_content_length_closes_the_connection(self):
        self.configure()
        self.publish(self.folder())
        path = self.ok(self.b, '/api/team/catalog')['deliverables'][0]['open_url'] + 'f/assets/a.png'
        demo = self.b.demo_files
        host = demo.deliverable_origin(*path.split('/')[3:5]).removeprefix('http://')

        def serve_legacy_file(handler, member, identity, path):
            self.assertIsNone(handler.headers.get('Range'))
            handler.send_response(200)
            handler.send_header('Content-Type', 'image/png')
            handler.end_headers()
            handler.wfile.write(demos.IMAGE)

        with patch.object(team, 'deliverable_manifest', return_value=None), \
                patch.object(team_hub.Handler, '_serve_deliverable', serve_legacy_file), \
                closing(http.client.HTTPConnection(*demo.server_address, timeout=2)) as connection:
            connection.request('GET', path, headers={'Host': host, 'Range': 'bytes=0-1', 'If-Range': '"old"'})
            with connection.getresponse() as response:
                self.assertEqual((response.status, response.version), (200, 10))
                self.assertIsNone(response.getheader('Content-Length'))
                self.assertTrue(response.will_close)
                self.assertEqual(response.getheader('Cache-Control'), 'no-store')
                self.assertEqual(response.read(), demos.IMAGE)

        self.b.demo_assets.invalidate()
        with closing(http.client.HTTPConnection(*demo.server_address, timeout=2)) as connection:
            connection.request('GET', path, headers={'Host': host, 'If-None-Match': '*'})
            with connection.getresponse() as response:
                self.assertEqual((response.status, response.version), (304, 11))
                self.assertIsNone(response.getheader('Content-Length'))
                self.assertFalse(response.will_close)
                self.assertEqual(response.read(), b'')
            sock = connection.sock
            connection.request('GET', path, headers={'Host': host})
            with connection.getresponse() as response:
                self.assertEqual((response.status, response.version, response.read()), (200, 11, demos.IMAGE))
                self.assertIs(connection.sock, sock)

    def test_batched_upload_and_download_speed_integrity_and_errors(self):
        count = 150
        configurations = [{'url': self.url, 'key': member['token']} for member in (self.first, self.second)]
        data = {'SKILL.md': b'---\nname: example\ndescription: Sample\n---\nText\n'}
        data.update({f'assets/{i}.txt': f'file {i}'.encode() for i in range(count - 1)})
        entries = {path: {'sha256': demos.sha(raw), 'size': len(raw), 'executable': False}
                   for path, raw in data.items()}
        source = test_team_hub.listing(kind='files')
        source['source']['files'] = entries
        payload = {'listings': [source]}
        by_digest = {demos.sha(raw): raw for raw in data.values()}
        serve = team_hub.Handler._serve_package_file
        receive = team_hub.Handler._receive_blob
        batch = team._transfer_blobs
        clients = {'upload': set(), 'download': set()}

        def delay_upload(handler, digest):
            clients['upload'].add(handler.client_address)
            time.sleep(.003)
            return receive(handler, digest)

        def delay_download(handler, *args):
            clients['download'].add(handler.client_address)
            time.sleep(.003)
            return serve(handler, *args)

        with patch.object(team_hub, 'INLINE_MAX_FILES', 1), \
                patch.object(team_hub.Handler, '_receive_blob', delay_upload), \
                patch.object(team_hub.Handler, '_serve_package_file', delay_download):
            upload_times, download_times = [], []
            for workers, cfg, author in zip((1, 8), configurations, (self.first, self.second)):
                serial = (patch.object(team, '_transfer_blobs',
                                       side_effect=lambda items, fn: batch(items, fn, max_workers=1))
                          if workers == 1 else nullcontext())
                for peers in clients.values():
                    peers.clear()
                with serial:
                    start = time.perf_counter()
                    result, uploaded = team._upload_missing(cfg, '/api/listings/me', payload, by_digest)
                    upload_times.append(time.perf_counter() - start)
                    self.assertEqual(uploaded, count)
                    version = result['listings'][0]['version']
                    self.assertEqual(version, team_hub.package_version(entries))
                    destination = self.root / f'Downloaded files {workers}'
                    start = time.perf_counter()
                    team.package(cfg, author['id'], 'example', version, destination)
                    download_times.append(time.perf_counter() - start)
                for path, raw in data.items():
                    self.assertEqual((destination / path).read_bytes(), raw)
                for peers in clients.values():
                    self.assertEqual(len(peers), 1) if workers == 1 else self.assertGreater(len(peers), 1)
                    self.assertLessEqual(len(peers), workers)
            for label, (serial, parallel) in [('upload', upload_times), ('download', download_times)]:
                print(f'\n{count} blobs at +3 ms per request, {label}: {serial:.3f} s → {parallel:.3f} s ({serial / parallel:.2f}×)')
                self.assertLess(parallel, serial * .8)

            cfg = configurations[1]
            blob = self.hub.store._blob_dir(self.second['id']) / entries['assets/0.txt']['sha256']
            blob.write_bytes(b'BROKEN')
            with self.assertRaisesRegex(team.RequestError, '完整性'):
                team.package(cfg, self.second['id'], 'example', version, self.root / 'Broken download')

            missing_data = {demos.sha(f'missing {i}'.encode()): b'wrong bytes' for i in range(12)}
            before = self.hub.store._listings(self.second['id'])
            pending = {'listings': [{**source, 'source': {**source['source'], 'files': {
                'SKILL.md': entries['SKILL.md'],
                **{f'bad/{i}': {'sha256': digest, 'size': len(raw), 'executable': False}
                   for i, (digest, raw) in enumerate(missing_data.items())}}}}]}
            with self.assertRaisesRegex(team.RequestError, '对不上'):
                team._upload_missing(cfg, '/api/listings/me', pending, missing_data)
            self.assertEqual(self.hub.store._listings(self.second['id']), before)

    def test_static_gzip_hot_reload_and_session_binding(self):
        get = demos.get
        headers = {'X-Skill-Pilot-Token': self.a.token}
        status, plain_headers, plain = get(self.a, '/app.js', headers)
        self.assertEqual(status, 200)
        self.assertEqual(plain, (server.STATIC / 'app.js').read_bytes())
        self.assertNotIn('Content-Encoding', plain_headers)
        status, gzip_headers, compressed = get(self.a, '/app.js', headers | {'Accept-Encoding': 'br, gzip'})
        self.assertEqual((status, gzip_headers['Content-Encoding']), (200, 'gzip'))
        self.assertEqual(gzip.decompress(compressed), plain)
        self.assertLess(len(compressed), len(plain) * .4)
        print(f'\napp.js gzip: {len(plain):,} → {len(compressed):,} bytes ({1 - len(compressed) / len(plain):.1%} smaller)')
        self.assertEqual(gzip_headers['Vary'], 'Accept-Encoding')
        self.assertEqual(gzip_headers['Cache-Control'], 'no-cache')
        self.assertNotEqual(gzip_headers['ETag'], plain_headers['ETag'])
        no_gzip = get(self.a, '/app.js', headers | {'Accept-Encoding': '*;q=1, gzip;q=0'})
        self.assertEqual(no_gzip[2], plain)
        self.assertNotIn('Content-Encoding', no_gzip[1])
        status, cached, body = get(self.a, '/app.js', headers | {
            'Accept-Encoding': 'gzip', 'If-None-Match': '"unused", W/' + gzip_headers['ETag']})
        self.assertEqual((status, body, cached['ETag'], cached['Vary']),
                         (304, b'', gzip_headers['ETag'], 'Accept-Encoding'))
        self.assertEqual(get(self.a, '/app.js', headers | {'If-None-Match': gzip_headers['ETag']})[0], 200)

        status, a_page, a_body = get(self.a, '/', headers | {'Accept-Encoding': 'gzip'})
        self.assertEqual(status, 200)
        self.assertIn(self.a.token.encode(), gzip.decompress(a_body))
        self.assertEqual(a_page['Cache-Control'], 'no-store')
        status, b_page, b_body = get(self.b, '/', {'X-Skill-Pilot-Token': self.b.token, 'Accept-Encoding': 'gzip',
                                                'If-None-Match': a_page['ETag']})
        self.assertEqual(status, 200)
        self.assertNotEqual(a_page['ETag'], b_page['ETag'])
        self.assertIn(self.b.token.encode(), gzip.decompress(b_body))
        self.assertNotIn(self.a.token.encode(), gzip.decompress(b_body))

        with patch.object(server, 'STATIC', self.root):
            asset = self.root / 'app.js'
            asset.write_bytes(b'first')
            status, tagged, body = get(self.a, '/app.js', headers)
            self.assertEqual((status, body), (200, b'first'))
            info = asset.stat()
            with patch.object(Path, 'read_bytes', side_effect=AssertionError('static file read again')):
                self.assertEqual(get(self.a, '/app.js', headers | {'If-None-Match': tagged['ETag']})[0], 304)
            asset.write_bytes(b'other')
            os.utime(asset, ns=(info.st_atime_ns, info.st_mtime_ns + 2_000_000_000))
            self.assertEqual(get(self.a, '/app.js', headers | {'If-None-Match': tagged['ETag']})[2], b'other')

    def test_connections_retry_with_rewound_bodies_and_respect_proxy(self):
        import io
        req = Request(self.url + '/api/blobs/me/' + demos.sha(b'payload'), data=io.BytesIO(b'payload'),
                      method='PUT', headers={'Authorization': 'Bearer ' + self.first['token'],
                                             'Content-Length': '7'})
        direct = blob_transport._direct

        def reset_on_first(request, timeout):
            if request.data.tell() == 0 and not attempts:
                attempts.append(request.data.read())
                raise ConnectionResetError
            return direct(request, timeout)

        attempts = []
        self.addCleanup(blob_transport.close)
        with patch.object(blob_transport.request, 'getproxies', return_value={}), \
                patch.object(blob_transport, '_direct', side_effect=reset_on_first) as calls:
            with blob_transport.open_response(req, 5) as response:
                self.assertEqual(response.status, 200)
                response.read()
            self.assertEqual((attempts, calls.call_count), ([b'payload'], 2))
        with patch.object(blob_transport.request, 'getproxies', return_value={'http': 'http://proxy.invalid'}), \
                patch.object(blob_transport.request, 'proxy_bypass', return_value=False), \
                patch.object(blob_transport.request, 'build_opener') as opener, \
                patch.object(blob_transport, '_direct') as connect:
            with blob_transport.open_response(req, 5):
                pass
            opener.return_value.open.assert_called_once_with(req, timeout=5)
            connect.assert_not_called()
