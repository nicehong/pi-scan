"""동영상 검사 (D-51): ① 부가 정보 ② 내장 자막 ③ 화면 속 글자. PyAV(FFmpeg) 사용.

① 부가 정보: 제목·만든 사람·설명·촬영 위치(GPS) 등 파일과 트랙의 메타데이터를 '이름: 값' 한 줄씩 검사.
② 내장 자막: 글자 자막 트랙(mov_text·SubRip·ASS 등)을 시간 순서로 꺼내 검사. 그림 자막(PGS·DVD)은 건너뜀.
③ 화면 속 글자: 정해진 간격(기본 2초)마다 화면 1장을 뽑아, 앞서 글자 인식한 화면과 거의 같으면 건너뛰고
   바뀐 화면만 글자 인식(OCR). 영상 1개당 글자 인식 상한(기본 600장)을 넘으면 그 뒤는 검사하지 않고 알린다.
   영상은 처음부터 끝까지 차례로 풀어 읽는다(찾아가며 읽는 것보다 빠름: 1080p 10분 약 22초, 4코어).
같은 설정으로 다시 읽으면 같은 순서·같은 레코드 번호가 나오므로 [검출 값 보기]도 동작한다.
"""
from __future__ import annotations

import re
import time
from collections import deque

from .base import CannotScan, OcrTimeout, Segment, context_only, resume_marker

FRAME_NOTE = "동영상 화면 글자 인식(OCR) 결과"
SKIP_META = {"major_brand", "minor_version", "compatible_brands", "encoder", "handler_name", "vendor_id",
             "duration", "creation_time", "language", "_statistics_tags", "number_of_frames", "number_of_bytes",
             "bps", "_statistics_writing_app", "_statistics_writing_date_utc"}
META_NAME = {"title": "제목", "artist": "만든 사람", "author": "만든 사람", "album_artist": "만든 사람", "composer": "만든 사람",
             "comment": "설명", "description": "설명", "synopsis": "설명", "copyright": "저작권", "location": "촬영 위치",
             "com.apple.quicktime.location.iso6709": "촬영 위치", "com.apple.quicktime.author": "만든 사람",
             "com.apple.quicktime.title": "제목", "com.apple.quicktime.description": "설명", "keywords": "키워드",
             "location-eng": "촬영 위치", "xyz": "촬영 위치", "©xyz": "촬영 위치"}
ISO6709 = re.compile(r"([+-]\d{1,2}(?:\.\d+)?)([+-]\d{1,3}(?:\.\d+)?)")


def _ts(sec: float) -> str:
    sec = max(0, int(sec))
    return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


THUMB = (320, 180)
# 바뀐 화면 판정 (D-96): 320×180 회색 축소본에서 밝기가 PIX_DIFF 넘게 바뀐 점이 MIN_CHANGED 개 이상이고,
# 바뀐 점들이 '작은 덩어리 몇 개'(마우스 포인터의 옛·새 자리, 작업 표시줄 시계)만이 아니면 '바뀐 화면'.
# 전에는 64×36이라 1080p 화면에서 연락처 몇 줄이 바뀌어도 점 3개뿐이라 놓쳤음(사용자 제보 2026-12-02 측정).
# 비교는 늘 마지막으로 글자를 읽은 화면과 하므로, 조금씩 입력하는 글자는 쌓여서 결국 '바뀐 화면'이 된다.
PIX_DIFF, MIN_CHANGED = 40, 4
SMALL_BLOB = (10, 12)              # 이보다 작은 덩어리(축소본 기준 폭×높이, 1080p에서 약 60×72)는 포인터·시계로 봄
MAX_SMALL_BLOBS = 3


def _thumb(frame) -> bytes:
    """화면이 바뀌었는지 보려고 만든 회색 축소본 (numpy 없이)."""
    img = frame.reformat(width=THUMB[0], height=THUMB[1], format="gray").to_image()
    return img.convert("L").tobytes()                      # 점 하나에 1바이트 (to_image가 RGB로 줄 때가 있음)


# 같은 장면은 간격을 늘렸다 줄이기 (D-110, 사용자 제안 2026-12-02 — TCP Slow Start처럼):
# 화면 녹화에는 발표자 카메라·움직이는 영상처럼 늘 바뀌는 곳이 있어, 글자는 그대로인데 2초마다 '바뀐 화면'이 되어
# 매번 글자를 읽었음(87분 영상 20분, 같은 값 반복 검출). → 축소본을 CELL 칸으로 나눠 최근 DYN_WIN 번 중 DYN_MIN 번 넘게
# 바뀐 칸을 '움직이는 영역'으로 보고, 그 밖이 바뀌면 바로 읽고(간격 처음으로), 움직이는 영역만 바뀌면 간격을 두 배씩
# (상한 MAX_BACKOFF) 늘려 가며 읽는다. 움직이는 영역이 화면 절반을 넘으면(영상 재생 등) 늘리지 않음(박힌 자막을 놓치지 않게).
# 판단은 축소본만으로 해 글자 인식 스레드 수와 관계없이 결과가 같다.
CELL = 10
GRID = (THUMB[0] // CELL, THUMB[1] // CELL)
DYN_WIN, DYN_MIN = 5, 3
MAX_BACKOFF = 32.0
DYN_MAX_SHARE = 0.5
# '큰 변화' 기준 (D-116): 움직이는 영역 밖에서 바뀐 칸이 이만큼(576칸의 약 3%) 이상이면 바로 읽음.
# 1280×720 화면의 640×80 알림 창(약 5%)은 큰 변화로 잡힘. 그보다 작은 변화만 있으면 간격을 늘려 감
BIG_CELLS = 17
AUTO_CAP_PER_HOUR = 600


def _diff_pts(a: bytes, b: bytes) -> list:
    return [i for i, (x, y) in enumerate(zip(a, b)) if abs(x - y) > PIX_DIFF]


def _cells(pts) -> set:
    w = THUMB[0]
    return {(p // w) // CELL * GRID[0] + (p % w) // CELL for p in pts}


def _dynamic(hist: list) -> set:
    """최근 비교에서 자주 바뀐 칸 + 이웃 한 칸 (카메라 영역 가장자리까지)."""
    count: dict = {}
    for cells in hist:
        for c in cells:
            count[c] = count.get(c, 0) + 1
    core = {c for c, n in count.items() if n >= DYN_MIN}
    out = set(core)
    for c in core:
        cx, cy = c % GRID[0], c // GRID[0]
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                x, y = cx + dx, cy + dy
                if 0 <= x < GRID[0] and 0 <= y < GRID[1]:
                    out.add(y * GRID[0] + x)
    if len(out) > DYN_MAX_SHARE * GRID[0] * GRID[1]:
        return set()                                       # 화면 대부분이 움직임(영상 재생) — 늘리지 않음
    return out


def _enc_cells(cells) -> str:
    """칸 목록 → 16진 비트열 (이어서 검사 상태용, 화면 내용이 아닌 '바뀐 칸 위치'만)."""
    v = 0
    for c in cells:
        v |= 1 << c
    return format(v, "x")


def _dec_cells(s: str) -> set:
    v = int(s or "0", 16)
    return {i for i in range(GRID[0] * GRID[1]) if v >> i & 1}


def _changed(a: bytes, b: bytes, ignore: set = None) -> bool:
    w = THUMB[0]
    pts = _diff_pts(a, b)
    if ignore:
        pts = [p for p in pts if (p // w) // CELL * GRID[0] + (p % w) // CELL not in ignore]
    if len(pts) < MIN_CHANGED:
        return False
    # 바뀐 점을 이웃끼리 묶어 덩어리로 (8방향, 한 칸 틈은 이어 봄)
    left = set(pts)
    blobs = 0
    while left:
        start = left.pop()
        stack, x0, x1, y0, y1 = [start], start % w, start % w, start // w, start // w
        while stack:
            p = stack.pop()
            px, py = p % w, p // w
            x0, x1, y0, y1 = min(x0, px), max(x1, px), min(y0, py), max(y1, py)
            for dy in (-2, -1, 0, 1, 2):
                for dx in (-2, -1, 0, 1, 2):
                    q = p + dy * w + dx
                    if q in left and abs((q % w) - px) <= 2:
                        left.discard(q)
                        stack.append(q)
        if x1 - x0 + 1 > SMALL_BLOB[0] or y1 - y0 + 1 > SMALL_BLOB[1]:
            return True                                    # 큰 덩어리: 화면 내용이 바뀜
        blobs += 1
        if blobs > MAX_SMALL_BLOBS:
            return True                                    # 작은 덩어리가 여럿: 글자가 바뀜
    return False


def _ocr_or_skip(img, settings):
    """글자 인식이 응답 없으면(D-119 B1) 그 화면만 건너뜀 — 동영상 전체를 '검사 못함'으로 만들지 않음."""
    from .binary import ocr_lines
    try:
        return ocr_lines(img, settings)
    except OcrTimeout:
        return []


def _frame_segments(frame, t, settings, lines=None):
    n = 0
    for line in (lines if lines is not None else _ocr_or_skip(frame.to_image(), settings)):
        if not line.strip():
            continue
        n += 1
        seg = Segment(f"화면 {_ts(t)} ({n}번째 줄)", line, n, "줄", notes=[(0, len(line), FRAME_NOTE)] + list(getattr(line, "fixes", [])))
        seg.zidx = int(round(t * 1000))
        yield seg


def _frame_at(container, at_ms: int, settings):
    """at_ms 시각의 화면 하나만 찾아 읽는다: 그 앞 키프레임으로 건너뛴 뒤 그 화면까지만 푼다 (D-93)."""
    if not container.streams.video:
        return
    vs = container.streams.video[0]
    vs.thread_type = "AUTO"
    target = at_ms / 1000.0
    try:
        container.seek(int(target / vs.time_base) + (vs.start_time or 0), stream=vs, backward=True)
    except Exception:
        container.seek(0)
    for frame in container.decode(vs):
        t = frame.time
        if t is None:
            continue
        ms = int(round(t * 1000))
        if ms < at_ms:
            continue
        if ms == at_ms:
            yield from _frame_segments(frame, t, settings)
        return


def _meta_lines(container):
    seen = set()
    sources = [("", container.metadata)] + [(f"{s.type} 트랙 {s.index + 1} ", s.metadata) for s in container.streams]
    for prefix, md in sources:
        for k, v in (md or {}).items():
            key = k.lower()
            if key in SKIP_META or key.startswith("_statistics") or not str(v).strip():
                continue
            name = META_NAME.get(key, k)
            val = str(v).strip()
            if name == "촬영 위치":
                m = ISO6709.search(val)
                if m:
                    val = f"(GPS 위도·경도) {float(m.group(1)):.4f}, {float(m.group(2)):.4f}"
            if (name, val) in seen:
                continue
            seen.add((name, val))
            # '만든 사람' 칸은 사람 이름이 들어가는 자리이므로 성명 표지를 붙여 이름 규칙이 적용되게 한다(이 칸에만)
            label = f"{name} 성명" if name == "만든 사람" else name
            yield f"{prefix}{name}", f"{label}: {val}"


def _sub_text(sub) -> list[str]:
    """자막 한 개 → 줄 목록. PyAV 18은 AssSubtitle(dialogue), 예전 판은 rects(text·ass)."""
    raw = []
    if hasattr(sub, "dialogue"):
        raw.append(sub.dialogue or b"")
    elif getattr(sub, "type", None) in (b"bitmap", "bitmap"):
        return []
    for r in getattr(sub, "rects", None) or []:
        t = getattr(r, "text", b"") or b""
        if not t and getattr(r, "ass", None):
            t = r.ass
            t = t.split(b",", 8)[-1] if isinstance(t, bytes) else t.split(",", 8)[-1]
        raw.append(t)
    out = []
    for t in raw:
        if isinstance(t, bytes):
            t = t.decode("utf-8", errors="replace")
        t = re.sub(r"\{[^}]*\}", "", t).replace("\\N", "\n").replace("\\n", "\n")
        t = re.sub(r"<[^>]+>", "", t)
        out += [ln.strip() for ln in t.splitlines() if ln.strip()]
    return out


def extract_video(path: str, settings: dict):
    """설정: video_meta·video_subs·video_frames(켬/끔), video_frame_interval(초), video_max_frames(장)."""
    try:
        import av
    except ImportError:
        raise CannotScan("동영상 구성요소(PyAV)가 없음")
    report = settings.get("_video_report")
    do_meta = settings.get("video_meta", True)
    do_subs = settings.get("video_subs", True)
    do_frames = settings.get("video_frames", True) and settings.get("ocr_enabled", True)
    interval = max(0.5, float(settings.get("video_frame_interval", 2)))
    cap_setting = int(settings.get("video_max_frames", 0))      # 0 자동 · -1 제한 없음 · 그 밖은 장 수 (D-116)
    try:
        container = av.open(path)
    except Exception as e:
        raise CannotScan(f"동영상을 열 수 없음 — 손상·암호화되었거나 지원하지 않는 형식 ({type(e).__name__})")
    rid = 0
    ev = 0                                 # 나오는 차례(부가 정보 줄·자막·바뀐 화면) — 나눠 검사해도 같은 번호 (D-94)
    part = settings.get("_video_part")     # (내 번호, 부분 수): 바뀐 화면의 글자 인식만 번갈아 맡음. 부가 정보·자막은 0번이
    mine0 = part is None or part[0] == 0
    at = settings.get("_video_at")        # [검출 값 보기]: 이 시각(밀리초)의 화면 하나만 읽음 (D-93)
    # 큰 파일 안에서 이어서 검사 (D-109): 지난번 '여기까지 끝남' 화면부터. 부가 정보는 이미 검사했으므로 건너뜀
    rck = settings.get("_resume_ck")
    rck = rck if (rck and rck.get("kind") == "video" and part is None) else None
    if rck:
        rid, ev = int(rck["rid"]), int(rck["ev"])
    try:
        if at is not None:
            yield from _frame_at(container, int(at), settings)
            return
        if do_meta and not rck:
            for base, text in _meta_lines(container):
                rid += 1
                ev += 1
                if mine0:
                    seg = Segment(f"부가 정보 '{base}'", text, rid, "항목")
                    seg.order = ev * 10000
                    yield seg
        # 글자 자막 트랙 (그림 자막은 건너뜀)
        subs, tags = [], {}
        all_subs = list(container.streams.subtitles)
        for st in all_subs if do_subs else []:
            lang = (st.metadata or {}).get("language", "")
            tag = f"내장 자막({lang})" if lang and lang != "und" and len(all_subs) > 1 else "내장 자막"
            if st.codec_context.name in ("hdmv_pgs_subtitle", "dvd_subtitle", "dvb_subtitle", "xsub"):
                if report is not None and not rck:
                    report.append(f"{tag}: 그림 자막이라 글자로 읽지 않음")
                continue
            subs.append(st)
            tags[st.index] = tag
        vs = container.streams.video[0] if (do_frames and container.streams.video) else None
        if not subs and vs is None:
            if not do_frames and report is not None and container.streams.video:
                report.append("화면 속 글자는 검사하지 않음 (설정에서 꺼짐)")
            return
        if vs is not None:
            vs.thread_type = "AUTO"
        nxt, last, done, sampled, stopped_at = 0.0, None, 0, 0, None
        adaptive = bool(settings.get("video_adaptive", True)) and part is None
        test_sleep = float(settings.get("_test_frame_sleep") or 0)   # 사용자 설정 아님(밑줄) — 일시 중지 시험이 시간에 기대지 않게
        prev_h, hist, backoff, last_ocr_t, n_dyn_skip = None, [], interval, -1e9, 0
        # '여기까지 끝남' 표시는 글자 자막이 없을 때만 (자막과 화면이 섞여 나오면 다시 시작할 자리를 하나로 정할 수 없음)
        resumable = bool(settings.get("_resumable")) and part is None and not subs and vs is not None
        resume_t = None
        if rck and resumable:
            nxt, done, sampled, resume_t = float(rck["nxt"]), int(rck["done"]), int(rck["sampled"]), float(rck["t"])
            hist = [_dec_cells(x) for x in rck.get("hist") or []]
            backoff, last_ocr_t = float(rck.get("backoff", interval)), float(rck.get("last_ocr_t", -1e9))
            n_dyn_skip = int(rck.get("dyn_skip", 0))
            try:
                container.seek(int(resume_t / vs.time_base) + (vs.start_time or 0), stream=vs, backward=True)
            except Exception:
                container.seek(0)
        elif rck:
            raise CannotScan("이어서 검사할 수 없는 동영상 (자막 트랙이 생김)")  # 보관할 때와 달라짐 — 드묾
        prog = settings.get("_progress")                 # 파일 안 진행 정도 — 화면 위치/전체 길이 (D-91·D-97)
        dur = float(container.duration) / 1_000_000 if container.duration else 0.0
        if cap_setting == -1:
            max_ocr, cap_label = 10 ** 9, "제한 없음"
        elif cap_setting == 0:
            # 자동: 영상 길이에 맞춰 1시간당 600장(최소 600장) — 고정 600장이면 긴 화면 녹화 뒷부분을 못 읽었음
            max_ocr = max(600, -(-int(dur * AUTO_CAP_PER_HOUR) // 3600)) if dur else 600
            cap_label = f"자동 {max_ocr:,}장"
        else:
            max_ocr, cap_label = max(1, cap_setting), f"{cap_setting:,}장"
        vstats = settings.get("_video_stats")
        # 자막과 화면을 한 번에 차례로 읽는다 (큰 파일을 두 번 읽지 않게)
        chk = settings.get("_checkpoint")              # 중지·일시 중지 (글자 없는 화면이 길게 이어져도 바로 듣게, D-92)
        # 영상은 한 번만 풀고, 바뀐 화면의 글자 인식만 여러 개를 동시에 (Tesseract는 별도 프로그램이라 스레드로 함께 돌 수 있음, D-96)
        threads = max(1, int(settings.get("_ocr_threads", 1)))
        pool = None
        if threads > 1 and vs is not None:
            from concurrent.futures import ThreadPoolExecutor
            pool = ThreadPoolExecutor(max_workers=threads)
        pending = deque()                                # (ev, 시각, 글자 인식 작업) — 나온 차례대로 내보냄

        def frame_out(pev, pt, segs, st):
            for seg in segs:
                seg.order = pev * 10000 + seg.record_id
                yield seg
            # 글자 2줄 이상을 읽은 화면 뒤: 근처 줄 문맥이 이 화면만으로 정해지므로 여기서 다시 시작할 수 있음 (D-109)
            if resumable and len(segs) >= 2:
                yield resume_marker(dict(st, kind="video"))

        def flush(keep):
            # 앞에서부터: keep 개를 넘는 것, 그리고 이미 끝난 것은 바로 (차례는 그대로 — '여기까지 끝남'이 늦지 않게, D-109)
            while pending and (len(pending) > keep or pending[0][2].done()):
                pev, pt, fut, st = pending.popleft()
                yield from frame_out(pev, pt, list(_frame_segments(None, pt, settings, fut.result())), st)
        for npk, pkt in enumerate(container.demux(*(subs + ([vs] if vs is not None else [])))):
            if npk % 20 == 0 and pending:
                yield from flush(threads * 2)            # 끝난 글자 인식을 먼저 내보내고 일시 중지 확인
            if chk is not None and npk % 20 == 0 and chk():
                if pool is not None:
                    pool.shutdown(wait=False, cancel_futures=True)
                return
            st = pkt.stream
            if st.type == "subtitle":
                if pkt.pts is None:
                    continue
                t0 = float(pkt.pts * st.time_base)
                yield from flush(0)                      # 자막보다 앞선 화면 글자를 먼저 (나오는 차례 유지)
                for sub in pkt.decode():
                    ev += 1
                    for i, ln in enumerate(_sub_text(sub), 1):
                        rid += 1
                        if mine0:
                            seg = Segment(f"{tags[st.index]} {_ts(t0)} ({i}번째 줄)", ln, rid, "줄")
                            seg.order = ev * 10000 + i
                            yield seg
                continue
            if stopped_at is not None:
                continue                                        # 상한에 닿은 뒤에는 자막만 계속 읽는다
            for frame in pkt.decode():
                t = frame.time
                if resume_t is not None and t is not None:
                    if t < resume_t - 1e-6:
                        continue                                # 다시 시작할 화면 앞 (키프레임부터 풀림)
                    if abs(t - resume_t) <= 1e-6:
                        # 멈춘 화면: 비교용 축소 화면과 근처 줄 문맥·앞 화면 줄만 되살림 (탐지·집계는 이미 함)
                        last = prev_h = _thumb(frame)
                        fsegs = list(_frame_segments(frame, t, settings))
                        for seg in fsegs[-6:]:   # D-182
                            yield context_only(seg)
                        resume_t = None
                        continue
                    resume_t = None                             # 그 화면을 찾지 못함(드묾) — 여기부터 그대로
                if t is None or t < nxt:
                    continue
                nxt = t + interval
                sampled += 1
                if test_sleep:
                    time.sleep(test_sleep)               # 시험 전용: 환경 속도와 상관없이 영상 검사가 일정 시간 걸리게 (D-123)
                if prog is not None:
                    prog(frac=(t / dur) if dur else None,
                         text=f"화면 {_ts(t)}" + (f" / {_ts(dur)}" if dur else "") + f" · 글자 읽은 화면 {done}장")
                h = _thumb(frame)
                if adaptive:
                    if prev_h is not None:
                        hist.append(_cells(_diff_pts(h, prev_h)))
                        del hist[:-DYN_WIN]
                    prev_h = h
                if last is not None:
                    if not adaptive:
                        if not _changed(h, last):
                            continue                            # 앞서 읽은 화면과 거의 같음
                    else:
                        if not _changed(h, last):
                            continue                            # 거의 같음
                        dyn = _dynamic(hist)
                        big = len(_cells(_diff_pts(h, last)) - dyn) >= BIG_CELLS
                        if not big:
                            # 움직이는 영역만, 또는 화면 여기저기 작은 곳만 바뀜(마우스로 가리키기·작은 표시 등)
                            # — 간격을 두 배씩 늘려 가며 읽음 (Slow Start, D-110·D-116)
                            if t - last_ocr_t < backoff - 1e-6:
                                n_dyn_skip += 1
                                continue
                            backoff = min(backoff * 2, MAX_BACKOFF)
                        else:
                            backoff = interval                  # 화면의 큰 부분이 바뀜(새 화면·새 창·슬라이드) — 처음 간격으로
                if done >= max_ocr:
                    stopped_at = t
                    if vstats is not None:
                        vstats["stopped_at"], vstats["cap"] = t, cap_label
                    break
                last = h
                last_ocr_t = t
                done += 1
                n = 0
                # 화면 글자의 레코드 번호는 그 화면 안에서 1부터, zidx = 화면 시각(밀리초) — [검출 값 보기]가 그 화면으로 바로 건너뜀 (D-93)
                ev += 1
                st = {"t": t, "nxt": nxt, "done": done, "sampled": sampled, "ev": ev, "rid": rid,   # 이 화면까지 끝났을 때의 상태
                      "hist": [_enc_cells(x) for x in hist], "backoff": backoff, "last_ocr_t": last_ocr_t,
                      "dyn_skip": n_dyn_skip}
                if part is None or (done - 1) % part[1] == part[0]:
                    if pool is not None:
                        pending.append((ev, t, pool.submit(_ocr_or_skip, frame.to_image(), settings), st))
                        yield from flush(threads * 2)
                    else:
                        yield from frame_out(ev, t, list(_frame_segments(frame, t, settings)), st)
        yield from flush(0)
        if pool is not None:
            pool.shutdown(wait=True)
        if report is not None and vs is not None:
            report.append(f"화면 {sampled}장을 {interval:g}초 간격으로 보고, 바뀐 화면 {done}장의 글자를 읽음")
            if n_dyn_skip:
                report.append(f"카메라처럼 늘 움직이는 곳이나 작은 곳만 바뀐 화면 {n_dyn_skip}장은 간격을 늘려 건너뜀")
            if stopped_at is not None:
                report.append(f"글자 인식 상한({cap_label})에 닿아 {_ts(stopped_at)} 이후 화면은 검사하지 않음")
        elif report is not None and container.streams.video:
            report.append("화면 속 글자는 검사하지 않음 (설정에서 꺼짐)")
    except av.error.FFmpegError as e:
        raise CannotScan(f"동영상을 끝까지 읽지 못함 ({type(e).__name__})")
    finally:
        container.close()
