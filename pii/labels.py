"""글자를 띄어 쓴 표지 붙이기 (D-252).

양식은 칸 너비를 맞추려고 '성    명 : 박서연', '생 년 월 일 : …'처럼 표지의 글자 사이에 빈칸을 넣는다. 탐지 규칙마다 빈칸을 허락하면
규칙이 늘 때마다 빠뜨리므로(이름·생년월일·계좌번호 등 18가지가 그랬음), 검사하기 전에 아는 표지만 한 번에 붙인다."""
from __future__ import annotations

import re

# 홀로 선 한 글자들이 이어져 이 낱말이 될 때만 표지로 본다 — '구성 명세'·'신청 인원'·'이 름다운'은 아님
SPACED_LABELS = frozenset("""성명 성함 이름 고객명 신청인 보호자 예금주 수령인 수취인 담당자 대표자 작성자 책임자 민원인 청구인 피해자 신고인 신고자 고소인 고발인 참고인 발신인 환자명
생년월일 생일 주소 거주지 주소지 현주소 배송지 전화 전화번호 연락처 휴대전화 휴대폰 핸드폰 자택 자택전화 이메일 전자우편 팩스 팩스번호 대표전화 직통 내선
주민등록번호 주민번호 외국인등록번호 여권번호 운전면허번호 면허번호 계좌번호 카드번호 차량번호 비밀번호 학번 사번 회원번호 고객번호 건강보험증번호
법인등록번호 법인번호 사업자등록번호 사업자번호 등록번호 접수번호 허가번호 문서번호 소속 부서 부서명 기관명 직위 직급 직책""".split())
_LONGEST = max(map(len, SPACED_LABELS))
_RUN = re.compile("[" + "".join(sorted({w[0] for w in SPACED_LABELS})) + r"](?<![가-힣].) {1,8}["
                  + "".join(sorted({w[1] for w in SPACED_LABELS})) + r"](?: {1,8}[가-힣])*(?![가-힣])")


def _join(m) -> str:
    run = m.group()
    at = [i for i, c in enumerate(run) if c != " "]
    out, done, i = [], 0, 0                              # done: 여기까지 옮겨 적음
    while i < len(at) - 1:
        for n in range(min(len(at) - i, _LONGEST), 1, -1):
            if "".join(run[k] for k in at[i: i + n]) not in SPACED_LABELS:
                continue
            a, b = at[i], at[i + n - 1] + 1
            inner = max(at[k + 1] - at[k] for k in range(i, i + n - 1))
            # 두 번째 표지부터는 앞 글자와 더 벌어져 있을 때만 — '성 명 주 소 영'의 '주 소 영'은 띄어 쓴 이름일 수 있음
            if i and a - at[i - 1] <= inner:
                continue
            out.append(run[done:a] + " " * (b - a - n) + run[a:b].replace(" ", ""))
            done, i = b, i + n
            break
        else:
            i += 1
    return "".join(out) + run[done:]


def join_labels(text: str) -> str:
    """'성    명 : 박서연' → '    성명 : 박서연'. 뺀 빈칸은 표지 앞으로 옮기므로 글자 수와 값의 위치는 그대로다."""
    return _RUN.sub(_join, text)
