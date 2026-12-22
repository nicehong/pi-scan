"""제한된 환경에서 작업자 프로세스의 Manager 공유 사전 연결 실패 폴백 시험 (PERF-04).

실제 Windows 보안 프로그램 환경을 바꾼 것이 아니라, 주 프로세스의 Manager 생성·연결은 성공하고
자식 작업자의 소켓·파이프 연결만 거절되거나 중간에 끊기는 상황을 시험 코드로 흉내 낸다.
모든 시험 자료는 합성 값만 쓴다.
"""
from __future__ import annotations

from contextlib import contextmanager
import io
import multiprocessing
import multiprocessing.managers as mm
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))
os.environ.setdefault("APPDATA", tempfile.mkdtemp())

from pii import settings as cfg  # noqa: E402
from pii.scanner import FileProgress, PAUSE_KEY, Scanner, _worker_checkpoint  # noqa: E402


def wait_until(cond, timeout=60.0, step=0.03):
    t = time.time()
    while time.time() - t < timeout:
        if cond():
            return True
        time.sleep(step)
    return False


def _pump(src: socket.socket, dst: socket.socket):
    try:
        while True:
            data = src.recv(16384)
            if not data:
                break
            dst.sendall(data)
    except OSError:
        pass
    finally:
        for s in (src, dst):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                s.close()
            except OSError:
                pass


class _ManagerProxyGate:
    """자식 작업자의 Manager 연결을 전부 또는 앞쪽 N번만 끊어 연결 실패를 흉내 내는 로컬 중계기."""

    def __init__(self, target_addr: tuple[str, int], fail_first: int | None):
        self.target_addr = target_addr
        self.fail_first = fail_first  # None이면 전부 거절(소켓 즉시 닫음), 정수면 앞쪽 N개 연결만 끊음
        self.accepted = 0
        self._lock = threading.Lock()
        self._stop = False
        self._srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._srv.bind(("127.0.0.1", 0))
        self.address = self._srv.getsockname()
        if fail_first is None:
            # 닫힌 포트로 두어 자식 작업자가 즉시 ConnectionRefusedError를 받게 흉내 냄
            self._srv.close()
            self._thread = None
        else:
            self._srv.listen(32)
            self._thread = threading.Thread(target=self._serve, daemon=True)
            self._thread.start()

    def _serve(self):
        while not self._stop:
            try:
                cli, _ = self._srv.accept()
            except OSError:
                break
            with self._lock:
                self.accepted += 1
                idx = self.accepted
            if self.fail_first is not None and idx <= self.fail_first:
                try:
                    cli.close()
                except OSError:
                    pass
                continue
            try:
                up = socket.create_connection(self.target_addr, timeout=5.0)
            except OSError:
                cli.close()
                continue
            threading.Thread(target=_pump, args=(cli, up), daemon=True).start()
            threading.Thread(target=_pump, args=(up, cli), daemon=True).start()

    def close(self):
        self._stop = True
        try:
            self._srv.close()
        except OSError:
            pass


@contextmanager
def simulate_worker_manager_block(fail_first: int | None = None):
    """주 프로세스의 Manager·사전 생성은 성공하고, 자식 작업자의 연결만 거절(None) 또는 앞쪽 N번 실패하게 흉내 낸다."""
    real_get_ctx = multiprocessing.get_context
    gates: list[_ManagerProxyGate] = []

    class CtxWrapper:
        def __init__(self, inner):
            self._inner = inner

        def __getattr__(self, name):
            return getattr(self._inner, name)

        def Manager(self):
            m = mm.SyncManager(address=("127.0.0.1", 0), ctx=self._inner)
            m.start()
            real_dict = m.dict
            gate = _ManagerProxyGate(m.address, fail_first=fail_first)
            gates.append(gate)

            def wrapped_dict(*a, **kw):
                px = real_dict(*a, **kw)
                px._connect()  # 주 프로세스는 실제 Manager 주소로 먼저 정상 연결
                px._token.address = gate.address
                return px

            m.dict = wrapped_dict
            return m

    def fake_get_context(method=None):
        return CtxWrapper(real_get_ctx(method))

    multiprocessing.get_context = fake_get_context
    try:
        yield gates
    finally:
        multiprocessing.get_context = real_get_ctx
        for g in gates:
            g.close()


def _finding_sig(files: list[dict]) -> dict:
    return {
        f["name"]: (
            f["status"],
            dict(f["counts"]),
            dict(f["grade_counts"]),
            sorted((x["type_id"], x["masked"], x["grade"], x["location"]) for x in f["findings"]),
        )
        for f in files
    }


_scale = None


def _speed_scale() -> float:
    """이 컴퓨터에서 시료 하나가 약 4초 걸리게 하는 배율. 진행 공유는 파일 시작 1초 뒤부터라, 빠른 서버에서는
    고정 크기 시료가 그 전에 끝나 시험이 들쭉날쭉 실패했음 (PR #1 자동 시험)."""
    global _scale
    if _scale is None:
        from pii.scanner import scan_file
        d = tempfile.mkdtemp()
        try:
            _scale = 1.0
            p = os.path.join(d, "속도.zip")
            _make_slow_zip(p, members=20)
            took = []
            for _ in range(3):                       # 첫 회는 준비 시간이 섞이므로 가장 빠른 값
                t = time.perf_counter()
                scan_file(p, cfg.defaults())
                took.append(time.perf_counter() - t)
            _scale = min(8.0, max(1.0, 4.0 / (min(took) * 75 / 20)))
        finally:
            shutil.rmtree(d, ignore_errors=True)
    return _scale


def _make_slow_zip(path: str, members: int = 75, lines_per_member: int = 420, tag: int = 0):
    """글자 인식(Tesseract) 없이 순수 파이썬 추출기만으로 몇 초 걸려 진행 공유(>=1.0초)가 안정적으로 일어나는 합성 압축 시료."""
    members = round(members * _speed_scale())
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for m in range(members):
            rows = []
            # 찾아야 할 합성 개인정보(휴대전화, 담당자 이름 연결 업무 전화) + 찾지 말아야 할 기관 공용 번호
            rows.append(f"담당자 홍길동 주무관 044-215-{3100 + (tag * 40 + m) % 800:04d} / 휴대전화 010-2345-{1100 + (tag * 50 + m) % 8000:04d}")
            for k in range(lines_per_member):
                rows.append(f"기관 대표전화 02-123-4567 / 민원실 02-120-0000 / 안내 문장 {m}-{k}")
            zf.writestr(f"part_{m:03d}.txt", "\n".join(rows) + "\n")
    with open(path, "wb") as fh:
        fh.write(buf.getvalue())


class _ScanCleanup(unittest.TestCase):
    """시험이 중간에 실패해도 시작한 검사를 모두 끝낸다. 일시 중지로 남은 작업자를 기다리느라 시험 프로그램이
    끝나지 않아 자동 시험이 30분 제한까지 멈췄음 (PR #1)."""

    def run(self, result=None):
        started = []
        real = Scanner.start

        def start(sc, *a, **k):
            started.append(sc)
            return real(sc, *a, **k)

        with mock.patch.object(Scanner, "start", start):
            try:
                return super().run(result)
            finally:
                for sc in started:
                    if sc.running:
                        sc.cancel()
                        sc.wait(30)


class ManagerFallbackTest(_ScanCleanup):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def _populate_small_files(self, count: int = 8) -> list[str]:
        paths = []
        for i in range(count):
            p = os.path.join(self.d, f"합성시료_{i:02d}.txt")
            with open(p, "w", encoding="utf-8") as fh:
                # 찾아야 할 값: 휴대전화 1건 + 직위어 붙은 이름 1건 + 이름과 연결된 일반전화 1건
                # 찾지 말아야 할 값: 대표전화·민원실·팩스
                fh.write(
                    f"연락처 010-2345-67{i + 10:02d}\n"
                    f"담당자 박서연 주무관 044-215-34{i + 10:02d}\n"
                    "대표전화 02-123-4567 / 민원실 02-120-0000 / 팩스 02-123-4568\n"
                )
            paths.append(p)
        return paths

    def test_all_workers_blocked_completes_with_same_findings_and_single_clean_log(self):
        """모든 작업자의 Manager 연결이 거절되어도 세부 진행만 끄고 병렬 검사를 끝까지 완료하며 로그는 1회만 남김."""
        self._populate_small_files(8)

        base = Scanner()
        base.start([self.d], dict(cfg.defaults(), workers=1, reuse_unchanged=False))
        base.wait(60)
        want = _finding_sig(base.files)
        self.assertEqual(len(want), 8)
        for _, (st, counts, _, _) in want.items():
            self.assertEqual(st, "detected")
            self.assertEqual(counts, {"mobile": 1, "name": 1, "tel": 1})

        errs = []
        with simulate_worker_manager_block(fail_first=None):
            with self.assertLogs("pi-scan", level="WARNING") as cm:
                sc = Scanner()
                sc.start([self.d], dict(cfg.defaults(), workers=2, reuse_unchanged=False), on_error=errs.append)
                sc.wait(60)

        self.assertEqual(errs, [])
        self.assertEqual(sc.state, "done")
        self.assertEqual(_finding_sig(sc.files), want)

        warn_lines = [line for line in cm.output if "공유 사전" in line]
        self.assertEqual(len(warn_lines), 1, cm.output)
        for p in sc.files:
            self.assertNotIn(p["name"], warn_lines[0])
            self.assertNotIn(p["path"], warn_lines[0])
        self.assertNotIn("010-", warn_lines[0])
        self.assertNotIn("044-", warn_lines[0])

    def test_partial_worker_failure_still_completes_and_healthy_worker_reports_progress(self):
        """일부 작업자(첫 작업자 1개)만 연결에 실패하고 나머지 작업자는 연결에 성공해도 검사가 정상 완료됨."""
        for i in range(4):
            _make_slow_zip(os.path.join(self.d, f"묶음_{i}.zip"), members=75, lines_per_member=420, tag=i)

        base = Scanner()
        base.start([self.d], dict(cfg.defaults(), workers=1, reuse_unchanged=False))
        base.wait(120)
        want = _finding_sig(base.files)

        seen_frac = []
        errs = []
        with simulate_worker_manager_block(fail_first=1):
            with self.assertLogs("pi-scan", level="WARNING") as cm:
                sc = Scanner()
                sc.start([self.d], dict(cfg.defaults(), workers=2, reuse_unchanged=False), on_error=errs.append)
                while sc.running:
                    for f in sc.progress()["current_files"]:
                        if isinstance(f.get("frac"), (int, float)) and f["frac"] > 0:
                            seen_frac.append(f["frac"])
                    time.sleep(0.05)
                sc.wait(120)

        self.assertEqual(errs, [])
        self.assertEqual(sc.state, "done")
        self.assertEqual(_finding_sig(sc.files), want)
        self.assertTrue(seen_frac, "연결에 성공한 작업자의 진행 정도가 보고되어야 함")
        warn_lines = [line for line in cm.output if "공유 사전" in line]
        self.assertEqual(len(warn_lines), 1, cm.output)

    def test_mid_scan_box_exception_degrades_cleanly(self):
        """연결 후 공유 사전 읽기·쓰기 중 예외가 나도 예외를 삼키고 세부 진행만 끈다."""
        class BrokenBox:
            def __setitem__(self, k, v):
                raise PermissionError("pipe broken")

            def get(self, k, default=None):
                raise PermissionError("pipe broken")

        fp = FileProgress(None, (BrokenBox(), "j1"))
        fp.t0 -= 15.0
        fp(frac=0.4, text="2/5")
        self.assertIsNone(fp.box)

        fp2 = FileProgress(None, (BrokenBox(), "j2"))
        chk = _worker_checkpoint(fp2)
        time.sleep(0.55)
        self.assertFalse(chk())
        self.assertIsNone(fp2.box)

    @mock.patch("pii.partscan.plan", new=lambda *a, **k: None)      # 끝난 파일 수를 세므로 나눠 검사하지 않게
    def test_blocked_pause_finishes_only_active_files_and_matches_ui_states(self):
        """연결이 막힌 상태에서 일시 중지하면 읽던 파일만 끝까지 검사되고 새 파일은 시작되지 않으며,
        멈추는 중(pause_settling > 0) → 일시 중지됨(pause_settling == 0) 상태가 실제와 일치한다."""
        with open(os.path.join(self.d, "00_시작확인.txt"), "w", encoding="utf-8") as fh:
            fh.write("연락처 010-2345-6799\n")
        for i in range(1, 7):
            _make_slow_zip(os.path.join(self.d, f"자료_{i:02d}.zip"), members=75, lines_per_member=420, tag=i)

        base = Scanner()
        base.start([self.d], dict(cfg.defaults(), workers=1, reuse_unchanged=False))
        base.wait(120)
        want = _finding_sig(base.files)

        with simulate_worker_manager_block(fail_first=None):
            sc = Scanner()
            sc.start([self.d], dict(cfg.defaults(), workers=2, reuse_unchanged=False))
            # 첫 작은 파일이 끝나 작업자 프로세스들이 실제로 파일을 읽는 상태에 들어갈 때까지 동기화
            self.assertTrue(wait_until(lambda: len(sc.files) >= 1 and sc.in_progress >= 1, 30))
            done_before_pause = len(sc.files)
            sc.pause()
            p_immediately = sc.progress()
            self.assertEqual(p_immediately["state"], "paused")
            self.assertGreater(p_immediately["pause_settling"], 0, p_immediately)

            # 읽던 파일들이 마저 끝나 멈춤이 완료될 때까지 대기
            self.assertTrue(wait_until(lambda: sc.progress()["pause_settling"] == 0, 60))
            p_settled = sc.progress()
            self.assertEqual(p_settled["state"], "paused")
            self.assertEqual(p_settled["pause_settling"], 0)
            self.assertEqual(p_settled["current_files"], [])
            done_at_pause = len(sc.files)
            # 이미 읽고 있던 파일(최대 작업자 수 2개)만 마저 끝나고, 대기 중이던 나머지 새 파일은 시작되지 않아야 함
            self.assertGreater(done_at_pause, done_before_pause)
            self.assertLessEqual(done_at_pause, done_before_pause + 2, [f["name"] for f in sc.files])
            time.sleep(0.4)
            self.assertEqual(len(sc.files), done_at_pause, "일시 중지 완료 뒤 새 파일이 검사되면 안 됨")

            sc.resume()
            sc.wait(120)

        self.assertEqual(sc.state, "done")
        self.assertEqual(_finding_sig(sc.files), want)

    def test_blocked_cancel_stops_promptly_without_unfinished_results(self):
        """연결이 막힌 상태에서도 중지(cancel)는 작업자를 바로 끝내고 읽다 만 파일을 결과에 넣지 않는다."""
        with open(os.path.join(self.d, "00_시작확인.txt"), "w", encoding="utf-8") as fh:
            fh.write("연락처 010-2345-6798\n")
        for i in range(1, 5):
            _make_slow_zip(os.path.join(self.d, f"긴압축_{i}.zip"), members=90, lines_per_member=500, tag=i)

        with simulate_worker_manager_block(fail_first=None):
            sc = Scanner()
            sc.start([self.d], dict(cfg.defaults(), workers=2, reuse_unchanged=False))
            self.assertTrue(wait_until(lambda: len(sc.files) >= 1 and sc.in_progress >= 1, 30))
            t0 = time.time()
            sc.cancel()
            sc.wait(30)
            took = time.time() - t0

        self.assertLess(took, 10)
        self.assertEqual(sc.state, "cancelled")
        self.assertLess(len(sc.files), 5)


    def test_cancel_returns_even_if_worker_died_while_checking_pause_signal(self):
        """작업자가 일시 중지 신호를 확인하던 순간 강제 종료돼도 [중지]가 끝난다 (Event 는 잠금이 남아 멈췄음)."""
        with open(os.path.join(self.d, "00_시작확인.txt"), "w", encoding="utf-8") as fh:
            fh.write("연락처 010-2345-6796\n")
        for i in range(1, 4):
            _make_slow_zip(os.path.join(self.d, f"긴압축_{i}.zip"), tag=i)
        sc = Scanner()
        sc.start([self.d], dict(cfg.defaults(), workers=2, reuse_unchanged=False))
        self.assertTrue(wait_until(lambda: len(sc.files) >= 1 and sc.in_progress >= 1, 30))
        sig = sc._pause_ev
        self.assertIsNotNone(sig)
        lock = getattr(sig, "_cond", None) or (sig.get_lock() if hasattr(sig, "get_lock") else None)
        if lock is not None:
            lock.acquire()                           # 죽은 작업자가 쥔 채 남긴 잠금
        try:
            t = threading.Thread(target=sc.cancel, daemon=True)
            t.start()
            t.join(5)
            stuck = t.is_alive()
        finally:
            if lock is not None:
                lock.release()
        sc.wait(30)
        self.assertFalse(stuck, "[중지]가 남은 잠금을 기다리며 멈춤")
        self.assertEqual(sc.state, "cancelled")


class NormalModeRegressionTest(_ScanCleanup):
    """정상 환경에서 진행 막대·파일 중간 일시 중지·멈춘 자리 이어서 검사·큰 파일 분할·단일 작업자가 그대로 동작하는지 확인."""

    def setUp(self):
        self.d = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def test_normal_progress_and_midfile_pause_single_and_parallel(self):
        for workers in (1, 2):
            sub = os.path.join(self.d, f"w{workers}")
            os.makedirs(sub)
            n_files = 1 if workers == 1 else 3  # 파일이 2개 이하이고 분할 대상이 아니면 단일 프로세스로 돌므로 3개로 병렬 경로 검증
            for i in range(n_files):
                _make_slow_zip(os.path.join(sub, f"정상_{i}.zip"), members=80, lines_per_member=450, tag=i)

            sc = Scanner()
            sc.start([sub], dict(cfg.defaults(), workers=workers, reuse_unchanged=False))
            self.assertTrue(
                wait_until(
                    lambda: any(isinstance(f.get("frac"), (int, float)) and 0 < f["frac"] < 0.95 for f in sc.progress()["current_files"]),
                    30,
                ),
                f"workers={workers}: 파일 안 진행 막대가 보고되지 않음",
            )
            sc.pause()
            self.assertTrue(wait_until(lambda: sc.progress()["pause_settling"] == 0, 15))
            p1 = sc.progress()
            # 정상 환경에서는 파일을 끝까지 기다리지 않고 파일 중간에서 멈춰야 함
            self.assertTrue(p1["current_files"], f"workers={workers}: 파일 중간에 멈추지 않고 끝나 버림")
            self.assertTrue(all(f["held"] for f in p1["current_files"]))
            snap1 = [(f["name"], f["frac"]) for f in p1["current_files"] if not f.get("queued")]
            time.sleep(0.7)
            snap2 = [(f["name"], f["frac"]) for f in sc.progress()["current_files"] if not f.get("queued")]
            self.assertEqual(snap1, snap2)
            sc.resume()
            sc.wait(120)
            self.assertEqual(sc.state, "done")
            self.assertEqual(len(sc.files), n_files)
            self.assertTrue(all(f["status"] == "detected" for f in sc.files))

    def test_normal_midfile_resume_and_large_split_scan(self):
        import app
        from pii import session_store

        # 1) 큰 파일(CSV) 분할 검사(partscan)와 단일 작업자(workers=1) 결과 일치 및 진행 막대 확인
        split_dir = os.path.join(self.d, "split")
        os.makedirs(split_dir)
        big_csv = os.path.join(split_dir, "대용량표.csv")
        with open(big_csv, "w", encoding="utf-8") as fh:
            fh.write("성명,연락처,대표전화,비고\n")
            for i in range(130000):
                fh.write(f"홍길동,010-5{i % 1000:03d}-{(i * 7 + 13) % 10000:04d},02-123-4567,메모 {i} {'가나다라마바사' * 4}\n")

        s1 = Scanner()
        s1.start([split_dir], dict(cfg.defaults(), workers=1, reuse_unchanged=False))
        s1.wait(120)

        s3 = Scanner()
        s3.start([split_dir], dict(cfg.defaults(), workers=3, reuse_unchanged=False))
        split_texts = []
        while s3.running:
            for f in s3.progress()["current_files"]:
                if f.get("text"):
                    split_texts.append(f["text"])
            time.sleep(0.05)
        s3.wait(120)
        self.assertTrue(any("부분으로 나눠 검사" in t for t in split_texts), split_texts)
        self.assertEqual(s1.files[0]["counts"], s3.files[0]["counts"])
        self.assertEqual(s1.files[0]["grade_counts"], s3.files[0]["grade_counts"])

        # 2) 큰 압축 파일 중간 멈춘 자리부터 이어서 검사 (workers=2 병렬 환경)
        res_dir = os.path.join(self.d, "resume_zip")
        os.makedirs(res_dir)
        for i in range(3):
            _make_slow_zip(os.path.join(res_dir, f"이어서_{i}.zip"), members=80, lines_per_member=450, tag=i + 10)

        old_appdata = os.environ.get("APPDATA")
        os.environ["APPDATA"] = os.path.join(self.d, "appdata")
        # 큰 압축은 부분으로 나눠 검사하고 그때는 '멈춘 자리'를 남기지 않으므로(원래 동작), 여기서는 나누지 않게 함
        no_split = mock.patch("pii.partscan.plan", return_value=None)
        no_split.start()
        try:
            opts = dict(cfg.defaults(), workers=2, keep_last_result=True, reuse_unchanged=True)
            cfg.save(opts)
            full_api = app.Api("browser")
            full_api.start_scan([res_dir], opts)
            full_api._scanner.wait(120)
            want = _finding_sig(full_api._scanner.files)
            full_api._flush_save()
            session_store.delete()

            a = app.Api("browser")
            a.AUTOSAVE_EVERY = 1.0
            a.start_scan([res_dir], opts)
            self.assertTrue(
                wait_until(
                    lambda: any(isinstance(f.get("frac"), (int, float)) and f["frac"] >= 0.25 for f in a._scanner.progress()["current_files"]),
                    30,
                )
            )
            a.pause_scan()
            self.assertTrue(wait_until(lambda: bool((session_store.header() or {}).get("partials")), 15))
            a._persist = lambda *x, **k: None
            a._scanner.cancel()
            a._scanner.wait(30)

            b = app.Api("browser")
            self.assertTrue(b.resume_last(False).get("ok"))
            b._scanner.wait(120)
            b._flush_save()
            self.assertTrue(any(f.get("resumed") for f in b._scanner.files))
            self.assertEqual(_finding_sig(b._scanner.files), want)
        finally:
            no_split.stop()
            if old_appdata is not None:
                os.environ["APPDATA"] = old_appdata


class PauseAutosaveTest(_ScanCleanup):
    """일시 중지 중 읽던 파일이 모두 멈춘 시점의 1회 추가 보관 및 대용량 반복 저장 방지 시험."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self._old_appdata = os.environ.get("APPDATA")
        os.environ["APPDATA"] = os.path.join(self.d, "appdata")

    def tearDown(self):
        if self._old_appdata is not None:
            os.environ["APPDATA"] = self._old_appdata
        shutil.rmtree(self.d, ignore_errors=True)

    def test_saves_once_when_all_workers_settle_without_repeating_per_file_and_keeps_periodic(self):
        import app
        from pii import session_store

        opts = dict(cfg.defaults(), workers=3, keep_last_result=True)
        cfg.save(opts)
        a = app.Api("browser")
        a.AUTOSAVE_EVERY = 30.0
        sc = a._scanner
        sc.options = opts
        sc.targets = [self.d]
        sc.state = "scanning"

        def fake_item(idx: int) -> dict:
            return {
                "path": os.path.join(self.d, f"f{idx}.txt"),
                "name": f"f{idx}.txt",
                "status": "detected",
                "counts": {"mobile": 1},
                "grade_counts": {"sure": 1, "likely": 0, "suspect": 0},
                "findings": [],
                "total": 1,
            }

        sc.files = [fake_item(0)]
        sc.cur_files = [
            {"path": os.path.join(self.d, "f1.txt"), "held": False, "queued": False},
            {"path": os.path.join(self.d, "f2.txt"), "held": False, "queued": False},
            {"path": os.path.join(self.d, "f3.txt"), "held": False, "queued": False},
        ]
        stop_ev = threading.Event()
        sc.thread = threading.Thread(target=lambda: stop_ev.wait(20), daemon=True)
        sc.thread.start()

        saves = []
        real_save = session_store.save

        def tracked_save(snap):
            ok = real_save(snap)
            saves.append(len(snap["files"]))          # 다 쓴 뒤에 셈 — 먼저 세면 느린 디스크에서 바뀌기 전 보관본을 읽음 (0.5.45 빌드 서버 실패)
            return ok

        try:
            with mock.patch.object(session_store, "save", side_effect=tracked_save):
                a._start_autosave()
                a.pause_scan()
                self.assertTrue(wait_until(lambda: len(saves) == 1, 5))
                self.assertEqual(saves, [1])

                # 아직 다른 작업자가 멈추는 중(pause_settling > 0)일 때 파일이 하나씩 끝나도 매번 반복 저장하지 않음
                sc.files.append(fake_item(1))
                sc.cur_files = sc.cur_files[1:]
                time.sleep(1.2)
                self.assertEqual(saves, [1])

                sc.files.append(fake_item(2))
                sc.cur_files = sc.cur_files[1:]
                time.sleep(1.2)
                self.assertEqual(saves, [1])

                # 마지막 작업자까지 멈춘 시점(pause_settling == 0)에 30초 주기를 기다리지 않고 정확히 한 번만 추가 저장
                sc.files.append(fake_item(3))
                sc.cur_files = []
                self.assertTrue(wait_until(lambda: len(saves) == 2, 5))
                self.assertEqual(saves, [1, 4])
                self.assertEqual(session_store.info()["files_total"], 4)

                # 멈춘 상태가 유지되는 동안 추가 반복 저장 없음
                time.sleep(1.3)
                self.assertEqual(saves, [1, 4])

                # 정해진 주기(every) 저장도 그대로 유지되는지 확인 (멈추는 중이 길어질 때 주기 도달 시 저장)
                a.AUTOSAVE_EVERY = 1.0
            stop_ev.set()
            sc.thread.join(2)

            # 별도 실행으로 정해진 주기 저장 유지 확인
            saves2 = []
            b = app.Api("browser")
            b.AUTOSAVE_EVERY = 1.1
            sb = b._scanner
            sb.options = opts
            sb.targets = [self.d]
            sb.state = "scanning"
            sb.files = [fake_item(10)]
            sb.cur_files = [{"path": os.path.join(self.d, "slow.txt"), "held": False, "queued": False}]
            stop_ev2 = threading.Event()
            sb.thread = threading.Thread(target=lambda: stop_ev2.wait(20), daemon=True)
            sb.thread.start()
            with mock.patch.object(session_store, "save", side_effect=lambda snap: (saves2.append(len(snap["files"])), real_save(snap))[1]):
                b._start_autosave()
                b.pause_scan()
                self.assertTrue(wait_until(lambda: len(saves2) == 1, 5))
                sb.files.append(fake_item(11))  # 아직 slow.txt가 멈추는 중(settling == 1)
                self.assertTrue(wait_until(lambda: len(saves2) == 2, 5))
                self.assertEqual(saves2, [1, 2])
            stop_ev2.set()
            sb.thread.join(2)
        finally:
            stop_ev.set()

    @mock.patch("pii.partscan.plan", new=lambda *a, **k: None)      # 끝난 파일 수를 세므로 나눠 검사하지 않게
    def test_blocked_pause_and_crash_resume_reuses_all_settled_files(self):
        import app
        from pii import session_store

        src = os.path.join(self.d, "src")
        os.makedirs(src)
        with open(os.path.join(src, "00_시작확인.txt"), "w", encoding="utf-8") as fh:
            fh.write("연락처 010-2345-6797\n")
        for i in range(1, 6):
            _make_slow_zip(os.path.join(src, f"보관_{i:02d}.zip"), members=75, lines_per_member=420, tag=i + 20)

        opts = dict(cfg.defaults(), workers=2, keep_last_result=True, reuse_unchanged=True)
        cfg.save(opts)
        base = Scanner()
        base.start([src], dict(opts, workers=1, reuse_unchanged=False))
        base.wait(120)
        want = _finding_sig(base.files)

        with simulate_worker_manager_block(fail_first=None):
            a = app.Api("browser")
            a.AUTOSAVE_EVERY = 30.0  # 기본 30초 주기 그대로 두어도 멈춤 완료 직후 바로 보관되어야 함
            a.start_scan([src], opts)
            self.assertTrue(wait_until(lambda: len(a._scanner.files) >= 1 and a._scanner.in_progress >= 1, 30))
            a.pause_scan()
            self.assertTrue(wait_until(lambda: a._scanner.progress()["pause_settling"] == 0, 60))
            settled_n = len(a._scanner.files)
            self.assertGreaterEqual(settled_n, 2)
            self.assertLess(settled_n, 6)
            self.assertTrue(wait_until(lambda: (session_store.info() or {}).get("files_total") == settled_n, 5))

            a._persist = lambda *x, **k: None  # 강제 종료 흉내
            a._scanner.cancel()
            a._scanner.wait(30)

            b = app.Api("browser")
            self.assertTrue(b.resume_last(False).get("ok"))
            b._scanner.wait(120)
            b._flush_save()

        reused = sum(1 for f in b._scanner.files if f.get("reused"))
        self.assertEqual(reused, settled_n)
        self.assertEqual(_finding_sig(b._scanner.files), want)


if __name__ == "__main__":
    unittest.main()
