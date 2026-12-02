from pathlib import Path
import hashlib
import json
import os
import shutil
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from version import VERSION
from bootstrap_runtime import bootstrap


def build():
    work = ROOT / 'work'
    work.mkdir(exist_ok=True)
    bootstrap()
    numbers = ','.join(VERSION.split('.') + ['0'])
    (work / 'backend-version.txt').write_text(f'''VSVersionInfo(
      ffi=FixedFileInfo(filevers=({numbers}),prodvers=({numbers}),mask=0x3f,flags=0,OS=0x40004,fileType=1,subtype=0,date=(0,0)),
      kids=[StringFileInfo([StringTable('080404B0',[
      StringStruct('FileDescription','蔚蓝档案募集记录'),StringStruct('FileVersion','{VERSION}'),
      StringStruct('ProductName','蔚蓝档案募集记录'),StringStruct('ProductVersion','{VERSION}')
      ])]),VarFileInfo([VarStruct('Translation',[2052,1200])])])''', encoding='utf-8')
    subprocess.run([sys.executable, '-m', 'PyInstaller', '--noconfirm', '--distpath', str(work / 'backend-dist'),
                    '--workpath', str(work / 'backend-build'), str(ROOT / 'scripts/backend.spec')], check=True)
    desktop = ROOT / 'desktop'
    if not (desktop / 'node_modules/electron-builder/cli.js').is_file():
        subprocess.run(['npm.cmd', 'ci'], cwd=desktop, check=True)
    environment = {**os.environ, 'CSC_IDENTITY_AUTO_DISCOVERY': 'false'}
    subprocess.run(['node', str(desktop / 'node_modules/electron-builder/cli.js'), '--win', 'portable',
                    '--x64', '--publish', 'never'], cwd=desktop, env=environment, check=True)
    assemble()


def assemble():
    release = ROOT / 'release'
    release.mkdir(exist_ok=True)
    filename = f'BaGaChaHistory-{VERSION}-Windows-x64'
    executable = release / (filename + '.exe')
    shutil.copy2(ROOT / 'work/desktop-dist' / (filename + '.exe'), executable)
    archive_path = release / (filename + '.zip')
    licenses = {'ECharts.txt': ROOT / 'ui/ECHARTS_LICENSE.txt', 'Android-platform-tools.txt': ROOT / 'adb/NOTICE.txt',
                'LICENSE.electron.txt': ROOT / 'work/desktop-dist/win-unpacked/LICENSE.electron.txt',
                'LICENSES.chromium.html': ROOT / 'work/desktop-dist/win-unpacked/LICENSES.chromium.html'}
    licenses.update({path.name: path for path in (ROOT / 'licenses').glob('*') if path.is_file()})
    with zipfile.ZipFile(archive_path, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        prefix = 'BaGaChaHistory-' + VERSION + '/'
        archive.write(executable, prefix + '蔚蓝档案募集记录.exe')
        for name, path in licenses.items():
            archive.write(path, prefix + 'licenses/' + name)
    with zipfile.ZipFile(archive_path) as archive:
        if archive.testzip() is not None:
            raise RuntimeError('压缩包校验失败。')
        if any('/data/' in name or '/work/' in name or name.endswith(('.cmd', '.bat', '.png', '.jpg', 'README.md')) for name in archive.namelist()):
            raise RuntimeError('压缩包包含非发布文件。')
    report = {'version': VERSION, 'assets': []}
    for path in (executable, archive_path):
        digest = hashlib.sha256()
        with path.open('rb') as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                digest.update(chunk)
        report['assets'].append({'name': path.name, 'bytes': path.stat().st_size, 'sha256': digest.hexdigest()})
    binary = report['assets'][0]
    update = {'tag_name': 'v' + VERSION, 'assets': [{'name': binary['name'], 'size': binary['bytes'],
        'digest': 'sha256:' + binary['sha256'], 'browser_download_url':
        'https://github.com/tianyisama/BaGaChaHistory/releases/download/v' + VERSION + '/' + binary['name']}]}
    (release / 'update.json').write_text(json.dumps(update, indent=2), encoding='utf-8')
    (ROOT / 'work/release-manifest.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report))


if __name__ == '__main__':
    build()
