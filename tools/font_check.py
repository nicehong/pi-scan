"""화면 글꼴 점검 (Windows 에서 실제로 어떤 글꼴로 그려지는지 확인).

    python tools/font_check.py 출력폴더 [덧씌울CSS파일]

브라우저 모드로 PI-Scan 을 띄워 합성 샘플(tests/samples)을 검사하고, Edge(Chromium)의 개발자 도구 기능
(CSS.getPlatformFontsForNode)으로 요소마다 **실제로 쓰인 글꼴 이름**을 뽑고 화면을 캡처한다.
덧씌울 CSS 를 주면 같은 화면을 한 번 더 찍어 고치기 전·후를 비교한다. 실제 개인정보는 쓰지 않는다.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _s in (sys.stdout, sys.stderr):
    if _s is not None and hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")

TARGETS = {   # 점검할 요소: 이름 → (CSS 선택자, 설명)
    "masked_korean": ("#rows .tr .v .vv", "가린 값 (한글 포함 줄)"),
    "file_name_bold600": (".fitem .n", "파일 이름 (굵게 600)"),
    "tab_bold700": (".tabs button[aria-selected=true]", "선택한 탭 (굵게 700)"),
    "grade_bold700": ("#rows .tr .g-sure, #rows .tr .g-likely", "등급 (굵게 700)"),
    "badge_bold700": (".fitem .badge", "배지 (굵게 700, 11px)"),
    "headline": ("#sTitle", "요약 제목"),
    "body_text": (".fitem .s", "보통 글자 (12px)"),
    "rep_badge": ("#rows .rep", "같은 값·다른 파일 배지"),
}


def platform_fonts(page, cdp, selector, want_korean=False):
    """선택자에 맞는 요소(한글이 든 것을 우선) 하나의 실제 글꼴 목록."""
    idx = page.evaluate("""([sel, kor]) => {
        const els = [...document.querySelectorAll(sel)];
        const i = kor ? els.findIndex(e => /[가-힣]/.test(e.textContent)) : 0;
        return els.length ? Math.max(0, i) : -1; }""", [selector, want_korean])
    if idx < 0:
        return None, ""
    page.evaluate("([sel, i]) => document.querySelectorAll(sel)[i].setAttribute('data-fc', '1')", [selector, idx])
    doc = cdp.send("DOM.getDocument", {"depth": -1})
    node = cdp.send("DOM.querySelector", {"nodeId": doc["root"]["nodeId"], "selector": "[data-fc='1']"})["nodeId"]
    fonts = cdp.send("CSS.getPlatformFontsForNode", {"nodeId": node})["fonts"]
    text = page.evaluate("() => { const e = document.querySelector('[data-fc=\"1\"]'); const t = e.textContent.trim(); e.removeAttribute('data-fc'); return t; }")
    return [{"font": f["familyName"], "글자 수": f["glyphCount"]} for f in fonts], text


def main():
    out = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "build/font_check")
    extra_css = open(sys.argv[2], encoding="utf-8").read() if len(sys.argv) > 2 else ""
    os.makedirs(out, exist_ok=True)
    env = dict(os.environ, APPDATA=os.path.join(out, "appdata"))
    srv = subprocess.Popen([sys.executable, os.path.join(ROOT, "app.py"), "--browser", "--port", "8791", "--no-open"],
                           stdout=subprocess.PIPE, text=True, encoding="utf-8", env=env, cwd=ROOT)
    url = None
    t0 = time.time()
    while time.time() - t0 < 30 and url is None:
        line = srv.stdout.readline()
        m = re.search(r"(http://127\.0\.0\.1:\d+/\?t=\S+)", line or "")
        if m:
            url = m.group(1)
    print("주소:", bool(url), flush=True)
    if not url:
        srv.kill()
        raise SystemExit("브라우저 모드 주소를 받지 못했습니다")
    report = {"fonts_dir_has_malgun": [f for f in os.listdir(r"C:\Windows\Fonts") if f.lower().startswith(("malgun", "gulim", "consola", "batang", "dotum"))]
              if os.name == "nt" else []}
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="msedge") if os.name == "nt" else pw.chromium.launch(executable_path=os.environ.get("FONT_CHECK_CHROME") or None)
            for scale in (1, 1.25, 1.5):
                page = browser.new_page(viewport={"width": 1360, "height": 860}, device_scale_factor=scale)
                page.goto(url)
                page.wait_for_timeout(1500)
                page.evaluate("p => addTargets([p])", os.path.join(ROOT, "tests", "samples"))
                page.click("#btnStart")
                print(f"검사 시작 ({scale}x)", flush=True)
                for _ in range(360):          # 화면의 보안 설정(CSP)이 문자열 실행을 막아 wait_for_function 대신 주기적으로 확인
                    if page.evaluate("() => !!(S.summary && S.summary.state === 'done')"):
                        break
                    page.wait_for_timeout(500)
                page.wait_for_timeout(1500)
                # 한글 가린 값이 보이도록 주소 항목만 보기
                page.evaluate("() => { S.sel = 'all'; S.pane = { type: 'address', grade: '', text: '', offset: 0, total: 0 }; renderPane(); }")
                page.wait_for_timeout(1200)
                cdp = page.context.new_cdp_session(page)
                cdp.send("DOM.enable")
                cdp.send("CSS.enable")
                for label, css in (("before", ""), ("after", extra_css)):
                    if label == "after":
                        if not css:
                            break
                        page.add_style_tag(content=css)
                        page.wait_for_timeout(500)
                    key = f"{label}@{scale}x"
                    report[key] = {}
                    for name, (sel, desc) in TARGETS.items():
                        fonts, text = platform_fonts(page, cdp, sel, want_korean=True)
                        report[key][name] = {"설명": desc, "글자": text[:30], "실제 글꼴": fonts}
                    page.screenshot(path=os.path.join(out, f"{key}.png"))
                    # 같은 값 배지가 보이는 묶음 보기의 가린 값 칸을 확대 캡처
                    page.evaluate("() => { S.sel = 'all'; S.pane = { type: 'name', grade: '', text: '', offset: 0, total: 0, group: false }; renderPane(); }")
                    page.wait_for_timeout(1200)
                    cells = page.query_selector_all("#rows .tr .v")[:6]
                    if cells:
                        b0, b1 = cells[0].bounding_box(), cells[-1].bounding_box()
                        page.screenshot(path=os.path.join(out, f"{key}_cells.png"),
                                        clip={"x": b0["x"] - 4, "y": b0["y"] - 4, "width": max(b0["width"], 200) + 8,
                                              "height": b1["y"] + b1["height"] - b0["y"] + 8})
                    report[key]["rep_badge"] = dict(zip(("설명", "글자", "실제 글꼴"), ("같은 값·다른 파일 배지",) + tuple(reversed(platform_fonts(page, cdp, "#rows .rep", want_korean=True)))))
                    page.evaluate("() => { S.sel = 'all'; S.pane = { type: 'address', grade: '', text: '', offset: 0, total: 0 }; renderPane(); }")
                    page.wait_for_timeout(1000)
                page.close()
            browser.close()
    finally:
        srv.kill()
    with open(os.path.join(out, "fonts.json"), "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=1)
    print(json.dumps(report, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
