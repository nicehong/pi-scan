"""D-174: 7-Zip 에 형식을 지정해(-t7z·-trar·-trar5) 다른 형식 처리기(NTFS·XZ 등, 취약점 거듭 발생)가 돌지 않게."""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pii.extractors import sevenzip  # noqa: E402
from pii.extractors.base import CannotScan  # noqa: E402


class ArchiveType(unittest.TestCase):
    def _file(self, head, name="a.7z"):
        d = tempfile.mkdtemp()
        p = os.path.join(d, name)
        with open(p, "wb") as fh:
            fh.write(head + b"\0" * 64)
        self.addCleanup(lambda: (os.remove(p), os.rmdir(d)))
        return p

    def test_magic(self):
        self.assertEqual(sevenzip.archive_type(self._file(b"7z\xbc\xaf\x27\x1c")), "7z")
        self.assertEqual(sevenzip.archive_type(self._file(b"Rar!\x1a\x07\x00", "a.rar")), "rar")
        self.assertEqual(sevenzip.archive_type(self._file(b"Rar!\x1a\x07\x01\x00", "a.rar")), "rar5")     # 7-Zip 에서는 rar 와 다른 형식 (D-248)

    def test_other_formats_never_reach_7zip(self):
        for head in (b"\xebR\x90NTFS    ", b"\xfd7zXZ\x00", b"PK\x03\x04", b"MSCF\0\0\0\0"):     # NTFS 이미지·xz·zip·cab
            p = self._file(head)
            with mock.patch.object(sevenzip, "_run") as run, mock.patch.object(sevenzip, "find_7z", return_value="7z"):
                with self.assertRaises(CannotScan):
                    sevenzip.list_members(p)
                run.assert_not_called()

    def test_type_switch_passed(self):
        p = self._file(b"7z\xbc\xaf\x27\x1c")
        fake = mock.Mock(returncode=0, stdout=b"", stderr=b"")
        with mock.patch.object(sevenzip, "_run", return_value=fake) as run, mock.patch.object(sevenzip, "find_7z", return_value="7z"):
            sevenzip.list_members(p)
        self.assertIn("-t7z", run.call_args[0][0])


if __name__ == "__main__":
    unittest.main()
