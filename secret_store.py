from __future__ import annotations

import ctypes as C
from ctypes import wintypes as W
import json
from pathlib import Path
import secrets


class Blob(C.Structure):
    _fields_ = [('size', W.DWORD), ('data', C.POINTER(C.c_ubyte))]


def _transform(data, decrypt=False):
    crypt = C.WinDLL('crypt32', use_last_error=True)
    kernel = C.WinDLL('kernel32', use_last_error=True)
    signature = [C.POINTER(Blob), W.LPCWSTR, C.POINTER(Blob), C.c_void_p,
                 C.c_void_p, W.DWORD, C.POINTER(Blob)]
    crypt.CryptProtectData.argtypes = signature
    crypt.CryptUnprotectData.argtypes = [C.POINTER(Blob), C.c_void_p, *signature[2:]]
    kernel.LocalFree.argtypes = [C.c_void_p]
    kernel.LocalFree.restype = C.c_void_p
    buffer = C.create_string_buffer(data)
    source = Blob(len(data), C.cast(buffer, C.POINTER(C.c_ubyte)))
    result = Blob()
    if decrypt:
        ok = crypt.CryptUnprotectData(C.byref(source), None, None, None, None, 1, C.byref(result))
    else:
        ok = crypt.CryptProtectData(C.byref(source), 'BaGaChaHistory', None, None, None, 1, C.byref(result))
    if not ok:
        raise OSError('当前 Windows 用户无法读取保存的登录态，请重新登录。')
    try:
        return C.string_at(result.data, result.size)
    finally:
        kernel.LocalFree(result.data)


def save(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    encoded = json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    temporary = path.with_name(path.name + '.' + secrets.token_hex(4) + '.tmp')
    try:
        temporary.write_bytes(_transform(encoded))
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def load(path):
    path = Path(path)
    if path.stat().st_size > 2 * 1024 * 1024:
        raise ValueError('保存的登录态格式无效。')
    return json.loads(_transform(path.read_bytes(), decrypt=True))
