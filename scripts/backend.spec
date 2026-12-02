from pathlib import Path

project = Path(SPECPATH).parent
resources = [(str(project / 'ui'), 'ui'), (str(project / 'characters.json'), '.'),
             (str(project / 'name-map.base.json'), '.'), (str(project / 'licenses'), 'licenses'),
             (str(project / 'adb'), 'adb'), (str(project / 'auth'), 'auth')]
for arch in ('x86_64', 'arm64'):
    resources.append((str(project / 'android' / ('ba-reader-' + arch)), 'android'))
a = Analysis([str(project / 'backend_entry.py')], pathex=[str(project)], binaries=[], datas=resources,
             hiddenimports=[], hookspath=[], hooksconfig={}, runtime_hooks=[], excludes=['PIL', 'tkinter'],
             noarchive=False, optimize=0)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name='BlueArchiveBackend', debug=False,
          bootloader_ignore_signals=False, strip=False, upx=False, console=False,
          version=str(project / 'work/backend-version.txt'), icon=str(project / 'ui/app.ico'))
