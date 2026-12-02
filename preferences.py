from __future__ import annotations

import json
from pathlib import Path
import threading
from urllib.parse import urlsplit

DEFAULTS = {'name_source': 'schale', 'extraction_method': 'credentials', 'input_source': 'auto', 'adb_target': '',
            'auto_update': True, 'proxy_mode': 'system', 'proxy_url': '', 'game_directory':''}
LOCK = threading.RLock()


def load(root):
    with LOCK:
        try:
            value = json.loads((Path(root) / 'data/preferences.json').read_text(encoding='utf-8'))
            if not isinstance(value, dict):
                value = {}
        except (OSError, ValueError):
            value = {}
        return {**DEFAULTS, **value}


def save(root, changes):
    if not isinstance(changes, dict) or not changes or set(changes) - DEFAULTS.keys():
        raise ValueError('无效的设置项。')
    with LOCK:
        value = {**load(root), **changes}
        for key, allowed in [('name_source', ('schale', 'community')), ('input_source', ('auto', 'pc', 'adb')),
                             ('extraction_method', ('credentials', 'process')),
                             ('proxy_mode', ('direct', 'system', 'custom'))]:
            if value[key] not in allowed:
                raise ValueError('请选择有效的设置。')
        if not isinstance(value['auto_update'], bool):
            raise ValueError('自动更新设置无效。')
        if not isinstance(value['adb_target'], str) or len(value['adb_target']) > 300:
            raise ValueError('模拟器设置无效。')
        if not isinstance(value['game_directory'],str) or len(value['game_directory'])>32767:
            raise ValueError('PC 客户端目录格式无效。')
        value['game_directory'] = value['game_directory'].strip().strip('"')
        proxy = value['proxy_url']
        if not isinstance(proxy, str) or len(proxy) > 1024:
            raise ValueError('代理地址格式不正确。')
        value['proxy_url'] = proxy.strip()
        if value['proxy_mode'] == 'custom':
            try:
                parsed = urlsplit(value['proxy_url'])
                valid = (parsed.scheme in ('http', 'https') and parsed.hostname and parsed.port
                         and parsed.path in ('', '/') and not parsed.query and not parsed.fragment)
            except ValueError:
                valid = False
            if not valid:
                raise ValueError('请输入包含端口的 HTTP 代理地址，如 http://127.0.0.1:7890。')
        path = Path(root) / 'data/preferences.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix('.json.tmp')
        temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
        temporary.replace(path)
        return value
