"""탐지기용 정규식 모듈 — 숫자 `\\d`·`\\D` 를 아스키 숫자 [0-9] 로 (D-163).

파이썬 정규식의 `\\d` 는 태국·아랍·데바나가리 등 다른 문자권 숫자도 받아, 번호 검증(int·ipaddress·표 찾기)에서
오류가 나 파일 전체가 '열 수 없음'이 되던 결함(D-162)이 있었다. 전각 숫자(０～９)는 탐지 전에 보통 숫자로
바꾸므로(detectors._FW) 그대로 찾는다. `re.ASCII` 는 `\\w`·`\\s` 까지 바꿔 한글 경계가 깨지므로 쓰지 않는다.
"""
import functools
import re as _re


@functools.lru_cache(maxsize=4096)
def ascii_digits(p: str) -> str:
    out, i, n, in_cls = [], 0, len(p), False
    while i < n:
        c = p[i]
        if c == "\\" and i + 1 < n:
            nx = p[i + 1]
            if nx == "d":
                out.append("0-9" if in_cls else "[0-9]")
            elif nx == "D" and not in_cls:
                out.append("[^0-9]")
            else:
                out.append(p[i:i + 2])
            i += 2
            continue
        if not in_cls and c == "[":
            in_cls = True
            out.append(c)
            i += 1
            if i < n and p[i] == "^":
                out.append("^")
                i += 1
            if i < n and p[i] == "]":      # 맨 앞의 ] 는 글자
                out.append("]")
                i += 1
            continue
        if in_cls and c == "]":
            in_cls = False
        out.append(c)
        i += 1
    return "".join(out)


def _p(pattern):
    return ascii_digits(pattern) if isinstance(pattern, str) else pattern


def compile(pattern, flags=0):
    return _re.compile(_p(pattern), flags)


def search(pattern, string, flags=0):
    return _re.search(_p(pattern), string, flags)


def match(pattern, string, flags=0):
    return _re.match(_p(pattern), string, flags)


def fullmatch(pattern, string, flags=0):
    return _re.fullmatch(_p(pattern), string, flags)


def sub(pattern, repl, string, count=0, flags=0):
    return _re.sub(_p(pattern), repl, string, count=count, flags=flags)


def subn(pattern, repl, string, count=0, flags=0):
    return _re.subn(_p(pattern), repl, string, count=count, flags=flags)


def split(pattern, string, maxsplit=0, flags=0):
    return _re.split(_p(pattern), string, maxsplit=maxsplit, flags=flags)


def findall(pattern, string, flags=0):
    return _re.findall(_p(pattern), string, flags)


def finditer(pattern, string, flags=0):
    return _re.finditer(_p(pattern), string, flags)


def __getattr__(name):          # I·IGNORECASE·escape·Pattern 등은 표준 모듈 그대로
    return getattr(_re, name)
