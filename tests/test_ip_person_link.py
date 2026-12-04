"""IP 주소: 탐지하되 사람과의 연결 가능성으로 등급을 나눈다 (D-143, 사용자 지시 2026-12-04). 합성·문서용 주소만."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("APPDATA", tempfile.mkdtemp())

from pii.detectors import Detector  # noqa: E402
from pii.settings import ALL_TYPES  # noqa: E402


class IpPersonLink(unittest.TestCase):
    def setUp(self):
        self.det = Detector(enabled=ALL_TYPES)

    def _ip(self, text, header=""):
        h = (lambda pos: header) if header else None
        return [(f.grade, f.evidence) for f in self.det.scan(text, header_at=h) if f.type_id == "ip"]

    def test_person_cue_likely(self):
        for t in ("user=kim01 src=211.234.56.7", "사용자 ID: kim01, IP 211.234.56.7", "접속자 211.234.56.7",
                  "계정 kim01 로그인 IP 121.130.40.20", "login from 121.130.40.20", "아이디 kim01 / 10.20.30.40"):
            r = self._ip(t)
            self.assertEqual([g for g, _ in r], ["likely"], t)
            self.assertIn("사용자·계정 등 사람과 연결되는 문맥", r[0][1])

    def test_header_cue_likely(self):
        self.assertEqual([g for g, _ in self._ip("211.234.56.7", header="사용자 접속 IP")], ["likely"])

    def test_lone_public_suspect(self):
        r = self._ip("서버 IP 211.234.56.7")
        self.assertEqual([g for g, _ in r], ["suspect"])
        self.assertIn("사람과 연결되는 문맥 없음", r[0][1])

    def test_lone_private_suspect_with_reason(self):
        for v in ("10.1.2.3", "172.16.0.5", "172.31.255.1", "192.168.0.10"):
            r = self._ip(f"게이트웨이 {v}")
            self.assertEqual([g for g, _ in r], ["suspect"], v)
            self.assertIn("내부망 주소 — 사람과 연결되는 문맥 없음", r[0][1])
        r = self._ip("게이트웨이 172.32.0.5")        # 172.16/12 밖 — 내부망 아님
        self.assertIn("사람과 연결되는 문맥 없음", r[0][1])

    def test_english_word_boundary(self):
        # 'username'은 단서, 'users'·'accountant' 같은 다른 낱말 속 글자는 단서 아님
        self.assertEqual([g for g, _ in self._ip("superuserdo 211.234.56.7")], ["suspect"])
        self.assertEqual([g for g, _ in self._ip("username: kim 211.234.56.7")], ["likely"])

    def test_excluded_unchanged(self):
        self.assertEqual(self._ip("127.0.0.1 0.0.0.0 224.0.0.1 version 1.2.3.4"), [])


if __name__ == "__main__":
    unittest.main()
