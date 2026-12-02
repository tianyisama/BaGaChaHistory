from __future__ import annotations

import ctypes as C
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

import network
import preferences
from version import REPOSITORY, VERSION

RELEASES = 'https://github.com/' + REPOSITORY + '/releases'
MAX_DOWNLOAD = 512 * 1024 * 1024


def file_sha256(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def version_tuple(value):
    match = re.fullmatch(r'v?(\d+)\.(\d+)\.(\d+)', value or '')
    if not match:
        raise ValueError('发布版本号格式不正确。')
    return tuple(map(int, match.groups()))


def release_asset(release):
    version = release.get('tag_name', '')
    version_tuple(version)
    if release.get('draft') or release.get('prerelease'):
        raise ValueError('该版本不是正式发布版本。')
    name = 'BaGaChaHistory-' + version.removeprefix('v') + '-Windows-x64.exe'
    prefix = RELEASES + '/download/' + version + '/'
    for asset in release.get('assets', []):
        digest = asset.get('digest', '') or ''
        url = asset.get('browser_download_url', '')
        size = asset.get('size', 0)
        if (asset.get('name') == name and url == prefix + name
                and re.fullmatch(r'sha256:[0-9a-fA-F]{64}', digest)
                and isinstance(size, int) and 128 * 1024 <= size <= MAX_DOWNLOAD):
            return {'version': version.removeprefix('v'), 'url': url, 'size': size,
                    'sha256': digest[7:].lower(), 'name': name}
    raise ValueError('新版暂未提供可校验的 Windows 更新文件，请稍后重试。')


class SoftwareUpdater:
    def __init__(self, root, fetch=None):
        self.root = Path(root)
        self.directory = self.root / 'work/updates'
        self.fetch = fetch or (lambda request, timeout=15: network.open_url(self.root, request, timeout))
        self.lock = threading.RLock()
        self.asset = None
        self.state = {'state': 'idle', 'current': VERSION, 'message': '', 'release_url': RELEASES + '/latest',
                      'can_install': bool(getattr(sys, 'frozen', False) and os.environ.get('BA_PORTABLE_PATH'))}
        self.worker = None

    def status(self):
        with self.lock:
            return dict(self.state)

    def _set(self, **values):
        with self.lock:
            self.state.update(values)

    def check(self, automatic=False):
        with self.lock:
            if self.worker and self.worker.is_alive():
                return self.status()
            self._set(state='checking', message='正在检查更新…')
            self.worker = threading.Thread(target=self._check, args=(automatic,), daemon=True)
            self.worker.start()
            return self.status()

    def _check(self, automatic):
        try:
            try:
                # Public release assets avoid GitHub's unauthenticated API quota.
                release = self._release_json(RELEASES + '/latest/download/update.json')
            except (OSError, ValueError):
                release = self._release_json('https://api.github.com/repos/' + REPOSITORY + '/releases/latest')
            latest = release.get('tag_name', '')
            if version_tuple(latest) <= version_tuple(VERSION):
                self._set(state='latest', latest=latest.removeprefix('v'), message='当前已是最新版本。')
                return
            self.asset = release_asset(release)
            self._set(state='available', latest=self.asset['version'], message='发现新版本 ' + self.asset['version'])
            if self._ready_file():
                self._set(state='ready', message='新版已下载，重启后更新。')
            elif automatic and preferences.load(self.root)['auto_update'] and self.state['can_install']:
                self._download()
        except (OSError, ValueError, TypeError, KeyError):
            self._set(state='error', message='检查更新失败，请检查网络或代理设置后重试。')

    def _release_json(self, url):
        request = urllib.request.Request(url, headers={'User-Agent': 'BaGaChaHistory/' + VERSION,
            'Accept': 'application/vnd.github+json', 'X-GitHub-Api-Version': '2026-03-10'})
        try:
            with self.fetch(request, timeout=15) as response:
                raw = response.read(2 * 1024 * 1024 + 1)
            if len(raw) > 2 * 1024 * 1024:
                raise ValueError('版本信息过大，请稍后重试。')
            return json.loads(raw)
        except urllib.error.HTTPError as error:
            if url.startswith('https://api.github.com/') and error.code == 404:
                return {'tag_name': VERSION}
            raise

    def _ready_file(self):
        if not self.asset:
            return None
        path = self.directory / self.asset['name']
        if not path.is_file() or path.stat().st_size != self.asset['size']:
            return None
        return path if file_sha256(path) == self.asset['sha256'] else None

    def download(self):
        with self.lock:
            if self.worker and self.worker.is_alive():
                return self.status()
            if not self.asset:
                raise ValueError('请先检查更新。')
            self._set(state='downloading', percent=0, message='正在下载新版…')
            self.worker = threading.Thread(target=self._download, daemon=True)
            self.worker.start()
            return self.status()

    def _download(self):
        temporary = None
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            asset = dict(self.asset)
            target = self.directory / asset['name']
            temporary = target.with_suffix('.download')
            digest = hashlib.sha256()
            received = 0
            self._set(state='downloading', percent=0, message='正在下载新版…')
            request = urllib.request.Request(asset['url'], headers={'User-Agent': 'BaGaChaHistory/' + VERSION})
            with self.fetch(request, timeout=30) as response, temporary.open('wb') as output:
                if not response.geturl().startswith('https://'):
                    raise ValueError('更新下载地址无效。')
                while chunk := response.read(1024 * 1024):
                    received += len(chunk)
                    if received > asset['size']:
                        raise ValueError('更新文件大小不匹配。')
                    output.write(chunk)
                    digest.update(chunk)
                    self._set(percent=round(received / asset['size'] * 100))
            with temporary.open('rb') as stream:
                executable = stream.read(2) == b'MZ'
            if not executable or received != asset['size'] or digest.hexdigest() != asset['sha256']:
                raise ValueError('更新文件校验失败，请重新下载。')
            temporary.replace(target)
            self._set(state='ready', percent=100, message='新版已下载，重启后更新。')
        except (OSError, ValueError, TypeError):
            self._set(state='error', message='下载或校验失败，请检查网络后重新下载。')
        finally:
            if temporary:
                temporary.unlink(missing_ok=True)

    def apply(self):
        with self.lock:
            if not self.state['can_install']:
                raise ValueError('源码版请从 Releases 下载新版。')
            source = self._ready_file()
            if self.state['state'] != 'ready' or not source:
                raise ValueError('请先下载并校验新版。')
            target = Path(os.environ['BA_PORTABLE_PATH']).resolve()
            if not target.is_file() or target.suffix.lower() != '.exe':
                raise ValueError('未找到便携版启动文件，请重新打开工具。')
            helper = self.directory / ('updater-' + VERSION + '.exe')
            shutil.copy2(sys.executable, helper)
            desktop = int(os.environ.get('BA_DESKTOP_PID', 0))
            manifest = self.directory / 'apply.json'
            manifest.write_text(json.dumps({'home': str(self.root.resolve()), 'source': str(source.resolve()),
                'target': str(target), 'sha256': self.asset['sha256'],
                'wait_pids': [os.getpid(), desktop, int(os.environ.get('BA_PORTABLE_LAUNCHER_PID', 0))]}), encoding='utf-8')
            environment = {**os.environ, 'PYINSTALLER_RESET_ENVIRONMENT': '1'}
            subprocess.Popen([str(helper), '--apply-update', str(manifest)], env=environment,
                             creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), close_fds=True)
            (self.directory / f'restart-{desktop}').write_text('ready', encoding='ascii')
            self._set(state='applying', message='正在重启更新…')
            return self.status()

    def automatic(self):
        def run():
            while True:
                if preferences.load(self.root)['auto_update']:
                    self.check(automatic=True)
                time.sleep(4 * 60 * 60)
        threading.Thread(target=run, daemon=True).start()


def apply_manifest(filename):
    manifest = json.loads(Path(filename).read_text(encoding='utf-8'))
    home = Path(manifest['home']).resolve()
    source, target = Path(manifest['source']).resolve(), Path(manifest['target']).resolve()
    updates = (home / 'work/updates').resolve()
    if source.parent != updates or target.suffix.lower() != '.exe':
        raise ValueError('更新文件路径无效。')
    if file_sha256(source) != manifest['sha256']:
        raise ValueError('更新文件校验失败。')
    kernel = C.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.argtypes = [C.c_uint32, C.c_bool, C.c_uint32]
    kernel.OpenProcess.restype = C.c_void_p
    kernel.WaitForSingleObject.argtypes = [C.c_void_p, C.c_uint32]
    kernel.CloseHandle.argtypes = [C.c_void_p]
    for pid in manifest['wait_pids']:
        if not pid or pid == os.getpid():
            continue
        handle = kernel.OpenProcess(0x100000, False, pid)
        if handle:
            try:
                if kernel.WaitForSingleObject(handle, 90000) != 0:
                    raise RuntimeError('等待旧版本退出超时。')
            finally:
                kernel.CloseHandle(handle)
    backup = updates / 'previous.exe'
    replacement = target.with_suffix('.update')
    try:
        shutil.copy2(target, backup)
        shutil.copy2(source, replacement)
        for attempt in range(60):
            try:
                replacement.replace(target)
                break
            except PermissionError:
                if attempt == 59:
                    raise
                time.sleep(.5)
    except OSError:
        replacement.unlink(missing_ok=True)
        (updates / 'error.txt').write_text('更新未完成，旧版本已保留。', encoding='utf-8')
        raise
    environment = {key: value for key, value in os.environ.items() if not key.startswith('_PYI')}
    environment.update(BA_GACHA_HOME=str(home), PYINSTALLER_RESET_ENVIRONMENT='1')
    subprocess.Popen([str(target)], cwd=str(home), env=environment, close_fds=True)
