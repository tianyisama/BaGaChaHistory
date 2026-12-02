from __future__ import annotations

import datetime as dt
import hashlib
import json
from pathlib import Path
import re
import urllib.error
import urllib.request

from runtime_paths import RESOURCE_ROOT
import network
import preferences
from version import VERSION

CN_URL = 'https://schaledb.com/data/cn/students.json'
JP_URL = 'https://schaledb.com/data/jp/students.json'
FALLBACK_CN_URL = 'https://raw.githubusercontent.com/SchaleDB/SchaleDB/main/data/cn/students.json'
FALLBACK_JP_URL = 'https://raw.githubusercontent.com/SchaleDB/SchaleDB/main/data/jp/students.json'
COMMUNITY_SUPPLEMENTS = {'20064': ('https://api.bgm.tv/v0/characters/229331', '云林院')}


def rows(data):
    if isinstance(data, dict):
        data = list(data.values())
    if not isinstance(data, list):
        raise ValueError('角色表格式不正确。')
    result = {}
    for row in data:
        if not isinstance(row, dict):
            continue
        identifier = row.get('Id')
        name = row.get('Name')
        if isinstance(identifier, int) and 10000 <= identifier < 30000 and isinstance(name, str) and 0 < len(name) < 120:
            result[str(identifier)] = row
    if len(result) < 100:
        raise ValueError('角色表内容不完整。')
    return result


def chinese_name(value):
    return (isinstance(value, str) and re.search(r'[\u3400-\u9fff]', value) is not None
            and re.search(r'[\u3040-\u30ff]', value) is None)


def preference(root):
    value = preferences.load(root)['name_source']
    return value if value in ('schale', 'community') else 'schale'


def set_preference(root, value):
    if value not in ('schale', 'community'):
        raise ValueError('请选择有效的中文名来源。')
    preferences.save(root, {'name_source': value})


def make_mapping(cn_data, jp_data):
    cn, jp = rows(cn_data), rows(jp_data)
    result = {}
    for identifier in jp.keys() | cn.keys():
        original = jp.get(identifier, {}).get('Name')
        translated = cn.get(identifier, {}).get('Name')
        star = jp.get(identifier, cn.get(identifier, {})).get('StarGrade')
        if not isinstance(original, str):
            continue
        result[identifier] = {'jp_name': original, 'cn_name': translated if chinese_name(translated) else None,
                              'star_grade': star if star in (1, 2, 3) else None}
    return result


def supplement_names(characters, downloader):
    for identifier, (url, family) in COMMUNITY_SUPPLEMENTS.items():
        row = characters.get(identifier)
        if not row or row.get('cn_name'):
            continue
        try:
            data = downloader(url)
            entries = data.get('infobox', []) if isinstance(data, dict) else []
            full = next((item.get('value') for item in entries if item.get('key') == '简体中文名'), None)
            if chinese_name(full):
                row['community_name'] = full[len(family):] if full.startswith(family) else full
                row['community_source'] = url
        except (OSError, ValueError, TypeError):
            pass
    return characters


def load_cache(root):
    for path in [Path(root) / 'data' / 'name-map.json', RESOURCE_ROOT / 'name-map.base.json']:
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
            if isinstance(data.get('characters'), dict) and len(data['characters']) >= 100:
                return data
        except (OSError, ValueError, TypeError):
            pass
    return {'characters': {}, 'revision': ''}


def dictionary(root):
    path = Path(root) / 'characters.json'
    if not path.exists():
        path = RESOURCE_ROOT / 'characters.json'
    result = json.loads(path.read_text(encoding='utf-8'))
    cache = load_cache(root)
    source = preference(root)
    for identifier, names in cache['characters'].items():
        if not isinstance(names, dict):
            continue
        previous = result['characters'].get(identifier, {})
        original = names.get('jp_name') or previous.get('jp_name') or previous.get('name')
        if not isinstance(original, str):
            continue
        translated = names.get('cn_name')
        if not chinese_name(translated) and source == 'community':
            translated = names.get('community_name')
        if not chinese_name(translated):
            translated = None
        result['characters'][identifier] = {**previous, 'name': translated or original,
            'jp_name': original, 'cn_name': translated, 'star_grade': previous.get('star_grade') or names.get('star_grade')}
    result['mapping_revision'] = cache.get('revision', '') + ':' + source
    result['name_source'] = source
    return result


def download(url, opener=urllib.request.urlopen):
    request = urllib.request.Request(url, headers={'User-Agent': 'BaGaChaHistory/' + VERSION, 'Accept': 'application/json'})
    with opener(request, timeout=7) as response:
        data = response.read(8 * 1024 * 1024 + 1)
    if len(data) > 8 * 1024 * 1024:
        raise ValueError('角色表超过预期大小。')
    return json.loads(data)


def update(root, downloader=None):
    if downloader is None:
        downloader = lambda url: download(url, lambda request, timeout: network.open_url(root, request, timeout))
    old = load_cache(root)
    cn = jp = None
    errors = []
    for cn_url, jp_url in [(CN_URL, JP_URL), (FALLBACK_CN_URL, FALLBACK_JP_URL)]:
        try:
            cn = downloader(cn_url)
            jp = downloader(jp_url)
            fresh = make_mapping(cn, jp)
            if preference(root) == 'community':
                supplement_names(fresh, downloader)
            break
        except (OSError, ValueError) as error:
            errors.append(str(error))
    else:
        return {'state': 'cached', 'revision': old.get('revision', ''), 'count': len(old['characters'])}
    # A smaller fallback table must not discard translations cached by a newer table.
    combined = {**old['characters']}
    for identifier, item in fresh.items():
        previous = combined.get(identifier, {})
        if not item['cn_name'] and previous.get('cn_name'):
            item['cn_name'] = previous['cn_name']
        if not item.get('community_name') and previous.get('community_name'):
            item['community_name'] = previous['community_name']
            item['community_source'] = previous.get('community_source')
        combined[identifier] = item
    revision = hashlib.sha256(json.dumps(combined, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:20]
    payload = {'schema_version': 1, 'revision': revision,
               'updated_at': dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).isoformat(timespec='seconds'),
               'sources': [cn_url, jp_url], 'characters': combined}
    path = Path(root) / 'data' / 'name-map.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix('.json.tmp')
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
    temp.replace(path)
    return {'state': 'complete', 'revision': revision, 'count': len(combined)}
