"""릴리스에 붙일 latest.json 만들기 (새 버전 알림, D-99).

사용: python tools/make_latest_json.py --tag v0.5.19 --sums SHA256SUMS.txt [--body release_body.md] -o latest.json
- version: 태그에서 v 를 뗀 값
- notes: 릴리스 설명 글의 글머리(- 또는 *) 줄 중 앞 5개 (굵게 표시 ** 는 뗌)
- critical: 설명 글에 '[중요]' 가 있으면 true (오탐·누락 등 꼭 올려야 하는 수정)
- sha256: SHA256SUMS.txt 의 파일별 값 — 프로그램의 [설치 파일 확인]이 비교에 씀
프로그램은 pii/update.py validate() 로 이 형식만 받아들인다.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

REPO_PAGE = "https://github.com/nicehong/pi-scan/releases/tag/"


def build(tag: str, sums_text: str, body: str = "", date: str = "") -> dict:
    ver = tag.lstrip("vV")
    sha = {}
    for ln in sums_text.splitlines():
        m = re.match(r"^\s*([0-9a-fA-F]{64})\s+\*?(\S.*?)\s*$", ln.lstrip("﻿"))
        if m:
            sha[os.path.basename(m.group(2))] = m.group(1).lower()
    notes = []
    for ln in body.splitlines():
        m = re.match(r"^\s*[-*]\s+(.+)$", ln)
        if m:
            t = re.sub(r"\*\*|`", "", m.group(1)).strip()
            if t:
                notes.append(t[:200])
        if len(notes) >= 5:
            break
    data = {"version": ver, "date": date or datetime.date.today().isoformat(), "page": REPO_PAGE + tag,
            "notes": notes, "critical": "[중요]" in body, "sha256": sha}
    from pii.update import validate
    validate(data)                    # 프로그램이 받아들이는 형식인지 빌드에서 확인
    return data


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", required=True)
    ap.add_argument("--sums", required=True)
    ap.add_argument("--body", default="")
    ap.add_argument("-o", "--out", default="latest.json")
    a = ap.parse_args()
    with open(a.sums, encoding="utf-8-sig") as fh:
        sums = fh.read()
    body = ""
    if a.body and os.path.exists(a.body):
        with open(a.body, encoding="utf-8-sig") as fh:
            body = fh.read()
    data = build(a.tag, sums, body)
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    print(f"latest.json: {data['version']} notes={len(data['notes'])} files={len(data['sha256'])} critical={data['critical']}")


if __name__ == "__main__":
    main()
