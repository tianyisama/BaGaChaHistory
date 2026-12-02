"""Export Blue Archive recruitment history through a Windows VA snapshot.

The game process is queried and cloned for inspection. Its memory is never
written to, and no code, driver, proxy, or network request is installed/sent.
"""
from __future__ import annotations

import argparse
import collections
import csv
import ctypes as C
from ctypes import wintypes as W
import datetime as dt
import html
import json
import math
from pathlib import Path
import struct
import subprocess
import sys

from runtime_paths import APP_ROOT, RESOURCE_ROOT

ROOT = APP_ROOT
K = C.WinDLL('kernel32', use_last_error=True)


class ProcessEntry(C.Structure):
    _fields_ = [('size', W.DWORD), ('usage', W.DWORD), ('pid', W.DWORD),
                ('heap', C.c_size_t), ('module', W.DWORD), ('threads', W.DWORD),
                ('parent', W.DWORD), ('priority', W.LONG), ('flags', W.DWORD),
                ('exe', W.WCHAR * 260)]


class MemoryInfo(C.Structure):
    _fields_ = [('base', C.c_void_p), ('allocation', C.c_void_p),
                ('allocation_protect', W.DWORD), ('partition', W.WORD),
                ('size', C.c_size_t), ('state', W.DWORD),
                ('protect', W.DWORD), ('kind', W.DWORD)]


K.CreateToolhelp32Snapshot.argtypes = [W.DWORD, W.DWORD]
K.CreateToolhelp32Snapshot.restype = W.HANDLE
K.Process32FirstW.argtypes = [W.HANDLE, C.POINTER(ProcessEntry)]
K.Process32NextW.argtypes = [W.HANDLE, C.POINTER(ProcessEntry)]
K.OpenProcess.argtypes = [W.DWORD, W.BOOL, W.DWORD]
K.OpenProcess.restype = W.HANDLE
K.CloseHandle.argtypes = [W.HANDLE]
K.GetCurrentProcess.restype = W.HANDLE
K.QueryFullProcessImageNameW.argtypes = [W.HANDLE, W.DWORD, W.LPWSTR, C.POINTER(W.DWORD)]
K.VirtualQueryEx.argtypes = [W.HANDLE, C.c_void_p, C.POINTER(MemoryInfo), C.c_size_t]
K.VirtualQueryEx.restype = C.c_size_t
K.ReadProcessMemory.argtypes = [W.HANDLE, C.c_void_p, C.c_void_p, C.c_size_t, C.POINTER(C.c_size_t)]
K.PssCaptureSnapshot.argtypes = [W.HANDLE, W.DWORD, W.DWORD, C.POINTER(W.HANDLE)]
K.PssCaptureSnapshot.restype = W.DWORD
K.PssQuerySnapshot.argtypes = [W.HANDLE, W.DWORD, C.c_void_p, W.DWORD]
K.PssQuerySnapshot.restype = W.DWORD
K.PssFreeSnapshot.argtypes = [W.HANDLE, W.HANDLE]
K.PssFreeSnapshot.restype = W.DWORD


def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + '.tmp')
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    temp.replace(path)


def find_game():
    handle = K.CreateToolhelp32Snapshot(2, 0)
    if handle == C.c_void_p(-1).value:
        raise C.WinError(C.get_last_error())
    try:
        entry = ProcessEntry()
        entry.size = C.sizeof(entry)
        ok = K.Process32FirstW(handle, C.byref(entry))
        matches = []
        while ok:
            if entry.exe.casefold() == 'bluearchive.exe':
                matches.append(entry.pid)
            ok = K.Process32NextW(handle, C.byref(entry))
    finally:
        K.CloseHandle(handle)
    if not matches:
        raise RuntimeError('请启动游戏并打开「募集記録」；离线统计可使用 --offline records.json。')
    if len(matches) != 1:
        raise RuntimeError('检测到多个游戏进程，请只保留一个 BlueArchive.exe。')
    return matches[0]


class Snapshot:
    def __init__(self, pid):
        self.original = self.snapshot = self.handle = None
        self.original = K.OpenProcess(0x1480, False, pid)
        if not self.original:
            raise C.WinError(C.get_last_error())
        try:
            image = C.create_unicode_buffer(32768)
            length = W.DWORD(len(image))
            if not K.QueryFullProcessImageNameW(self.original, 0, image, C.byref(length)):
                raise C.WinError(C.get_last_error())
            self.game_dir = Path(image.value).parent
            self.snapshot = W.HANDLE()
            code = K.PssCaptureSnapshot(self.original, 1, 0, C.byref(self.snapshot))
            if code:
                raise C.WinError(code)
            self.handle = W.HANDLE()
            code = K.PssQuerySnapshot(self.snapshot, 1, C.byref(self.handle), C.sizeof(self.handle))
            if code:
                raise C.WinError(code)
            self.regions = list(self._regions())
        except BaseException:
            self.close()
            raise

    def close(self):
        code = 0
        if self.snapshot and self.snapshot.value:
            code = K.PssFreeSnapshot(K.GetCurrentProcess(), self.snapshot)
        if self.original:
            K.CloseHandle(self.original)
        self.original = self.snapshot = self.handle = None
        if code:
            raise C.WinError(code)

    def read(self, address, size):
        buffer = C.create_string_buffer(size)
        count = C.c_size_t()
        K.ReadProcessMemory(self.handle, address, buffer, size, C.byref(count))
        return buffer.raw[:count.value]

    def pointer(self, address):
        raw = self.read(address, 8)
        return struct.unpack('<Q', raw)[0] if len(raw) == 8 else 0

    def _regions(self):
        address = 0
        info = MemoryInfo()
        while address < 0x7FFF_FFFF_FFFF:
            if not K.VirtualQueryEx(self.handle, address, C.byref(info), C.sizeof(info)):
                break
            base = info.base or 0
            end = base + info.size
            if end <= address:
                break
            if info.state == 0x1000 and not info.protect & 0x101 and info.protect & 0xFE:
                yield base, info.size, info.kind
            address = end

    def chunks(self):
        step = 8 * 1024 * 1024
        for base, size, kind in self.regions:
            if kind == 0x20000:
                for offset in range(0, size, step):
                    yield base + offset, self.read(base + offset, min(size - offset, step + 64))


def schema(metadata):
    magic, version = struct.unpack_from('<II', metadata)
    if magic != 0xFAB11BAF or version not in (38, 39):
        raise RuntimeError(f'当前提取器已验证 metadata v39，本机文件版本为 {version}，请先更新结构解析。')
    sections = [struct.unpack_from('<III', metadata, 8 + i * 12) for i in range(31)]
    strings = sections[2][0]
    types, type_size, type_count = sections[19]
    stride = type_size // type_count
    if stride != 82:
        raise RuntimeError('客户端类型结构已变化，已停止读取记录。')
    def text(index):
        pos = strings + index
        return metadata[pos:metadata.index(0, pos)].decode('utf-8')
    for i in range(type_count):
        pos = types + stride * i
        ni, ns = struct.unpack_from('<II', metadata, pos)
        if text(ni) != 'GachaHistoryDB' or text(ns) != 'MX.GameLogic.DBModel':
            continue
        start = struct.unpack_from('<i', metadata, pos + 26)[0]
        count = struct.unpack_from('<H', metadata, pos + 62)[0]
        fields = []
        for j in range(count):
            fi = struct.unpack_from('<I', metadata, sections[11][0] + (start + j) * 12)[0]
            fields.append(text(fi))
        expected = [f'<{name}>k__BackingField' for name in
                    ('RecruitedAt', 'ShopRecruitId', 'RecruitCount', 'SeqInBatch', 'CharacterId')]
        if fields != expected:
            raise RuntimeError('GachaHistoryDB 字段已变化，已停止读取记录。')
        return strings + ni, strings + ns
    raise RuntimeError('客户端中未找到 GachaHistoryDB。')


def decode_record(raw):
    if len(raw) < 48:
        return None
    ticks, shop, count, seq, character = struct.unpack_from('<QQiiQ', raw, 16)
    time_ticks = ticks & ((1 << 62) - 1)
    # Managed object headers also appear in type metadata. Check every record
    # field before treating a pointer match as a recruitment-history object.
    if not (637134336000000000 <= time_ticks <= 640605888000000000
            and 10000 <= character < 30000 and count in (1, 10)
            and 0 <= seq < count and 0 < shop < 1000000000):
        return None
    return {'RecruitedAtTicks': ticks, 'ShopRecruitId': shop,
            'RecruitCount': count, 'SeqInBatch': seq, 'CharacterId': character}


def type_locations(metadata, wanted):
    sections = [struct.unpack_from('<III', metadata, 8 + i * 12) for i in range(31)]
    strings = sections[2][0]
    start, size, count = sections[19]
    stride = size // count
    found = {}
    for i in range(count):
        ni, ns = struct.unpack_from('<II', metadata, start + i * stride)
        pos = strings + ni
        name = metadata[pos:metadata.index(0, pos)].decode('utf-8')
        if name in wanted:
            pos = strings + ns
            namespace = metadata[pos:metadata.index(0, pos)].decode('utf-8')
            found[name] = (strings + ni, namespace)
    if set(found) != set(wanted):
        raise RuntimeError('客户端账号或募集缓存结构已变化。')
    return found


def read_utf8(reader, address, limit=120):
    if not address:
        return ''
    return reader.read(address, limit).split(b'\0', 1)[0].decode('utf-8', errors='replace')


def read_history_list(reader, address, record_classes):
    raw = reader.read(address, 40)
    if len(raw) != 40:
        return None
    array = struct.unpack_from('<Q', raw, 16)[0]
    count = struct.unpack_from('<i', raw, 24)[0]
    if not array or not 0 <= count <= 100000:
        return None
    header = reader.read(array, 32)
    if len(header) != 32:
        return None
    capacity = struct.unpack_from('<Q', header, 24)[0]
    if not count <= capacity <= 200000:
        return None
    raw = reader.read(array + 32, count * 8)
    if len(raw) != count * 8:
        return None
    result = []
    for (pointer,) in struct.iter_unpack('<Q', raw):
        if reader.pointer(pointer) not in record_classes:
            return None
        record = decode_record(reader.read(pointer, 48))
        if record is None:
            return None
        result.append(record)
    return result


def extract(progress):
    reader = Snapshot(find_game())
    try:
        path = reader.game_dir / 'BlueArchive_Data' / 'il2cpp_data' / 'Metadata' / 'global-metadata.dat'
        metadata = path.read_bytes()
        schema(metadata)
        locations = type_locations(metadata, ['GachaHistoryDB', 'GachaInfoObject', 'AccountInfo', 'SessionKey'])
        bases = [base for base, _, kind in reader.regions
                 if kind in (0x40000, 0x20000) and reader.read(base, 8) == metadata[:8]]
        if not bases:
            raise RuntimeError('快照中未找到已加载的客户端元数据。')
        progress('正在定位募集历史类型…')
        names = {struct.pack('<Q', base + info[0]): name
                 for name, info in locations.items() for base in bases}
        classes = {name: set() for name in locations}
        for base, chunk in reader.chunks():
            for needle, name in names.items():
                start = 0
                while (pos := chunk.find(needle, start)) >= 0:
                    start = pos + 8
                    address = base + pos - 16
                    if address % 8 == 0 and read_utf8(reader, reader.pointer(address + 24)) == locations[name][1]:
                        classes[name].add(address)
        if not classes['GachaHistoryDB'] or not classes['GachaInfoObject']:
            raise RuntimeError('募集历史尚未加载。请打开「募集記録」，等待记录显示后再提取。')
        progress('正在读取账号和完整募集列表…')
        needles = {struct.pack('<Q', address): name for name in ['GachaInfoObject', 'AccountInfo']
                   for address in classes[name]}
        caches = {}
        accounts = set()
        for base, chunk in reader.chunks():
            for needle, name in needles.items():
                start = 0
                while (pos := chunk.find(needle, start)) >= 0:
                    start = pos + 8
                    if (base + pos) % 8:
                        continue
                    address = base + pos
                    if name == 'AccountInfo':
                        account_id = reader.pointer(address + 0x10)
                        session = reader.pointer(address + 0x18)
                        if (0 < account_id < 10**18 and reader.pointer(session) in classes['SessionKey']
                                and reader.pointer(session + 0x10) == account_id):
                            accounts.add(str(account_id))
                    else:
                        # _gachaHistoryCache is the List<GachaHistoryDB> used by
                        # the client; read its actual Count, never the UI page size.
                        pointer = reader.pointer(address + 0x28)
                        records = read_history_list(reader, pointer, classes['GachaHistoryDB']) if pointer else None
                        if records is not None and records:
                            key = tuple(sorted(tuple(record.values()) for record in records))
                            caches[key] = records
        if len(caches) != 1:
            raise RuntimeError('募集缓存未唯一确定，请重新打开「募集記録」；切换过账号时请重启游戏后更新。')
        account_path = Path.home() / 'AppData' / 'LocalLow' / 'YostarJP' / 'BlueArchive' / 'LastConnectSaveData'
        try:
            connected_id = str(json.loads(account_path.read_text(encoding='utf-8-sig'))['UserId'])
        except (OSError, ValueError, KeyError):
            connected_id = None
        if connected_id in accounts:
            account_id = connected_id
        elif len(accounts) == 1:
            account_id = next(iter(accounts))
        else:
            raise RuntimeError('未能确定当前账号唯一 ID，请进入游戏后重试。')
        records = next(iter(caches.values()))
        return {'account': {'id': account_id, 'id_type': 'AccountServerId'},
                'records': sorted(records, key=lambda r: (r['RecruitedAtTicks'], r['SeqInBatch']), reverse=True),
                'loaded_count': len(records)}
    finally:
        reader.close()


def game_time(ticks):
    value = ticks & ((1 << 62) - 1)
    return dt.datetime(1, 1, 1) + dt.timedelta(microseconds=value // 10)


def decorate(records, dictionary):
    characters = dictionary.get('characters', {})
    pools = dictionary.get('pools', {})
    result = []
    for record in records:
        row = {k: record[k] for k in ('RecruitedAtTicks', 'ShopRecruitId', 'RecruitCount', 'SeqInBatch', 'CharacterId')}
        student = characters.get(str(row['CharacterId']), {})
        pool = pools.get(str(row['ShopRecruitId']), {})
        row.update(Time=game_time(row['RecruitedAtTicks']).strftime('%Y-%m-%d %H:%M:%S'),
                   Name=student.get('name', f"ID {row['CharacterId']}"),
                   NameJP=student.get('jp_name', student.get('name', f"ID {row['CharacterId']}")),
                   StarGrade=student.get('star_grade'),
                   PoolName=pool.get('name', str(row['ShopRecruitId'])),
                   IsPickup=row['CharacterId'] in pool['pickup_character_ids'] if 'pickup_character_ids' in pool else None)
        result.append(row)
    return sorted(result, key=lambda r: (r['RecruitedAtTicks'], r['SeqInBatch']), reverse=True)


def summarize(rows):
    counts = collections.Counter(row['StarGrade'] for row in rows)
    batches = collections.defaultdict(list)
    for row in rows:
        batches[(row['RecruitedAtTicks'], row['ShopRecruitId'], row['RecruitCount'])].append(row['SeqInBatch'])
    partial = sum(sorted(values) != list(range(key[2])) for key, values in batches.items())
    return {'total': len(rows), 'rarities': {str(k): counts[k] for k in (3, 2, 1, None) if counts[k]},
            'rates': {str(k): counts[k] / len(rows) for k in (3, 2, 1, None) if counts[k]},
            'batch_count': len(batches), 'ten_pull_batches': sum(key[2] == 10 for key in batches),
            'incomplete_batches': partial, 'start_time': min(row['Time'] for row in rows),
            'end_time': max(row['Time'] for row in rows),
            'pool_ids': sorted({row['ShopRecruitId'] for row in rows}),
            'pickup_count': sum(row['IsPickup'] is True for row in rows),
            'unknown_character_ids': sorted({row['CharacterId'] for row in rows if row['StarGrade'] is None}),
            'three_star_records': [row for row in rows if row['StarGrade'] == 3]}


PALETTE = {3: '#b050ab', 2: '#27a6c9', 1: '#8c9db1', None: '#d1d6dd'}


def chart(output, rows, summary):
    total = len(rows)
    counts = collections.Counter(row['StarGrade'] for row in rows)
    stars = [k for k in (3, 2, 1, None) if counts[k]]
    rare_rows = summary['three_star_records'][:8]
    height = 650 + 46 * len(rare_rows)
    subtitle = f"{summary['start_time']} — {summary['end_time']}  ·  {summary['ten_pull_batches']} 组十连"
    text_items = [(64, 64, '募集记录 · 星级比例', 32, '#152d46'),
                  (64, 105, subtitle, 17, '#687a8c'),
                  (280, 324, str(total), 60, '#152d46'), (280, 365, '总募集 / 抽', 18, '#687a8c')]
    for i, star in enumerate(stars):
        y = 220 + i * 83
        text_items.extend([(570, y, f'★{star}' if star else '未识别', 26, '#152d46'),
                           (815, y, f'{counts[star]} 抽', 27, '#152d46'),
                           (1035, y, f'{counts[star] / total:.1%}', 27, PALETTE[star])])
    text_items.append((64, 566, f"三星记录  ·  {summary['rarities'].get('3', 0)} 个", 24, '#152d46'))
    for i, row in enumerate(rare_rows):
        y = 614 + i * 46
        text_items.extend([(64, y, row['Name'] + ('  ·  PICKUP' if row['IsPickup'] else ''), 21, '#152d46'),
                           (810, y, row['Time'], 18, '#687a8c')])
    text_items.append((64, height - 28, '原始募集缓存导出  ·  基础星级  ·  卡池 ' + ', '.join(map(str, summary['pool_ids'])), 15, '#7a8998'))
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="{height}" viewBox="0 0 1200 {height}">',
             '<rect width="100%" height="100%" fill="#fbfcfe"/>',
             '<g font-family="Microsoft YaHei UI, Meiryo, sans-serif">']
    circumference = 2 * math.pi * 143
    offset = 0
    for star in stars:
        length = circumference * counts[star] / total
        parts.append(f'<circle cx="280" cy="305" r="143" fill="none" stroke="{PALETTE[star]}" stroke-width="62" stroke-dasharray="{length:.6f} {circumference:.6f}" stroke-dashoffset="{-offset:.6f}" transform="rotate(-90 280 305)"/>')
        offset += length
    for i, star in enumerate(stars):
        parts.append(f'<circle cx="535" cy="{210 + i * 83}" r="7" fill="{PALETTE[star]}"/>')
    parts.append('<path d="M64 515 H1136" stroke="#dde4ec"/>')
    for x, y, value, size, color in text_items:
        anchor = ' text-anchor="middle"' if x == 280 else ''
        parts.append(f'<text x="{x}" y="{y}" fill="{color}" font-size="{size}"{anchor}>{html.escape(value)}</text>')
    parts.append('</g></svg>')
    (output / 'rarity.svg').write_text(''.join(parts), encoding='utf-8')
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return
    scale = 2
    image = Image.new('RGB', (2400, height * scale), '#fbfcfe')
    draw = ImageDraw.Draw(image)
    angle = -90
    for star in stars:
        end = angle + 360 * counts[star] / total
        draw.pieslice(tuple(int(v * scale) for v in (106, 131, 454, 479)), start=angle, end=end, fill=PALETTE[star])
        angle = end
    draw.ellipse(tuple(int(v * scale) for v in (168, 193, 392, 417)), fill='#fbfcfe')
    draw.line((128, 1030, 2272, 1030), fill='#dde4ec', width=2)
    for i, star in enumerate(stars):
        x, y = 535, 210 + i * 83
        draw.ellipse(((x - 7) * scale, (y - 7) * scale, (x + 7) * scale, (y + 7) * scale), fill=PALETTE[star])
    font_path = Path('C:/Windows/Fonts/msyh.ttc')
    if not font_path.exists():
        font_path = Path('C:/Windows/Fonts/meiryo.ttc')
    for x, y, value, size, color in text_items:
        font = ImageFont.truetype(str(font_path), size * scale)
        draw.text((x * scale, y * scale), value, font=font, fill=color, anchor='ms' if x == 280 else 'ls')
    image.resize((1200, height), Image.Resampling.LANCZOS).save(output / 'rarity.png')


def export(records, output, dictionary, account=None):
    rows = decorate(records, dictionary)
    if not rows:
        raise RuntimeError('输入文件没有募集记录。')
    summary = summarize(rows)
    write_json(output / 'records.json', {'schema_version': 1, 'exported_at': dt.datetime.now().isoformat(timespec='seconds'),
              'source': 'BlueArchive.exe / Windows PSS / GachaHistoryDB',
              'time_basis': '游戏内显示时间，保留原始 .NET ticks，未额外转换时区',
              'scope': '当前游戏进程中已加载的募集历史', 'account': account, 'records': rows})
    write_json(output / 'summary.json', summary)
    with (output / 'records.csv').open('w', encoding='utf-8-sig', newline='') as file:
        writer = csv.writer(file)
        writer.writerow(['时间', '角色', '基础星级', '卡池', '卡池ID', '募集类型', '批次内序号(0起)', '角色ID', 'PICKUP', '原始时间Ticks'])
        for row in rows:
            writer.writerow([row['Time'], row['Name'], row['StarGrade'], row['PoolName'], row['ShopRecruitId'],
                             f"{row['RecruitCount']}连", row['SeqInBatch'], row['CharacterId'],
                             '' if row['IsPickup'] is None else ('是' if row['IsPickup'] else '否'), row['RecruitedAtTicks']])
    chart(output, rows, summary)
    return summary


def elevate():
    shell = C.WinDLL('shell32', use_last_error=True)
    shell.IsUserAnAdmin.restype = W.BOOL
    if shell.IsUserAnAdmin():
        return False
    shell.ShellExecuteW.argtypes = [W.HWND, W.LPCWSTR, W.LPCWSTR, W.LPCWSTR, W.LPCWSTR, C.c_int]
    shell.ShellExecuteW.restype = C.c_ssize_t
    args = subprocess.list2cmdline([str(Path(__file__).resolve()), *sys.argv[1:]])
    result = shell.ShellExecuteW(None, 'runas', sys.executable, args, str(ROOT), 1)
    if result <= 32:
        raise RuntimeError('管理员启动未完成。可右键启动脚本，以管理员身份运行。')
    return True


def main():
    parser = argparse.ArgumentParser(description='Blue Archive 募集记录提取与星级比例图')
    parser.add_argument('--offline', type=Path, help='从已保存的 records.json 重新生成 CSV 与比例图')
    parser.add_argument('--output', type=Path, default=ROOT / 'data')
    parser.add_argument('--elevate', action='store_true', help='在线提取时请求管理员权限')
    parser.add_argument('--pause', action='store_true', help='结束后保留窗口')
    parser.add_argument('--capture-only', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if C.sizeof(C.c_void_p) != 8:
        raise RuntimeError('请使用 64 位 Python。')
    try:
        if args.elevate and not args.offline and elevate():
            return 0
        output = args.output.resolve()
        output.mkdir(parents=True, exist_ok=True)
        def progress(message):
            print(message, flush=True)
            write_json(output / 'status.json', {'state': 'running', 'message': message})
        from name_mapper import dictionary as load_dictionary
        dictionary = load_dictionary(ROOT)
        if args.offline:
            data = json.loads(args.offline.read_text(encoding='utf-8-sig'))
            records = data['records'] if isinstance(data, dict) else data
            account = data.get('account') if isinstance(data, dict) else None
        else:
            progress('正在创建只读进程快照…')
            capture = extract(progress)
            records, account = capture['records'], capture['account']
            if args.capture_only:
                write_json(output / 'capture.json', capture)
                write_json(output / 'status.json', {'state': 'complete', 'total': len(records)})
                return 0
            from history_store import HistoryStore
            store = HistoryStore(ROOT)
            store.merge(capture)
            records = store.load(account['id'])['records']
        progress('正在导出数据与比例图…')
        summary = export(records, output, dictionary, account)
        write_json(output / 'status.json', {'state': 'complete', 'total': summary['total'],
                   'rarities': summary['rarities'], 'incomplete_batches': summary['incomplete_batches']})
        print(f"完成：{summary['total']} 抽，三星 {summary['rarities'].get('3', 0)} 个。\n{output}", flush=True)
        result = 0
    except Exception as error:
        args.output.mkdir(parents=True, exist_ok=True)
        write_json(args.output / 'status.json', {'state': 'error', 'message': str(error)})
        print(f'提取失败：{error}', file=sys.stderr, flush=True)
        result = 1
    if args.pause:
        input('按回车关闭窗口…')
    return result


if __name__ == '__main__':
    raise SystemExit(main())
