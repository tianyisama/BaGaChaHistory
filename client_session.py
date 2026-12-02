from __future__ import annotations

import base64
from pathlib import Path
import re
import time
from urllib.parse import urlsplit

import secret_store
from server_transport import Session

FILE = 'data/private/client-session.bin'
DIRECTORY = 'data/private/sessions'


def account_id(value):
    value = str(value)
    if not re.fullmatch(r'[1-9][0-9]{0,19}',value):
        raise ValueError('请选择有效的游戏账号。')
    return value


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
    uid = account_id(session.session_key['AccountServerId'])
    secret_store.save(Path(root) / DIRECTORY / (uid+'.bin'), encode(session, profile))


def accounts(root):
    result = {path.stem for path in (Path(root)/DIRECTORY).glob('*.bin') if re.fullmatch(r'[1-9][0-9]{0,19}',path.stem)}
    try:
        session,_ = decode(secret_store.load(Path(root)/FILE))
        result.add(account_id(session.session_key['AccountServerId']))
    except (OSError,ValueError,KeyError,TypeError):
        pass
    return sorted(result,key=int)


def load(root, uid=None):
    try:
        if uid is None:
            available = accounts(root)
            if len(available)!=1:
                raise ValueError('请选择要更新的账号。')
            uid = available[0]
        uid = account_id(uid)
        path = Path(root)/DIRECTORY/(uid+'.bin')
        if path.is_file():
            session,profile = decode(secret_store.load(path))
        else:
            session,profile = decode(secret_store.load(Path(root)/FILE))
            if str(session.session_key['AccountServerId'])!=uid:
                raise ValueError('账号没有保存的会话。')
            save(root,session,profile)
        if str(session.session_key['AccountServerId'])!=uid:
            raise ValueError('保存的会话与所选账号不一致。')
        return session,profile
    except (OSError, ValueError, KeyError, TypeError):
        raise ValueError('该账号没有可用登录态，请在设置中登录账号，或从游戏初始化登录态。') from None


def status(root,uid=None):
    try:
        session, _ = load(root,uid)
        return {'ready': True, 'account_id': str(session.session_key['AccountServerId'])}
    except ValueError:
        return {'ready': False, 'account_id': None}


def delete(root,uid):
    uid = account_id(uid)
    (Path(root)/DIRECTORY/(uid+'.bin')).unlink(missing_ok=True)
    try:
        session,_ = decode(secret_store.load(Path(root)/FILE))
        if str(session.session_key['AccountServerId'])==uid:
            (Path(root)/FILE).unlink()
    except (OSError,ValueError,KeyError,TypeError):
        pass
