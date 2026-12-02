from __future__ import annotations

import ctypes as C
from ctypes import wintypes as W
import hashlib
import json
from pathlib import Path
import re
import secrets
import shlex
import shutil
import socket
import subprocess
import time

import ba_gacha as core
import preferences as settings
from runtime_paths import RESOURCE_ROOT

KNOWN_PACKAGES = {'com.YostarJP.BlueArchive'}
PACKAGE = re.compile(r'^[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)+$')


def preferences(root):
    return settings.load(root)


def set_source(root, source, target=''):
    if source not in ('auto', 'pc', 'adb') or not isinstance(target, str) or len(target) > 300:
        raise ValueError('请选择有效的数据来源。')
    settings.save(root, {'input_source': source, 'adb_target': target})


def parse_devices(text):
    devices = []
    for line in text.splitlines():
        pieces = line.split()
        if len(pieces) < 2 or pieces[1] != 'device':
            continue
        serial = pieces[0]
        # Emulator support must not silently inspect an unrelated USB phone.
        if serial.startswith('emulator-') or re.fullmatch(r'(127\.0\.0\.1|localhost):[0-9]+', serial):
            devices.append(serial)
    return devices


def parse_activities(text):
    result = []
    for package, pid in re.findall(r'ACTIVITY\s+([A-Za-z0-9_.]+)/[^\r\n]*?\bpid=(\d+)', text):
        if PACKAGE.fullmatch(package) and package in KNOWN_PACKAGES:
            entry = (package, int(pid))
            if entry not in result:
                result.append(entry)
    return result


def emulator_roots():
    k = core.K
    handle = k.CreateToolhelp32Snapshot(2, 0)
    if handle == C.c_void_p(-1).value:
        return []
    roots = set()
    try:
        entry = core.ProcessEntry()
        entry.size = C.sizeof(entry)
        ok = k.Process32FirstW(handle, C.byref(entry))
        while ok:
            if any(name in entry.exe.lower() for name in ('mumu', 'nemu')):
                process = k.OpenProcess(0x1000, False, entry.pid)
                if process:
                    try:
                        buffer = C.create_unicode_buffer(32768)
                        length = W.DWORD(len(buffer))
                        if k.QueryFullProcessImageNameW(process, 0, buffer, C.byref(length)):
                            for parent in list(Path(buffer.value).parents)[:5]:
                                if (parent / 'vms').is_dir():
                                    roots.add(parent)
                    finally:
                        k.CloseHandle(process)
            ok = k.Process32NextW(handle, C.byref(entry))
    finally:
        k.CloseHandle(handle)
    return sorted(roots)


def configured_ports(roots=None):
    result = {}
    for root in emulator_roots() if roots is None else roots:
        for file in (Path(root) / 'vms').glob('*/configs/vm_config.json'):
            try:
                data = json.loads(file.read_text(encoding='utf-8-sig'))
                port = data['vm']['nat']['port_forward']['adb']['host_port']
                if isinstance(port, str) and port.isdigit():
                    port = int(port)
                if isinstance(port, int) and not isinstance(port, bool) and 1 <= port <= 65535:
                    result[port] = 'MuMu ' + file.parents[1].name.replace('MuMuPlayer-', '')
            except (OSError, ValueError, KeyError, TypeError):
                pass
    return result


def adb_path(root):
    bundled = RESOURCE_ROOT / 'adb' / 'adb.exe'
    if bundled.is_file():
        # The adb server can outlive its client. Run it from a stable cache,
        # rather than locking a PyInstaller extraction directory after exit.
        signature = hashlib.sha256(bundled.read_bytes()).hexdigest()[:12]
        directory = Path(root) / 'work' / 'adb' / signature
        directory.mkdir(parents=True, exist_ok=True)
        for name in ('adb.exe', 'AdbWinApi.dll', 'AdbWinUsbApi.dll'):
            source, target = bundled.parent / name, directory / name
            if source.exists() and (not target.exists() or target.stat().st_size != source.stat().st_size):
                shutil.copy2(source, target)
        return directory / 'adb.exe'
    found = shutil.which('adb')
    if not found:
        raise RuntimeError('未找到 ADB，当前程序包的 ADB 文件不完整。')
    return Path(found)


class Adb:
    def __init__(self, executable, serial=None):
        self.executable = str(executable)
        self.serial = serial
        self.root_command = None

    def run(self, arguments, timeout=12, check=True):
        command = [self.executable]
        if self.serial:
            command += ['-s', self.serial]
        command += list(arguments)
        result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if check and result.returncode:
            error = (result.stderr or result.stdout).decode('utf-8', errors='replace').strip()
            raise RuntimeError(error[:1000] or 'ADB 命令未能完成。')
        return result.stdout

    def shell(self, command, timeout=12, root=False, check=True):
        if root and self.root_command:
            command = self.root_command + ' -c ' + shlex.quote(command)
        return self.run(['exec-out', 'sh', '-c', command], timeout=timeout, check=check)

    def text(self, command, **kwargs):
        return self.shell(command, **kwargs).decode('utf-8', errors='replace').strip()

    def ensure_root(self):
        if re.search(r'\buid=0\b', self.text('id')):
            return
        reply = self.run(['root'], check=False).decode('utf-8', errors='replace')
        if 'restarting' in reply or 'already running as root' in reply:
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                try:
                    if ':' in self.serial:
                        Adb(self.executable).run(['connect', self.serial], timeout=3, check=False)
                    if re.search(r'\buid=0\b', self.text('id', timeout=3)):
                        return
                except (OSError, subprocess.SubprocessError, RuntimeError):
                    pass
                time.sleep(0.3)
        for binary in ('su', '/system/bin/su', '/system/xbin/su'):
            try:
                command = shlex.quote(binary)
                result = self.text(command + ' -c id', timeout=4, check=False)
                if re.search(r'\buid=0\b', result):
                    self.root_command = command
                    return
            except (OSError, subprocess.SubprocessError):
                pass
        raise RuntimeError('ADB 尚未获得 root 权限。请开启模拟器 Root 并允许 ADB/Shell 使用 Root。')


def discover(root):
    executable = adb_path(root)
    client = Adb(executable)
    ports = configured_ports()
    for port in ports:
        try:
            with socket.create_connection(('127.0.0.1', port), timeout=0.2):
                pass
            client.run(['connect', f'127.0.0.1:{port}'], timeout=3, check=False)
        except (OSError, subprocess.SubprocessError):
            pass
    serials = parse_devices(client.run(['devices', '-l']).decode('utf-8', errors='replace'))
    serials.sort(key=lambda value: (0 if value.rsplit(':', 1)[-1].isdigit() and int(value.rsplit(':', 1)[-1]) in ports else 1, value))
    targets = []
    seen = set()
    for serial in serials:
        device = Adb(executable, serial)
        try:
            boot = device.text('cat /proc/sys/kernel/random/boot_id', timeout=4)
            activities = parse_activities(device.text("dumpsys activity top | grep -E '^[[:space:]]*ACTIVITY '", timeout=8))
            for package, pid in activities:
                key = (boot or serial, package)
                if key in seen:
                    continue
                seen.add(key)
                port = serial.rsplit(':', 1)[-1]
                brand = ports.get(int(port), 'Android 模拟器') if port.isdigit() else 'Android 模拟器'
                targets.append({'id': serial + '|' + package, 'serial': serial, 'package': package, 'pid': pid,
                                'label': f'{brand} · {serial} · {package}'})
        except (OSError, subprocess.SubprocessError, RuntimeError):
            continue
    return targets


def capture(root, target_id='', targets=None, progress=lambda _: None, session_only=False):
    targets = discover(root) if targets is None else targets
    selected = [target for target in targets if target['id'] == target_id] if target_id else targets
    if not selected:
        raise RuntimeError('未找到模拟器中运行的蔚蓝档案。请连接 ADB、进入游戏后刷新模拟器列表。')
    if len(selected) != 1:
        raise RuntimeError('检测到多个模拟器游戏实例，请在选项里选择设备和包名。')
    target = selected[0]
    device = Adb(adb_path(root), target['serial'])
    progress('正在检查模拟器 Root…')
    device.ensure_root()
    # The process can rename argv[0]; re-resolve its PID from Android ActivityManager.
    running = dict(parse_activities(device.text("dumpsys activity top | grep -E '^[[:space:]]*ACTIVITY '")))
    if target['package'] not in running:
        raise RuntimeError('所选游戏已退出，请重新进入游戏。')
    pid = running[target['package']]
    abi = device.text('getprop ro.product.cpu.abi')
    architectures = {'x86_64': 'x86_64', 'arm64-v8a': 'arm64'}
    if abi not in architectures:
        raise RuntimeError(f'当前读取器需要 64 位 Android，设备 ABI 为 {abi}。')
    binary = RESOURCE_ROOT / 'android' / ('ba-reader-' + architectures[abi])
    if not binary.is_file():
        raise RuntimeError('程序包缺少模拟器读取器，请重新解压完整程序。')
    signature = hashlib.sha256(binary.read_bytes()).hexdigest()
    remote = '/data/local/tmp/ba-gacha-' + signature[:16]
    existing = device.text('sha256sum ' + shlex.quote(remote) + ' 2>/dev/null', root=True, check=False)
    if not existing.startswith(signature):
        device.run(['push', str(binary), remote], timeout=20)
        device.text('chmod 700 ' + shlex.quote(remote), root=True)
    account = '0'
    cache = f'/sdcard/Android/data/{target["package"]}/files/LastConnectSaveData'
    try:
        value = json.loads(device.text('cat ' + shlex.quote(cache), root=True, check=False)).get('UserId')
        if str(value).isdigit():
            account = str(value)
    except (ValueError, TypeError):
        pass
    progress('正在读取模拟器登录态…' if session_only else '正在读取模拟器完整募集列表…')
    arguments = [remote, str(pid), target['package'], account] + (['--session'] if session_only else [])
    command = ' '.join(shlex.quote(value) for value in arguments)
    raw = device.shell(command, timeout=100, root=True, check=False)
    try:
        result = json.loads(raw.decode('utf-8'))
    except (ValueError, UnicodeError):
        raise RuntimeError('模拟器读取器未返回有效数据，请保持募集记录窗口打开后重试。')
    if not result.get('ok'):
        raise RuntimeError(result.get('message', '模拟器读取失败。'))
    if session_only:
        import client_session
        from server_transport import Session
        candidates = []
        for item in result.get('candidates', []):
            session = Session(*(bytes.fromhex(item[name]) for name in ('key','iv','encrypted_key','encrypted_iv')),
                session_key={'AccountServerId':int(item['account_id']),'MxToken':item['token']},
                publisher_id=item['account_id'],counter=secrets.randbelow(1 << 29)+1024)
            profile = {'api_url':'https://prod-game.bluearchiveyostar.com:5000/api/',
                       'gateway_url':'https://prod-gateway.bluearchiveyostar.com:5100/api/', 'bundle_version':item['bundle_version']}
            candidates.append(client_session.encode(session,profile))
        if not candidates:
            raise RuntimeError('未读取到登录态，请进入游戏主界面后重试。')
        return candidates
    return {'account': {'id': result['account_id'], 'id_type': 'AccountServerId'},
            'records': result['records'], 'loaded_count': result['loaded_count'],
            'source': {'kind': 'adb', 'serial': target['serial'], 'package': target['package'], 'pid': pid,
                       'abi': abi, 'metadata_version': result['metadata_version']}}


def capture_session(root, target_id='', targets=None, progress=lambda _: None):
    return capture(root,target_id,targets,progress,session_only=True)
