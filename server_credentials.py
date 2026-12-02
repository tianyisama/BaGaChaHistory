from __future__ import annotations

from dataclasses import dataclass, field, replace
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import xml.etree.ElementTree as ET

import client_session
import secret_store

DIRECTORY = 'data/private/credentials'


@dataclass(frozen=True)
class Credentials:
    publisher_id: str
    token: str = field(repr=False)
    device_id: str = field(repr=False)
    game_account_id: str
    source: str = ''
    source_key: str = ''

    def __post_init__(self):
        client_session.account_id(self.game_account_id)
        if (not re.fullmatch(r'[1-9][0-9]{0,19}',self.publisher_id)
                or not isinstance(self.token,str) or not 1<=len(self.token)<=4096
                or not isinstance(self.device_id,str) or not 1<=len(self.device_id)<=256):
            raise ValueError('登录凭据格式不正确。')

    @property
    def id(self):
        return hashlib.sha256((self.source_key+':'+self.game_account_id+':'+self.publisher_id).encode()).hexdigest()[:24]

    def public(self):
        return {'id':self.id,'account_id':self.game_account_id,'source':self.source}


def nested(value):
    return json.loads(value) if isinstance(value,(str,bytes)) else value


def pc_cache():
    return Path(os.environ.get('USERPROFILE') or Path.home())/'AppData/LocalLow/YostarJP/BlueArchive/YoSDK_UserInfo_jp'


def from_pc(path=None):
    path = Path(path) if path else pc_cache()
    if path.stat().st_size>4*1024*1024:
        raise ValueError('Yostar 登录缓存过大。')
    try:
        cache = json.loads(path.read_bytes())
        current = nested(cache['current_Login_User_Info_Key'])
        uid = str(current['LOGIN_UID'])
        history = [nested(item) for item in nested(cache.get('all_user_login_history','[]'))]
        device = next((item.get('DeviceID') for item in history if str(item.get('ID'))==uid),None)
        role = nested(cache.get('Game_Role_Info_Collection','{}'))
        return Credentials(uid,current['LOGIN_TOKEN'],device,str(role.get('game_role_id') or ''),'PC','pc')
    except (ValueError,KeyError,TypeError) as error:
        raise ValueError('PC 登录缓存不完整，请先在游戏中正常登录一次。') from error


def from_android(data,serial):
    if len(data)>4*1024*1024 or b'<!DOCTYPE' in data or b'<!ENTITY' in data:
        raise ValueError('模拟器登录缓存格式无效。')
    try:
        values = {item.attrib.get('name'):item.text or '' for item in ET.fromstring(data) if item.tag=='string'}
        uid = values['login_uid']
        device = hashlib.sha256(('BaGaChaHistory:'+socket.gethostname()+':'+uid).encode()).hexdigest()
        return Credentials(uid,values['login_token'],device,values['roleUid'],'模拟器 '+serial,'adb:'+serial)
    except (ValueError,KeyError,ET.ParseError) as error:
        raise ValueError('模拟器登录缓存不完整，请先在日服游戏中正常登录一次。') from error


def from_emulators(root):
    import adb_capture
    executable = adb_capture.adb_path(root)
    client = adb_capture.Adb(executable)
    ports = adb_capture.configured_ports()
    for port in ports:
        client.run(['connect',f'127.0.0.1:{port}'],timeout=3,check=False)
    serials = adb_capture.parse_devices(client.run(['devices','-l']).decode('utf-8',errors='replace'))
    serials.sort(key=lambda value:(0 if value.rsplit(':',1)[-1].isdigit() and int(value.rsplit(':',1)[-1]) in ports else 1,value))
    result = []
    seen = set()
    for serial in serials:
        device = adb_capture.Adb(executable,serial)
        try:
            boot = device.text('cat /proc/sys/kernel/random/boot_id',timeout=4)
            if boot and boot in seen:
                continue
            packages = device.text('pm list packages com.YostarJP.BlueArchive',timeout=5).splitlines()
            if 'package:com.YostarJP.BlueArchive' not in packages:
                continue
            device.ensure_root()
            data = device.shell('head -c 4194305 /data/user/0/com.YostarJP.BlueArchive/shared_prefs/airisdk_user_info_jp.xml',root=True)
            result.append(from_android(data,serial))
            if boot:
                seen.add(boot)
        except (OSError,RuntimeError,ValueError,subprocess.SubprocessError):
            continue
    return [replace(result[0],source='模拟器')] if len(result)==1 else result


def save(root,credentials):
    uid = client_session.account_id(credentials.game_account_id)
    secret_store.save(Path(root)/DIRECTORY/(uid+'.bin'),{
        name:getattr(credentials,name) for name in ('publisher_id','token','device_id','game_account_id','source','source_key')})


def discover(root):
    result = {}
    for path in (Path(root)/DIRECTORY).glob('*.bin'):
        try:
            credentials = Credentials(**secret_store.load(path))
            if path.stem!=credentials.game_account_id:
                continue
            result[credentials.id] = credentials
        except (OSError,ValueError,KeyError,TypeError):
            continue
    try:
        credentials = from_pc()
        result[credentials.id] = credentials
    except (OSError,ValueError):
        pass
    try:
        for credentials in from_emulators(root):
            result[credentials.id] = credentials
    except (OSError,RuntimeError,subprocess.SubprocessError):
        pass
    return sorted(result.values(),key=lambda item:(int(item.game_account_id),0 if item.source_key=='pc' else 1,item.source_key))


def delete(root,uid):
    uid = client_session.account_id(uid)
    (Path(root)/DIRECTORY/(uid+'.bin')).unlink(missing_ok=True)
