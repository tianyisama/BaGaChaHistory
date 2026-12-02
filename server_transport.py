from __future__ import annotations

import base64
from dataclasses import dataclass, field
from enum import IntEnum
import gzip
import http.cookiejar
import json
from pathlib import Path
import secrets
import struct
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import hashes, serialization, padding as symmetric_padding
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

import network
from runtime_paths import RESOURCE_ROOT


class QueryProtocol(IntEnum):
    Queuing_GetAuthTicket = 50002
    Queuing_ProcessWaitingQueue = 50003
    Account_CheckYostar = 1009
    Account_Auth = 1002
    ProofToken_RequestQuestion = 37000
    ProofToken_Submit = 37001
    Shop_GachaHistory = 10020


MAX_RESPONSE = 16 * 1024 * 1024
GATEWAY_PROTOCOLS = frozenset((QueryProtocol.Queuing_GetAuthTicket, QueryProtocol.Queuing_ProcessWaitingQueue))
REQUEST_FIELDS = {
    QueryProtocol.Queuing_GetAuthTicket: frozenset(('ClientGeneratedKey','ClientGeneratedIV','YostarUID','YostarToken',
        'PassCheck','MakeStandby','PassCheckVersion','PassCheckYostar','ClientVersion','OSType')),
    QueryProtocol.Queuing_ProcessWaitingQueue: frozenset(('WaitingTicket','AuthTicket','ClientVersion','OSType')),
    QueryProtocol.Account_CheckYostar: frozenset(('UID','EnterTicket','PassCookieResult','Cookie','ClientGeneratedKey','ClientGeneratedIV')),
    QueryProtocol.Account_Auth: frozenset(('Version','DevId','IMEI','AccessIP','MarketId','UserType','AdvertisementId',
        'OSType','OSVersion','DeviceUniqueId','DeviceModel','DeviceSystemMemorySize')),
    QueryProtocol.ProofToken_RequestQuestion: frozenset(),
    QueryProtocol.ProofToken_Submit: frozenset(('Answer',)),
    QueryProtocol.Shop_GachaHistory: frozenset(),
}



class QueryError(RuntimeError):
    def __init__(self, message, *, code=None, protocol=None):
        super().__init__(message)
        self.code = code
        self.protocol = protocol


@dataclass
class Session:
    key: bytes = field(repr=False)
    iv: bytes = field(repr=False)
    encrypted_key: bytes = field(default=b'', repr=False)
    encrypted_iv: bytes = field(default=b'', repr=False)
    session_key: dict = field(default_factory=dict, repr=False)
    publisher_id: str = ''
    counter: int = 0
    cookies: list = field(default_factory=list, repr=False)


def crc32(data):
    value = 0
    for byte in data:
        value ^= byte << 24
        for _ in range(8):
            value = ((value << 1) ^ (0x04C11DB7 if value & 0x80000000 else 0)) & 0xFFFFFFFF
    return value


def encrypt_aes(data, key, iv):
    padder = symmetric_padding.PKCS7(128).padder()
    padded = padder.update(data) + padder.finalize()
    encryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    return encryptor.update(padded) + encryptor.finalize()


def decrypt_aes(data, key, iv):
    decryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    plain = decryptor.update(data) + decryptor.finalize()
    unpadder = symmetric_padding.PKCS7(128).unpadder()
    return unpadder.update(plain) + unpadder.finalize()


class Transport:
    def __init__(self, root, profile, open_url=None):
        self.root = Path(root)
        self.profile = profile
        self.cookie_jar = http.cookiejar.CookieJar()
        self.cookie_session = None
        self.opener = network.opener(self.root, self.cookie_jar) if open_url is None else None
        self.open_url = open_url or (lambda request: self.opener.open(request, timeout=25))
        self.public_key = None
        self.tables = None

    def _cookies_for(self, request, session):
        hosts = {urlsplit(self.profile[name]).hostname for name in ('api_url', 'gateway_url')}
        if session is not None and self.cookie_session is not session:
            for values in session.cookies:
                if values.get('domain', '').lstrip('.') not in hosts:
                    continue
                self.cookie_jar.set_cookie(http.cookiejar.Cookie(**values))
            self.cookie_session = session
        host = urlsplit(request.full_url).hostname
        if not any(cookie.name == 'uuid' and cookie.domain.lstrip('.') == host for cookie in self.cookie_jar):
            self.cookie_jar.set_cookie(http.cookiejar.Cookie(version=0, name='uuid', value='0',
                port=None, port_specified=False, domain=host, domain_specified=False, domain_initial_dot=False,
                path='/', path_specified=True, secure=True, expires=None, discard=True, comment=None,
                comment_url=None, rest={}, rfc2109=False))
        self.cookie_jar.add_cookie_header(request)

    def _save_cookies(self, session):
        if session is None:
            return
        session.cookies = [{**{key: getattr(cookie, key) for key in (
            'version', 'name', 'value', 'port', 'port_specified', 'domain', 'domain_specified', 'domain_initial_dot',
            'path', 'path_specified', 'secure', 'expires', 'discard', 'comment', 'comment_url', 'rfc2109')},
            'rest': cookie._rest} for cookie in self.cookie_jar]

    def build_request(self, protocol, fields, session=None):
        if not isinstance(protocol, QueryProtocol):
            raise ValueError('该接口不在募集记录查询白名单中。')
        if not isinstance(fields, dict) or set(fields) - REQUEST_FIELDS[protocol]:
            raise ValueError('查询参数包含未允许的字段。')
        if protocol == QueryProtocol.Queuing_GetAuthTicket and any(fields.get(name,False) is not False
                for name in ('PassCheck','PassCheckVersion','PassCheckYostar')):
            raise ValueError('登录必须完成正常账号和版本校验。')
        if protocol == QueryProtocol.Account_CheckYostar and fields.get('PassCookieResult',False) is not False:
            raise ValueError('登录必须完成官方认证。')
        if protocol == QueryProtocol.ProofToken_Submit:
            answer = fields.get('Answer')
            if isinstance(answer,bool) or not isinstance(answer,int) or not -(1<<63) <= answer < (1<<63):
                raise ValueError('登录确认答案格式无效。')
        if session is None or len(session.key) != 16 or len(session.iv) != 16:
            raise ValueError('登录态中的加密参数无效。')
        gateway = protocol in GATEWAY_PROTOCOLS
        logged_in = bool(session.session_key.get('MxToken'))
        if protocol not in GATEWAY_PROTOCOLS | {QueryProtocol.Account_CheckYostar} and not logged_in:
            raise ValueError('请先在设置中登录账号。')
        if protocol == QueryProtocol.Shop_GachaHistory and [len(session.encrypted_key),len(session.encrypted_iv)] != [32,32]:
            raise ValueError('登录态中的加密参数无效。')
        if not gateway:
            session.counter += 1
        packet = {'Protocol':int(protocol), **fields, 'Resendable':True if gateway else logged_in,
                  'Hash':0 if gateway else (int(protocol)<<32)|session.counter, 'IsTest':False,
                  'SessionKey':session.session_key or None, 'AccountId':session.session_key.get('AccountServerId',0)}
        plain = json.dumps(packet,ensure_ascii=False,separators=(',',':')).encode('utf-8')
        encrypted = encrypt_aes(plain,session.key,session.iv)
        compressed = struct.pack('<I',len(encrypted))+gzip.compress(encrypted,mtime=0)
        compressed = bytes(value^0xD9 for value in compressed)
        checksum = crc32(compressed)
        if protocol == QueryProtocol.Shop_GachaHistory:
            encoded_protocol = int(protocol)
        else:
            if self.tables is None:
                self.tables = json.loads((RESOURCE_ROOT/'auth/protocol-table.json').read_text(encoding='utf-8'))
            encoded_protocol = self.tables[str(int(protocol))][checksum % 99]
        server_key, server_iv = session.encrypted_key, session.encrypted_iv
        if len(server_key)>255 or len(server_iv)>255:
            raise ValueError('登录态中的包装密钥格式无效。')
        wire = struct.pack('<II',checksum,encoded_protocol)+bytes((len(server_key),len(server_iv)))+server_key+server_iv+compressed
        boundary = 'BestHTTP_HTTPMultiPartForm_'+secrets.token_hex(8).upper()
        body = (f'--{boundary}\r\nContent-Disposition: form-data; name="mx"; filename="mx.dat"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode('ascii')+wire+b'\r\n')
        if not server_key and not server_iv:
            if self.public_key is None:
                self.public_key = serialization.load_pem_public_key((RESOURCE_ROOT/'auth/public-key.pem').read_bytes())
            combined = self.public_key.encrypt(session.key+session.iv,padding.OAEP(
                mgf=padding.MGF1(hashes.SHA1()),algorithm=hashes.SHA1(),label=None))
            body += f'--{boundary}\r\nContent-Disposition: form-data; name="ek"\r\n\r\n{base64.b64encode(combined).decode()}\r\n'.encode('ascii')
        body += f'--{boundary}--\r\n'.encode('ascii')
        headers = {'User-Agent':'BestHTTP/2 v2.4.0','mx':'2','Bundle-Version':self.profile['bundle_version'],
                   'Accept-Encoding':'identity','Content-Type':f'multipart/form-data; boundary={boundary}'}
        if gateway:
            headers['ks'] = '4096'
        endpoint = self.profile['gateway_url' if gateway else 'api_url']
        request = urllib.request.Request(endpoint.rstrip('/')+'/gateway',data=body,headers=headers)
        self._cookies_for(request,session)
        return request

    def request(self, protocol, fields, session=None):
        request = self.build_request(protocol, fields, session)
        try:
            with self.open_url(request) as response:
                raw = response.read(MAX_RESPONSE + 1)
            self._save_cookies(session)
            if len(raw) > MAX_RESPONSE:
                raise QueryError('服务器响应过大。', protocol=protocol)
            if raw.startswith(b'\x1f\x8b'):
                import io
                with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
                    raw = stream.read(MAX_RESPONSE + 1)
                if len(raw) > MAX_RESPONSE:
                    raise QueryError('服务器响应过大。', protocol=protocol)
            if session and not raw.lstrip().startswith(b'{'):
                raw = decrypt_aes(base64.b64decode(raw, validate=True), session.key, session.iv)
            envelope = json.loads(raw)
            envelope = {key[:1].upper() + key[1:]: value for key, value in envelope.items()}
            packet = envelope.get('Packet')
            if isinstance(packet, str):
                packet = json.loads(packet)
            if not isinstance(packet, dict):
                raise QueryError('服务器返回的数据格式不匹配。', protocol=protocol)
            if envelope.get('Protocol') in ('Error', -1):
                code = packet.get('ErrorCode')
                raise QueryError('游戏登录态已失效，请重新查询。' if code == 33005 else f'游戏服务器返回错误（{code}）。',
                                 code=code, protocol=protocol)
            if envelope.get('Protocol') not in (protocol.name, int(protocol)):
                raise QueryError('服务器响应的协议与查询不一致。', protocol=protocol)
            return packet
        except urllib.error.HTTPError as error:
            self._save_cookies(session)
            raise QueryError(f'服务器查询失败（HTTP {error.code}）。', code=error.code, protocol=protocol) from None
        except (urllib.error.URLError, TimeoutError, OSError):
            raise QueryError('连接游戏服务器失败，请检查网络或代理设置。', protocol=protocol) from None
        except (ValueError, TypeError, AttributeError):
            raise QueryError('服务器返回的数据格式不匹配。', protocol=protocol) from None
