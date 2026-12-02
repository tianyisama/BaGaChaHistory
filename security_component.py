from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import queue
import shutil
import subprocess
import sys
import threading
import os

from runtime_paths import RESOURCE_ROOT


class CookieLease(str):
    def __new__(cls,value,send,messages,metadata):
        result = super().__new__(cls,value)
        result.send = send
        result.messages = messages
        result.metadata = metadata
        return result

    def set_user_info(self,value):
        self.send({'action':'set_user_info','user_info':value})
        response = self.messages.get(timeout=10)
        if not response or not response.get('ok') or response.get('stage') != 'userinfo_updated':
            raise RuntimeError('认证组件用户信息更新失败。')
        return response


def find_game_root():
    for letter in 'DC EFGHIJKLMNOPQRSTUVWXYZ'.replace(' ', ''):
        for directory in ('YostarGames/BlueArchive_JP', 'YostarGames/BlueArchive_JP_Gamelauncher/BlueArchive_JP'):
            root = Path(letter + ':/') / directory
            if (root / 'BlueArchive_Data/StreamingAssets/Xigncode/x3_x64.xem').is_file():
                return root
    raise ValueError('未找到官方安全组件，请指定日服 PC 客户端的安装目录。')


def prepare(root, game_root):
    source = Path(game_root) / 'BlueArchive_Data/StreamingAssets/Xigncode'
    library = source / 'x3_x64.xem'
    if not library.is_file():
        raise ValueError('指定目录缺少日服 PC 客户端的官方安全组件。')
    digest = hashlib.sha256(library.read_bytes()).hexdigest()[:20]
    directory = Path(root) / 'work/security' / digest
    directory.mkdir(parents=True, exist_ok=True)
    for path in source.glob('*.xem'):
        target = directory / path.name
        if not target.is_file() or target.stat().st_size != path.stat().st_size:
            shutil.copy2(path, target)
    return directory


@contextmanager
def cookie(root, game_root, user_info, seed):
    directory = prepare(root, game_root)
    command = [sys.executable, '--security-cookie'] if getattr(sys,'frozen',False) else [sys.executable,str(RESOURCE_ROOT/'security_worker.py')]
    environment = dict(os.environ)
    if getattr(sys,'frozen',False):
        environment['PYINSTALLER_RESET_ENVIRONMENT'] = '1'
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0,
                               env=environment,
                               creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    messages = queue.Queue()
    metadata = []
    def send(value):
        process.stdin.write(json.dumps(value,separators=(',',':')).encode('utf-8')+b'\n')
        process.stdin.flush()
    def collect():
        try:
            for raw in process.stdout:
                if raw.startswith(b'BA_COOKIE_RESULT '):
                    messages.put(json.loads(raw[len(b'BA_COOKIE_RESULT '):]))
        except (OSError, ValueError):
            pass
        finally:
            messages.put(None)
    threading.Thread(target=collect, daemon=True).start()
    def collect_stages():
        for raw in process.stderr:
            if raw.startswith(b'BA_COOKIE_STAGE '):
                metadata.append(json.loads(raw[len(b'BA_COOKIE_STAGE '):]))
    threading.Thread(target=collect_stages,daemon=True).start()
    try:
        value = {'action': 'cookie', 'sdk_dir': str(directory.resolve()), 'license': 'zL_cNryitNj0',
                 'user_info': user_info, 'seed': seed, 'keepalive': True}
        send(value)
        try:
            result = messages.get(timeout=45)
        except queue.Empty:
            raise RuntimeError('安全组件认证超时，请重试。') from None
        if not result or not result.get('ok') or not isinstance(result.get('cookie'), str):
            raise RuntimeError('官方安全组件认证未完成，请重新查询。')
        yield CookieLease(result['cookie'],send,messages,metadata)
    finally:
        try:
            process.stdin.write(b'close\n')
            process.stdin.flush()
            process.stdin.close()
            process.wait(timeout=8)
        except (OSError, subprocess.TimeoutExpired):
            # A frozen helper has a bootloader parent and a Python child. Both
            # must exit before closing a pipe being read by the collector.
            try:
                subprocess.run([str(Path(os.environ['SystemRoot'])/'System32/taskkill.exe'),
                    '/PID',str(process.pid),'/T','/F'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                    timeout=8,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            finally:
                if process.poll() is None:
                    process.kill()
                process.wait(timeout=5)
        process.stdout.close()
        process.stderr.close()
