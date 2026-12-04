"""BMT 도구가 함께 쓰는 규칙 (make_bmt.py · fill_vendor_report.py · edition5.py).

한 곳에만 두어 두 생성 경로·채우기 도구가 같은 결과를 내게 한다 (2026-12-04 외부 검토 2번).
"""
from __future__ import annotations

import math


def split_ip(found: int, ans_ip: int, ans_other: int):
    """제품이 센 IP 개수 하나를 (사람 연결 IP, 사람 연결 없는 IP, 정답에 배정 안 된 초과)로 나눈다 (D-148 보완, D-158).

    두 제품 모두 같은 규칙: 사람 연결 IP 정답까지 먼저, 남으면 '사람 연결 없음' 정답까지, 그래도 남으면 '초과'.
    개수로만 나누므로 어느 주소를 찾았는지는 확인하지 않는다(주소별 정답 여부를 알 수 없는 추정 — 결과에 한계로 적음).
    전에는 초과를 사람 연결 IP 칸에 더해 그 칸의 뜻이 흐려졌다."""
    found, ans_ip, ans_other = max(0, int(found or 0)), max(0, int(ans_ip or 0)), max(0, int(ans_other or 0))
    ip = min(found, ans_ip)
    other = min(found - ip, ans_other)
    return ip, other, found - ip - other


def wilson(hit: int, n: int, z: float = 1.96):
    """탐지율의 95% 신뢰구간 (Wilson). n=0 이면 None"""
    if n <= 0:
        return None
    p = hit / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def wilson_formula(hit: str, n: str) -> tuple[str, str]:
    """엑셀 수식용 Wilson 하한·상한 (hit·n 은 셀 주소)"""
    z2 = "3.8416"
    core = f"({hit}/{n}+{z2}/(2*{n}))"
    rad = f"1.96*SQRT(({hit}/{n})*(1-{hit}/{n})/{n}+{z2}/(4*{n}^2))"
    den = f"(1+{z2}/{n})"
    return f"MAX(0,({core}-{rad})/{den})", f"MIN(1,({core}+{rad})/{den})"
