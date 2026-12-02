from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import copy
import hashlib
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import adb_capture
from app import Application, make_handler
from history_store import HistoryStore
import network
import preferences
from software_update import SoftwareUpdater, release_asset, version_tuple


def capture(uid='123456'):
    return {'account': {'id': uid}, 'records': [
        {'RecruitedAtTicks': 639312910515320000, 'ShopRecruitId': 51091, 'RecruitCount': 10,
         'SeqInBatch': sequence, 'CharacterId': 10000} for sequence in range(10)]}


class SettingsTests(unittest.TestCase):
    def test_partial_preferences_remain_independent_and_invalid_update_is_atomic(self):
        with tempfile.TemporaryDirectory() as root:
            preferences.save(root, {'name_source': 'community', 'input_source': 'adb'})
            preferences.save(root, {'proxy_mode': 'custom', 'proxy_url': 'http://127.0.0.1:7890', 'auto_update': False})
            adb_capture.set_source(root, 'pc')
            result = preferences.load(root)
            self.assertEqual((result['name_source'], result['input_source'], result['proxy_mode'], result['auto_update']),
                             ('community', 'pc', 'custom', False))
            previous = (Path(root) / 'data/preferences.json').read_bytes()
            with self.assertRaises(ValueError):
                preferences.save(root, {'name_source': 'schale', 'proxy_url': 'file:///tmp/proxy'})
            self.assertEqual((Path(root) / 'data/preferences.json').read_bytes(), previous)

    def test_only_japanese_package_is_discovered(self):
        text = '\n'.join(f'ACTIVITY {package}/.UnityActivity x pid={index + 200}' for index, package in enumerate(
            ['com.YostarJP.BlueArchive', 'com.nexon.bluearchive', 'com.RoamingStar.BlueArchive', 'com.fake.bluearchive']))
        self.assertEqual(adb_capture.parse_activities(text), [('com.YostarJP.BlueArchive', 200)])

    def test_delete_is_scoped_and_updates_local_snapshots(self):
        with tempfile.TemporaryDirectory() as root:
            store = HistoryStore(root)
            store.merge(capture())
            store.merge(capture('654321'))
            preserved = store.path('123456').read_bytes()
            with self.assertRaises(ValueError):
                store.delete('../123456')
            store.delete('654321')
            self.assertEqual(store.path('123456').read_bytes(), preserved)
            snapshot = json.loads((Path(root) / 'data/records.json').read_text(encoding='utf-8'))
            self.assertEqual(snapshot['account']['id'], '123456')
            store.delete('123456')
            self.assertEqual(store.accounts(), [])
            self.assertFalse((Path(root) / 'data/records.json').exists())
            self.assertIsNone(store.selected())

    def test_proxy_modes_dispatch_without_modifying_system_proxy(self):
        with tempfile.TemporaryDirectory() as root:
            with patch('urllib.request.getproxies', return_value={'https': 'http://system:7890'}) as system, patch('urllib.request.build_opener') as build:
                preferences.save(root, {'proxy_mode': 'direct'})
                network.opener(root)
                self.assertEqual(build.call_args.args[0].proxies, {})
                system.assert_not_called()
                preferences.save(root, {'proxy_mode': 'system'})
                network.opener(root)
                self.assertEqual(build.call_args.args[0].proxies, {'https': 'http://system:7890'})
                preferences.save(root, {'proxy_mode': 'custom', 'proxy_url': 'http://localhost:12345'})
                network.opener(root)
                self.assertEqual(build.call_args.args[0].proxies['https'], 'http://localhost:12345')

    def test_custom_proxy_is_used_for_real_http_request(self):
        seen = []
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append(self.path)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"proxy":true}')
            def log_message(self, *_):
                pass
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as root:
                preferences.save(root, {'proxy_mode': 'custom', 'proxy_url': f'http://127.0.0.1:{server.server_port}'})
                with patch('urllib.request.proxy_bypass', return_value=False):
                    with network.open_url(root, 'http://ba-proxy-test.invalid/metadata') as response:
                        self.assertEqual(json.load(response), {'proxy': True})
                self.assertEqual(seen, ['http://ba-proxy-test.invalid/metadata'])
        finally:
            server.shutdown(); server.server_close()


class Response(io.BytesIO):
    def geturl(self):
        return 'https://release-assets.githubusercontent.com/test'


class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.binary = b'MZ' + bytes(200000)
        self.release = {'tag_name': 'v99.1.0', 'draft': False, 'prerelease': False, 'assets': [{
            'name': 'BaGaChaHistory-99.1.0-Windows-x64.exe',
            'browser_download_url': 'https://github.com/tianyisama/BaGaChaHistory/releases/download/v99.1.0/BaGaChaHistory-99.1.0-Windows-x64.exe',
            'size': len(self.binary), 'digest': 'sha256:' + hashlib.sha256(self.binary).hexdigest()}]}

    def fetch(self, request, timeout=15):
        return Response(json.dumps(self.release).encode() if request.full_url.endswith(('/latest', '/update.json')) else self.binary)

    def test_public_manifest_avoids_github_api_rate_limit(self):
        calls = []
        def fetch(request, timeout=15):
            calls.append(request.full_url)
            if 'api.github.com' in request.full_url:
                raise urllib.error.HTTPError(request.full_url, 403, 'rate limit', {}, None)
            return self.fetch(request, timeout)
        updater = SoftwareUpdater(self.root, fetch)
        updater._check(False)
        self.assertEqual(updater.status()['state'], 'available')
        self.assertEqual(calls, ['https://github.com/tianyisama/BaGaChaHistory/releases/latest/download/update.json'])

    def test_version_order_and_asset_origin_validation(self):
        self.assertGreater(version_tuple('v1.10.0'), version_tuple('1.9.9'))
        self.assertEqual(release_asset(self.release)['version'], '99.1.0')
        invalid = copy.deepcopy(self.release)
        invalid['assets'][0]['browser_download_url'] = 'https://example.com/update.exe'
        with self.assertRaises(ValueError):
            release_asset(invalid)

    def test_download_is_verified_before_ready_and_cached_file_is_rechecked(self):
        updater = SoftwareUpdater(self.root, self.fetch)
        updater._check(False)
        self.assertEqual(updater.status()['state'], 'available')
        updater._download()
        self.assertEqual(updater.status()['state'], 'ready')
        updater._check(False)
        self.assertEqual(updater.status()['state'], 'ready')
        file = updater._ready_file()
        file.write_bytes(b'MZ' + b'x' * 200000)
        self.assertIsNone(updater._ready_file())

    def test_corrupted_download_and_missing_digest_are_rejected(self):
        updater = SoftwareUpdater(self.root, self.fetch)
        updater._check(False)
        self.binary = b'MZ' + b'x' * 200000
        updater._download()
        self.assertEqual(updater.status()['state'], 'error')
        self.assertFalse(list((self.root / 'work/updates').glob('*.exe')))
        self.release['assets'][0]['digest'] = None
        with self.assertRaises(ValueError):
            release_asset(self.release)

    def test_automatic_download_respects_switch_and_source_runtime(self):
        updater = SoftwareUpdater(self.root, self.fetch)
        updater.state['can_install'] = True
        preferences.save(self.root, {'auto_update': False})
        updater._check(True)
        self.assertEqual(updater.status()['state'], 'available')
        preferences.save(self.root, {'auto_update': True})
        updater._check(True)
        self.assertEqual(updater.status()['state'], 'ready')
        source = SoftwareUpdater(self.root, self.fetch)
        source.state['can_install'] = False
        with self.assertRaises(ValueError):
            source.apply()

    def test_failed_network_check_keeps_user_data_intact(self):
        store = HistoryStore(self.root)
        store.merge(capture())
        before = store.path('123456').read_bytes()
        def offline(*args, **kwargs):
            raise OSError('offline')
        updater = SoftwareUpdater(self.root, offline)
        updater._check(True)
        self.assertEqual(updater.status()['state'], 'error')
        self.assertEqual(store.path('123456').read_bytes(), before)

    def test_apply_starts_detached_helper_with_verified_manifest(self):
        target = self.root / 'tracker.exe'
        target.write_bytes(b'MZ old version')
        with patch.object(sys, 'frozen', True, create=True), patch.dict(os.environ, {
            'BA_PORTABLE_PATH': str(target), 'BA_DESKTOP_PID': '123', 'BA_PORTABLE_LAUNCHER_PID': '456'}):
            updater = SoftwareUpdater(self.root, self.fetch)
            updater._check(False)
            updater._download()
            with patch('software_update.shutil.copy2'), patch('software_update.subprocess.Popen') as launch:
                self.assertEqual(updater.apply()['state'], 'applying')
                arguments = launch.call_args.args[0]
                self.assertEqual(arguments[1], '--apply-update')
                manifest = json.loads(Path(arguments[2]).read_text(encoding='utf-8'))
                self.assertEqual(manifest['sha256'], self.release['assets'][0]['digest'][7:])
                self.assertEqual(manifest['wait_pids'][1:], [123, 456])
                self.assertEqual(Path(manifest['target']), target.resolve())
                self.assertEqual(target.read_bytes(), b'MZ old version')
                self.assertEqual(launch.call_args.kwargs['env']['PYINSTALLER_RESET_ENVIRONMENT'], '1')
                self.assertTrue((self.root / 'work/updates/restart-123').exists())


class HttpTests(unittest.TestCase):
    def test_settings_account_management_and_authentication(self):
        with tempfile.TemporaryDirectory() as root:
            app = Application(root)
            app.start_mapping_update = lambda: None
            app.store.merge(capture())
            server = ThreadingHTTPServer(('127.0.0.1', 0), make_handler(app))
            threading.Thread(target=server.serve_forever, daemon=True).start()
            def request(path, data=None, authenticated=True):
                encoded = json.dumps(data).encode() if data is not None else None
                headers = {'X-Gacha-Token': app.token} if authenticated else {}
                return json.load(urllib.request.urlopen(urllib.request.Request(
                    f'http://127.0.0.1:{server.server_port}' + path, data=encoded, headers=headers)))
            try:
                with self.assertRaises(urllib.error.HTTPError) as denied:
                    request('/api/accounts', authenticated=False)
                self.assertEqual(denied.exception.code, 403)
                denied.exception.close()
                request('/api/preferences', {'proxy_mode': 'direct', 'auto_update': False})
                result = request('/api/preferences')
                self.assertEqual((result['proxy_mode'], result['auto_update']), ('direct', False))
                self.assertEqual(request('/api/accounts')['accounts'][0]['count'], 10)
                app.job = {'state': 'running'}
                with self.assertRaises(urllib.error.HTTPError) as running:
                    request('/api/accounts/delete', {'account_id': '123456'})
                running.exception.close()
                app.job = {'state': 'idle'}
                request('/api/accounts/delete', {'account_id': '123456'})
                self.assertEqual(request('/api/state')['accounts'], [])
                self.assertIn('current', request('/api/software'))
            finally:
                server.shutdown(); server.server_close()


if __name__ == '__main__':
    unittest.main()
