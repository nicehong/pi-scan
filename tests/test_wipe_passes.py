"""D-175: 완전 삭제는 0 또는 1로 3회 이상 덮어씀 (국가용 보안요구사항 13장 1.1.3)."""
import io
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pii import actions  # noqa: E402


class Rec(io.BytesIO):
    def __init__(self, data):
        super().__init__(data)
        self.passes = []

    def seek(self, *a):
        if a and a[0] == 0:
            self.passes.append(bytearray())
        return super().seek(*a)

    def write(self, b):
        if self.passes:
            self.passes[-1].extend(b)
        return super().write(b)


class WipePasses(unittest.TestCase):
    def test_three_passes_zero_one_zero(self):
        size = 3 * 1024 * 1024 + 123
        fh = Rec(b"\x55" * size)
        syncs, prog = [], []
        actions.overwrite_passes(fh, size, prog.append, lambda: syncs.append(1))
        self.assertEqual(len(fh.passes), 3)
        for got, pat in zip(fh.passes, (0x00, 0xFF, 0x00)):
            self.assertEqual(len(got), size)
            self.assertEqual(set(got), {pat})
        self.assertEqual(len(syncs), 3)                  # 한 번 덮어쓸 때마다 디스크에 반영
        self.assertEqual(sum(prog), size)               # 진행 막대 전체 크기는 그대로

    def test_wipe_file_uses_passes(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "a.txt")
        with open(p, "wb") as fh:
            fh.write(b"010-1234-5678\n" * 1000)
        with mock.patch.object(actions, "overwrite_passes", wraps=actions.overwrite_passes) as op, \
                mock.patch.object(actions, "log_action"):
            self.assertTrue(actions.wipe_file(p)["ok"])
        op.assert_called_once()
        self.assertFalse(os.path.exists(p))
        self.assertEqual(os.listdir(d), [])
        os.rmdir(d)


if __name__ == "__main__":
    unittest.main()
