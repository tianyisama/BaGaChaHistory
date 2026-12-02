from __future__ import annotations

import argparse
import base64
import ctypes as C
import json
import os
from pathlib import Path
import re
import secrets
import struct
import subprocess
import sys
import time

import ba_gacha as core
import client_session
import secret_store
from runtime_paths import RESOURCE_ROOT
from server_transport import Session


def extract():
    try:
        pid = core.find_game()
    except RuntimeError:
        raise RuntimeError('请启动日服 PC 客户端并进入游戏主界面。') from None
    reader = core.Snapshot(pid)
    try:
        metadata = (reader.game_dir / 'BlueArchive_Data/il2cpp_data/Metadata/global-metadata.dat').read_bytes()
        locations = core.type_locations(metadata, ['GameSessionManager', 'AccountInfo', 'SessionKey'])
        bases = [base for base, _, kind in reader.regions if kind in (0x40000, 0x20000) and reader.read(base, 8) == metadata[:8]]
        names = {struct.pack('<Q', base + item[0]): name for name, item in locations.items() for base in bases}
        classes = {name: set() for name in locations}
        for base, chunk in reader.chunks():
            for needle, name in names.items():
                for match in re.finditer(re.escape(needle), chunk):
                    address = base + match.start() - 16
                    if address % 8 == 0 and core.read_utf8(reader, reader.pointer(address + 24)) == locations[name][1]:
                        classes[name].add(address)
        def text(address):
            raw = reader.read(address, 20)
            if len(raw) != 20:
                return ''
            count = struct.unpack_from('<i', raw, 16)[0]
            return reader.read(address + 20, count * 2).decode('utf-16-le', errors='replace') if 0 <= count <= 4096 else ''
        def array(address):
            count = reader.pointer(address + 24)
            return reader.read(address + 32, count) if 0 < count <= 1024 else b''
        expected = None
        try:
            path = Path(os.environ.get('USERPROFILE') or Path.home()) / 'AppData/LocalLow/YostarJP/BlueArchive/LastConnectSaveData'
            expected = str(json.loads(path.read_text(encoding='utf-8-sig'))['UserId'])
        except (OSError, ValueError, KeyError, TypeError):
            pass
        accounts, managers = set(), {}
        needles = {struct.pack('<Q', pointer): name for name in ('AccountInfo', 'GameSessionManager') for pointer in classes[name]}
        for base, chunk in reader.chunks():
            for needle, name in needles.items():
                for match in re.finditer(re.escape(needle), chunk):
                    address = base + match.start()
                    if address % 8:
                        continue
                    if name == 'AccountInfo':
                        uid, pointer = reader.pointer(address + 16), reader.pointer(address + 24)
                        if not 0 < uid < 10**20 or reader.pointer(pointer) not in classes['SessionKey'] or reader.pointer(pointer + 16) != uid:
                            continue
                        token = text(reader.pointer(pointer + 24))
                        if token and len(token) <= 4096 and (not expected or expected == str(uid)):
                            accounts.add((uid, token))
                    else:
                        profile = {'api_url': text(reader.pointer(address + 0x98)),
                                   'gateway_url': text(reader.pointer(address + 0xa0)),
                                   'bundle_version': text(reader.pointer(address + 0x50))}
                        if profile['api_url'] != 'https://prod-game.bluearchiveyostar.com:5000/api/':
                            continue
                        holder = reader.pointer(address + 0x58)
                        parts = [array(reader.pointer(holder + offset)) for offset in (0x10, 0x18, 0x20)]
                        if list(map(len, parts)) != [5, 5, 6]:
                            continue
                        values = (b''.join(parts), array(reader.pointer(address + 0x60)),
                                  array(reader.pointer(address + 0x68)), array(reader.pointer(address + 0x70)))
                        if [len(value) for value in values] != [16,16,32,32]:
                            continue
                        managers[values] = profile
        if not accounts or not managers or len({uid for uid, _ in accounts}) != 1 or len(accounts) * len(managers) > 16:
            raise RuntimeError('未找到当前账号的有效登录态，请进入游戏主界面后重试。')
        result = []
        for uid, token in accounts:
            for values, profile in managers.items():
                session = Session(*values, session_key={'AccountServerId': uid, 'MxToken': token},
                                  publisher_id=str(uid), counter=secrets.randbelow(1 << 29) + 1024)
                result.append(client_session.encode(session, profile))
        return result
    finally:
        reader.close()


def capture(root, progress=lambda _: None):
    work = Path(root) / 'work'
    work.mkdir(parents=True, exist_ok=True)
    directory = work / ('session-' + secrets.token_hex(8))
    directory.mkdir()
    try:
        command = ['--session-only', '--output', str(directory.resolve())]
        if not getattr(sys, 'frozen', False):
            command.insert(0, str(RESOURCE_ROOT / 'session_capture.py'))
        shell = C.WinDLL('shell32', use_last_error=True)
        shell.ShellExecuteW.argtypes = [C.c_void_p,C.c_wchar_p,C.c_wchar_p,C.c_wchar_p,C.c_wchar_p,C.c_int]
        shell.ShellExecuteW.restype = C.c_ssize_t
        previous = os.environ.get('PYINSTALLER_RESET_ENVIRONMENT')
        if getattr(sys, 'frozen', False):
            os.environ['PYINSTALLER_RESET_ENVIRONMENT'] = '1'
        try:
            code = shell.ShellExecuteW(None, 'runas', sys.executable, subprocess.list2cmdline(command), str(root), 0)
        finally:
            if previous is None:
                os.environ.pop('PYINSTALLER_RESET_ENVIRONMENT', None)
            else:
                os.environ['PYINSTALLER_RESET_ENVIRONMENT'] = previous
        if code <= 32:
            raise RuntimeError('系统权限确认未完成，请重新初始化。')
        progress('正在读取客户端登录态…')
        deadline = time.monotonic() + 150
        while time.monotonic() < deadline:
            try:
                status = json.loads((directory / 'status.json').read_text(encoding='utf-8'))
            except (OSError, ValueError):
                time.sleep(.3)
                continue
            if status['state'] == 'error':
                raise RuntimeError(status['message'])
            if status['state'] == 'complete':
                return secret_store.load(directory / 'candidates.bin')['candidates']
        raise RuntimeError('初始化超时，请进入游戏主界面后重试。')
    finally:
        for name in ('status.json','status.json.tmp','candidates.bin'):
            (directory / name).unlink(missing_ok=True)
        try:
            directory.rmdir()
        except OSError:
            pass


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--session-only', action='store_true')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        candidates = extract()
        secret_store.save(args.output / 'candidates.bin', {'candidates': candidates})
        core.write_json(args.output / 'status.json', {'state':'complete'})
        return 0
    except Exception as error:
        core.write_json(args.output / 'status.json', {'state':'error','message':str(error)})
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
