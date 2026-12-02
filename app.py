from __future__ import annotations

import argparse
from contextlib import contextmanager
import ctypes as C
import csv
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
import re
from pathlib import Path
import secrets
import subprocess
import sys
import threading
import time
from urllib.parse import parse_qs, urlsplit
import webbrowser

from history_store import HistoryStore
import name_mapper
import adb_capture
import preferences
import client_session
from software_update import SoftwareUpdater
from runtime_paths import APP_ROOT, RESOURCE_ROOT
from version import VERSION, REPOSITORY

ROOT = APP_ROOT


@contextmanager
def capture_directory(root):
    work = (Path(root) / 'work').resolve()
    work.mkdir(exist_ok=True)
    directory = work / ('capture-' + secrets.token_hex(8))
    # On Windows, tempfile's mode 0700 uses an OWNER RIGHTS ACL. An elevated
    # writer then owns its result files as Administrators, making them unreadable
    # by the normal UI. Inherit the application's existing directory permissions.
    directory.mkdir()
    try:
        yield str(directory)
    finally:
        if directory.parent == work:
            try:
                for name in ('status.json', 'status.json.tmp', 'capture.json', 'capture.json.tmp'):
                    (directory / name).unlink(missing_ok=True)
                directory.rmdir()
            except OSError:
                pass


class Application:
    def __init__(self, root=ROOT):
        self.root = Path(root)
        self.store = HistoryStore(root)
        self.token = secrets.token_urlsafe(32)
        self.job = {'state': 'idle'}
        self.lock = threading.Lock()
        self.clients = {}
        self.had_client = False
        self.last_client = time.monotonic()
        self.mapping = {'state': 'idle', 'revision': self.store.dictionary.get('mapping_revision', '')}
        self.mapping_lock = threading.Lock()
        self.mapping_generation = 0
        self.software = SoftwareUpdater(self.root)
        self.login_accounts = {}

    def about(self):
        cache = name_mapper.load_cache(self.root)
        sources = self.store.dictionary.get('sources', [])
        revision = next((match.group(1) for item in sources if isinstance(item,str)
                         and (match := re.search(r'bluearchive-data/tree/([0-9a-f]{40})',item))), '')
        return {'version':VERSION, 'license':'MIT', 'repository':'https://github.com/'+REPOSITORY,
                'game_data_revision':revision, 'mapping_revision':cache.get('revision',''),
                'name_source':preferences.load(self.root)['name_source']}

    def start_mapping_update(self):
        self.mapping['state'] = 'updating'
        self.mapping_generation += 1
        generation = self.mapping_generation
        def run():
            with self.mapping_lock:
                try:
                    result = name_mapper.update(self.root)
                    self.store.reload_dictionary()
                    result['revision'] = self.store.dictionary.get('mapping_revision', '')
                    with self.lock:
                        if generation == self.mapping_generation:
                            self.mapping = result
                except Exception:
                    with self.lock:
                        if generation == self.mapping_generation:
                            self.mapping = {'state': 'cached', 'revision': self.store.dictionary.get('mapping_revision', '')}
        threading.Thread(target=run, daemon=True).start()

    def client(self, identifier, close=False):
        if not isinstance(identifier, str) or not 1 <= len(identifier) <= 80:
            raise ValueError('无效的界面会话。')
        with self.lock:
            self.had_client = True
            self.last_client = time.monotonic()
            if close:
                self.clients.pop(identifier, None)
            else:
                self.clients[identifier] = time.monotonic()

    def watch_clients(self, server):
        while True:
            time.sleep(1)
            with self.lock:
                now = time.monotonic()
                self.clients = {key: value for key, value in self.clients.items() if now - value < 150}
                done = self.had_client and not self.clients and now - self.last_client > 4 and self.job['state'] != 'running'
            if done:
                server.shutdown()
                return

    def update(self,account_id=None):
        account_id = client_session.account_id(account_id) if account_id else None
        with self.lock:
            if self.job['state'] == 'running':
                return self.job
            self.job = {'state': 'running', 'message': '正在读取募集记录…'}
            threading.Thread(target=self._capture, args=(account_id,), daemon=True).start()
            return self.job

    def _capture(self,account_id=None):
        try:
            preferences = adb_capture.preferences(self.root)
            if preferences.get('extraction_method', 'credentials') == 'credentials':
                import server_query
                def progress(message):
                    with self.lock:
                        self.job['message'] = message
                target = account_id or self.store.selected()
                payload = server_query.query(self.root, account_id=target, progress=progress)
                result = self.store.merge(payload)
                with self.lock:
                    self.job = {'state': 'complete', **result, 'loaded_count': payload['loaded_count'], 'source': 'server'}
                return
            source = preferences.get('input_source', 'auto')
            if source != 'pc':
                targets = adb_capture.discover(self.root)
                if source == 'adb' or targets:
                    def progress(message):
                        with self.lock:
                            self.job['message'] = message
                    payload = adb_capture.capture(self.root, preferences.get('adb_target', ''), targets, progress)
                    if account_id and payload['account']['id']!=account_id:
                        raise ValueError('模拟器当前账号与所选账号不同，请切换右上角账号后更新。')
                    result = self.store.merge(payload)
                    with self.lock:
                        self.job = {'state': 'complete', **result, 'loaded_count': payload['loaded_count'],
                                    'source': payload['source']}
                    return
            self._capture_pc(account_id)
        except Exception as error:
            with self.lock:
                self.job = {'state': 'error', 'message': str(error)}

    def initialize_session(self):
        with self.lock:
            if self.job['state'] == 'running':
                return self.job
            self.job = {'state':'running','message':'正在初始化登录态…'}
            threading.Thread(target=self._initialize_session, daemon=True).start()
            return self.job

    def discover_login_accounts(self):
        import server_credentials
        with self.lock:
            if self.job['state']=='running':
                raise ValueError('请等当前操作完成后再读取本机账号。')
        accounts = server_credentials.discover(self.root)
        with self.lock:
            self.login_accounts = {item.id:item for item in accounts}
        return [item.public() for item in accounts]

    def login(self,credential_id):
        with self.lock:
            if self.job['state']=='running':
                return self.job
            credentials = self.login_accounts.get(credential_id)
            if credentials is None:
                raise ValueError('请先读取本机账号并选择要登录的账号。')
            self.job = {'state':'running','message':'正在登录账号 '+credentials.game_account_id+'…'}
            threading.Thread(target=self._login,args=(credentials,),daemon=True).start()
            return self.job

    def _login(self,credentials):
        import client_login
        def progress(message):
            with self.lock:
                self.job['message'] = message
        try:
            payload = client_login.login(self.root,credentials,preferences.load(self.root)['game_directory'],progress)
            result = self.store.merge(payload)
            with self.lock:
                self.job = {'state':'complete',**result,'loaded_count':payload['loaded_count'],
                            'source':'server','session_ready':True}
        except Exception as error:
            with self.lock:
                self.job = {'state':'error','message':str(error)}

    def _initialize_session(self):
        import session_capture
        import server_query
        from server_transport import Transport, QueryProtocol
        def progress(message):
            with self.lock:
                self.job['message'] = message
        try:
            settings = preferences.load(self.root)
            source = settings['input_source']
            targets = adb_capture.discover(self.root) if source != 'pc' else []
            if source == 'adb' or (source == 'auto' and targets):
                candidates = adb_capture.capture_session(self.root, settings.get('adb_target',''), targets, progress)
            else:
                candidates = session_capture.capture(self.root, progress)
            progress('正在验证服务器查询…')
            last_error = None
            for candidate in candidates:
                session, profile = client_session.decode(candidate)
                try:
                    packet = Transport(self.root, profile).request(QueryProtocol.Shop_GachaHistory, {}, session)
                    payload = server_query.history_document(session.session_key['AccountServerId'], packet)
                except RuntimeError as error:
                    last_error = error
                    continue
                client_session.save(self.root, session, profile)
                result = self.store.merge(payload)
                with self.lock:
                    self.job = {'state':'complete', **result, 'loaded_count':payload['loaded_count'],
                                'source':'server','session_ready':True}
                return
            if getattr(last_error,'code',None) in (33000,33001,33002,33003,33004,33005,33006,33007):
                raise RuntimeError('客户端登录态已失效，请重新进入游戏后初始化。')
            raise RuntimeError('登录态未通过验证，请进入游戏主界面后重新初始化。')
        except Exception as error:
            with self.lock:
                self.job = {'state':'error','message':str(error)}

    def _capture_pc(self,expected_uid=None):
        try:
            with capture_directory(self.root) as directory:
                shell = C.WinDLL('shell32', use_last_error=True)
                shell.ShellExecuteW.argtypes = [C.c_void_p, C.c_wchar_p, C.c_wchar_p, C.c_wchar_p, C.c_wchar_p, C.c_int]
                shell.ShellExecuteW.restype = C.c_ssize_t
                command = ['--capture-only', '--output', directory]
                if not getattr(sys, 'frozen', False):
                    command.insert(0, str(RESOURCE_ROOT / 'ba_gacha.py'))
                arguments = subprocess.list2cmdline(command)
                previous_reset = os.environ.get('PYINSTALLER_RESET_ENVIRONMENT')
                if getattr(sys, 'frozen', False):
                    os.environ['PYINSTALLER_RESET_ENVIRONMENT'] = '1'
                try:
                    code = shell.ShellExecuteW(None, 'runas', sys.executable, arguments, str(ROOT), 0)
                finally:
                    if previous_reset is None:
                        os.environ.pop('PYINSTALLER_RESET_ENVIRONMENT', None)
                    else:
                        os.environ['PYINSTALLER_RESET_ENVIRONMENT'] = previous_reset
                if code <= 32:
                    raise RuntimeError('管理员启动未完成，请重新点击更新数据。')
                deadline = time.monotonic() + 180
                while time.monotonic() < deadline:
                    path = Path(directory) / 'status.json'
                    if path.exists():
                        try:
                            status = json.loads(path.read_text(encoding='utf-8'))
                        except (PermissionError, FileNotFoundError, json.JSONDecodeError):
                            time.sleep(0.5)
                            continue
                        if status.get('state') == 'error':
                            raise RuntimeError(status.get('message', '读取失败。'))
                        if status.get('state') == 'complete':
                            payload = json.loads((Path(directory) / 'capture.json').read_text(encoding='utf-8'))
                            if expected_uid and payload['account']['id']!=expected_uid:
                                raise ValueError('PC 游戏当前账号与所选账号不同，请切换右上角账号后更新。')
                            result = self.store.merge(payload)
                            with self.lock:
                                self.job = {'state': 'complete', **result, 'loaded_count': payload['loaded_count']}
                            return
                    time.sleep(0.5)
                raise RuntimeError('读取超时，请保持游戏募集记录窗口打开后重试。')
        except Exception as error:
            with self.lock:
                self.job = {'state': 'error', 'message': str(error)}


def make_handler(app):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def send(self, status, body, content_type='application/json; charset=utf-8', filename=None):
            if not isinstance(body, bytes):
                body = json.dumps(body, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; connect-src 'self'; object-src 'none'; frame-ancestors 'none'")
            if filename:
                self.send_header('Content-Disposition', f'attachment; filename="{filename}"')
            self.end_headers()
            self.wfile.write(body)

        def authorized(self):
            expected = f'127.0.0.1:{self.server.server_port}'
            return self.headers.get('Host') == expected and secrets.compare_digest(self.headers.get('X-Gacha-Token', ''), app.token)

        def do_GET(self):
            parsed = urlsplit(self.path)
            path = parsed.path
            if not path.startswith('/api/'):
                files = {'/': ('index.html', 'text/html; charset=utf-8'),
                         '/app.js': ('app.js', 'text/javascript; charset=utf-8'),
                         '/style.css': ('style.css', 'text/css; charset=utf-8'),
                         '/echarts.min.js': ('echarts.min.js', 'text/javascript; charset=utf-8'),
                         '/app.ico': ('app.ico', 'image/x-icon')}
                if path not in files or self.headers.get('Host') != f'127.0.0.1:{self.server.server_port}':
                    self.send(404, {'error': '未找到文件。'})
                    return
                filename, mime = files[path]
                body = (RESOURCE_ROOT / 'ui' / filename).read_bytes()
                if path == '/':
                    body = body.replace(b'__API_TOKEN__', app.token.encode())
                self.send(200, body, mime)
                return
            if not self.authorized():
                self.send(403, {'error': '访问已拒绝。'})
                return
            try:
                uid = parse_qs(parsed.query).get('account', [None])[0]
                if path == '/api/state':
                    state = app.store.view(uid)
                    state.update(preferences.load(app.root))
                    self.send(200, state)
                elif path == '/api/preferences':
                    self.send(200, preferences.load(app.root))
                elif path == '/api/session':
                    self.send(200, client_session.status(app.root,uid or app.store.selected()))
                elif path == '/api/login/accounts':
                    self.send(200,{'accounts':app.discover_login_accounts()})
                elif path == '/api/about':
                    self.send(200, app.about())
                elif path == '/api/software':
                    self.send(200, app.software.status())
                elif path == '/api/accounts':
                    self.send(200, {'accounts': app.store.manage_accounts()})
                elif path == '/api/adb-targets':
                    self.send(200, {'targets': adb_capture.discover(app.root)})
                elif path == '/api/job':
                    with app.lock:
                        self.send(200, app.job)
                elif path == '/api/mapping':
                    with app.lock:
                        self.send(200, app.mapping)
                elif path == '/api/export':
                    uid = uid or app.store.selected()
                    if not uid:
                        raise ValueError('暂无可导出的账号。')
                    document = app.store.export_document(uid)
                    kind = parse_qs(parsed.query).get('format', ['json'])[0]
                    if kind == 'csv':
                        buffer = io.StringIO(newline='')
                        writer = csv.writer(buffer)
                        writer.writerow(['账号ID', '时间', '角色', '日文名', '基础星级', '卡池ID', '募集类型', '批次序号', '角色ID', 'PICKUP', '原始时间Ticks'])
                        for row in document['records']:
                            writer.writerow([uid, row['Time'], row['Name'], row.get('NameJP', ''), row['StarGrade'], row['ShopRecruitId'], row['RecruitCount'], row['SeqInBatch'], row['CharacterId'], '是' if row.get('IsPickup') else '否', row['RecruitedAtTicks']])
                        self.send(200, buffer.getvalue().encode('utf-8-sig'), 'text/csv; charset=utf-8', f'BlueArchive-{uid}.csv')
                    else:
                        self.send(200, json.dumps(document, ensure_ascii=False, indent=2).encode(), filename=f'BlueArchive-{uid}.json')
                else:
                    self.send(404, {'error': '未找到接口。'})
            except (ValueError, OSError, KeyError, RuntimeError, subprocess.SubprocessError) as error:
                self.send(400, {'error': str(error)})

        def do_POST(self):
            if not self.authorized():
                self.send(403, {'error': '访问已拒绝。'})
                return
            try:
                length = int(self.headers.get('Content-Length', 0))
                if not 0 < length <= 32 * 1024 * 1024:
                    raise ValueError('文件大小不符合要求。')
                request = json.loads(self.rfile.read(length))
                if not isinstance(request, dict):
                    raise ValueError('请求格式不正确。')
                if self.path == '/api/update':
                    self.send(202, app.update(request.get('account_id')))
                elif self.path == '/api/login':
                    self.send(202,app.login(request.get('credential_id')))
                elif self.path == '/api/session/initialize':
                    self.send(202, app.initialize_session())
                elif self.path in ('/api/client', '/api/close'):
                    app.client(request.get('client'), self.path == '/api/close')
                    self.send(200, {'ok': True})
                elif self.path == '/api/import':
                    payload = json.loads(request['text'].lstrip('\ufeff'))
                    self.send(200, app.store.merge(payload, request.get('account_id')))
                elif self.path == '/api/preferences':
                    with app.store.lock:
                        previous = preferences.load(app.root)
                        settings = preferences.save(app.root, request)
                    app.store.reload_dictionary()
                    if settings['name_source'] != previous['name_source']:
                        app.start_mapping_update()
                    if settings['auto_update'] and not previous['auto_update']:
                        app.software.check(automatic=True)
                    self.send(200, settings)
                elif self.path == '/api/accounts/delete':
                    with app.lock:
                        if app.job['state'] == 'running':
                            raise ValueError('正在读取记录，请等读取完成后再管理数据。')
                        uid = request.get('account_id')
                        result = app.store.delete(uid)
                        import server_credentials
                        client_session.delete(app.root,uid)
                        server_credentials.delete(app.root,uid)
                        app.login_accounts = {key:item for key,item in app.login_accounts.items() if item.game_account_id!=uid}
                        self.send(200,result)
                elif self.path == '/api/software':
                    action = request.get('action')
                    if action == 'check':
                        self.send(202, app.software.check())
                    elif action == 'download':
                        self.send(202, app.software.download())
                    elif action == 'apply':
                        with app.lock:
                            if app.job['state'] == 'running':
                                raise ValueError('请等募集记录读取完成后再更新软件。')
                            result = app.software.apply()
                        self.send(202, result)
                        threading.Timer(1.5, self.server.shutdown).start()
                    else:
                        raise ValueError('无效的更新操作。')
                else:
                    self.send(404, {'error': '未找到接口。'})
            except (ValueError, OSError, KeyError, TypeError, RuntimeError) as error:
                self.send(400, {'error': str(error)})
    return Handler


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--no-open', action='store_true')
    parser.add_argument('--port', type=int, default=0)
    parser.add_argument('--port-file', type=Path)
    args = parser.parse_args()
    mutex = None
    session_path = ROOT / 'data' / 'session.json'
    if not args.no_open:
        kernel = C.WinDLL('kernel32', use_last_error=True)
        kernel.CreateMutexW.argtypes = [C.c_void_p, C.c_bool, C.c_wchar_p]
        kernel.CreateMutexW.restype = C.c_void_p
        name = 'Local\\BlueArchiveGacha-' + hashlib.sha256(str(ROOT).casefold().encode()).hexdigest()[:24]
        mutex = kernel.CreateMutexW(None, False, name)
        if C.get_last_error() == 183:
            try:
                webbrowser.open(json.loads(session_path.read_text(encoding='utf-8'))['url'])
            finally:
                kernel.CloseHandle.argtypes = [C.c_void_p]
                kernel.CloseHandle(mutex)
            return
    app = Application()
    app.start_mapping_update()
    app.software.automatic()
    server = ThreadingHTTPServer(('127.0.0.1', args.port), make_handler(app))
    url = f'http://127.0.0.1:{server.server_port}/'
    session_path.write_text(json.dumps({'url': url}), encoding='utf-8')
    if args.port_file:
        args.port_file.write_text(url, encoding='utf-8')
    if not args.no_open:
        candidates = [Path(os.environ.get('ProgramFiles(x86)', 'C:/Program Files (x86)')) / 'Microsoft/Edge/Application/msedge.exe',
                      Path(os.environ.get('ProgramFiles', 'C:/Program Files')) / 'Microsoft/Edge/Application/msedge.exe']
        browser = next((path for path in candidates if path.exists()), None)
        if browser:
            subprocess.Popen([str(browser), '--app=' + url, '--window-size=800,640'])
        else:
            webbrowser.open(url)
    threading.Thread(target=app.watch_clients, args=(server,), daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        session_path.unlink(missing_ok=True)
        if mutex:
            kernel.CloseHandle.argtypes = [C.c_void_p]
            kernel.CloseHandle(mutex)


if __name__ == '__main__':
    main()
