from __future__ import annotations

import base64
import ctypes as C
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import socket
import time
from urllib.parse import urlsplit
import urllib.request
import winreg

import client_session
import network
import security_component
import server_credentials
from runtime_paths import RESOURCE_ROOT
from server_transport import QueryError, QueryProtocol as Protocol, Session, Transport


def solve_proof(question, hint, *, seconds=30, max_candidates=1<<24):
    if isinstance(hint,bool) or not isinstance(hint,int) or not -(1<<63)<=hint<(1<<63) or hint==0:
        raise ValueError('登录确认参数格式无效。')
    if not isinstance(question,str) or len(question)!=26:
        raise ValueError('登录确认摘要格式无效。')
    expected = base64.b32decode(question+'='*((-len(question))%8),casefold=False)
    if len(expected)!=16:
        raise ValueError('登录确认摘要长度无效。')
    limit = hint & -hint
    if limit>max_candidates:
        raise ValueError('登录确认范围超出当前支持范围，请更新工具。')
    started = time.monotonic()
    for offset in range(limit):
        candidate = hint | offset
        if hashlib.md5(str(candidate).encode('utf-16-le')).digest()==expected:
            return candidate
        if offset%8192==0 and time.monotonic()-started>seconds:
            raise TimeoutError('登录确认计算超时，请重试。')
    raise ValueError('登录确认数据与客户端版本不匹配，请更新工具。')


def device_fields(credentials):
    class MemoryStatus(C.Structure):
        _fields_ = [('length',C.c_uint32),('load',C.c_uint32),
                    *[(name,C.c_uint64) for name in ('total_physical','available_physical','total_page',
                        'available_page','total_virtual','available_virtual','available_extended')]]
    memory = MemoryStatus()
    memory.length = C.sizeof(memory)
    if not C.windll.kernel32.GlobalMemoryStatusEx(C.byref(memory)):
        raise OSError('读取系统内存信息失败。')
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,r'HARDWARE\DESCRIPTION\System\BIOS') as key:
            model = winreg.QueryValueEx(key,'SystemProductName')[0]
            manufacturer = winreg.QueryValueEx(key,'SystemManufacturer')[0]
        model = f'{model} ({manufacturer})'
    except OSError:
        model = platform.machine()
    try:
        address = socket.gethostbyname(socket.gethostname())
    except OSError:
        address = '127.0.0.1'
    return {'Version':0,'DevId':None,'IMEI':0,'AccessIP':address,'MarketId':'yps','UserType':None,
            'AdvertisementId':None,'OSType':'WindowsPlayer','OSVersion':platform.platform(),
            'DeviceUniqueId':credentials.device_id,'DeviceModel':model,
            'DeviceSystemMemorySize':memory.total_physical//(1024*1024)}


def configuration(root, game_root):
    config = json.loads((RESOURCE_ROOT/'auth/config.json').read_text(encoding='utf-8'))
    data = (game_root/'BlueArchive_Data/globalgamemanagers').read_bytes()
    versions = set(re.findall(rb'(?<![\d.])1\.\d{1,3}\.\d{5,8}(?![\d.])',data))
    if versions!={config['client_version'].encode('ascii')}:
        raise ValueError('PC 客户端版本与登录模块不匹配，请更新工具。')
    request = urllib.request.Request(config['server_info_url'])
    with network.open_url(root,request,timeout=15) as response:
        data = response.read(2*1024*1024+1)
    if len(data)>2*1024*1024:
        raise ValueError('服务器配置过大。')
    document = json.loads(data)
    group = next(item for item in document['ConnectionGroups'] if item['Name']=='Prod-Audit')
    profile = {'api_url':group['ApiUrl'],'gateway_url':group['GatewayUrl'],'bundle_version':group['BundleVersion']}
    for field,host in [('api_url','prod-game.bluearchiveyostar.com'),('gateway_url','prod-gateway.bluearchiveyostar.com')]:
        parsed = urlsplit(profile[field])
        if parsed.scheme!='https' or parsed.hostname!=host or parsed.path!='/api/' or parsed.username or parsed.password:
            raise ValueError('官方服务器配置中的地址无效。')
    return config['client_version'],profile


def login(root, credentials, game_directory='', progress=lambda _:None):
    from server_query import history_document
    game = Path(game_directory) if game_directory else security_component.find_game_root()
    if not (game/'BlueArchive_Data/StreamingAssets/Xigncode/x3_x64.xem').is_file():
        raise ValueError('未找到官方认证组件，请在设置中填写 PC 客户端目录。')
    version,profile = configuration(root,game)
    transport = Transport(root,profile)
    session = Session(os.urandom(16),os.urandom(16),publisher_id=credentials.publisher_id)
    expected = credentials.game_account_id
    progress('正在获取登录票据…')
    ticket = transport.request(Protocol.Queuing_GetAuthTicket,{'ClientGeneratedKey':'','ClientGeneratedIV':'',
        'YostarUID':int(credentials.publisher_id),'YostarToken':credentials.token,'PassCheck':False,'MakeStandby':False,
        'PassCheckVersion':False,'PassCheckYostar':False,'ClientVersion':version,'OSType':'WINDOWS'},session)
    session.encrypted_key = base64.b64decode(ticket['EncryptedKey'],validate=True)
    session.encrypted_iv = base64.b64decode(ticket['EncryptedIV'],validate=True)
    if [len(session.encrypted_key),len(session.encrypted_iv)]!=[32,32]:
        raise ValueError('服务器返回的登录密钥格式无效。')
    queued = transport.request(Protocol.Queuing_ProcessWaitingQueue,{'WaitingTicket':'','AuthTicket':ticket['AuthTicket'],
        'ClientVersion':version,'OSType':'WINDOWS'},session)
    if not queued.get('EnterTicket'):
        raise QueryError('游戏服务器正在排队，请稍后重试。')
    progress('正在完成账号认证…')
    with security_component.cookie(root,game,'C_'+expected,queued['ServerSeed']) as lease:
        checked = transport.request(Protocol.Account_CheckYostar,{'UID':0,'EnterTicket':queued['EnterTicket'],
            'PassCookieResult':False,'Cookie':str(lease),'ClientGeneratedKey':'','ClientGeneratedIV':''},session)
        if checked.get('ResultState')!=1 or not checked.get('SessionKey'):
            raise QueryError('本机登录凭据已失效，请先在游戏中重新登录账号。')
        session.session_key = checked['SessionKey']
        if str(session.session_key.get('AccountServerId'))!=expected:
            raise QueryError('登录凭据与所选账号不一致，请重新读取本机账号。')
        if checked.get('EncryptedKey') and checked.get('EncryptedIV'):
            session.encrypted_key = base64.b64decode(checked['EncryptedKey'],validate=True)
            session.encrypted_iv = base64.b64decode(checked['EncryptedIV'],validate=True)
            if [len(session.encrypted_key),len(session.encrypted_iv)]!=[32,32]:
                raise QueryError('服务器返回的账号密钥格式无效。')
        authenticated = transport.request(Protocol.Account_Auth,device_fields(credentials),session)
        if not isinstance(authenticated.get('AccountDB'),dict):
            raise QueryError('账号认证未完成，请重试。')
        session.session_key = authenticated['SessionKey']
        if str(session.session_key.get('AccountServerId'))!=expected:
            raise QueryError('账号认证结果与所选账号不一致。')
        progress('正在确认登录凭证…')
        question = transport.request(Protocol.ProofToken_RequestQuestion,{},session)
        answer = solve_proof(question['Question'],question['Hint'])
        confirmed = transport.request(Protocol.ProofToken_Submit,{'Answer':answer},session)
        if str(confirmed.get('SessionKey',{}).get('AccountServerId'))!=expected:
            raise QueryError('登录确认结果与所选账号不一致。')
        session.session_key = confirmed['SessionKey']
        lease.set_user_info(expected)
        progress('正在查询募集记录…')
        packet = transport.request(Protocol.Shop_GachaHistory,{},session)
        payload = history_document(expected,packet)
    client_session.save(root,session,profile)
    server_credentials.save(root,credentials)
    return payload
