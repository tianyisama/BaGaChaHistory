from __future__ import annotations

import base64
from pathlib import Path
import re
import time
from urllib.parse import urlsplit

import secret_store
from server_transport import Session

FILE = 'data/private/client-session.bin'


def decode(value):
    if not isinstance(value, dict):
        raise ValueError('登录态格式无效。')
    profile = value['profile']
    for key, host in [('api_url', 'prod-game.bluearchiveyostar.com'), ('gateway_url', 'prod-gateway.bluearchiveyostar.com')]:
        url = urlsplit(profile[key])
        if url.scheme != 'https' or url.hostname != host or url.path != '/api/' or url.username or url.password:
            raise ValueError('登录态中的服务器地址无效。')
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', profile['bundle_version']):
        raise ValueError('登录态中的服务器版本无效。')
    fields = dict(value['session'])
    for name in ('key', 'iv', 'encrypted_key', 'encrypted_iv'):
        fields[name] = base64.b64decode(fields[name], validate=True)
    if (len(fields['key']) != 16 or len(fields['iv']) != 16
            or len(fields['encrypted_key']) != 32 or len(fields['encrypted_iv']) != 32):
        raise ValueError('登录态中的加密参数无效。')
    session = Session(**fields)
    uid = str(session.session_key.get('AccountServerId', ''))
    token = session.session_key.get('MxToken')
    if not re.fullmatch(r'[1-9][0-9]{0,19}', uid) or not isinstance(token, str) or not 1 <= len(token) <= 4096:
        raise ValueError('登录态中的游戏账号无效。')
    if not isinstance(session.cookies, list) or len(session.cookies) > 64:
        raise ValueError('登录态中的网络信息无效。')
    return session, profile


def encode(session, profile):
    fields = {name: base64.b64encode(getattr(session, name)).decode('ascii')
              for name in ('key', 'iv', 'encrypted_key', 'encrypted_iv')}
    fields.update(session_key=session.session_key, publisher_id=session.publisher_id,
                  counter=session.counter, cookies=session.cookies)
    value = {'schema_version': 1, 'saved_at': time.time(), 'session': fields, 'profile': profile}
    decode(value)
    return value


def save(root, session, profile):
    secret_store.save(Path(root) / FILE, encode(session, profile))


def load(root):
    try:
        return decode(secret_store.load(Path(root) / FILE))
    except (OSError, ValueError, KeyError, TypeError):
        raise ValueError('请先进入游戏，再在设置中初始化登录态。') from None


def status(root):
    try:
        session, _ = load(root)
        return {'ready': True, 'account_id': str(session.session_key['AccountServerId'])}
    except ValueError:
        return {'ready': False, 'account_id': None}
