from pathlib import Path
import base64
import ctypes as C
from ctypes import wintypes as W
import json
import os
import re
import sys
import threading

K = C.WinDLL('kernel32', use_last_error=True)
K.CreateJobObjectW.argtypes = [C.c_void_p, W.LPCWSTR]
K.CreateJobObjectW.restype = W.HANDLE
K.GetCurrentProcess.restype = W.HANDLE
K.AssignProcessToJobObject.argtypes = [W.HANDLE, W.HANDLE]
K.SetInformationJobObject.argtypes = [W.HANDLE, C.c_int, C.c_void_p, W.DWORD]
K.GetProcAddress.argtypes = [W.HMODULE, C.c_void_p]
K.GetProcAddress.restype = C.c_void_p


class BasicLimits(C.Structure):
    _fields_ = [('process_time', C.c_int64), ('job_time', C.c_int64), ('flags', W.DWORD),
                ('min_working_set', C.c_size_t), ('max_working_set', C.c_size_t), ('processes', W.DWORD),
                ('affinity', C.c_size_t), ('priority', W.DWORD), ('scheduling', W.DWORD)]


class Limits(C.Structure):
    _fields_ = [('basic', BasicLimits), ('io', C.c_uint64 * 6), ('memory', C.c_size_t * 4)]


def restrict_worker():
    if C.WinDLL('shell32').IsUserAnAdmin():
        raise RuntimeError('请以普通用户权限启动服务器查询。')
    job = K.CreateJobObjectW(None, None)
    limits = Limits()
    limits.basic.flags = 0x2000 | 0x8
    limits.basic.processes = 4
    if not job or not K.SetInformationJobObject(job, 9, C.byref(limits), C.sizeof(limits)):
        raise C.WinError(C.get_last_error())
    if not K.AssignProcessToJobObject(job, K.GetCurrentProcess()):
        raise C.WinError(C.get_last_error())
    K.SetErrorMode(0x0001 | 0x0002)
    return job


def stage(name, **values):
    print('BA_COOKIE_STAGE ' + json.dumps({'stage': name, **values}), file=sys.stderr, flush=True)


def run(request):
    global worker_job
    worker_job = restrict_worker()
    directory = Path(request['sdk_dir']).resolve()
    library = directory / 'x3_x64.xem'
    if not library.is_file():
        raise ValueError('缺少安全组件。')
    stage('load_sdk')
    os.chdir(directory)
    module = C.WinDLL(str(library), use_last_error=True, winmode=0)
    stage('sdk_loaded')
    entry = K.GetProcAddress(module._handle, C.c_void_p(1))
    if not entry:
        raise C.WinError(C.get_last_error())
    query = C.WINFUNCTYPE(C.c_uint32, C.POINTER(C.c_void_p), C.c_uint32)(entry)
    addresses = {}
    def resolve(name, fid):
        pointer = C.c_void_p()
        stage('query_function', fid=fid)
        result = query(C.byref(pointer), fid)
        if result or not pointer.value:
            raise RuntimeError(f'SDK {name} interface error 0x{result:08X}')
        addresses[name] = pointer.value
        return pointer.value
    resolve('enter', 1)
    inspecting = request.get('action') == 'inspect'
    uid = request.get('user_info', request.get('uid', '0')) if inspecting else request['user_info']
    if not isinstance(uid, str) or not re.fullmatch(r'(?:C_)?[0-9]{1,20}', uid):
        raise ValueError('无效的账号凭据。')
    seed = b'' if inspecting else base64.b64decode(request['seed'], validate=True)
    if not inspecting and not 0 < len(seed) <= 65536:
        raise ValueError('无效的安全校验数据。')
    enter = C.WINFUNCTYPE(C.c_uint32, C.c_wchar_p, C.c_wchar_p, C.c_uint32)(addresses['enter'])
    user_callback_type = C.WINFUNCTYPE(C.c_uint32, C.c_uint32, C.c_void_p, C.c_uint32, C.c_void_p)
    probe_callback_type = C.WINFUNCTYPE(None, C.c_void_p, C.c_void_p, C.c_void_p, C.c_uint32, C.c_void_p)
    class UserInfo(C.Structure):
        _fields_ = [('callback', user_callback_type), ('context', C.c_void_p)]
    done = threading.Event()
    result_bytes = []
    user_state = {'encoded': (uid + '\0').encode('utf-16-le'), 'calls': 0}

    @user_callback_type
    def user_info(iid, buffer, size, context):
        user_state['calls'] += 1
        encoded_uid = user_state['encoded']
        if iid != 1:
            return 3759736066
        if not buffer or size < len(encoded_uid) or size > 65536:
            return 3759736066
        C.memset(buffer, 0, size)
        C.memmove(buffer, encoded_uid, len(encoded_uid))
        return 0

    @probe_callback_type
    def completed(cbox, packet, buffer, size, context):
        if buffer and 80 <= size <= 1024 * 1024:
            # The Windows client sends the first 80 bytes of the SDK response.
            result_bytes.append(C.string_at(buffer, 80))
        done.set()

    stage('initialize_sdk')
    initialized = enter(request['license'], str(directory), 0)
    stage('initialize_result', code=initialized)
    if not initialized:
        return {'ok': False, 'stage': 'sdk_initialize', 'code': initialized}
    leave = C.WINFUNCTYPE(C.c_uint32)(resolve('exit', 2))
    try:
        if inspecting:
            return {'ok': True, 'stage': 'sdk_exports', 'functions': sorted(addresses)}
        probe = C.WINFUNCTYPE(C.c_uint32, C.c_void_p, C.c_uint32, probe_callback_type, C.c_void_p)(resolve('probe', 6))
        command = C.WINFUNCTYPE(C.c_bool, C.c_uint32, C.POINTER(UserInfo))(resolve('command', 26))
        info = UserInfo(user_info, None)
        if not command(200, C.byref(info)):
            return {'ok': False, 'stage': 'sdk_userinfo'}
        challenge = C.create_string_buffer(seed)
        stage('probe_challenge')
        status = probe(challenge, len(seed), completed, None)
        stage('probe_result', code=status)
        if not done.wait(20):
            return {'ok': False, 'stage': 'sdk_timeout', 'code': status}
        if not result_bytes:
            return {'ok': False, 'stage': 'sdk_response', 'code': status}
        result = {'ok': True, 'cookie': base64.b64encode(result_bytes[0]).decode()}
        if request.get('keepalive'):
            print('BA_COOKIE_RESULT ' + json.dumps(result), flush=True)
            for raw in sys.stdin.buffer:
                if raw.strip() == b'close':
                    break
                message = json.loads(raw)
                value = message.get('user_info')
                if message.get('action') != 'set_user_info' or not isinstance(value,str) or not re.fullmatch(r'(?:C_)?[0-9]{1,20}', value):
                    raise ValueError('无效的认证组件更新指令。')
                user_state['encoded'] = (value+'\0').encode('utf-16-le')
                updated = bool(command(200,C.byref(info)))
                print('BA_COOKIE_RESULT '+json.dumps({'ok':updated,'stage':'userinfo_updated','callback_calls':user_state['calls']}),flush=True)
            return {'ok': True, 'stage': 'closed'}
        return result
    finally:
        stage('callback_summary', calls=user_state['calls'])
        stage('shutdown_sdk')
        leave()


def main():
    if sys.stdin is None or sys.stdout is None:
        import io
        import msvcrt
        K.GetStdHandle.argtypes = [W.DWORD]
        K.GetStdHandle.restype = W.HANDLE
        if sys.stdin is None:
            handle = K.GetStdHandle(W.DWORD(-10 & 0xffffffff))
            descriptor = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
            sys.stdin = io.TextIOWrapper(os.fdopen(descriptor, 'rb'), encoding='utf-8')
        if sys.stdout is None:
            handle = K.GetStdHandle(W.DWORD(-11 & 0xffffffff))
            descriptor = msvcrt.open_osfhandle(handle, os.O_WRONLY | os.O_BINARY)
            sys.stdout = io.TextIOWrapper(os.fdopen(descriptor, 'wb'), encoding='utf-8', write_through=True)
        if sys.stderr is None:
            sys.stderr = open(os.devnull, 'w', encoding='utf-8')
    try:
        request = json.loads(sys.stdin.buffer.readline(131072))
        result = run(request)
    except Exception as error:
        result = {'ok': False, 'stage': 'worker', 'error': type(error).__name__, 'message': str(error)}
    print('BA_COOKIE_RESULT ' + json.dumps(result), flush=True)


if __name__ == '__main__':
    main()
