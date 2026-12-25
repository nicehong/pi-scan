"""Windows 로그인 계정으로 잠그기 (D-240) — 데이터 폴더를 복사해 가거나 다른 계정으로 열어도 내용을 쓸 수 없게 한다.

Windows 에 있는 기능(DPAPI, crypt32.dll)만 쓴다(새 구성요소 없음). 여는 열쇠는 Windows 가 로그인 계정에 묶어 지키며 PI-Scan 은
갖지 않는다. 막지 못하는 것: 같은 계정으로 돌아가는 다른 프로그램. Windows 가 아니면(개발용) 잠그지 않고 파일 권한(600)만 쓴다.
"""
from __future__ import annotations

import contextlib
import functools
import io
import logging
import os

log = logging.getLogger("pi-scan")

HEAD = b"PI-SCAN LOCKED 1\n"      # 잠근 파일의 첫머리. 뒤에 [길이 4바이트][잠근 토막]이 이어진다
BLOCK = 1 << 20                   # 한 토막에 넣는 내용


class CannotUnlock(OSError):
    """지금 계정으로 열 수 없음: 다른 PC·다른 계정에서 잠갔거나, 관리자가 계정 암호를 초기화했거나, 파일이 깨짐."""


def _dpapi(name: str, data: bytes) -> bytes:
    if os.name != "nt":
        raise CannotUnlock(0, "Windows 가 아님")
    import ctypes
    from ctypes import wintypes as w

    class Blob(ctypes.Structure):
        _fields_ = [("size", w.DWORD), ("data", ctypes.c_void_p)]

    ref = ctypes.POINTER(Blob)
    fn = getattr(ctypes.WinDLL("crypt32", use_last_error=True), name)
    fn.argtypes = [ref, ctypes.c_void_p, ref, ctypes.c_void_p, ctypes.c_void_p, w.DWORD, ref]
    fn.restype = w.BOOL
    free = ctypes.WinDLL("kernel32").LocalFree
    free.argtypes, free.restype = [ctypes.c_void_p], ctypes.c_void_p
    buf, out = ctypes.create_string_buffer(data, len(data)), Blob()
    src = Blob(len(data), ctypes.cast(buf, ctypes.c_void_p))
    if not fn(ctypes.byref(src), None, None, None, None, 0x1, ctypes.byref(out)):      # 0x1: 창을 띄우지 않음
        raise CannotUnlock(ctypes.get_last_error(), f"{name} 실패")
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        free(out.data)


def protect(data: bytes) -> bytes:
    return _dpapi("CryptProtectData", data)


def unprotect(blob: bytes) -> bytes:
    return _dpapi("CryptUnprotectData", blob)


@functools.lru_cache(maxsize=1)
def available() -> bool:
    """이번 실행에서 계정으로 잠글 수 있는가. 쓸 수 없는 Windows 도 있어(암호 없이 도는 예약 작업 등) 실제로 잠갔다 열어 본다."""
    if os.name != "nt":
        return False
    try:
        return unprotect(protect(HEAD)) == HEAD
    except Exception as e:
        log.warning("Windows 계정으로 잠글 수 없어 파일 권한으로만 지킴 (%s)", e)
        return False


def off_for_now() -> bool:
    """Windows 인데 이번 실행에서만 잠금을 쓸 수 없음(암호 없이 도는 예약 작업 등) — 잠가 둔 것은 다음에 다시 열리므로
    못 여는 것으로 치워 두거나 덮어쓰지 않는다 (D-250)."""
    return os.name == "nt" and not available()


@functools.lru_cache(maxsize=None)
def warn_once(msg: str):
    """계정 잠금을 쓸 수 없는 실행에서 같은 경고가 로그에 되풀이되지 않게 한 번만 적는다."""
    log.warning(msg)


class _Locker(io.RawIOBase):
    """쓰는 내용을 토막마다 잠가 raw 에 적는다."""

    def __init__(self, raw):
        self._raw, self._buf = raw, bytearray()
        raw.write(HEAD)

    def writable(self):
        return True

    def write(self, b):
        self._buf += b
        while len(self._buf) >= BLOCK:
            self._put(BLOCK)
        return len(b)

    def _put(self, n):
        blob = protect(bytes(self._buf[:n]))
        del self._buf[:n]
        self._raw.write(len(blob).to_bytes(4, "little") + blob)

    def close(self):
        if not self.closed:
            try:
                if self._buf:
                    self._put(len(self._buf))
            finally:
                super().close()


class _Unlocker(io.RawIOBase):
    """_Locker 가 적은 것을 토막마다 풀어 읽는다."""

    def __init__(self, raw):
        self._raw, self._buf, self._pos = raw, b"", 0

    def readable(self):
        return True

    def readinto(self, b):
        if self._pos >= len(self._buf):
            head = self._raw.read(4)
            if not head:
                return 0
            n = int.from_bytes(head, "little")
            blob = self._raw.read(n)
            if len(head) < 4 or len(blob) < n:
                raise EOFError("잠근 파일이 중간에서 잘림")
            self._buf, self._pos = unprotect(blob), 0
        part = self._buf[self._pos:self._pos + len(b)]
        b[:len(part)] = part
        self._pos += len(part)
        return len(part)


def writer(raw):
    """raw 에 잠가 쓰는 파일 (with 로 닫아야 마지막 토막까지 적힘). 잠글 수 없는 곳이면 raw 그대로."""
    return _Locker(raw) if available() else contextlib.nullcontext(raw)


def reader(raw):
    """잠근 파일이면 풀어서, 잠그지 않은 파일(예전 판·Windows 가 아닌 곳)이면 그대로 읽는다."""
    if raw.read(len(HEAD)) == HEAD:
        return io.BufferedReader(_Unlocker(raw), BLOCK)
    raw.seek(0)
    return raw
