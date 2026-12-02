from __future__ import annotations

import collections
import colorsys
import datetime as dt
import hashlib
import json
from pathlib import Path
import re
import threading

import ba_gacha as core
import name_mapper

FIELDS = ('RecruitedAtTicks', 'ShopRecruitId', 'RecruitCount', 'SeqInBatch', 'CharacterId')
CHARACTER_COLORS = ('#008577', '#b64f86', '#8463bd', '#996011', '#3677b5', '#b34e50', '#427c3f', '#827428')


def account_id(value):
    value = str(value or '')
    if not re.fullmatch(r'[1-9][0-9]{0,19}', value):
        raise ValueError('账号必须使用游戏内唯一数字 ID。')
    return value


def identity(row):
    return row['RecruitedAtTicks'], row['ShopRecruitId'], row['SeqInBatch']


def normalize(row):
    values = {}
    for key in FIELDS:
        value = row.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, str)):
            raise ValueError(f'募集记录的 {key} 不是有效整数。')
        values[key] = int(value)
    if (not 637134336000000000 <= values['RecruitedAtTicks'] & ((1 << 62) - 1) <= 640605888000000000
            or values['RecruitCount'] not in (1, 10)
            or not 0 <= values['SeqInBatch'] < values['RecruitCount']
            or not 10000 <= values['CharacterId'] < 30000
            or not 0 < values['ShopRecruitId'] < 1000000000):
        raise ValueError('募集记录包含无效的时间、角色或批次序号。')
    for key in ('Name', 'NameJP', 'StarGrade', 'IsPickup', 'PoolName'):
        if key in row:
            values[key] = row[key]
    return values


def merge_records(old, new):
    merged = {}
    duplicates = 0
    added = 0
    for is_new, source in ((False, old), (True, new)):
        for item in source:
            row = normalize(item)
            key = identity(row)
            if key in merged:
                previous = merged[key]
                if any(previous[field] != row[field] for field in FIELDS):
                    raise ValueError('同一募集记录的角色或募集类型不一致，历史数据未被覆盖。')
                if is_new:
                    duplicates += 1
                continue
            merged[key] = row
            if is_new:
                added += 1
    return sorted(merged.values(), key=lambda row: (row['RecruitedAtTicks'], row['ShopRecruitId'], row['SeqInBatch'])), added, duplicates


def text_contrast(color):
    channels = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4 for value in channels]
    luminance = sum(value * weight for value, weight in zip(linear, (0.2126, 0.7152, 0.0722)))
    return 1.05 / (luminance + 0.05)


def readable_color(color):
    while text_contrast(color) < 4.5:
        color = '#' + ''.join(f'{int(int(color[i:i + 2], 16) * 0.94):02x}' for i in (1, 3, 5))
    return color


def name_colors(rows, existing=None):
    colors = {}
    for name, value in (existing or {}).items():
        if isinstance(name, str) and isinstance(value, str) and re.fullmatch(r'#[0-9a-fA-F]{6}', value):
            value = readable_color(value)
            if value not in colors.values():
                colors[name] = value
    used = set(colors.values())
    for row in sorted(rows, key=lambda value: (value['RecruitedAtTicks'], value['SeqInBatch'])):
        if row['StarGrade'] != 3 or row['Name'] in colors:
            continue
        available = next((value for value in CHARACTER_COLORS if value not in used), None)
        index = len(colors)
        while available is None or available in used:
            rgb = colorsys.hls_to_rgb((index * 0.381966 + 0.04) % 1,
                                     0.30 + (index // 5 % 5) * 0.025,
                                     0.50 + (index % 5) * 0.07)
            available = readable_color('#' + ''.join(f'{round(value * 255):02x}' for value in rgb))
            index += 1
        colors[row['Name']] = available
        used.add(available)
    return colors


class HistoryStore:
    def __init__(self, root):
        self.root = Path(root)
        self.directory = self.root / 'data' / 'accounts'
        self.directory.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.reload_dictionary()

    def reload_dictionary(self):
        with self.lock:
            self.dictionary = name_mapper.dictionary(self.root)

    def _decorate(self, records):
        rows = core.decorate(records, self.dictionary)
        fallback = {identity(row): row for row in records}
        for row in rows:
            old = fallback[identity(row)]
            if row['StarGrade'] is None and old.get('StarGrade') in (1, 2, 3):
                row['StarGrade'] = old['StarGrade']
                row['Name'] = old.get('Name', row['Name'])
                row['NameJP'] = old.get('NameJP', row['NameJP'])
                row['IsPickup'] = old.get('IsPickup', row['IsPickup'])
            if 'RecordId' in old:
                row['RecordId'] = old['RecordId']
        return rows

    def _character_colors(self, document, rows):
        existing = dict(document.get('character_colors', {}))
        legacy = document.get('name_colors', {})
        for row in document.get('records', []):
            key = str(row['CharacterId'])
            if key not in existing:
                color = legacy.get(row.get('Name')) or legacy.get(row.get('NameJP'))
                if color:
                    existing[key] = color
        indexed = [{**row, 'Name': str(row['CharacterId'])} for row in rows]
        return name_colors(indexed, existing)

    def path(self, uid):
        return self.directory / (account_id(uid) + '.json')

    def accounts(self):
        return sorted((path.stem for path in self.directory.glob('*.json') if path.stem.isdigit()), key=int)

    def load(self, uid):
        return json.loads(self.path(uid).read_text(encoding='utf-8'))

    def merge(self, payload, uid=None):
        if not isinstance(payload, dict) or not isinstance(payload.get('records'), list):
            raise ValueError('请选择本工具导出的募集记录 JSON。')
        uid = account_id((payload.get('account') or {}).get('id') or uid)
        with self.lock:
            path = self.path(uid)
            old = self.load(uid) if path.exists() else {'records': []}
            merged, added, duplicates = merge_records(old['records'], payload['records'])
            rows = self._decorate(merged)
            for row in rows:
                row['RecordId'] = hashlib.sha256((uid + ':' + ':'.join(map(str, identity(row)))).encode()).hexdigest()[:32]
            colors = self._character_colors(old, rows)
            result = {'schema_version': 2, 'account': {'id': uid, 'id_type': 'AccountServerId'},
                      'updated_at': dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).isoformat(timespec='seconds'),
                      'character_colors': colors,
                      'name_colors': {row['Name']: colors[str(row['CharacterId'])] for row in rows if row['StarGrade'] == 3}, 'records': rows}
            core.write_json(path, result)
            core.write_json(self.root / 'data' / 'records.json', result)
            core.write_json(self.root / 'data' / 'selection.json', {'account_id': uid})
            return {'account_id': uid, 'total': len(rows), 'added': added, 'duplicates': duplicates}

    def selected(self):
        try:
            uid = json.loads((self.root / 'data' / 'selection.json').read_text(encoding='utf-8'))['account_id']
        except (OSError, KeyError, ValueError):
            uid = None
        accounts = self.accounts()
        return uid if uid in accounts else next(iter(accounts), None)

    def manage_accounts(self):
        with self.lock:
            result = []
            for uid in self.accounts():
                document = self.load(uid)
                result.append({'id': uid, 'count': len(document['records']),
                               'updated_at': document.get('updated_at'), 'bytes': self.path(uid).stat().st_size})
            return result

    def delete(self, uid):
        uid = account_id(uid)
        with self.lock:
            if not self.path(uid).is_file():
                raise ValueError('该账号数据已不存在。')
            self.path(uid).unlink()
            selected = self.selected()
            core.write_json(self.root / 'data/selection.json', {'account_id': selected})
            snapshot = self.root / 'data/records.json'
            if selected:
                core.write_json(snapshot, self.load(selected))
            else:
                snapshot.unlink(missing_ok=True)
            return {'deleted': uid, 'account_id': selected}

    def export_document(self, uid):
        with self.lock:
            document = self.load(uid)
            rows = self._decorate(document['records'])
            colors = self._character_colors(document, rows)
            return {**document, 'records': rows, 'character_colors': colors,
                    'name_colors': {row['Name']: colors[str(row['CharacterId'])] for row in rows if row['StarGrade'] == 3}}

    def view(self, uid=None):
        accounts = self.accounts()
        uid = account_id(uid) if uid else self.selected()
        if not uid:
            return {'accounts': accounts, 'account_id': None, 'total': 0, 'rarities': {}, 'history': [], 'updated_at': None,
                    'name_source': self.dictionary.get('name_source', 'schale'),
                    'mapping_revision': self.dictionary.get('mapping_revision', '')}
        document = self.export_document(uid)
        rows = sorted(document['records'], key=lambda row: (row['RecruitedAtTicks'], row['ShopRecruitId'], row['SeqInBatch']))
        counts = collections.Counter(row['StarGrade'] for row in rows)
        history = []
        previous = 0
        for number, row in enumerate(rows, 1):
            if row['StarGrade'] == 3:
                history.append({'name': row['Name'], 'pickup': bool(row.get('IsPickup')),
                                'color': document['character_colors'][str(row['CharacterId'])], 'pulls': number - previous, 'time': row['Time']})
                previous = number
        if rows and counts.get(None):
            raise ValueError('角色字典需要更新后才能完整计算比例。原始记录已保存。')
        total = len(rows)
        return {'accounts': accounts, 'account_id': uid, 'updated_at': document['updated_at'],
                'mapping_revision': self.dictionary.get('mapping_revision', ''),
                'name_source': self.dictionary.get('name_source', 'schale'),
                'total': total, 'rarities': {str(star): counts[star] for star in (3, 2, 1)},
                'rates': {str(star): counts[star] / total if total else 0 for star in (3, 2, 1)},
                'history': history, 'since_last_three': total - previous,
                'average_three': total / counts[3] if counts[3] else None,
                'start_date': rows[0]['Time'][:10].replace('-', '/') if rows else '',
                'end_date': rows[-1]['Time'][:10].replace('-', '/') if rows else ''}
