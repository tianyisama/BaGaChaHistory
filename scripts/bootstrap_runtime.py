from pathlib import Path
import io
import importlib.metadata
import os
import re
import shutil
import subprocess
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parent.parent
ADB_FILES = ('adb.exe', 'AdbWinApi.dll', 'AdbWinUsbApi.dll', 'NOTICE.txt')


def android_sdk():
    return Path(os.environ.get('ANDROID_SDK_ROOT') or os.environ.get('ANDROID_HOME')
                or Path(os.environ.get('LOCALAPPDATA', '')) / 'Android/Sdk')


def bootstrap():
    distribution = importlib.metadata.distribution('cryptography')
    for entry in distribution.files or []:
        if '/licenses/LICENSE' in str(entry).replace('\\','/'):
            source = Path(distribution.locate_file(entry))
            if source.is_file():
                shutil.copy2(source, ROOT / 'licenses' / ('cryptography-' + source.name + '.txt'))
    sdk = android_sdk()
    adb = ROOT / 'adb'
    adb.mkdir(exist_ok=True)
    missing = [name for name in ADB_FILES if not (adb / name).is_file()]
    if missing:
        installed = sdk / 'platform-tools'
        if all((installed / name).is_file() for name in missing):
            for name in missing:
                shutil.copy2(installed / name, adb / name)
        else:
            url = 'https://dl.google.com/android/repository/platform-tools-latest-windows.zip'
            with urllib.request.urlopen(url, timeout=60) as response:
                contents = response.read(64 * 1024 * 1024)
            with zipfile.ZipFile(io.BytesIO(contents)) as archive:
                for name in missing:
                    (adb / name).write_bytes(archive.read('platform-tools/' + name))
    binaries = {'x86_64': 'x86_64-linux-android26', 'arm64': 'aarch64-linux-android26'}
    if all((ROOT / 'android' / ('ba-reader-' + arch)).is_file() for arch in binaries):
        return
    ndk = os.environ.get('ANDROID_NDK_HOME') or os.environ.get('ANDROID_NDK_ROOT')
    if not ndk:
        installed = list((sdk / 'ndk').glob('*'))
        if not installed:
            raise RuntimeError('请安装 Android NDK，或设置 ANDROID_NDK_HOME。')
        ndk = max(installed, key=lambda path: tuple(map(int, re.findall(r'\d+', path.name))))
    ndk = Path(ndk)
    clang = ndk / 'toolchains/llvm/prebuilt/windows-x86_64/bin/clang++.exe'
    for arch, target in binaries.items():
        subprocess.run([str(clang), '--target=' + target, '-std=c++17', '-O3', '-fPIE', '-pie',
                        '-static-libstdc++', '-s', str(ROOT / 'android/reader.cpp'),
                        '-o', str(ROOT / 'android' / ('ba-reader-' + arch))], check=True)
    shutil.copy2(ndk / 'NOTICE', ROOT / 'licenses/Android-NDK.txt')
    shutil.copy2(ndk / 'toolchains/llvm/prebuilt/windows-x86_64/NOTICE', ROOT / 'licenses/LLVM-libcxx.txt')


if __name__ == '__main__':
    bootstrap()
