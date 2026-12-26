/* PI-Scan 화면 동작 (화면 개편판).
   Python과는 pywebview js_api(데스크톱) 또는 로컬 API(개발용 브라우저 모드)로 통신한다. */
"use strict";
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmt = (n) => Number(n || 0).toLocaleString("ko-KR");
const baseName = (p) => String(p).replace(/[\\/]+$/, "").split(/[\\/]/).pop() || p;
const dirName = (p) => { const s = String(p); const i = Math.max(s.lastIndexOf("\\"), s.lastIndexOf("/")); return i > 0 ? s.slice(0, i) : s; };
const GRADE = { sure: ["●", "확실"], likely: ["◐", "가능성 높음"], suspect: ["○", "의심"] };
const gradeCell = (g) => `<span class="g-${g}">${GRADE[g][0]} ${GRADE[g][1]}</span>`;
const secText = (t) => {
  t = Math.round(t || 0);
  if (t < 60) return `${t}초`;
  if (t < 3600) return `${Math.floor(t / 60)}분 ${t % 60}초`;
  return `${Math.floor(t / 3600)}시간 ${Math.floor((t % 3600) / 60)}분`;      // 87분 → 1시간 27분
};
// 파일별 진행 막대 (사용자 요청 2026-12-02, D-97): 막대 + 지금 위치 + '마지막 진행 n초 전'으로 실제로 일하는지 보이게
// 접은 상태(기본)는 한 줄 요약 + 초록·주황·빨강 활동 표시, 펼치면 파일마다 2줄 (D-100, 사용자 결정 2026-12-02)
const PF_LIVE = 20, PF_STUCK = 120;              // 초: 이 안에 진행이 있으면 초록, 넘으면 주황, 2분 넘으면 빨강
const pfState = (f, paused) => f.queued ? "queued" : paused ? "pause" : (typeof f.frac !== "number" && !f.text) ? "wait"
  : f.ago <= PF_LIVE ? "live" : f.ago < PF_STUCK ? "slow" : "stuck";
function renderFileBars(list, paused) {
  const box = $("pFiles"), btn = $("btnPFiles");
  // 줄 순서 고정: 전에 보이던 파일은 그 자리에, 새 파일은 아래에 (파일이 끝날 때마다 줄이 밀려 같은 자리 막대가
  // 다른 파일 것으로 바뀌어 오르내리는 것처럼 보였음, D-114)
  const prev = (S.pfOrder || []).filter((p) => (list || []).some((f) => (f.path || f.name) === p));
  for (const f of list || []) if (!prev.includes(f.path || f.name)) prev.push(f.path || f.name);
  S.pfOrder = prev;
  list = (list || []).slice().sort((a, b) => prev.indexOf(a.path || a.name) - prev.indexOf(b.path || b.name));
  S.pf = { list: list || [], paused };
  if (!list || !list.length) { box.hidden = true; box.innerHTML = ""; btn.hidden = true; return; }
  const open = !!(S.settings && S.settings.progress_files_open);
  box.hidden = false; btn.hidden = false;
  btn.textContent = open ? "파일별 진행 접기 ▴" : `파일별 진행 (${list.length}) ▾`;
  btn.setAttribute("aria-expanded", String(open));
  box.classList.toggle("collapsed", !open);
  const st = list.map((f) => pfState(f, paused));
  if (!open) {
    const stuck = st.filter((x) => x === "stuck").length, slow = st.filter((x) => x === "slow").length;
    const known = list.filter((f) => typeof f.frac === "number");
    const late = known.length ? known.reduce((a, f) => (f.frac < a.frac ? f : a)) : null;
    const dot = stuck ? "stuck" : slow ? "slow" : "";
    const nq = list.filter((f) => f.queued).length, run = list.length - nq;
    const held = list.filter((f) => f.held && !f.queued).length;
    const qtxt = nq ? ` · ${fmt(nq)}개 대기 중(시작 전)` : "";
    const state = paused ? (held < run ? `일시 중지 · ${fmt(held)}개 멈춤, ${fmt(run - held)}개 멈추는 중${qtxt}` : `일시 중지 · 읽던 파일 모두 멈춤${qtxt}`) : stuck ? `<span class="pf-stuck">${stuck}개 ${PF_STUCK / 60}분 넘게 진행 없음 — 펼쳐서 확인해 주세요</span>`
      : slow ? `<span class="pf-warn">${slow}개 잠시 진행 없음</span>` : "모두 진행 중";
    box.innerHTML = `<div class="pf-sum">${paused ? "" : `<span class="pf-live ${dot}" aria-hidden="true"></span>`}${fmt(list.filter((f) => !f.queued).length)}개 검사 중 · ${state}` +
      (late && list.length > 1 ? ` · 가장 늦은 파일: ${esc(late.name)} ${Math.floor(late.frac * 100)}%` : late ? ` · ${esc(late.name)} ${Math.floor(late.frac * 100)}%` : "") + `</div>`;
    return;
  }
  box.innerHTML = list.map((f, i) => {
    const known = typeof f.frac === "number";
    const pct = known ? Math.min(100, Math.floor(f.frac * 100)) : 0;
    const s = st[i];
    if (s === "queued") {
      return `<div class="pf queued" title="${esc(f.name)}"><span class="pf-line"><b class="pf-name">${esc(f.name)}</b>` +
        `<span class="pf-note">대기 중 — 아직 시작 전 (작업자가 비면 시작)</span></span><span class="pf-pct"></span></div>`;
    }
    const live = s === "pause" ? (f.held ? "⏸ 멈춤" : `<span class="pf-warn">⏳ 멈추는 중</span> — 지금 하던 글자 인식이 끝나면 멈춤`)
      : s === "wait" ? "준비 중"
      : s === "live" ? `<span class="pf-live" aria-hidden="true"></span>진행 중`
      : s === "slow" ? `<span class="pf-live slow" aria-hidden="true"></span><span class="pf-warn">마지막 진행 ${secText(f.ago)} 전</span>`
      : `<span class="pf-live stuck" aria-hidden="true"></span><span class="pf-stuck">${secText(f.ago)} 동안 진행 없음 — 작업 관리자에서 tesseract.exe가 '일시 중단됨'인지 확인해 주세요</span>`;
    const tip = f.name + (f.where ? ` › ${f.where}` : "");
    return `<div class="pf" title="${esc(tip)}"><span class="pf-line"><b class="pf-name">${esc(f.name)}</b>` +
      `<span class="pf-note">${live} · ${secText(f.secs)}째${f.text ? ` · ${esc(f.text)}` : ""}</span></span>` +
      `<span class="pf-pct">${known ? pct + "%" : ""}</span>` +
      `<div class="bar${known ? "" : " unk"}" role="progressbar" aria-label="${esc(f.name)} 진행률"${known ? ` aria-valuenow="${pct}" aria-valuemin="0" aria-valuemax="100"` : ""}><i style="${known ? `width:${pct}%` : ""}"></i></div></div>`;
  }).join("");
}
async function togglePFiles() {
  S.settings.progress_files_open = !S.settings.progress_files_open;
  if (S.pf) renderFileBars(S.pf.list, S.pf.paused);
  try { S.settings = await call("save_settings", Object.assign({}, S.settings)); } catch (_) { /* 저장 못 해도 지금 화면은 유지 */ }
}

// ------------------------------------------------------------------ 통신
const TOKEN = new URLSearchParams(location.search).get("t");
async function call(method, ...args) {
  if (window.pywebview && window.pywebview.api) return await window.pywebview.api[method](...args);
  const r = await fetch("/api/" + method, { method: "POST", headers: { "Content-Type": "application/json", "X-Token": TOKEN || "" }, body: JSON.stringify(args) });
  if (!r.ok) throw new Error("응답 오류 " + r.status);
  return await r.json();
}
function toast(msg, ms = 3000) {
  const t = $("toast"); t.textContent = msg; t.classList.remove("act"); t.classList.add("show");
  clearTimeout(toast.t); toast.t = setTimeout(() => t.classList.remove("show"), ms);
}

// 확인 창 대신 되돌리기 (D-201): 방금 한 검토 판단 하나를 되돌리는 단추가 달린 알림
function toastUndo(msg) {
  toast(msg + " ", 9000);
  const b = document.createElement("button");
  b.className = "btn sm"; b.id = "btnUndo"; b.textContent = "되돌리기"; b.onclick = undoReview;
  $("toast").appendChild(b); $("toast").classList.add("act");
}
async function undoReview() {
  toast("되돌리는 중…", 20000);
  let r = await call("undo_review");
  if (r && r.ok && r.pending) r = Object.assign(await call("review_done"), { label: r.label });
  if (!r || r.error) return toast((r && r.error) || "되돌리지 못했습니다", 5000);
  S.summary = r.summary; await refreshFiles(true); renderSummaryBar();
  toast(`되돌렸습니다: ${r.label || ""}`, 4000);
}

const S = {
  info: null, settings: null, view: "start", targets: [], drives: [], scanning: false, paused: false,
  summary: null, files: [], tab: "all", search: "", listPage: 1, sel: "summary",
  pane: { type: "", grade: "", text: "", offset: 0, total: 0, group: true }, poll: null, lastFilesAt: 0, lastDone: -1,
};

// ------------------------------------------------------------------ 테마
function applyTheme(t) {
  if (t === "light" || t === "dark") document.documentElement.setAttribute("data-theme", t);
  else document.documentElement.removeAttribute("data-theme");
  $("themeSel").value = t || "auto";
}
$("themeSel").onchange = async () => {
  S.settings = await call("save_settings", Object.assign({}, S.settings, { theme: $("themeSel").value }));
  applyTheme(S.settings.theme);
};

// ------------------------------------------------------------------ 화면 배치
// 파일 번호 → 파일. 파일마다 목록을 처음부터 찾으면 개수의 제곱만큼 느려짐 (1만 5천 개에서 갱신 한 번 1~2초, D-200)
let fileMap = null, fileMapOf = null;
function fileOf(i) {
  if (fileMapOf !== S.files) { fileMap = new Map(S.files.map((f) => [f.index, f])); fileMapOf = S.files; }
  return fileMap.get(i);
}
function layout(view) {
  if (view === "scan" || view === "start") S.showTargets = false;       // 결과 화면은 검사 대상 칸을 접은 채로 시작 (D-200)
  S.view = view;
  $("startView").hidden = view !== "start";
  $("splitView").hidden = view === "start";
  syncTargetBar();
  $("progressBar").hidden = view !== "scan";
  $("summaryBar").hidden = view !== "result";
}

// 결과 화면의 검사 대상 칸: 결과 줄이 더 보이게 접어 두고 [검사 대상 ▾]로 폄. 파일을 끌어오거나 대상을 넣으면 저절로 펴짐 (D-200)
function syncTargetBar() {
  const on = S.view === "result" && !!S.showTargets;
  $("targetBar").hidden = !on;
  $("btnTargets").setAttribute("aria-expanded", String(on));
  $("btnTargets").textContent = `검사 대상 ${fmt(S.targets.length)}곳 ${on ? "▴" : "▾"}`;
}
// ------------------------------------------------------------------ 초기화
// ------------------------------------------------------------------ 파일 목록 너비 조절 (끌기·화살표·두 번 눌러 기본값)
const LIST_W_DEFAULT = 360, LIST_W_MIN = 260, PANE_MIN = 560;
function clampListW(w) { return Math.round(Math.max(LIST_W_MIN, Math.min(w, window.innerWidth - PANE_MIN, 1200))); }
function setListWidth(w) {
  const v = clampListW(w);
  document.documentElement.style.setProperty("--list-w", v + "px");
  const sp = $("splitter"); if (sp) { sp.setAttribute("aria-valuenow", String(v)); sp.setAttribute("aria-valuemin", String(LIST_W_MIN)); }
  return v;
}
let saveListWT;
function saveListWidth(v) {
  clearTimeout(saveListWT);
  saveListWT = setTimeout(async () => {
    try { S.settings = await call("save_settings", Object.assign({}, S.settings, { list_width: v })); } catch (_) { /* 저장 못 해도 지금 화면은 유지 */ }
  }, 300);
}
(function bindSplitter() {
  const sp = $("splitter"); if (!sp) return;
  const list = document.querySelector(".filelist");
  sp.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    e.preventDefault(); sp.setPointerCapture(e.pointerId);
    const left = list.getBoundingClientRect().left;
    sp.classList.add("drag"); document.body.classList.add("resizing");
    let last = null;
    const move = (ev) => { last = setListWidth(ev.clientX - left); };
    const up = () => {
      sp.removeEventListener("pointermove", move); sp.removeEventListener("pointerup", up); sp.removeEventListener("pointercancel", up);
      sp.classList.remove("drag"); document.body.classList.remove("resizing");
      if (last) saveListWidth(last);
    };
    sp.addEventListener("pointermove", move); sp.addEventListener("pointerup", up); sp.addEventListener("pointercancel", up);
  });
  sp.addEventListener("dblclick", () => saveListWidth(setListWidth(LIST_W_DEFAULT)));
  sp.addEventListener("keydown", (e) => {
    const cur = list.getBoundingClientRect().width, step = e.shiftKey ? 60 : 20;
    let v = null;
    if (e.key === "ArrowLeft") v = cur - step; else if (e.key === "ArrowRight") v = cur + step; else if (e.key === "Home") v = LIST_W_DEFAULT;
    if (v === null) return;
    e.preventDefault(); saveListWidth(setListWidth(v));
  });
  window.addEventListener("resize", () => { if (S.settings) setListWidth(S.settings.list_width || LIST_W_DEFAULT); });
})();

async function init() {
  const info = S.info = await call("init");
  S.settings = info.settings;
  applyTheme(S.settings.theme);
  setListWidth(S.settings.list_width || LIST_W_DEFAULT);
  S.settings.include_subfolders = true;          // 프로그램을 켤 때마다 하위 폴더 검사 체크
  document.querySelectorAll(".optSub").forEach((c) => (c.checked = true));
  $("verText").textContent = `${info.app} ${info.version} · 법령 기준일 ${info.law_base_date}` + (info.mode === "browser" ? " · 개발용 브라우저 모드" : "");
  const auto = Math.max(1, Math.min(8, info.cpu - 1));
  $("setWorkers").innerHTML = `<option value="auto">자동 (작업자 ${auto}개)</option>` +
    [1, 2, 4, 8].map((n) => `<option value="${n}">작업자 ${n}개${n === 1 ? " (PC 부담 최소)" : ""}</option>`).join("");
  document.querySelectorAll(".lockhow").forEach((e) => { e.textContent = info.data_locked
    ? "지금 로그인한 Windows 계정으로 잠가, 다른 계정이나 다른 PC에서는 열 수 없습니다. 다만 같은 계정으로 돌아가는 악성 프로그램까지 막지는 못합니다."
    : "이 PC에서는 계정으로 잠그지 못해 파일 권한으로만 지킵니다."; });
  $("ocrNote").textContent = info.ocr_ready ? "글자 인식 프로그램 준비됨" : "글자 인식 프로그램을 찾지 못했습니다. 이미지 파일은 '검사 못함'으로 표시됩니다. 다시 설치해 주세요.";
  renderHelp();
  initUpdHelp().catch(() => {});
  renderSetSummary();
  S.drivesLoading = true;
  renderTargets();
  renderLastBox(info.last_result);
  layout("start");
  setTimeout(updateOnStart, 1500);              // 새 버전 알림은 화면이 뜬 뒤 뒤에서 (D-99)
  const boot = $("boot"); boot.classList.add("done"); setTimeout(() => boot.remove(), 300);
  // 드라이브 목록은 화면을 연 뒤 뒤에서 — 대답 없는 드라이브 때문에 시작 화면이 '준비 중'에서 멈추던 문제 (D-169)
  if (!window.pywebview) setInterval(() => { call("ping").catch(() => {}); }, 30000);   // 브라우저 화면: 열려 있음 알림 (D-172)
  call("list_drives").then((d) => { S.drives = d || []; }, () => { S.drives = []; })
    .finally(() => { S.drivesLoading = false; renderTargets(); });
}

// ------------------------------------------------------------------ 새 버전 알림 (D-99, 사용자 결정 2026-12-02)
// 받기만 하고 보내는 정보 없음, 설치는 사람이 직접. 처음 실행 때 사용 여부를 묻고, 켜면 켤 때 하루 한 번 확인.
const fmtDate = (t) => new Date(t * 1000).toLocaleString("ko-KR", { year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
function updBar(html, crit) { const b = $("updBar"); b.innerHTML = html; b.classList.toggle("crit", !!crit); b.hidden = !html; }
async function setUpdPref(on) {
  await call("set_update_pref", on);
  S.settings.update_check = !!on;                // 설정 저장 때 되돌아가지 않게 화면 쪽 값도 맞춤
  $("updPref").checked = !!on;
}
async function updateOnStart() {
  try {
    if (S.settings.update_check === null || S.settings.update_check === undefined) {
      updBar(`<span><b>새 버전 알림을 받을까요?</b> 켜면 프로그램을 켤 때 하루 한 번 GitHub에서 버전 번호와 바뀐 점만 받아 옵니다. 검사 내용·PC 정보는 보내지 않고, 설치는 직접 합니다.</span>
        <span class="grow"></span><button class="btn primary sm" id="updYes">알림 받기</button><button class="btn sm" id="updNo">받지 않기</button>`);
      $("updYes").onclick = async () => { await setUpdPref(true); updBar(""); showUpdate(await call("check_update", true), false); };
      $("updNo").onclick = async () => { await setUpdPref(false); updBar(""); toast("새 버전 알림을 끕니다. 도움말 › 버전·새 버전 알림에서 다시 켤 수 있습니다", 5000); };
      return;
    }
    if (S.settings.update_check) showUpdate(await call("check_update", false), false);
  } catch (_) { /* 알림은 부가 기능 — 실패해도 조용히 */ }
}
function showUpdate(r, manual) {
  renderUpdHelp(r);
  if (!r || r.status !== "new" || (!manual && r.skipped)) return;
  const notes = (r.notes || []).length ? `<ul>${r.notes.map((n) => `<li>${esc(n)}</li>`).join("")}</ul>` : "";
  updBar(`<span><b>${r.critical ? "중요 수정 — " : ""}새 버전 ${esc(r.version)}이 나왔습니다</b> (지금 ${esc(r.current)}${r.date ? ` · ${esc(r.date)} 공개` : ""})${notes}</span>
    <span class="grow"></span><button class="btn primary sm" id="updOpen">내려받기 페이지 열기</button>
    <button class="btn sm" id="updSkip">이 버전 건너뛰기</button><button class="btn sm" id="updClose" aria-label="알림 닫기">닫기</button>`, r.critical);
  $("updOpen").onclick = () => call("open_release_page", r.page);
  $("updSkip").onclick = async () => { await call("skip_update", r.version); S.settings.update_skip = r.version; updBar(""); toast(`${r.version} 알림을 더는 보이지 않습니다. 도움말에서 직접 확인할 수 있습니다`, 5000); };
  $("updClose").onclick = () => updBar("");
}
function renderUpdHelp(r) {
  if (!S.info) return;
  $("updCur").textContent = S.info.version;
  $("updPref").checked = S.settings.update_check === true;
  if (r && r.checked_at) {
    $("updLast").textContent = `마지막 확인 ${fmtDate(r.checked_at)} — ` + (r.status === "new" ? `새 버전 ${r.version} 있음` : r.status === "latest" ? "최신 버전입니다" : "확인할 수 없음");
  } else if (!r) $("updLast").textContent = "아직 확인하지 않음";
}
async function initUpdHelp() {
  const st = await call("update_status");
  renderUpdHelp(st.last || null);
  $("updPref").onchange = () => setUpdPref($("updPref").checked);
  $("btnUpdNow").onclick = async () => {
    $("updMsg").textContent = "확인 중…";
    const r = await call("check_update", true);
    $("updMsg").innerHTML = r.status === "new" ? `새 버전 <b>${esc(r.version)}</b>이 있습니다. 위쪽 알림에서 내려받기 페이지를 열 수 있습니다.`
      : r.status === "latest" ? `최신 버전입니다 (${esc(r.version)}).` : esc(r.message || "확인할 수 없음");
    showUpdate(r, true);
  };
  $("btnUpdVerify").onclick = async () => {
    $("updMsg").textContent = "설치 파일을 고르세요…";
    const r = await call("verify_installer");
    if (!r || r.cancelled) { $("updMsg").textContent = ""; return; }
    if (r.error) { $("updMsg").textContent = r.error; return; }
    $("updMsg").innerHTML = r.ok
      ? `<span class="good">일치</span> — ${esc(r.name)} 는 최신 릴리스에 적힌 값과 같습니다. (내려받다 깨지지 않았음을 확인한 것이며, 같은 곳에서 받은 값끼리의 비교라 배포 계정이 뚫린 경우까지 막지는 못합니다.)`
      : `<span class="bad">확인 안 됨</span> — ${esc(r.name || "")}: ${esc(r.reason || "")}`;
  };
}

// 설정 › 파일 형식 (D-48)
const FAST_OFF = ["image", "video", "subtitle"];   // 압축은 켜 둠 — 안의 문서만 검사(안의 이미지 등은 이 설정에 따라 건너뜀)
function renderFileTypes(on) {
  const defs = (S.info && S.info.file_groups) || [];
  const set = on ? new Set(on) : new Set(defs.map((g) => g.id));
  $("ftList").innerHTML = defs.map((g) => `<label class="check ft"><input type="checkbox" data-ft="${g.id}" ${set.has(g.id) ? "checked" : ""}>
      <span><b>${esc(g.name)}</b> <span class="muted small">${esc(g.exts.join(" "))}</span>${g.note ? `<br><span class="small ${g.id === "image" ? "warn-t" : "muted"}">${esc(g.note)}</span>` : ""}</span></label>
      ${g.id === "video" ? videoOptsHtml() : g.id === "image" ? imageOptsHtml() : ""}`).join("");
  const ib = document.querySelector('#ftList [data-ft="image"]');
  if (ib) { const si = () => { $("imgMeta").disabled = !ib.checked; }; ib.addEventListener("change", si); si(); }
  const vb = document.querySelector('#ftList [data-ft="video"]');
  const sync = () => { document.querySelectorAll("#vidOpts input, #vidOpts select").forEach((x) => (x.disabled = !vb.checked)); syncFrames(); };
  const syncFrames = () => { const on = vb.checked && $("vidFrames").checked; $("vidInterval").disabled = $("vidMaxMode").disabled = $("vidAdaptive").disabled = !on; $("vidMax").disabled = !on || $("vidMaxMode").value !== "n"; };
  if ($("vidMaxMode")) $("vidMaxMode").onchange = () => syncFrames();
  if (vb) { vb.onchange = sync; $("vidFrames").onchange = syncFrames; sync(); }
}
// 사진 세부 설정 (D-53)
function imageOptsHtml() {
  const s = S.settings || {};
  return `<div class="vidopts" id="imgOpts">
    <label class="check"><input type="checkbox" id="imgMeta" ${s.image_meta !== false ? "checked" : ""}> 부가 정보 <span class="muted small">촬영 위치(GPS)·만든 사람·설명 — 빠름</span></label>
    <p class="muted small">이미지 속 글자 인식은 'CSV·글자 인식' 탭의 '이미지·스캔 PDF 속 글자 읽기'를 따릅니다.</p>
  </div>`;
}
// 동영상 세부 설정 (D-51)
function videoOptsHtml() {
  const s = S.settings || {}, iv = s.video_frame_interval || 2;
  return `<div class="vidopts" id="vidOpts">
    <label class="check"><input type="checkbox" id="vidMeta" ${s.video_meta !== false ? "checked" : ""}> 부가 정보 <span class="muted small">제목·만든 사람·설명·촬영 위치(GPS) — 빠름</span></label>
    <label class="check"><input type="checkbox" id="vidSubs" ${s.video_subs !== false ? "checked" : ""}> 내장 자막 <span class="muted small">영상 파일 안에 든 글자 자막 — 빠름</span></label>
    <label class="check"><input type="checkbox" id="vidFrames" ${s.video_frames !== false ? "checked" : ""}> 화면 속 글자 <span class="small warn-t">글자 인식 — 느림 (1시간 영상 약 3~10분)</span></label>
    <div class="row wrap vidframe">
      <label for="vidInterval" class="small">화면 뽑는 간격</label>
      <select id="vidInterval">${[1, 2, 3, 5, 10, 30].map((n) => `<option value="${n}" ${+iv === n ? "selected" : ""}>${n}초마다${n === 2 ? " (기본)" : n === 1 ? " (가장 꼼꼼, 가장 느림)" : n >= 10 ? " (빠름, 짧게 나온 화면은 놓칠 수 있음)" : ""}</option>`).join("")}</select>
      <label for="vidMaxMode" class="small">영상 1개당 글자 인식 상한</label>
      <select id="vidMaxMode"><option value="0" ${!s.video_max_frames ? "selected" : ""}>자동 (영상 1시간당 600장, 최소 600장)</option>
        <option value="-1" ${s.video_max_frames === -1 ? "selected" : ""}>제한 없음 (끝까지, 오래 걸릴 수 있음)</option>
        <option value="n" ${s.video_max_frames > 0 ? "selected" : ""}>직접 정하기</option></select>
      <span class="inl"><input id="vidMax" type="number" min="10" max="100000" value="${s.video_max_frames > 0 ? s.video_max_frames : 600}"> 장</span>
    </div>
    <label class="check"><input type="checkbox" id="vidAdaptive" ${s.video_adaptive !== false ? "checked" : ""}> 같은 장면은 빨리 넘기기 <span class="muted small">화면의 큰 부분이 바뀌면 바로 읽고, 카메라처럼 늘 움직이는 곳이나 화면 여기저기 작은 곳만 바뀌면 간격을 늘려 읽음(2→4→…→32초). 계속 보이던 같은 값은 처음 위치만 남김 — 화면 녹화가 크게 빨라짐. 작은 곳에 잠깐(32초 미만) 나온 글자는 놓칠 수 있음</span></label>
    <p class="muted small">앞 화면과 거의 같은 화면은 건너뛰고 바뀐 화면만 읽습니다. '이미지·스캔 PDF 속 글자 읽기'(CSV·글자 인식 탭)를 끄면 화면 속 글자도 읽지 않습니다.</p>
  </div>`;
}
function readFileTypes() {
  const boxes = [...document.querySelectorAll("#ftList [data-ft]")];
  const on = boxes.filter((b) => b.checked).map((b) => b.dataset.ft);
  return on.length === boxes.length ? null : on;          // 전부 켜면 null(앞으로 새 형식이 생겨도 검사)
}
$("ftAll").onclick = () => document.querySelectorAll("#ftList [data-ft]").forEach((b) => (b.checked = true));
$("ftFast").onclick = () => document.querySelectorAll("#ftList [data-ft]").forEach((b) => (b.checked = !FAST_OFF.includes(b.dataset.ft)));
function renderSetSummary() {
  const s = S.settings, n = s.enabled_types.length;
  const grade = { suspect: "의심까지", likely: "가능성 높음까지", sure: "확실만" }[s.min_grade];
  const total = ((S.info && S.info.file_groups) || []).length;
  const ft = s.file_groups ? ` · 파일 형식 ${s.file_groups.length}/${total}종` : "";
  $("setSummary").textContent = `검사 항목 ${n}종 · 결과 등급 ${grade} · 이미지 글자 읽기 ${s.ocr_enabled ? "켬" : "끔"}${ft}`;
}

// ------------------------------------------------------------------ 검사 대상 모으기
const normPath = (p) => (S.info && S.info.os === "Windows" ? p.toLowerCase() : p);
async function addTargets(paths) {
  if (S.scanning) return toast("검사 중에는 대상을 바꿀 수 없습니다. 끝나거나 중지한 뒤 추가하세요");
  const list = (paths || []).filter(Boolean);
  if (!list.length) return;
  const desc = await call("describe_paths", list);
  let added = 0, missing = 0;
  for (const d of desc) {
    if (d.kind === "없음") { missing++; continue; }
    if (S.targets.some((t) => normPath(t.path) === normPath(d.path))) continue;
    S.targets.push(d); added++;
  }
  if (S.view === "result") S.showTargets = true;
  S.justAdded = new Set(desc.filter((d) => d.kind !== "없음").map((d) => normPath(d.path)));
  renderTargets();
  setTimeout(() => { S.justAdded = null; document.querySelectorAll(".flash").forEach((x) => x.classList.remove("flash")); }, 1800);
  if (missing) toast(`찾을 수 없는 경로 ${missing}곳은 넣지 않았습니다`);
  else if (added && S.view === "result") {
    // 결과 화면: 바로 검사하지 않고 [다시 검사]를 강조 (사용자 결정 2026-12-02, D-102)
    toast(`${added}곳을 추가했습니다 — [다시 검사]를 누르면 함께 검사합니다 (바뀌지 않은 파일은 지난 결과를 다시 씀)`, 5000);
    const rb = $("btnRescan"); rb.classList.remove("pulse"); void rb.offsetWidth; rb.classList.add("pulse");
  } else if (added) toast(`검사 대상 ${added}곳을 추가했습니다`, 1800);
}
function removeTarget(path) { S.targets = S.targets.filter((t) => t.path !== path); renderTargets(); }
function toggleDrive(path) {
  if (S.targets.some((t) => normPath(t.path) === normPath(path))) removeTarget(path);
  else addTargets([path]);
}
function renderTargets() {
  const has = (p) => S.targets.some((t) => normPath(t.path) === normPath(p));
  $("drives").innerHTML = S.drives.length ? S.drives.map((d) => `<button class="drive" data-drive="${esc(d.path)}" aria-pressed="${has(d.path)}" ${d.ready ? "" : "disabled"}>
      <strong>${esc(d.name)} ${esc(d.label || "")}</strong>
      <span>${esc(d.kind)}${d.system ? " · 시스템 폴더 자동 제외" : ""}${d.ready || d.kind === "응답 없음" ? "" : " · 준비 안 됨"}</span>
      ${d.size ? `<span>${esc(d.size)}</span>` : ""}</button>`).join("")
    : `<p class="muted">${S.drivesLoading ? "드라이브 목록을 불러오는 중…" : "드라이브 목록을 불러오지 못했습니다."}</p>`;
  $("tgtCount").textContent = `${S.targets.length}곳`;
  const fl = (p) => (S.justAdded && S.justAdded.has(normPath(p)) ? ' class="flash"' : "");
  $("targetList").innerHTML = S.targets.length ? S.targets.map((t) => `<li${fl(t.path)}>
      <span class="badge b-summary kind">${esc(t.kind)}</span><span class="p" title="${esc(t.path)}">${esc(t.path)}</span>
      <button class="icon-btn" data-remove="${esc(t.path)}" aria-label="${esc(t.path)} 대상에서 빼기">✕</button></li>`).join("")
    : `<li class="empty">아직 고른 대상이 없습니다. 위에 끌어다 놓거나 파일·폴더·드라이브를 고르세요.</li>`;
  $("btnStart").disabled = !S.targets.length;
  $("targetChips").innerHTML = S.targets.map((t) => `<span class="tchip${S.justAdded && S.justAdded.has(normPath(t.path)) ? " flash" : ""}" title="${esc(t.path)}"><span>${esc(t.path)}</span>
      <button data-remove="${esc(t.path)}" aria-label="${esc(t.path)} 대상에서 빼기">✕</button></span>`).join("");
  $("btnRescan").disabled = !S.targets.length;
  syncTargetBar();
  $("driveMenu").innerHTML = S.drives.map((d) => `<button role="menuitemcheckbox" aria-checked="${has(d.path)}" data-drive="${esc(d.path)}" ${d.ready ? "" : "disabled"}>
      <span>${has(d.path) ? "☑" : "☐"}</span> ${esc(d.name)} ${esc(d.label || d.kind)}</button>`).join("");
}
document.addEventListener("click", (e) => {
  const rm = e.target.closest("[data-remove]"); if (rm) { e.stopPropagation(); removeTarget(rm.dataset.remove); return; }
  const dv = e.target.closest("[data-drive]"); if (dv) { toggleDrive(dv.dataset.drive); return; }
  const ad = e.target.closest("[data-add]");
  if (ad) {
    (async () => {
      const r = await call(ad.dataset.add === "files" ? "pick_files" : "pick_folder");
      if (r && r.error) return toast(r.error, 4500);
      addTargets(r);
    })();
  }
});
$("btnClearTargets").onclick = () => { S.targets = []; renderTargets(); };
$("btnSetQuick").onclick = () => openSettings("types");
document.querySelectorAll(".optSub").forEach((c) => (c.onchange = () => {
  document.querySelectorAll(".optSub").forEach((o) => (o.checked = c.checked));
  S.settings.include_subfolders = c.checked;
}));
function toggleMenu(btn, menu, open) {
  const m = $(menu), willOpen = open ?? m.hidden;
  document.querySelectorAll(".menu").forEach((x) => (x.hidden = true));
  document.querySelectorAll("[aria-haspopup]").forEach((b) => b.setAttribute("aria-expanded", "false"));
  m.hidden = !willOpen; $(btn).setAttribute("aria-expanded", String(willOpen));
  if (willOpen) { const f = m.querySelector("button:not([disabled])"); if (f) f.focus(); }
}
$("btnDriveMenu").onclick = (e) => { e.stopPropagation(); toggleMenu("btnDriveMenu", "driveMenu"); };
$("btnSave").onclick = (e) => { e.stopPropagation(); toggleMenu("btnSave", "menuSave"); };
document.addEventListener("click", (e) => { if (!e.target.closest(".menu-wrap")) document.querySelectorAll(".menu").forEach((m) => (m.hidden = true)); });

// ------------------------------------------------------------------ 끌어놓기 (창 어디에나)
// 안내('놓으면 검사 대상에 추가됩니다')가 사라지지 않고 화면을 가리던 문제 (사용자 제보 2026-12-02, D-101):
// 전에는 dragenter로 띄우고 dragleave 개수가 맞거나 drop이 와야만 숨겨, 끌기 취소(Esc)·창 밖에서 놓기·화면 안 글자 끌기 때 남았음.
// → 파일을 끌 때만 띄우고, 끄는 동안 계속 오는 dragover가 0.4초 끊기면 숨김. dragend·drop·Esc·창 전환으로도 숨김(안내는 클릭을 막지 않음 — pointer-events: none).
let lastNativeDrop = 0, dragTimer = 0;
const isFileDrag = (e) => !!(e.dataTransfer && Array.from(e.dataTransfer.types || []).includes("Files"));
function hideDropOverlay() {
  clearTimeout(dragTimer); $("dropOverlay").hidden = true;
  document.body.classList.remove("filedrag");
  $("dropSlotHint").textContent = "⤓ 여기로 끌어 놓기";
}
// 끄는 동안: 가운데 안내 상자 대신 놓는 곳(결과 화면 검사 대상 칸·시작 화면 점선 상자)만 강조, 나머지는 흐리게 (D-102).
// 검사 중에는 대상 칸이 없으므로 가운데에 '검사 중에는 추가할 수 없습니다'.
function showDropOverlay() {
  $("dropOverlay").hidden = false;
  $("dropBusy").hidden = !S.scanning;
  if (!S.scanning) { if (S.view === "result" && !S.showTargets) { S.showTargets = true; syncTargetBar(); } document.body.classList.add("filedrag"); $("dropSlotHint").textContent = "놓으면 검사 대상에 추가됩니다"; }
  armDropOverlay();
}
function armDropOverlay() { clearTimeout(dragTimer); dragTimer = setTimeout(hideDropOverlay, 400); }
document.addEventListener("dragenter", (e) => {
  if (!isFileDrag(e)) return;
  e.preventDefault();
  showDropOverlay();
});
document.addEventListener("dragover", (e) => { if (!isFileDrag(e)) return; e.preventDefault(); if (!$("dropOverlay").hidden) armDropOverlay(); });
document.addEventListener("dragleave", (e) => { if (!e.relatedTarget) armDropOverlay(); });   // 창 밖으로 나감
document.addEventListener("dragend", hideDropOverlay);
window.addEventListener("blur", hideDropOverlay);
// 실제 창(WebView2)에서 끌기를 창 밖에서 끝내면 끝났다는 신호가 오지 않아 강조가 남던 문제 (사용자 제보 2026-12-02, D-106):
// 끄는 동안에는 마우스 이동·누르기 신호가 오지 않으므로, 이 신호가 오면 끌기는 이미 끝난 것 → 바로 지움. 창 활성화·화면 숨김 때도.
const dropStale = () => { if (!$("dropOverlay").hidden) hideDropOverlay(); };
["mousemove", "mousedown", "pointerdown", "wheel", "keydown"].forEach((ev) => document.addEventListener(ev, dropStale, { passive: true }));
window.addEventListener("focus", dropStale);
document.addEventListener("visibilitychange", dropStale);
document.addEventListener("keydown", (e) => { if (e.key === "Escape") hideDropOverlay(); });
document.addEventListener("drop", (e) => {
  e.preventDefault(); hideDropOverlay();
  if (!isFileDrag(e)) return;
  if (S.scanning) return toast("검사 중에는 대상을 추가할 수 없습니다");
  setTimeout(() => {
    if (Date.now() - lastNativeDrop < 3000) return;
    toast(S.info && S.info.mode === "desktop" ? "끌어다 놓은 항목의 위치를 받지 못했습니다. [＋ 파일]·[＋ 폴더]를 이용해 주세요"
      : "개발용 브라우저 모드에서는 끌어놓기 대신 [＋ 파일]·[＋ 폴더]를 써 주세요", 4500);
  }, 1500);
});

// ------------------------------------------------------------------ 검사 시작·진행
async function startScan() {
  if (!S.targets.length) return toast("검사할 대상을 먼저 골라 주세요");
  const opts = Object.assign({}, S.settings, { include_subfolders: document.querySelector(".optSub").checked });
  const r = await call("start_scan", S.targets.map((t) => t.path), opts);
  if (r && r.error) return toast(r.error, 4500);
  beginScanUi();
}
function beginScanUi() {
  S.scanNo = (S.scanNo || 0) + 1;
  if (!$("actScrim").hidden) { actPending = null; closeScrim("actScrim"); toast("새 검사를 시작해 조치 확인 창을 닫았습니다", 4000); }     // 옛 결과의 확인 창을 남기지 않음 (D-204)
  S.ocrModalDone = false; S.ocrLineHiddenAt = 0; $("ocrLine").hidden = true;   // 글자 인식 응답 없음 알림은 검사마다 새로 (D-121)
  S.rv = null;
  S.scanning = true; S.paused = false; S.stopping = false; S.summary = null; S.files = []; S.sel = "summary"; S.tab = "all"; S.search = "";
  S.lastDone = -1; $("fileSearch").value = ""; S.picked.clear();
  layout("scan");
  setPausedUi(false);
  $("pTitle").textContent = "검사할 파일을 찾는 중…"; $("pTime").textContent = ""; $("pNote").textContent = ""; renderFileBars([]);
  $("pBar").classList.add("ind");
  renderFileList(); renderPane();
  if (!window.pywebview) { clearInterval(S.poll); S.poll = setInterval(pollEvents, 250); }
}
// ------------------------------------------------------------------ 지난 결과 (D-59)
function fmtWhen(t) {
  const d = new Date(t * 1000), p = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}
function renderLastBox(lr) {
  const box = $("lastBox");
  $("btnOpenLast").hidden = !!(lr && lr.locked);
  if (lr && lr.locked) {                 // 다른 PC·다른 Windows 계정에서 보관한 것 (D-240)
    $("lastText").innerHTML = lr.no_lock
      ? `<strong>지난 검사 결과를 열 수 없습니다</strong> <span class="muted">이번 실행에서는 Windows 계정 잠금을 쓸 수 없습니다. 보관한 결과와 답은 그대로 두었으니, Windows에 로그인한 상태에서 PI-Scan을 다시 켜면 열립니다. 이번에 검사한 결과와 답은 보관하지 않습니다.</span>`
      : `<strong>지난 검사 결과를 열 수 없습니다</strong> <span class="muted">다른 PC나 다른 Windows 계정에서 보관했거나, 계정 암호를 초기화했거나, 보관 파일이 깨진 경우입니다. 다시 검사하면 새로 보관합니다.${lr.lost_rules
      ? ` 전에 답한 오탐·맞음·예외 ${fmt(lr.lost_rules)}개도 적용되지 않으니 필요하면 다시 정하세요(설정 › 예외·오탐).` : ""}</span>`;
    $("btnResumeLast").hidden = $("btnRestartLast").hidden = true;
    box.classList.remove("unfinished"); box.hidden = false;
    return;
  }
  if (!lr || !lr.exists) { box.hidden = true; return; }
  const where = (lr.targets || []).slice(0, 2).map(baseName).join(", ") + ((lr.targets || []).length > 2 ? ` 외 ${lr.targets.length - 2}곳` : "");
  // 끝나지 않은 검사(중지·닫기·강제 종료·PC 꺼짐)는 [이어서 검사] (사용자 결정 2026-12-02, D-108)
  const unfinished = lr.state && lr.state !== "done";
  const how = lr.state === "paused" ? "일시 중지한 채 꺼짐" : lr.state === "cancelled" ? "중지함" : "검사 중에 꺼짐";
  $("lastText").innerHTML = unfinished
    ? `<strong>지난 검사가 끝나지 않았습니다</strong> <span class="muted">${esc(fmtWhen(lr.saved_at))} · ${esc(where)} · ${esc(how)} · 파일 ${fmt(lr.files_total)}개까지 검사함(개인정보 ${fmt(lr.files_found)}개)${lr.partials ? ` · 읽다 멈춘 큰 파일 ${fmt(lr.partials)}개는 멈춘 자리부터` : ""}</span>`
    : `<strong>지난 검사 결과</strong> <span class="muted">${esc(fmtWhen(lr.saved_at))} · ${esc(where)} · 파일 ${fmt(lr.files_total)}개 중 개인정보 ${fmt(lr.files_found)}개</span>`;
  $("btnResumeLast").hidden = $("btnRestartLast").hidden = !unfinished;
  $("btnOpenLast").textContent = unfinished ? "결과만 보기" : "지난 결과 열기";
  box.classList.toggle("unfinished", !!unfinished);
  box.hidden = false;
}
$("btnOpenLast").onclick = async () => {
  const r = await call("open_last_result");
  if (r && r.error) return toast(r.error, 4500);
  S.scanning = false; S.paused = false; S.summary = r.summary; S.sel = "summary"; S.tab = "all"; S.search = "";
  $("fileSearch").value = ""; S.picked.clear();
  S.targets = [];
  await addTargets(r.summary.targets || []);
  await refreshFiles(true);
  layout("result");
  renderSummaryBar();
  renderPane();
};
async function resumeLast(fresh) {
  const r = await call("resume_last", fresh);
  if (r && r.error) return toast(r.error, 5000);
  S.targets = [];
  await addTargets(r.targets || []);
  document.querySelectorAll(".optSub").forEach((c) => (c.checked = r.include_subfolders !== false));
  beginScanUi();
  if (r.missing) toast(`지난 검사 대상 중 ${r.missing}곳은 찾을 수 없어 빼고 검사합니다`, 5000);
  else if (!fresh) toast("끝난 파일은 건너뛰고 나머지 파일을 검사합니다", 3500);
}
$("btnResumeLast").onclick = () => resumeLast(false);
$("btnRestartLast").onclick = () => resumeLast(true);
$("btnForgetLast").onclick = async () => {
  await call("forget_last_result");
  renderLastBox(null);
  toast("보관해 둔 지난 결과를 지웠습니다", 2500);
};
// 개발용 브라우저 화면에서는 창 닫기를 막을 수 없어 브라우저 기본 확인 창을 띄운다 (데스크톱 창은 Python이 확인)
window.addEventListener("beforeunload", (e) => {
  if (!window.pywebview && (S.scanning || S.encBusy)) { e.preventDefault(); e.returnValue = ""; }
});
async function pollEvents() {
  try { for (const [name, payload] of await call("poll_events")) App[name](payload); } catch (_) { /* 다음 주기에 다시 */ }
}
$("btnTargets").onclick = () => { S.showTargets = !S.showTargets; syncTargetBar(); };
$("btnStart").onclick = startScan;
$("btnRescan").onclick = () => { $("btnRescan").classList.remove("pulse"); startScan(); };
// 일시 중지·중지 알림 상자 (사용자 결정 2026-12-02, D-105). settling = 아직 읽던 자리에서 멈추지 않은 파일 수(엔진이 알려 줌, D-104)
function renderNotice(settling) {
  const n = $("pNotice");
  if (S.stopping) {
    n.className = "pnotice stop"; n.hidden = false;
    n.innerHTML = `<b>■ 중지하는 중</b><span>검사 중인 파일을 끊고 멈추는 중입니다. 끝까지 읽지 못한 파일은 결과에 넣지 않습니다.</span>`;
  } else if (S.paused) {
    n.className = "pnotice"; n.hidden = false;
    n.innerHTML = settling > 0
      ? `<b>⏳ 멈추는 중</b><span>읽던 파일 ${fmt(settling)}개가 지금 자리에서 멈추는 중입니다 — 보통 수 초 걸리며, 사진 한 장이나 스캔한 쪽 하나처럼 글자 인식 한 번이 오래 걸리면 그 인식이 끝난 뒤 멈춥니다. 파일마다 상태는 [파일별 진행]에서 볼 수 있습니다.</span>`
      : `<b>⏸ 일시 중지했습니다</b><span>지금까지 찾은 결과는 왼쪽 목록에서 바로 볼 수 있습니다. [계속]을 누르면 멈춘 자리부터 이어서 검사합니다.</span>`;
    $("pState").textContent = settling > 0 ? "멈추는 중" : "일시 중지됨";
  } else { n.hidden = true; n.innerHTML = ""; }
}
function setPausedUi(p) {
  S.paused = p;
  $("progressBar").classList.toggle("paused", p);
  $("btnPause").textContent = p ? "계속" : "일시 중지";
  $("pState").textContent = p ? "멈추는 중" : "검사 중";
  renderNotice(p ? 1 : 0);
}
$("btnPause").onclick = async () => {
  const r = await call(S.paused ? "resume_scan" : "pause_scan");
  setPausedUi(!!r.paused);                   // [계속] 뒤에는 알림 상자를 바로 숨김 (전에는 안내 줄이 잠깐 남던 문제)
};
$("btnPFiles").onclick = togglePFiles;
// 글자 인식 응답 없음이 여러 파일에서 이어짐 (D-121): 검사는 멈추지 않음(기본이 '응답 없는 파일만 건너뛰고 계속').
// 처음 한 번은 창으로 알리고, 그 뒤엔 진행 막대 아래 경고 줄에 수만 갱신 — 창을 되풀이하지 않음 (사용자 결정 2026-12-02)
function showOcrAlert(a) {
  S.ocrModalDone = true;
  $("ocrBody").innerHTML = `<p>지금까지 <b>파일 ${fmt(a.files)}개</b>에서 글자 인식(이미지·스캔한 쪽·동영상 화면 속 글자 읽기)이 2분 넘게 끝나지 않았습니다.
    보안 프로그램(백신·DRM 등)이 글자 인식 프로그램 <code>tesseract.exe</code>를 멈추고 있을 수 있습니다. 검사는 멈추지 않고 <b>응답 없는 파일만 건너뛰며 계속하는 중</b>입니다.</p>
    <ul class="small"><li><b>응답 없는 파일만 건너뛰고 계속</b>(지금 그대로): 응답이 없던 파일은 '검사 못함·일부만 검사'로 두고, 남은 파일은 글자 인식을 하며 검사합니다. 건너뛴 파일은 검사가 끝난 뒤 [다시 검사]로 다시 읽을 수 있습니다.</li>
    <li><b>글자 인식 끄고 계속</b>: 모든 이미지에서 응답이 없으면 이미지·쪽마다 2분씩 기다려 몇 시간이 걸릴 수 있습니다. 끄면 남은 파일의 이미지·스캔 쪽·동영상 화면 속 글자만 건너뛰고 나머지는 그대로 검사합니다.</li>
    <li>정보보안 담당자에게 PI-Scan의 <code>tesseract.exe</code>가 허용되어 있는지 확인하면 다음 검사에서는 끝까지 읽을 수 있습니다.</li></ul>`;
  openScrim("ocrScrim", "ocrSkip");
}
// 경고 줄: [닫기]를 누르면 새로 파일 3개에서 또 응답이 없을 때 다시 보임
function renderOcrLine(a) {
  const el = $("ocrLine");
  const show = !!a && S.scanning && S.ocrModalDone && $("ocrScrim").hidden && !(S.ocrLineHiddenAt && a.files < S.ocrLineHiddenAt + 3);
  el.hidden = !show;
  if (!show) return;
  el.innerHTML = `<b>⚠ 글자 인식이 응답하지 않는 파일 ${fmt(a.files)}개</b><span>보안 프로그램이 <code>tesseract.exe</code>를 멈추고 있을 수 있습니다. 응답 없는 파일은 건너뛰고 계속 검사 중입니다.
    <button class="btn sm" data-ocr="off">글자 인식 끄고 계속</button> <button class="btn sm" data-ocr="stop">검사 중지</button> <button class="link" data-ocr="hide">닫기</button></span>`;
  el.dataset.files = a.files;
}
$("ocrLine").onclick = (e) => {
  const b = e.target.closest("[data-ocr]"); if (!b) return;
  if (b.dataset.ocr === "hide") { S.ocrLineHiddenAt = +$("ocrLine").dataset.files; $("ocrLine").hidden = true; return; }
  ocrDecide(b.dataset.ocr);
};
async function ocrDecide(choice) {
  closeScrim("ocrScrim");
  if (choice === "skip") { toast("응답 없는 파일만 건너뛰고 계속 검사합니다", 4000); return; }   // 이미 그렇게 검사 중
  await call("ocr_decision", choice);
  $("ocrLine").hidden = true;
  if (choice === "stop") { S.stopping = true; $("pState").textContent = "중지하는 중"; renderNotice(0); return; }
  toast("남은 파일은 글자 인식 없이 검사합니다", 4000);
}
$("ocrSkip").onclick = () => ocrDecide("skip");
$("ocrOff").onclick = () => ocrDecide("off");
$("ocrStop").onclick = () => ocrDecide("stop");
$("btnStop").onclick = async () => { await call("cancel_scan"); S.stopping = true; $("pState").textContent = "중지하는 중"; renderNotice(0); };

const App = (window.App = {
  onDropPaths(paths) { lastNativeDrop = Date.now(); addTargets(paths); },
  onDropFailed() { lastNativeDrop = Date.now(); toast("끌어다 놓은 항목의 위치를 받지 못했습니다. [＋ 파일]·[＋ 폴더]를 이용해 주세요", 5000); },
  onProgress(p) {
    if (!S.scanning) return;
    const bar = $("pBar");
    if (p.state === "listing") {
      bar.classList.add("ind");
      $("pTitle").textContent = `검사할 파일을 찾는 중… (${fmt(p.listed)}개)`;
    } else {
      bar.classList.toggle("ind", !!p.listing);      // 파일을 찾으면서 검사하는 동안은 전체 개수가 늘어나 비율을 보이지 않음 (D-198)
      // 검사 중인 파일의 진행 정도도 더해 전체 막대가 큰 파일 하나에서 0%에 멈춰 보이지 않게 (D-97)
      const part = (p.current_files || []).reduce((a, f) => a + (typeof f.frac === "number" ? f.frac : 0), 0);
      const pct = p.total ? Math.min(100, Math.floor(((p.done + part) / p.total) * 100)) : 0;
      bar.querySelector("i").style.width = p.listing ? "" : pct + "%"; bar.setAttribute("aria-valuenow", String(pct));
      $("pTitle").textContent = `${p.listing ? `${fmt(p.done)}개 검사` : `${fmt(p.total)}개 중 ${fmt(p.done)}개 검사`} · 개인정보 ${fmt(p.findings)}건 발견`
        + (p.listing ? ` · 파일을 더 찾는 중 (지금까지 ${fmt(p.total)}개)` : "");
      const left = p.eta || 0;
      $("pTime").textContent = `경과 ${secText(p.elapsed)}${S.paused ? " (일시 중지 시간 제외)" : ""}${left > 3 ? ` · 남은 시간 약 ${secText(left)}` : ""}`;
    }
    if (p.state === "paused" && !S.paused) setPausedUi(true);
    if (p.ocr_alert && !S.ocrModalDone) showOcrAlert(p.ocr_alert);
    renderOcrLine(p.ocr_alert);
    if (S.paused || S.stopping) renderNotice(p.pause_settling || 0);
    if (!S.paused && !S.stopping && p.current) {
      // 지금 가장 오래 검사 중인 파일과 걸린 시간 (작업자 여러 개면 나머지 수도)
      const bars = (p.current_files || []).length > 0;   // 파일별 막대에 이미 보이면 아래 줄은 짧게
      // 파일별 막대가 보이면 같은 내용인 '검사 중: 경로' 줄은 숨겨 결과 칸을 넓게 (D-100). 전체 경로는 막대에 마우스를 올리면.
      $("pNote").textContent = bars ? "" : (p.state === "listing" ? "찾는 중: " : "검사 중: ") + p.current +
        (!bars && p.current_secs >= 3 ? ` (${secText(p.current_secs)}째)` : "") + (!bars && p.current_detail ? ` — ${p.current_detail}` : "") + (p.in_progress > 1 ? ` 외 ${fmt(p.in_progress - 1)}개 함께 검사 중` : "");
    }
    renderFileBars(p.state === "scanning" || p.state === "paused" ? p.current_files : [], p.state === "paused");
    if (p.unreadable_dirs) $("pNote").textContent += `${$("pNote").textContent ? " · " : ""}열지 못한 폴더 ${fmt(p.unreadable_dirs)}개`;
    $("pNote").hidden = !$("pNote").textContent;
    if (p.done !== S.lastDone && Date.now() - S.lastFilesAt > Math.max(1000, (S.filesCost || 0) * 5)) { S.lastDone = p.done; refreshFiles(); }
  },
  async onDone(summary) {
    clearInterval(S.poll); S.scanning = false; S.paused = false; S.stopping = false; renderNotice(0); $("ocrLine").hidden = true;
    S.summary = summary;
    await refreshFiles(true);
    layout("result");
    renderSummaryBar();
    renderTargets();
    renderPane();
  },
  onError(e) { toast((e && e.message) || "오류가 발생했습니다", 6000); },
});

// ------------------------------------------------------------------ 요약 막대
// 검사 못함 사유의 내부 오류 이름('(InvalidDataError)' 등)은 화면 글에서 빼고 마우스를 올리면 보이게 (D-119 A6)
const ERR_RE = /\s*\(((?:[a-z_]+\.)*(?:[A-Za-z_][A-Za-z0-9_]*(?:Error|Exception|Timeout|Failure)|[A-Z][a-z]+[A-Z][A-Za-z0-9]*))\)/;
function plainMsg(m) {
  const g = ERR_RE.exec(m || "");
  return g ? { text: (m.slice(0, g.index) + m.slice(g.index + g[0].length)).trim(), code: g[1] } : { text: m || "", code: "" };
}
function msgHtml(m) {
  const p = plainMsg(m);
  return p.code ? `<span title="오류 이름: ${esc(p.code)} (문의할 때 알려 주세요)">${esc(p.text)}</span>` : esc(p.text);
}

// '일부만 검사' 이유 (D-116 동영상 글자 인식 상한 · D-119 B1 글자 인식 응답 없음)
function partialShort(p) {
  if (p.reason === "stop") return "끝까지 읽지 못함 — 읽은 데까지 찾은 것만 보임";
  if (p.reason === "ocr_off") return "검사 중 글자 인식을 꺼서 화면·쪽 속 글자는 읽지 않음";
  if (p.reason === "ocr_fail") return `글자 인식 실패 등으로 그림·쪽 ${p.count}개를 읽지 못함 — 나머지는 검사함`;
  return p.reason === "ocr_timeout" ? `글자 인식 응답 없음 ${p.count}번 — 그 화면·쪽은 읽지 않음` : `${p.at} 이후 화면은 글자를 읽지 않음`;
}
function partialLong(p) {
  if (p.reason === "stop")
    return `이 파일을 끝까지 읽지 못했습니다: ${p.why}. 아래는 읽은 데까지 찾은 것입니다. 나머지는 파일을 열어 직접 확인하거나, 온전한 파일로 다시 검사하세요.`;
  if (p.reason === "ocr_off")
    return "검사 중 '글자 인식 응답 없음'이 여러 파일에서 이어져 [글자 인식 끄고 계속]을 골랐기 때문에 이 파일의 화면·쪽 속 글자는 읽지 않았습니다. 보안 프로그램 설정을 확인한 뒤 이 파일을 다시 검사하세요.";
  if (p.reason === "ocr_fail")
    return `글자 인식 실패 등으로 그림·쪽 ${p.count}개를 읽지 못했습니다(다시 시도해도 실패${p.code ? `, 오류 이름 ${p.code}` : ""}). 나머지는 모두 검사했습니다.${p.where && p.where.length ? ` 읽지 못한 곳: ${p.where.slice(0, 10).join(", ")}${p.where.length > 10 ? " 외" : ""}.` : ""} 다시 검사하거나 그 부분을 직접 확인하세요.`;
  if (p.reason === "ocr_timeout")
    return `글자 인식이 ${p.count}번 응답하지 않아(2분 넘게 끝나지 않음) 그 화면·쪽은 읽지 않았습니다. 보안 프로그램이 글자 인식(tesseract.exe)을 멈췄을 수 있습니다 — 정보보안 담당자에게 확인한 뒤 이 파일을 다시 검사하세요.`;
  return `${p.at} 이후 화면은 글자를 읽지 않았습니다(글자 인식 상한 ${p.cap || ""}). 끝까지 검사하려면 설정 › 파일 형식 › 동영상에서 상한을 '제한 없음'으로 바꾸고 이 파일을 다시 검사하세요.`;
}

function renderSummaryBar() {
  const s = S.summary, found = s.files_detected + s.files_need_check;
  $("sEyebrow").textContent = (s.restored_at ? `보관해 둔 지난 결과 (${fmtWhen(s.restored_at)} 저장)` + (s.state === "cancelled" ? " · 중지한 검사" : "")
    : (s.state === "cancelled" ? "검사 중지됨 — 멈춘 시점까지의 결과" : "검사 완료")) +
    (s.files_reused ? ` · 바뀌지 않은 파일 ${fmt(s.files_reused)}개는 지난 결과를 다시 씀` : "") +
    (s.files_partial ? ` · ⚠ 일부만 검사한 파일 ${fmt(s.files_partial)}개` : "");
  $("sEyebrow").title = $("sEyebrow").textContent;     // 좁은 화면에서 줄임표로 잘리면 마우스를 올려 전체를 봄
  // 걸린 시간을 눈에 띄게 (사용자 제보 2026-12-02: 검사가 끝난 뒤 얼마나 걸렸는지 안 보임, D-97)
  const hm = (t) => new Date(t * 1000).toLocaleTimeString("ko-KR", { hour: "2-digit", minute: "2-digit" });
  const took = $("sTook");
  took.hidden = !!s.restored_at || !s.finished_at;
  if (!took.hidden) { took.textContent = `걸린 시간 ${secText(s.elapsed)}`; took.title = `${hm(s.started_at)} 시작 → ${hm(s.finished_at)} ${s.state === "cancelled" ? "중지" : "끝"} (일시 중지한 시간${s.slept ? `과 PC 절전 ${secText(s.slept)}` : ""}은 빼고 셈)`; }
  $("sTitle").textContent = (s.state === "cancelled" ? "중지한 검사: " : "") + (s.files_total === 0 ? "검사할 수 있는 파일이 없었습니다"
    : found ? `${fmt(s.files_total)}개 파일 중 ${fmt(found)}개에서 개인정보 발견` : `${fmt(s.files_total)}개 파일에서 개인정보가 발견되지 않았습니다`);
  const k = [["detected", "검출 파일", s.files_detected, "danger"], ["need_check", "확인 필요", s.files_need_check, "warn"],
    ["cannot", "검사 못함", s.files_skipped, "info"]];
  // 칸을 누르면: 파일 상태 칸 → 왼쪽 파일 목록을 그 상태로, 건수 칸 → 전체 검출 목록을 그 조건으로 (사용자 요청 2026-12-01, D-86).
  // '가려진 값'은 검출 목록에 따로 남기지 않아 보여 줄 목록이 없으므로 누를 수 없는 모양(테두리 없음)으로 둔다.
  const go = (to, label, inner, cls = "") => `<button class="kpi go ${cls}" data-go="${to}" title="누르면 ${label}">${inner}</button>`;
  const review = s.fp_total || s.ok_total;
  // 검사 못함 칸: PI-Scan 암호화 보관본(열지 않는 것이 정상)이 섞여 있으면 작은 줄로 구분 — 숫자는 엑셀·보고서와 같게 둠 (D-127 N-4)
  const vaultSub = (tab) => tab === "cannot" && s.files_vault ? `<em class="kpi-sub" title="PI-Scan이 만든 암호화 보관본은 열지 않으므로 '검사 못함'으로 셉니다 — 조치가 끝난 정상 상태입니다">그중 보관본 ${fmt(s.files_vault)} (정상)</em>` : "";
  $("kpis").innerHTML = k.map(([tab, l, v, c]) => `<button class="kpi go ${c}" data-kpi="${tab}" title="누르면 ${l} 파일만 보기"><span>${l}</span><b>${fmt(v)}</b>${vaultSub(tab)}</button>`).join("") +
    `<div class="kpi go ksplit"><span>검출 / 서로 다른 값</span><b><button class="kgo" data-go="all" title="누르면 전체 검출 목록">${fmt(s.findings_total)}</button><small> / <button class="kgo" data-go="distinct" title="같은 값이 여러 번 나와도 하나로 센 값의 수 (상세 기록분 기준) — 누르면 같은 값 묶어 보기">${fmt(s.distinct_values || 0)}</button></small></b></div>` +
    go("riskA", "고유식별정보(위험도 A)만 검출 목록으로 보기", `<span>고유식별정보</span><b>${fmt(s.a_total)}</b>`, "danger") +
    (!s.masked_total ? "" : `<div class="kpi static muted" title="문서에 이미 가려져 있던 값의 수 — 조치 완료로 보고 검출 건수에서 뺌 (목록은 따로 없음)"><span>가려진 값</span><b>${fmt(s.masked_total)}</b></div>`) +
    // 사람 검토 결과(맞음·오탐, D-84)는 조치·예외 칸 안에 작은 줄로 (칸이 늘면 저장 버튼이 아래로 내려감)
    `<div class="kpi go ksplit"><span><button class="kgo" data-kpi="done" title="누르면 조치·예외 파일만 보기">조치·예외</button></span><b><button class="kgo" data-kpi="done" title="누르면 조치·예외 파일만 보기">${fmt((s.files_removed || 0) + (s.files_excepted || 0))}</button></b>` +
    (review ? `<em class="kpi-sub"><button class="kgo" data-go="ok" title="누르면 '개인정보 맞음'으로 확인한 검출만 보기">맞음 ${fmt(s.ok_total || 0)}</button> · <button class="kgo" data-go="fp" title="누르면 오탐 처리한 검출만 보기">오탐 ${fmt(s.fp_total || 0)}</button></em>` : "") + `</div>`;
  document.querySelectorAll("#kpis [data-kpi]").forEach((b) => (b.onclick = (e) => { e.stopPropagation(); S.tab = b.dataset.kpi; renderFileList(); }));
  document.querySelectorAll("#kpis [data-go]").forEach((b) => (b.onclick = (e) => { e.stopPropagation(); openFindingsBy(b.dataset.go); }));
  // 나뉜 칸의 빈 곳을 누르면 그 칸의 첫 동작 (검출 → 전체 목록, 조치·예외 → 조치·예외 파일)
  document.querySelectorAll("#kpis .kpi.ksplit").forEach((d) => (d.onclick = () => { const f = d.querySelector("[data-go], [data-kpi]"); if (f) f.click(); }));
}
// 요약 칸에서 전체 검출 목록을 조건과 함께 연다 (D-86)
function openFindingsBy(to) {
  S.sel = "all";
  S.pane = { type: "", grade: "", text: "", offset: 0, total: 0, group: to === "distinct" || groupOn(), risk: to === "riskA" ? "A" : "",
             review: to === "ok" ? "ok" : to === "fp" ? "fp" : "" };
  renderFileList(); renderPane();
}

// ------------------------------------------------------------------ 파일 목록
let filesAsked = 0, filesShown = 0;
async function refreshFiles(force) {
  const no = ++filesAsked;
  S.lastFilesAt = Date.now();
  let files;
  try { files = await call("get_files"); } catch (_) { return; }
  if (no < filesShown) return;                          // 나중에 물은 답이 먼저 와서 이미 그림 — 늦게 온 옛 답은 버림
  filesShown = no; S.files = files;
  renderFileList();
  if (force) renderPane();
  else if (S.scanning && S.sel === "summary") renderScanPane();       // 검사 중 갱신: 보던 자리(스크롤)를 그대로 둠
  S.filesCost = Date.now() - S.lastFilesAt; S.lastFilesAt = Date.now();   // 파일이 아주 많으면 갱신 간격을 늘려 화면이 멈추지 않게 (D-200)
}
const STATUS_TABS = [["all", "전체"], ["detected", "검출"], ["need_check", "확인 필요"], ["cannot", "검사 못함"], ["done", "조치·예외"]];
const inTab = (f, tab) => tab === "all" || f.status === tab || (tab === "done" && (f.status === "excepted" || f.status === "removed"));
S.picked = new Set();
// 연결 폴더로 이어진 곳에서 찾은 파일은 보이는 경로와 실제 위치가 다르다 (D-247)
const pathTip = (f) => f.path + (f.real_path ? `\n실제 위치: ${f.real_path}` : "");
function renderFileList() {
  const cnt = { all: S.files.length };
  for (const f of S.files) { cnt[f.status] = (cnt[f.status] || 0) + 1; if (f.status === "excepted" || f.status === "removed") cnt.done = (cnt.done || 0) + 1; }
  $("fileTabs").innerHTML = STATUS_TABS.map(([k, l]) => `<button role="tab" data-tab="${k}" aria-selected="${S.tab === k}">${l} ${fmt(cnt[k] || 0)}</button>`).join("");
  const q = S.search.toLowerCase();
  const list = S.files.filter((f) => inTab(f, S.tab) && (!q || f.path.toLowerCase().includes(q)) && (!S.listOnly || S.listOnly.idx.has(f.index)));
  S.visibleIdx = list.map((f) => f.index);
  // 정렬 (0.5.27): 기본은 엔진 순서(상태 → 위험도 → 검출 수) = '위험도 높은 순'
  const srt = S.listSort || "";
  if (srt === "count") list.sort((a, b) => b.total - a.total);
  else if (srt === "name") list.sort((a, b) => a.name.localeCompare(b.name, "ko"));
  else if (srt === "folder") list.sort((a, b) => a.path.localeCompare(b.path, "ko"));
  S.visibleIdx = list.map((f) => f.index);
  // 쪽 나누기 100개씩 — 오른쪽에서 다른 쪽의 파일을 열면 그 파일이 있는 쪽으로 넘어감
  const LP = 100, lastP = Math.max(1, Math.ceil(list.length / LP));
  if (typeof S.sel === "number" && S.sel !== S.listSelSeen) {
    const at = list.findIndex((f) => f.index === S.sel);
    if (at >= 0) S.listPage = Math.floor(at / LP) + 1;
  }
  S.listSelSeen = S.sel;
  S.listPage = Math.min(Math.max(1, S.listPage || 1), lastP);
  const shown = list.slice((S.listPage - 1) * LP, S.listPage * LP);
  const summaryItem = `<button class="fitem" data-sel="summary" aria-current="${S.sel === "summary"}">
      <span class="t"><span class="n">${S.scanning ? "검사 진행 요약" : "전체 결과 요약"}</span>
      <span class="s">${fmt(S.files.length)}개 파일${S.summary ? ` · 검출 ${fmt(S.summary.findings_total)}건` : ""}</span></span>
      <span class="badge b-summary">요약</span></button>`;
  const onlyChip = S.listOnly ? `<div class="listonly"><span>'${esc(S.listOnly.label)}' 파일 ${fmt(S.listOnly.idx.size)}개만 보는 중</span><button class="link" data-listonly-clear>모두 보기 ✕</button></div>` : "";
  $("fileList").innerHTML = onlyChip + summaryItem + shown.map((f) => {
    // 위험도 높은 항목을 먼저 (주민등록번호가 있으면 성명이 더 많아도 주민등록번호) — 같은 위험도면 많은 쪽 (D-119 A3)
    const top = Object.entries(f.counts).filter((e) => e[1] > 0)
      .sort((a, b) => typeCat(a[0]).localeCompare(typeCat(b[0])) || b[1] - a[1])[0];
    const typeName = top ? (S.info.catalog.find((t) => t.id === top[0]) || {}).name : "";
    const sub = f.status === "cannot" || (f.status === "clean" && f.message) ? plainMsg(f.message).text
      : `${dirName(f.path)}${typeName ? ` · ${typeName} ${fmt(top[1])}` : ""}${f.sensitive.length ? " · 민감정보 동반" : ""}`;
    const badge = f.status === "detected" ? fmt(f.total) : f.status === "need_check" ? `의심 ${fmt(f.total)}` : f.status === "cannot" ? (f.video ? "동영상" : f.vault ? "암호화 보관본" : f.protected ? "DRM·암호" : "검사 못함")
      : f.status === "excepted" ? "예외" : f.status === "removed" ? "조치 완료" : "없음";
    const sub2 = (f.status === "excepted" || f.status === "removed") ? f.message : sub;
    const canPick = !S.scanning && f.status !== "removed";
    return `<div class="frow${S.picked.has(f.index) ? " picked" : ""}">
      ${canPick ? `<label class="pick"><input type="checkbox" data-pick="${f.index}" ${S.picked.has(f.index) ? "checked" : ""} aria-label="${esc(f.name)} 선택"></label>` : ""}
      <button class="fitem" data-sel="${f.index}" aria-current="${S.sel === f.index}" title="${esc(pathTip(f))}">
      <span class="t"><span class="n">${esc(f.name)}${f.partial ? ` <span class="tag warn" title="${esc(partialShort(f.partial))}">⚠ 일부만 검사</span>` : ""}</span><span class="s">${esc(sub2)}${f.fp_count ? ` · 오탐 처리 ${fmt(f.fp_count)}` : ""}</span></span>
      <span class="badge b-${f.status}">${esc(badge)}</span></button></div>`;
  }).join("") + (!list.length && S.files.length ? `<p class="muted" style="padding:16px">조건에 맞는 파일이 없습니다.</p>` : "");
  $("fileFoot").innerHTML = lastP > 1 ? pagerHtml(S.listPage, lastP, (S.listPage - 1) * LP + 1, (S.listPage - 1) * LP + shown.length, list.length, "개", true) : "";
  renderSelBar();
}
function renderSelBar() {
  for (const i of [...S.picked]) { const f = fileOf(i); if (!f || f.status === "removed") S.picked.delete(i); }
  const vis = (S.visibleIdx || []).filter((i) => { const f = fileOf(i); return f && f.status !== "removed"; });
  // 전체 선택은 늘 보이게 한다 (전에는 파일을 하나 골라야 나타남)
  $("selBar").hidden = S.scanning || !vis.length;
  $("selBar").classList.toggle("idle", !S.picked.size);
  $("selCount").textContent = S.picked.size ? `${fmt(S.picked.size)}개 선택` : `전체 선택 (${fmt(vis.length)}개)`;
  $("btnSelAct").disabled = !S.picked.size; $("btnSelClear").hidden = !S.picked.size;
  $("selAll").checked = vis.length > 0 && vis.every((i) => S.picked.has(i));
  $("selAll").indeterminate = !$("selAll").checked && vis.some((i) => S.picked.has(i));
}
$("selAll").onchange = () => {
  const vis = (S.visibleIdx || []).filter((i) => { const f = fileOf(i); return f && f.status !== "removed"; });
  vis.forEach((i) => ($("selAll").checked ? S.picked.add(i) : S.picked.delete(i)));
  renderFileList();
};
$("btnSelClear").onclick = () => { S.picked.clear(); renderFileList(); };
$("fileTabs").onclick = (e) => { const b = e.target.closest("[data-tab]"); if (b) { S.tab = b.dataset.tab; S.listPage = 1; renderFileList(); } };
let stmr; $("fileSearch").oninput = () => { clearTimeout(stmr); stmr = setTimeout(() => { S.search = $("fileSearch").value.trim(); S.listPage = 1; renderFileList(); }, 200); };
$("listSort").onchange = () => { S.listSort = $("listSort").value; S.listPage = 1; renderFileList(); };
$("fileFoot").onclick = (e) => {
  const b = e.target.closest("[data-page]"); if (!b || b.disabled) return;
  S.listPage = +b.dataset.page; renderFileList(); $("fileList").scrollTop = 0;
};
// [맨 위로] (0.5.27): 결과 칸을 많이 내리면 오른쪽 아래에 보임
$("pane").addEventListener("scroll", () => { $("toTop").hidden = $("pane").scrollTop < 400; }, { passive: true });
$("toTop").onclick = () => $("pane").scrollTo({ top: 0, behavior: "smooth" });
$("fileList").onchange = (e) => {
  const c = e.target.closest("[data-pick]"); if (!c) return;
  const i = +c.dataset.pick; c.checked ? S.picked.add(i) : S.picked.delete(i);
  c.closest(".frow").classList.toggle("picked", c.checked);
  renderSelBar();
};
$("fileList").onclick = (e) => {
  if (e.target.closest("[data-listonly-clear]")) { S.listOnly = null; return renderFileList(); }
  if (e.target.closest(".pick")) return;
  const b = e.target.closest("[data-sel]"); if (!b) return;
  S.sel = b.dataset.sel === "summary" ? "summary" : +b.dataset.sel;
  S.pane = { type: "", grade: "", text: "", offset: 0, total: 0, group: groupOn(), risk: (S.pane && S.pane.risk) || "" };
  document.querySelectorAll("#fileList .fitem").forEach((x) => x.setAttribute("aria-current", String(x === b)));
  renderPane();
};

// ------------------------------------------------------------------ 오른쪽 상세
function renderPane() {
  if (S.rv && S.sel !== S.rv.fi) { finishReview(); }          // 다른 화면으로 가면 연속 검토를 마치고 반영 (D-201)
  const pane = $("pane");
  pane.scrollTop = 0;
  if (S.sel === "summary") return S.scanning || !S.summary ? renderScanPane() : renderSummaryPane();
  if (S.sel === "all") return renderAllPane();
  return renderFilePane(S.sel);
}
function renderScanPane() {
  const c = { detected: 0, need_check: 0, cannot: 0 };
  for (const f of S.files) c[f.status] = (c[f.status] || 0) + 1;
  $("pane").innerHTML = `<div class="kgrid">
      <div class="kpi danger"><span>검출 파일</span><b>${fmt(c.detected)}</b></div>
      <div class="kpi warn"><span>확인 필요</span><b>${fmt(c.need_check)}</b></div>
      <div class="kpi info"><span>검사 못함</span><b>${fmt(c.cannot)}</b></div>
      <div class="kpi"><span>검사한 파일</span><b>${fmt(S.files.length)}</b></div></div>
    ${scanHits()}
    <div class="notice"><strong>검사 중에도 결과를 볼 수 있습니다</strong><br>
      <span class="muted">이미 끝난 파일을 누르면 발견 위치와 [파일 위치] 버튼이 바로 나옵니다. 일시 중지하면 PC를 다른 일에 쓰다가 [계속]으로 이어서 검사할 수 있습니다.</span></div>`;
  bindPane();
}
// 검사 중: 위험도 높은 발견 파일부터 (D-200). S.files 는 엔진이 상태 → 위험도 → 건수 순으로 보냄. 가린 값도 싣지 않고 항목·건수만
const SCAN_HITS = 8;
function scanHits() {
  const hits = S.files.filter((f) => f.status === "detected" || f.status === "need_check");
  if (!hits.length) return "";
  return `<div class="tbl hits"><div class="hits-head"><strong>지금까지 발견한 파일 ${fmt(hits.length)}개</strong> <span class="muted small">위험도 높은 순 ${fmt(Math.min(SCAN_HITS, hits.length))}개 · 검사가 진행되면 순서가 바뀔 수 있습니다</span></div>` +
    hits.slice(0, SCAN_HITS).map((f) => {
      const ts = topTypes(f), a = ts[0] ? typeCat(ts[0][0]) : "";
      return `<button class="hit" data-gofile="${f.index}" title="${esc(f.path)}"><span class="riskpill ${a === "A" ? "risk-a" : a === "B" ? "risk-b" : "risk-c"}">${esc(typeName(ts[0] && ts[0][0]))}</span>
        <span class="hn"><b>${esc(f.name)}</b> <span class="muted small">${esc(dirName(f.path))}</span></span>
        <span class="muted small">${ts.slice(0, 3).map(([t, n]) => `${esc(typeName(t))} ${fmt(n)}`).join(" · ")}</span></button>`;
    }).join("") + `</div>`;
}
const typeName = (id) => (S.info.catalog.find((t) => t.id === id) || {}).name || id || "";
const topTypes = (f) => Object.entries(f.counts || {}).filter((e) => e[1] > 0).sort((a, b) => typeCat(a[0]).localeCompare(typeCat(b[0])) || b[1] - a[1]);

// '다음에 할 일' 항목마다 할 수 있는 단추 (D-118 ②): 위치 보기·목록 보기·파일 선택(→ 조치 메뉴). 조치는 사람이 골라 실행
const nsBtns = (list) => list.length ? `<span class="ns-btns">${list.map(([lab, act]) => `<button class="btn sm" data-ns="${act}">${lab}</button>`).join("")}</span>` : "";
const filesWhere = (fn) => S.files.filter((f) => f.status !== "removed" && fn(f));
const hasCat = (f, cats) => Object.keys(f.counts || {}).some((t) => cats.includes(typeCat(t)));
function nextSteps(s) {
  const G = S.info.guidance, out = [];
  const add = (key, lab, info, btns = []) => out.push(`<li><span class="lab${info ? " info" : ""}">${lab}</span><span>${esc(G[key][0])}${G[key][1] ? ` <span class="law">(${esc(G[key][1])})</span>` : ""}${nsBtns(btns)}</span></li>`);
  const nRrn = filesWhere((f) => (f.counts || {}).rrn).length, nAB = filesWhere((f) => hasCat(f, ["A", "B"])).length;
  if (s.rrn_total) add("rrn", "주민등록번호", false, [["위치 보기", "loc:type:rrn"], [`파일 ${fmt(nRrn)}개 선택 → 조치`, "pick:rrn"]]);
  if (s.ab_total) add("ab", "암호화 대상", false, [["위치 보기", "loc:risk:AB"], [`파일 ${fmt(nAB)}개 선택 → 조치`, "pick:ab"]]);
  if (s.sensitive_files) add("sensitive", "민감정보", false, [["파일 보기", "list:sensitive"]]);
  if (s.findings_total && !s.by_grade.sure && !s.by_grade.likely) add("suspect_only", "의심", true, [["의심 목록 보기", "loc:grade:suspect"]]);
  if (!s.findings_total) add("clean", "미검출", true);
  // 지난 검사와 비교 (3차 검토 ②) — 지난 결과가 있고 보관을 켰을 때만. 경로 기준(이름이 바뀌면 없어짐+새로 생김)
  const cmp = s.compare;
  if (cmp && (cmp.new_files.length || cmp.gone_files.length || cmp.cannot_now.length)) {
    const goneList = cmp.gone_files.length ? `<details class="small"><summary>개인정보가 없어진 파일 ${fmt(cmp.gone_files.length)}개 보기</summary><ul>${cmp.gone_files.slice(0, 100).map((p) => `<li>${esc(baseName(p))} <span class="muted">${esc(dirName(p))}</span></li>`).join("")}${cmp.gone_files.length > 100 ? `<li class="muted">… 외 ${fmt(cmp.gone_files.length - 100)}개</li>` : ""}</ul></details>` : "";
    out.push(`<li><span class="lab info">지난 검사와 비교</span><span>${cmp.base_at ? `${esc(fmtWhen(cmp.base_at))} 검사 기준 — ` : ""}개인정보가 새로 생긴 파일 <b>${fmt(cmp.new_files.length)}개</b> · 개인정보가 없어진 파일 <b>${fmt(cmp.gone_files.length)}개</b>(지움·옮김·내용 바뀜)${cmp.cannot_now.length ? ` · 이번에 검사하지 못해 비교에서 뺀 파일 ${fmt(cmp.cannot_now.length)}개` : ""}.${cmp.new_files.length ? nsBtns([["새로 생긴 파일 보기", "list:newpii"]]) : ""}${goneList}</span></li>`);
  }
  if (s.files_partial) out.push(`<li><span class="lab">일부만 검사</span><span>끝까지 읽지 못했거나, 글자 인식 상한에 닿았거나, 글자 인식이 실패·응답하지 않아(또는 검사 중 꺼서) 일부를 읽지 못한 파일 ${fmt(s.files_partial)}개 — 파일마다 [결과 상세]에서 이유와 다시 검사하는 방법을 볼 수 있습니다.${nsBtns([["파일 보기", "list:partial"]])}</span></li>`);
  // DRM·암호화는 위험 항목이 아니라 '읽지 못함' 안내 — 회색 표지, 등록 요청 문구는 파일 상세에만 (D-118 ④)
  if (s.files_protected) out.push(`<li><span class="lab info">DRM·암호화</span><span>DRM(Fasoo 등)이나 암호화로 내용을 읽지 못한 파일 ${fmt(s.files_protected)}개${s.files_vault ? ` (그중 PI-Scan 암호화 보관본 ${fmt(s.files_vault)}개 — 정상)` : ""}${nsBtns([["목록 보기", "list:protected"]])}</span></li>`);
  if (s.unreadable_dirs_total) out.push(`<li><span class="lab">열지 못한 폴더</span><span>접근 권한 등으로 열지 못한 폴더 ${fmt(s.unreadable_dirs_total)}개는 검사하지 않았습니다. 예: ${esc(s.unreadable_dirs.slice(0, 3).map((d) => d.path).join(", "))}</span></li>`);
  if (s.files_linked) out.push(`<li><span class="lab info">연결 폴더</span><span>고른 폴더 안에 다른 곳으로 이어진 폴더가 있어 그곳의 파일 ${fmt(s.files_linked)}개도 검사했습니다. 파일마다 실제 위치를 함께 보여 줍니다.${nsBtns([["파일 보기", "list:linked"]])}</span></li>`);
  if (s.findings_total) out.push(`<li><span class="lab info">조치</span><span>업무에 필요 없는 파일은 지우고, 보관해야 하면 가리거나 암호를 걸고 접근 권한을 줄이세요. 조치 뒤 [다시 검사]로 확인하세요.${nsBtns([[`검출 파일 ${fmt(s.files_detected + s.files_need_check)}개 선택 → 조치`, "pick:found"]])}</span></li>`);
  if (s.pii_files) out.push(`<li><span class="lab info">개인정보파일</span><span>같은 항목이 여러 행에 반복되는 표 파일 ${fmt(s.pii_files)}개는 개인정보파일일 수 있습니다. <span class="law">(개인정보 보호법 제2조제4호)</span>${nsBtns([["파일 보기", "list:pii"]])}</span></li>`);
  if (s.skipped_by_type_total) out.push(`<li><span class="lab info">형식 제외</span><span>설정 › 파일 형식에서 끈 형식의 파일 ${fmt(s.skipped_by_type_total)}개는 검사하지 않았습니다 (${esc(s.skipped_by_type.map((x) => `${x.name} ${fmt(x.count)}`).join(", "))}).</span></li>`);
  if (s.files_video) out.push(`<li><span class="lab info">동영상</span><span>동영상 ${fmt(s.files_video)}개는 검사하지 않았습니다(설정 › 파일 형식에서 동영상 검사를 모두 끔). 같은 이름의 자막 파일은 따로 검사합니다.</span></li>`);
  const other = s.files_skipped - (s.files_protected || 0) - (s.files_video || 0);
  if (other > 0) out.push(`<li><span class="lab info">검사 못함</span><span>손상·압축·크기 초과 등으로 검사하지 못한 파일 ${fmt(other)}개는 목록의 '검사 못함'에서 사유를 확인하세요.${nsBtns([["목록 보기", "tab:cannot"]])}</span></li>`);
  if (s.files_removed || s.files_excepted) out.push(`<li><span class="lab info">조치 현황</span><span>조치 완료 ${fmt(s.files_removed || 0)}개 · 예외 ${fmt(s.files_excepted || 0)}개${s.fp_total ? ` · 오탐 처리 ${fmt(s.fp_total)}건` : ""}${s.ok_total ? ` · 개인정보 맞음 확인 ${fmt(s.ok_total)}건` : ""} — 내용은 엑셀 '조치 이력' 시트에 남습니다.</span></li>`);
  if (s.masked_total) out.push(`<li><span class="lab info">가려진 값</span><span>이미 가려진 값 ${fmt(s.masked_total)}건은 조치 완료로 보고 검출 건수에서 뺐습니다.</span></li>`);
  // 급한 것(빨간 표지) 먼저 세 가지만 보이고 나머지는 접음 — 접힌 것의 이름은 보이게 해 놓치지 않게 (D-200)
  const urgent = out.filter((h) => h.startsWith('<li><span class="lab">')), rest = out.filter((h) => !h.startsWith('<li><span class="lab">'));
  const all = [...urgent, ...rest];
  if (all.length <= NS_SHOW + 1) return `<ul>${all.join("")}</ul>`;
  const labs = all.slice(NS_SHOW).map((h) => (/<span class="lab[^"]*">([^<]*)</.exec(h) || [])[1]).filter(Boolean);
  return `<ul>${all.slice(0, NS_SHOW).join("")}</ul><details class="nsmore" ${S.nsOpen ? "open" : ""}><summary>그 밖의 안내 ${fmt(labs.length)}개 <span class="muted small">${labs.join(" · ")}</span></summary><ul>${all.slice(NS_SHOW).join("")}</ul></details>`;
}
const NS_SHOW = 3;
function bindNextSteps() {
  document.querySelectorAll("[data-ns]").forEach((b) => (b.onclick = (e) => { e.stopPropagation(); runNextStep(b.dataset.ns); }));
  const d = document.querySelector(".nsmore"); if (d) d.ontoggle = () => { S.nsOpen = d.open; };
}
function showOnly(label, files) {
  S.listOnly = { label, idx: new Set(files.map((f) => f.index)) };
  S.tab = "all"; S.listPage = 1;
  renderFileList();
}
function runNextStep(act) {
  const [kind, a, b] = act.split(":");
  const sets = { rrn: () => filesWhere((f) => (f.counts || {}).rrn), ab: () => filesWhere((f) => hasCat(f, ["A", "B"])),
    found: () => filesWhere((f) => f.status === "detected" || f.status === "need_check"), sensitive: () => filesWhere((f) => (f.sensitive || []).length),
    partial: () => filesWhere((f) => f.partial), linked: () => filesWhere((f) => f.real_path),
    newpii: () => { const set = new Set((S.summary.compare || {}).new_files || []); return filesWhere((f) => set.has(f.path)); }, protected: () => filesWhere((f) => f.status === "cannot" && f.protected), pii: () => filesWhere((f) => f.is_pii_file) };
  const labels = { rrn: "주민등록번호", ab: "암호화 대상", found: "검출", sensitive: "민감정보", partial: "일부만 검사", linked: "연결 폴더로 이어진", newpii: "지난 검사 뒤 새로 생긴 개인정보 파일", protected: "DRM·암호화", pii: "개인정보파일" };
  if (kind === "loc") {                       // 전체 발견 위치를 그 조건으로
    S.sel = "all";
    S.pane = { type: a === "type" ? b : "", grade: a === "grade" ? b : "", text: "", offset: 0, total: 0, group: groupOn(), risk: a === "risk" ? b : "", review: "" };
    renderFileList(); return renderPane();
  }
  if (kind === "tab") { S.listOnly = null; S.tab = a; return renderFileList(); }
  const files = sets[a]();
  if (kind === "list") { showOnly(labels[a], files); return toast(`${labels[a]} 파일 ${fmt(files.length)}개를 왼쪽 목록에 보여 줍니다`, 2500); }
  if (kind === "pick") {                      // 왼쪽 목록에서 골라 두고 조치 메뉴를 엶 — 실행은 사람이
    showOnly(labels[a], files);
    S.picked = new Set(files.map((f) => f.index));
    renderFileList();
    $("btnSelAct").click();
    toast(`${labels[a]} 파일 ${fmt(files.length)}개를 골랐습니다 — 조치를 고르세요`, 3000);
  }
}
// 항목 단추 — 목록 화면에서는 이것이 항목 거름 (아래 '모든 항목' 선택 상자는 같은 일을 해 없앰, 사용자 지적 2026-12-02, D-98).
// withAll: 맨 앞 '전체' 단추로 거름을 풂. 위험도 거름 범위 밖 항목은 흐리게 (누르면 위험도 거름을 풂).
function typeChips(byType, active, counts, withAll) {
  const shown = byType.filter((t) => !counts || counts[t.id]);
  const all = withAll ? `<button data-type="" aria-pressed="${!active}" title="항목 거름을 풉니다">전체<b>${fmt(shown.reduce((a, t) => a + (counts ? counts[t.id] : t.count), 0))}</b></button>` : "";
  const out = (t) => withAll && S.pane.risk && !S.pane.risk.includes(t.category);
  return `<div class="tchips" role="group" aria-label="항목">` + all + shown.map((t) =>
    `<button class="cat-${t.category}${out(t) ? " dim" : ""}" data-type="${t.id}" aria-pressed="${active === t.id}"${out(t) ? ` title="위험도 거름 범위 밖 — 누르면 위험도 거름을 풀고 이 항목을 봅니다"` : ""}>${esc(t.name)}<b>${fmt(counts ? counts[t.id] : t.count)}</b></button>`).join("") + `</div>`;
}
async function renderSummaryPane() {
  const s = S.summary;
  const single = s.files_total === 1;
  // 낮은 위험도(D·E: IP·MAC·위경도 등)는 요약에서 기본으로 빼고 봄 — A·B·C가 있을 때만 (D-119 B3).
  // 사용자가 위험도를 바꾸면 그 선택을 요약에서 계속 씀
  const bc = s.by_category || {}, lowN = (bc.D || 0) + (bc.E || 0), hasABC = (bc.A || 0) + (bc.B || 0) + (bc.C || 0) > 0;
  const runKey = `${s.started_at}|${s.restored_at || ""}`;    // 같은 검사 결과면 조치 뒤 요약이 새로 와도 고른 위험도 유지
  if (S.sumRisk === undefined || S.sumRiskFor !== runKey) { S.sumRisk = lowN && hasABC ? "ABC" : ""; S.sumRiskFor = runKey; }
  S.pane.risk = S.sumRisk;
  $("pane").innerHTML = `<div class="callout"><strong>다음에 할 일</strong>${nextSteps(s)}</div>
    ${s.by_type.length ? `<div><h2>항목별 건수 <span class="muted small">— 누르면 그 항목의 발견 위치만 봅니다</span></h2>${typeChips(s.by_type, "")}</div>` : ""}
    <div class="tbl all"><div class="row wrap" style="padding:10px 14px;border-bottom:1px solid var(--line);row-gap:6px"><strong class="grow" style="white-space:nowrap">위험도 높은 발견 위치</strong>
      <span class="muted small" id="sumNote"></span>
      ${single ? "" : `<button class="btn sm" data-foldall title="펼친 파일을 모두 접습니다">모두 접기</button>`}
      <button class="btn sm" id="btnAllRows">전체 발견 위치 보기 (${fmt(s.findings_total)}건)</button></div>
      <div class="filters-wrap sticky" id="sumFilters">${filtersHtml({ noGroup: true, byFile: !single })}</div>
      ${tableHead(true)}<div id="rows"></div><div id="sumMore"></div></div>`;
  // 요약에도 거름 상자 (D-118 ①): 위험도·등급·검토 결과·검색으로 20줄을 다시 뽑음. 파일별로 묶으면 파일마다 위험도 높은 3줄까지
  const reload = async () => {
    // 위험도 높은 파일 20개(파일마다 3줄) — 첫 파일만 펼치고 나머지는 머리줄만 (사용자 결정 2026-12-02, 0.5.27)
    const byFile = !single && S.byFile !== false, per = byFile ? SUM_PER_FILE : 0;
    const r = await call("get_findings", null, "", S.pane.grade || "", 0, byFile ? SUM_FILES * SUM_PER_FILE : SUM_ROWS, S.pane.text || "", true,
      S.pane.risk || "", S.pane.review || "", single ? "" : byFile ? "byfile" : "risk", per, 0, byFile ? SUM_FILES : 0);
    S.pane.lastFi = null;
    $("rows").innerHTML = rowsHtml(r.items, true, byFile, S.pane, per) || `<div class="empty">조건에 맞는 검출이 없습니다</div>`;
    if (byFile) openFirstFile();
    stickHead("#sumFilters");                  // 요약에서도 거름 상자·표 제목을 위에 고정 (2차 심층 QA ⑦, D-123)
    applyCols();
    S.rows = r.items;
    const restFiles = byFile ? Math.max(0, (r.total_files || 0) - SUM_FILES) : 0;
    $("sumMore").innerHTML = restFiles ? `<div class="fmore">그 밖의 검출 파일 ${fmt(restFiles)}개 — <button class="btn sm" data-allrows>전체 발견 위치 보기</button></div>` : "";
    $("sumNote").textContent = `${single ? `앞 ${SUM_ROWS}줄` : byFile ? `위험도 높은 파일 ${fmt(Math.min(SUM_FILES, r.total_files || 0))}개 · 머리줄을 누르면 펼치고 다시 누르면 접음 · 파일마다 ${SUM_PER_FILE}줄까지` : `위험도 높은 순 ${SUM_ROWS}줄`} · 같은 파일의 같은 값은 한 줄로 묶음 · 검출 ${fmt(s.findings_total)}건 (서로 다른 값 ${fmt(s.distinct_values || 0)}개)`
      + (S.pane.risk === "ABC" && lowN ? ` · 낮은 위험도(D·E: IP 주소 등) ${fmt(lowN)}건은 빼고 보여 줌 — 위험도에서 '모든 위험도'를 고르면 함께 봅니다` : "");
  };
  bindPane();
  bindFilters(reload);
  bindNextSteps();
  await reload();
  // 전체 발견 위치는 모든 위험도로 (요약의 기본 'D·E 빼기'는 넘기지 않음 — 사용자가 고른 다른 위험도만 넘김)
  const goAll = () => { S.sel = "all"; S.pane = { type: "", grade: "", text: "", offset: 0, total: 0, page: 1, group: groupOn(), risk: S.pane.risk === "ABC" ? "" : S.pane.risk || "" }; renderPane(); };
  const ar = $("btnAllRows"); if (ar) ar.onclick = goAll;
  $("sumMore").onclick = (e) => { if (e.target.closest("[data-allrows]")) goAll(); };
}
function tableHead(all) {
  const grip = (k, n) => `<button class="colgrip" data-col="${k}" aria-label="${n} 칸 너비 조절" title="끌어서 '${n}' 칸 너비를 바꿉니다 · 두 번 누르면 내용에 맞춤"></button>`;
  return `<div class="th"><span>등급${grip("grade", "등급")}</span><span>항목${grip("type", "항목")}</span><span>${all && S.byFile === false ? "파일 · 위치" : "위치"}${grip("loc", "위치")}</span><span title="줄을 펼쳐 [검출 값 보기]로 한 건씩 확인할 수 있습니다">가린 값${grip("val", "가린 값")}</span><span>근거</span></div>`;
}
// ------------------------------------------------------------------ 결과 표의 칸 너비 (D-208)
const COLS = ["grade", "type", "loc", "val"], COL_MIN = 60, LAST_COL_MIN = 100;
let saveColT;
// 손잡이로 정한 너비가 있으면 그대로(창이 좁으면 근거 칸이 남게 줄임), 없으면 '위치'는 보이는 내용만큼만 — 남는 자리는 근거가 씀
function applyCols() {
  const tbl = document.querySelector("#pane .tbl"), th = tbl && tbl.querySelector(".th");
  if (!th || getComputedStyle(th).display === "none") return;
  const w = (S.settings || {}).col_widths || {}, cells = [...th.children];
  COLS.forEach((k) => tbl.style.removeProperty("--cw-" + k));
  const cs = getComputedStyle(th), total = th.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight) - 8 * COLS.length;
  const now = COLS.map((k, i) => cells[i].getBoundingClientRect().width);
  const want = COLS.map((k, i) => w[k] || (k === "loc" ? Math.min(now[i], fitCol(tbl, i)) : now[i]));
  let over = want.reduce((a, b) => a + b, 0) + LAST_COL_MIN - total;
  const shrink = (i, least) => { if (over > 0) { const cut = Math.min(over, Math.max(0, want[i] - least)); want[i] -= cut; over -= cut; } };
  if (over > 0) [0, 1, 3].forEach((i) => { if (!w[COLS[i]]) shrink(i, fitCol(tbl, i)); });          // 좁은 창: 먼저 빈자리가 있는 칸을 내용만큼 줄이고
  [3, 2, 1, 0].forEach((i) => shrink(i, 90)); [3, 2, 1, 0].forEach((i) => shrink(i, COL_MIN));     // 그래도 모자라면 고르게
  COLS.forEach((k, i) => tbl.style.setProperty("--cw-" + k, Math.round(want[i]) + "px"));
}
// 한 칸이 가질 수 있는 가장 큰 너비: 근거 칸을 최소로 줄인 만큼까지 — 다른 칸을 찌그러뜨리지 않음
function colRoom(th, i) { const w = (n) => th.children[n].getBoundingClientRect().width; return w(i) + Math.max(0, w(COLS.length) - LAST_COL_MIN); }
// 그 칸에서 지금 보이는 줄의 가장 긴 내용 너비 (내용을 잘라 보여 주므로 글자 너비를 따로 잼)
function fitCol(tbl, i) {
  let m = 90;
  const r = document.createRange();
  tbl.querySelectorAll(".th, #rows .tr").forEach((row) => {
    const c = row.children[i];
    if (!c || !c.getClientRects().length) return;
    const wrap = getComputedStyle(c), pad = parseFloat(wrap.paddingLeft) || 0;
    const parts = row.classList.contains("th") ? [c.firstChild] : c.children.length ? [...c.children] : [c];
    parts.forEach((x) => { r.selectNodeContents(x); m = Math.max(m, r.getBoundingClientRect().width + pad); });
  });
  return Math.ceil(m) + 6;
}
function saveCols(w) {
  S.settings = Object.assign({}, S.settings, { col_widths: w });
  applyCols();
  clearTimeout(saveColT);
  saveColT = setTimeout(async () => { try { S.settings = await call("save_settings", S.settings); } catch (_) { /* 저장 못 해도 지금 화면은 유지 */ } }, 300);
}
function setCol(k, v, max) { return Object.assign({}, S.settings.col_widths, { [k]: Math.round(Math.max(COL_MIN, Math.min(v, max))) }); }
document.addEventListener("pointerdown", (e) => {
  const g = e.target.closest && e.target.closest(".colgrip");
  if (!g || e.button !== 0) return;
  e.preventDefault(); g.focus({ preventScroll: true }); g.setPointerCapture(e.pointerId);
  const x0 = e.clientX, w0 = g.parentElement.getBoundingClientRect().width, k = g.dataset.col, max = colRoom(g.closest(".th"), COLS.indexOf(k));
  let last = null;
  g.classList.add("drag"); document.body.classList.add("resizing");
  const move = (ev) => { if (last === null && Math.abs(ev.clientX - x0) < 3) return; last = setCol(k, w0 + ev.clientX - x0, max); S.settings = Object.assign({}, S.settings, { col_widths: last }); applyCols(); };
  const up = () => {
    g.removeEventListener("pointermove", move); g.removeEventListener("pointerup", up); g.removeEventListener("pointercancel", up);
    g.classList.remove("drag"); document.body.classList.remove("resizing");
    if (last) saveCols(last);
  };
  g.addEventListener("pointermove", move); g.addEventListener("pointerup", up); g.addEventListener("pointercancel", up);
});
document.addEventListener("dblclick", (e) => {
  const g = e.target.closest && e.target.closest(".colgrip"); if (!g) return;
  const i = COLS.indexOf(g.dataset.col);
  saveCols(setCol(COLS[i], fitCol(g.closest(".tbl"), i), colRoom(g.closest(".th"), i)));
});
document.addEventListener("keydown", (e) => {
  const g = e.target.closest && e.target.closest(".colgrip"); if (!g) return;
  const cur = g.parentElement.getBoundingClientRect().width, step = e.shiftKey ? 60 : 20;
  if (e.key === "Home") { e.preventDefault(); saveCols({}); return; }          // 모든 칸을 처음(자동)으로
  if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
  e.preventDefault(); saveCols(setCol(g.dataset.col, cur + (e.key === "ArrowRight" ? step : -step), colRoom(g.closest(".th"), COLS.indexOf(g.dataset.col))));
});
window.addEventListener("resize", () => applyCols());
// '첫 위치만 오탐'이 무슨 뜻인지 불분명하다는 지적 (D-118 ③): 묶인 줄의 맨 앞 위치를 버튼에 직접 적음
function shortLoc(loc) {
  const [, pos] = splitLoc(loc || "");
  const t = pos || loc || "";
  return t.length > 26 ? t.slice(0, 25) + "…" : t;
}
// 오탐 버튼에 마우스를 올리면 나오는 설명 (범위 차이)
const FP_TIP = {
  location: "범위: 이 파일의 이 위치 한 곳만.\n같은 값이 다른 줄·다른 파일에 있으면 그대로 검출합니다.\n파일 내용이 바뀌면 다시 검사합니다.\n예) 이 줄의 번호는 주문번호라 개인정보가 아님",
  file_value: "범위: 이 파일 안에서 같은 값이 나온 위치 모두.\n다른 파일의 같은 값은 그대로 검출합니다.",
  file_type: "범위: 이 파일 안에서 같은 항목(예: IP 주소)으로 검출된 위치 모두.\n다른 항목·다른 파일은 그대로 검출합니다.\n기술 문서·화면 녹화의 IP 주소처럼 한 파일에 같은 종류 오탐이 많을 때 씁니다.",
  value: "범위: 모든 파일·앞으로의 검사 전부.\n이 값은 어디에 있어도 검출하지 않습니다.\n회사 대표번호·공용 메일·시험용 번호처럼 개인정보가 아닌 값에만 쓰세요.\n원문 대신 가린 값과 지문만 이 PC에 저장합니다.",
};
// '개인정보 맞음' 버튼 설명 (D-84)
const OK_TIP = {
  location: "범위: 이 파일의 이 위치 한 곳만.\n사람이 보고 개인정보가 맞다고 확인한 것으로 적습니다(등급은 그대로).\n파일 내용이 바뀌면 확인이 풀립니다.",
  file_value: "범위: 이 파일 안에서 같은 값이 나온 위치 모두.",
  file_type: "범위: 이 파일 안에서 같은 항목으로 검출된 위치 모두.",
  value: "범위: 모든 파일·앞으로의 검사 전부.\n이 값은 어디서 나와도 '개인정보 맞음'으로 적습니다.\n원문 대신 가린 값과 지문만 이 PC에 저장합니다.",
};
// [검출 값 보기] (D-45): 한 건만, 파일에서 다시 읽어, 15초 동안. 값은 화면 요소에만 두고 저장하지 않는다
const REVEAL_SEC = 15;
function revealHtml(x) {
  if (S.settings && S.settings.allow_reveal === false)
    return `<div class="reveal"><b>검출 값</b> <span class="muted small">검출 값 보기가 꺼져 있습니다 (설정 › 결과 기준)</span></div>`;
  return `<div class="reveal" data-rv-fi="${x.file_index}" data-rv-seq="${x.seq}"><b>검출 값</b>
    <button class="btn sm" data-reveal="1" title="파일을 다시 읽어 이 한 건의 원래 값과 앞뒤 문맥을 ${REVEAL_SEC}초 동안 보여 줍니다. 저장·기록되지 않습니다.">검출 값 보기</button>
    <span class="muted small">파일을 다시 읽어 이 한 건만 ${REVEAL_SEC}초 동안 보여 줍니다</span></div>`;
}
function hideReveal(box) {
  if (!box) return;
  clearInterval(box._t); box._t = null;
  if (!box.isConnected) return;               // 화면이 바뀌어 이미 사라진 경우
  const x = { file_index: box.dataset.rvFi, seq: box.dataset.rvSeq };
  box.outerHTML = revealHtml(x);
}
function hideAllReveals() { document.querySelectorAll(".reveal.on").forEach(hideReveal); }
async function showReveal(box) {
  const btn = box.querySelector("[data-reveal]"); if (btn) { btn.disabled = true; btn.textContent = "읽는 중…"; }
  let r;
  try { r = await call("reveal_value", +box.dataset.rvFi, +box.dataset.rvSeq); } catch (e) { r = { error: "읽지 못했습니다" }; }
  if (!r || !r.ok) {
    box.innerHTML = `<b>검출 값</b> <span class="small rv-err">${esc((r && r.error) || "읽지 못했습니다")}</span>`;
    return;
  }
  let left = REVEAL_SEC;
  box.classList.add("on");
  box.innerHTML = `<b>검출 값</b> <code class="rv-val"></code> <button class="btn sm" data-unreveal="1">지금 가리기</button> <span class="muted small rv-left"></span>
    <br><b>앞뒤 문맥</b> <span class="rv-ctx"><span></span><mark></mark><span></span></span>`;
  // 파일에서 읽은 값은 HTML로 해석되지 않게 textContent로만 넣는다
  box.querySelector(".rv-val").textContent = r.value;
  const ctx = box.querySelectorAll(".rv-ctx > *");
  ctx[0].textContent = r.before; ctx[1].textContent = r.value; ctx[2].textContent = r.after;
  const tick = () => { box.querySelector(".rv-left").textContent = `${left}초 뒤 다시 가림`; if (left-- <= 0) hideReveal(box); };
  tick(); box._t = setInterval(tick, 1000);
  r.value = r.before = r.after = "";
}
// 압축·메일 안 위치 '안의 경로 › 3번째 줄' → [안의 경로, 3번째 줄] (화면에서 두 줄로 나눠 보여 줌)
const LOC_SEP = " › ";
function splitLoc(loc) {
  const s = String(loc || ""), i = s.lastIndexOf(LOC_SEP);
  return i < 0 ? ["", s] : [s.slice(0, i), s.slice(i + LOC_SEP.length)];
}
// 긴 안의 경로는 앞쪽 폴더를 줄여 끝의 파일 이름이 보이게: '…/workflows/deploy.yml' (전체는 마우스를 올리면)
function shortPath(p, max) {
  if (p.length <= max) return p;
  const parts = p.split("/");
  let out = parts.pop();
  while (parts.length && out.length + parts[parts.length - 1].length + 1 <= max) out = parts.pop() + "/" + out;
  return "…/" + out;
}
function locSummary(locs, n) {
  // 안의 경로가 모두 같으면 경로는 한 번만: 'a.zip 안/명단.txt › 13·16번째 줄 (2곳)'
  const parts = locs.map(splitLoc), pre = parts[0][0];
  if (pre && parts.every((p) => p[0] === pre)) return pre + LOC_SEP + locSummary(parts.map((p) => p[1]), n);
  // '13번째 줄' · '16번째 줄' → '13·16번째 줄'처럼 짧게. 형식이 다르면 앞 두 개만 보여 준다
  const m = locs.map((l) => /^(\d+)(번째 [^,]+)/.exec(l));
  if (m.every((x) => x && x[2] === m[0][2])) {
    const nums = m.map((x) => x[1]);
    return `${nums.slice(0, 4).join("·")}${nums.length > 4 ? "…" : ""}${m[0][2]} (${fmt(n)}곳)`;
  }
  return `${locs.slice(0, 2).join(", ")}${n > 2 ? " …" : ""} (${fmt(n)}곳)`;
}
// 위험도 높은 항목(A 고유식별정보·B 금융·인증정보)은 항목 이름을 색 알약으로 — 한눈에 알아보게 (사용자 요청 2026-12-01)
function riskName(x) {
  const c = x.category === "A" ? "risk-a" : x.category === "B" ? "risk-b" : "";
  return c ? `<span class="riskpill ${c}" title="${esc(x.category)} ${esc((S.info.categories[x.category] || {}).name || "")} · 위험도 ${esc(x.risk)}">${esc(x.type_name)}</span>` : esc(x.type_name);
}
// 발견 위치를 파일별로 묶어 그림 (D-118 ⑤): 파일마다 머리줄 하나 — [파일 위치]·[파일 열기]·[결과 상세]·[조치 ▾]는 여기에만 (D-119·D-120)
function fileHeadHtml(fi, shown) {
  const f = fileOf(fi) || {};
  const types = Object.entries(f.counts || {}).filter((e) => e[1] > 0)
    .sort((a, b) => typeCat(a[0]).localeCompare(typeCat(b[0])) || b[1] - a[1]).slice(0, 3)     // 위험도 높은 항목 먼저 (D-119 A3)
    .map(([t, n]) => `${esc((S.info.catalog.find((c) => c.id === t) || {}).name || t)} ${fmt(n)}`).join(" · ");
  const types2 = types.split(" · ").slice(0, 2).join(" · ");     // 머리줄은 한 줄로 짧게 (0.5.27)
  // 요약·전체 목록에서 바로 조치 (D-119): 파일 상세와 같은 조치 메뉴·확인 창. 조치를 마친 파일은 메뉴 없음
  const act = !S.scanning && f.status && f.status !== "removed" ? `<div class="menu-wrap"><button class="btn sm primary" id="fhAct-${fi}" data-fmenu-btn="${fi}" aria-haspopup="true" aria-expanded="false" title="이 파일을 암호화 보관·삭제·예외 처리합니다 (누르면 확인 창이 먼저 뜹니다)">조치 ▾</button>
        <div class="menu right" id="fhMenu-${fi}" data-fmenu="${fi}" role="menu" hidden>${actionMenu(f.status === "excepted", f.total ? fi : undefined)}</div></div>` : "";
  return `<div class="fhead" data-fhead="${fi}" title="머리줄을 누르면 펼치고, 다시 누르면 접습니다">
      <button class="fh-toggle" data-fhtoggle="${fi}" aria-expanded="false" aria-label="${esc(f.name || "")} 펼치기·접기">▸</button>
      <span class="fh-name" title="${esc(f.path || "")}"><b>${esc(f.name || "")}</b> <span class="muted small">${esc(dirName(f.path || ""))}</span></span>
      <span class="fh-meta small" title="검출 ${fmt(f.total || 0)}건${types ? ` · ${esc(types)}` : ""}">검출 ${fmt(f.total || 0)}건${f.max_risk ? ` · 최고 위험도 ${esc(f.max_risk)}` : ""}${types2 ? ` · ${types2}` : ""}</span>
      <span class="fh-btns"><button class="btn sm loc" data-folder="${esc(f.path || "")}">파일 위치</button><button class="btn sm" data-open="${esc(f.path || "")}">파일 열기</button><button class="btn sm" data-gofile="${fi}" title="이 파일의 검사 결과(검출 전부)를 보고, 한 건씩 검토하거나 파일을 조치합니다">결과 상세</button>${act}</span></div>`;
}
function rowsHtml(items, all, byFile, st, perFile) {
  if (!byFile) return items.map((x) => rowHtml(x, all, false)).join("");
  let html = "", open = false;
  const counts = {};
  if (perFile) for (const x of items) counts[x.file_index] = (counts[x.file_index] || 0) + 1;
  for (const x of items) {
    if (x.file_index !== st.lastFi) {
      if (open) html += moreNote(st.lastFi) + "</div>";
      html += fileHeadHtml(x.file_index, perFile ? counts[x.file_index] : 0) + `<div class="fgrp" data-fgrp="${x.file_index}" hidden>`;
      open = true; st.lastFi = x.file_index;
    } else if (!open) { html += `<div class="fgrp" data-fgrp="${x.file_index}" hidden>`; open = true; }     // 앞 쪽에서 이어지는 같은 파일
    html += rowHtml(x, all, true);
  }
  return html + (open ? moreNote(st.lastFi) + "</div>" : "");
  // 펼친 파일 맨 아래: 위험도 높은 몇 줄만 보였으면 나머지는 [결과 상세]로 (머리줄에서 옮김, 0.5.27)
  function moreNote(fi) {
    const n = counts[fi] || 0, f = fileOf(fi) || {};
    return perFile && f.total > n ? `<div class="fmore muted small">위험도 높은 ${fmt(n)}줄까지만 보임 — 나머지 ${fmt(f.total - n)}건은 <button class="link" data-gofile="${fi}">결과 상세</button>에서</div>` : "";
  }
}
// 표의 한 열이 통째로 오탐(또는 맞음)일 때 한 번에 (D-201). 기준(열·항목)과 건수를 단추에 적음
function colName(col) { const m = /열 '(.*)'\)?$/.exec(col || ""); return m ? `'${m[1]}' 열` : splitLoc(col)[1]; }
function colCount(x, kind) { const f = fileOf(x.file_index) || {}; return `${fmt(kind === "ok" ? x.col_total : x.col_count)}건${f.truncated ? " 이상" : ""}`; }
function colBtn(x, kind) {
  if (!x.col || (kind === "ok" ? x.col_total : x.col_count) < 2) return "";
  return `<button class="btn sm" data-${kind}="file_col" data-fi="${x.file_index}" data-seq="${x.seq}" title="${esc(`범위: 이 파일의 ${colName(x.col)}에서 나온 '${x.type_name}' 검출 모두.\n다른 열·다른 항목·다른 파일은 그대로입니다.`)}">${esc(colName(x.col))}의 ${esc(x.type_name)} 모두 ${kind === "ok" ? "맞음" : "오탐"} (${colCount(x, kind)})</button>`;
}
function rowHtml(x, all, inGroup) {
  const i = S.rowSeq = (S.rowSeq || 0) + 1;
  const grp = x.group_count > 1, rep = x.repeat_in_file || 0;
  // 이 파일의 같은 항목 수 (3차 검토 ①: 'IP 주소 모두 오탐'처럼 항목 단위로 한꺼번에) — 2건 이상일 때만 단추
  const ff = fileOf(x.file_index), nType = ff ? (ff.counts || {})[x.type_id] || 0 : 0;
  const nTypeAll = nType + (ff ? (ff.fp_types || {})[x.type_id] || 0 : 0);   // '맞음'은 오탐 처리한 것도 바꿈 (D-127 N-1)
  const tn = esc(x.type_name || "");
  const fpBtns = !x.fp && x.seq !== undefined ? `<div class="acts">
        <button class="btn sm" data-fp="location" data-fi="${x.file_index}" data-seq="${x.seq}" title="${esc(FP_TIP.location)}">${grp ? `'${esc(shortLoc(x.location))}'만 오탐` : "이 위치만 오탐"}</button>
        ${rep > 1 ? `<button class="btn sm" data-fp="file_value" data-fi="${x.file_index}" data-seq="${x.seq}" title="${esc(FP_TIP.file_value)}">이 파일의 같은 값 모두 오탐 (${fmt(rep)}곳)</button>` : ""}
        ${nType > 1 ? `<button class="btn sm" data-fp="file_type" data-fi="${x.file_index}" data-seq="${x.seq}" title="${esc(FP_TIP.file_type)}">이 파일의 ${tn} 모두 오탐 (${fmt(nType)}건)</button>` : ""}
        ${colBtn(x, "fp")}
        <button class="btn sm" data-fp="value" data-fi="${x.file_index}" data-seq="${x.seq}" title="${esc(FP_TIP.value)}">이 값은 항상 제외</button>
        <span class="muted small">오탐으로 처리하면 검출 건수에서 빠지고, 설정 › 예외·오탐에서 되돌릴 수 있습니다</span></div>` : "";
  // 사람 검토 '개인정보 맞음' (D-84): 등급은 그대로 두고 검토 결과만 적는다. 오탐 처리한 줄도 '맞음'으로 바꿀 수 있다
  const okBtns = !x.ok && x.seq !== undefined ? `<div class="acts ok-acts">
        <button class="btn sm" data-ok="location" data-fi="${x.file_index}" data-seq="${x.seq}" title="${esc(OK_TIP.location)}">${grp ? `'${esc(shortLoc(x.location))}'만 개인정보 맞음` : "이 위치만 개인정보 맞음"}</button>
        ${rep > 1 || grp ? `<button class="btn sm" data-ok="file_value" data-fi="${x.file_index}" data-seq="${x.seq}" title="${esc(OK_TIP.file_value)}">이 파일의 같은 값 모두 맞음${rep > 1 ? ` (${fmt(rep)}곳)` : ""}</button>` : ""}
        ${nTypeAll > 1 ? `<button class="btn sm" data-ok="file_type" data-fi="${x.file_index}" data-seq="${x.seq}" title="${esc(OK_TIP.file_type)}">이 파일의 ${tn} 모두 맞음 (${fmt(nTypeAll)}건)</button>` : ""}
        ${colBtn(x, "ok")}
        <button class="btn sm" data-ok="value" data-fi="${x.file_index}" data-seq="${x.seq}" title="${esc(OK_TIP.value)}">이 값은 어디서나 맞음</button>
        <span class="muted small">사람이 확인한 결과를 따로 적습니다(등급은 그대로). '의심'만 있던 파일은 '검출'이 됩니다</span></div>` : "";
  const loc = grp ? locSummary(x.group_locations, x.group_count) : x.location;
  const [locPre, locPos] = splitLoc(loc);
  const preShort = shortPath(locPre, all ? 34 : 48);
  const locHtml = (cls) => (locPre ? `<span class="${cls} inner" title="${esc(locPre)}">${esc(preShort)} ›</span>` : "") +
    `<span class="${cls}${locPre ? " pos" : ""}" title="${esc(loc)}">${esc(locPos)}</span>`;
  const badges = (x.ok ? `<span class="rep okmark" title="${esc(x.ok)}">확인함</span>` : "") + (rep > 1 && !grp ? `<span class="rep" title="이 파일 안에 같은 값이 ${fmt(rep)}곳 있습니다">같은 값 ${fmt(rep)}곳</span>` : "") +
    (x.other_files ? `<span class="rep other" title="같은 값이 다른 파일 ${fmt(x.other_files)}개에도 있습니다">다른 파일 ${fmt(x.other_files)}개</span>` : "");
  const sameLocs = grp ? `<br><b>이 파일의 같은 값 위치 (${fmt(x.group_count)}곳)</b> ${x.group_locations.map((l) => esc(l)).join(" · ")}${x.group_count > x.group_locations.length ? ` 외 ${fmt(x.group_count - x.group_locations.length)}곳` : ""}`
    : rep > 1 ? `<br><b>이 파일의 같은 값</b> ${fmt(rep)}곳 — 이 파일의 결과 상세에서 [같은 값 묶어 보기]로 한 줄에 모아 볼 수 있습니다` : "";
  const others = x.other_files ? `<br><b>같은 값이 있는 다른 파일 (${fmt(x.other_files)}개)</b> ${x.other_file_list.map((o) =>
      `<button class="link" data-gofile="${o.index}" title="이 파일의 상세로 이동">${esc(o.name)}</button> <span class="muted small">${fmt(o.count)}곳</span>`).join(" · ")}${x.other_files > x.other_file_list.length ? ` 외 ${fmt(x.other_files - x.other_file_list.length)}개` : ""}` : "";
  return `<div class="tr${x.fp ? " fp" : ""}${grp ? " grp" : ""}" data-row="${i}" aria-expanded="false">
      <span>${x.fp ? `<span class="fpmark" title="${esc(x.fp)}">오탐 처리</span>` : gradeCell(x.grade)}</span>
      <span><button class="link" data-expand="${i}" aria-expanded="false" style="text-decoration:none;color:inherit;font-weight:600">${riskName(x)}</button></span>
      <span class="loc">${all && !inGroup ? `<span class="f" title="${esc(x.path)}">${esc(x.file_name)}</span>${locHtml("l")}` : locHtml("f")}</span>
      <span class="v" title="${esc(x.masked)}"><span class="vv">${esc(x.masked)}</span>${badges ? `<span class="badges">${badges}</span>` : ""}</span>
      <span class="ev" title="${esc(x.evidence.join(", "))}">${esc(x.evidence.join(", "))}</span>
    </div>
    <div class="more" data-more="${i}" hidden>
      <b>등급</b> ${GRADE[x.grade][1]} · <b>분류</b> ${esc(x.category)} ${esc(S.info.categories[x.category].name)} · <b>위험도</b> ${esc(x.risk)}<br>
      <b>근거</b> ${esc(x.evidence.join(", "))}<br>
      <b>근거 조문</b> ${esc(S.info.type_basis[x.type_id] || "")}<br>
      <b>같은 줄·행의 다른 검출</b> ${x.same_record && x.same_record.length ? x.same_record.map((y) => `${esc(y.type_name)} <code>${esc(y.masked)}</code>`).join(", ") + (x.same_record_total > x.same_record.length ? ` 외 ${fmt(x.same_record_total - x.same_record.length)}건` : "") + (x.combo ? " → 결합 식별 가능" : "") : "없음"}
      ${sameLocs}${others}
      ${x.seq !== undefined ? revealHtml(x) : ""}
      ${x.sensitive_tags.length ? `<br><b>민감정보 동반</b> ${esc(x.sensitive_tags.join(", "))}` : ""}
      ${all && !inGroup ? `<br><b>전체 경로</b> ${esc(x.path)} <button class="btn sm" data-open="${esc(x.path)}">파일 열기</button> <button class="btn sm loc" data-folder="${esc(x.path)}">파일 위치</button>` : ""}
      ${x.fp ? `<br><b>처리 상태</b> ${esc(x.fp)}` : ""}
      <br><b>검토 결과</b> ${x.ok ? esc(x.ok) : x.fp ? "오탐" : "검토 전"}
      ${fpBtns}${okBtns}
    </div>`;
}
function bindPane() {
  const pane = $("pane");
  pane.onclick = async (e) => {
    const fhd = e.target.closest(".fhead");
    if (fhd && (e.target.closest("[data-fhtoggle]") || !e.target.closest("button, a, input, .menu-wrap"))) {
      // 파일 머리줄을 누르면 펼치고 다시 누르면 접음 — 다른 파일이 펼쳐져 있어도 그대로 둠(나란히 비교, 0.5.27)
      e.stopPropagation();
      const fi = fhd.dataset.fhead, t = fhd.querySelector("[data-fhtoggle]");
      setFileOpen(fi, t.getAttribute("aria-expanded") !== "true");
      return;
    }
    const fall = e.target.closest("[data-foldall]");
    if (fall) { e.stopPropagation(); pane.querySelectorAll(".fhead").forEach((h) => setFileOpen(h.dataset.fhead, false)); fall.closest(".tbl").scrollIntoView({ block: "start" }); return; }
    const pg = e.target.closest("[data-page]");
    if (pg && !pg.disabled) { e.stopPropagation(); S.pane.page = +pg.dataset.page; await S.pane.loadPage(); const t = $("pgTop"); if (t) t.closest(".tbl").scrollIntoView({ block: "start" }); return; }
    const fo = e.target.closest("[data-folder]"), op = e.target.closest("[data-open]");
    if (fo || op) {
      e.stopPropagation();
      const r = await call(fo ? "open_folder" : "open_file", (fo || op).dataset[fo ? "folder" : "open"]);
      if (r && r.error) toast(r.error, 4500);
      return;
    }
    const rv = e.target.closest("[data-reveal]"), urv = e.target.closest("[data-unreveal]");
    if (rv) { e.stopPropagation(); return showReveal(rv.closest(".reveal")); }
    if (urv) { e.stopPropagation(); return hideReveal(urv.closest(".reveal")); }
    if (e.target.closest(".reveal")) return;
    const gf = e.target.closest("[data-gofile]");
    if (gf) {                                  // 요약의 기본 위험도(D·E 빼기)는 파일 상세로 넘기지 않음 (D-119 B3)
      e.stopPropagation(); const risk = S.sel === "summary" ? "" : S.pane.risk || "";
      S.sel = +gf.dataset.gofile; S.pane = { type: "", grade: "", text: "", offset: 0, total: 0, group: groupOn(), risk }; renderFileList(); return renderPane();
    }
    const fmb = e.target.closest("[data-fmenu-btn]");
    if (fmb) { e.stopPropagation(); return toggleMenu(fmb.id, "fhMenu-" + fmb.dataset.fmenuBtn); }
    const fpb = e.target.closest("[data-fp]");
    if (fpb) { e.stopPropagation(); return confirmFp(fpb.dataset.fp, +fpb.dataset.fi, +fpb.dataset.seq, fpb.closest(".more")); }
    const okb = e.target.closest("[data-ok]");
    if (okb) { e.stopPropagation(); document.querySelectorAll(".menu").forEach((m) => (m.hidden = true)); return confirmOk(okb.dataset.ok, +okb.dataset.fi, +okb.dataset.seq); }
    const am = e.target.closest("[data-act]");
    if (am) {                                  // 파일 머리줄의 메뉴면 그 파일, 아니면 지금 보는 파일
      e.stopPropagation(); document.querySelectorAll(".menu").forEach((m) => (m.hidden = true));
      const fm = am.closest("[data-fmenu]");
      return confirmAction(am.dataset.act, [fm ? +fm.dataset.fmenu : S.sel]);
    }
    const amb = e.target.closest("#btnFileAct");
    if (amb) { e.stopPropagation(); return toggleMenu("btnFileAct", "fileActMenu"); }
    if (e.target.closest(".acts")) return;
    const ty = e.target.closest("[data-type]");
    if (ty) {
      const cur = S.pane.type === ty.dataset.type ? "" : ty.dataset.type;
      if (S.sel === "summary") { S.sel = "all"; }
      // 고른 항목이 위험도 거름 범위 밖이면 위험도 거름을 풂 (빈 결과가 되지 않게)
      const risk = cur && S.pane.risk && !S.pane.risk.includes(typeCat(cur)) ? "" : S.pane.risk;
      S.pane = Object.assign({}, S.pane, { type: cur, offset: 0, page: 1, risk });
      return renderPane();
    }
    const row = e.target.closest("[data-row]");
    if (row) {
      const id = row.dataset.row, more = pane.querySelector(`[data-more="${id}"]`), open = more.hidden;
      more.hidden = !open; row.setAttribute("aria-expanded", String(open));
      if (!open) more.querySelectorAll(".reveal.on").forEach(hideReveal);   // 접으면 바로 가림
      const b = row.querySelector("[data-expand]"); if (b) b.setAttribute("aria-expanded", String(open));
    }
  };
}

// 위험도 거름: 분류 기호만으로는 뜻이 잘 안 보여 위험도 말과 분류를 함께 적는다
const RISK_OPTS = [["A", "매우 높음 (A 고유식별)"], ["AB", "높음 이상 (A·B)"], ["ABC", "보통 이상 (A·B·C)"]];
const typeCat = (id) => ((S.info.catalog.find((t) => t.id === id) || {}).category || "");
// '같은 값 묶어 보기'는 기본으로 켬 — 한눈에 간략히 보고, 필요하면 체크를 풀어 모두 봄 (사용자 결정 2026-12-03, D-125)
const groupOn = () => S.groupPref !== false;
function filtersHtml(opt = {}) {
  return `<div class="filters${opt.sticky ? " sticky" : ""}">
    ${opt.sort ? `<label class="sr" for="fSort">정렬</label><select id="fSort" title="검출을 보여 주는 순서"><option value="">위치 순 (파일 앞에서부터)</option><option value="risk" ${S.fileOrder === "risk" ? "selected" : ""}>위험도 순 (높은 것부터)</option></select>` : ""}
    <label class="sr" for="fRisk">위험도</label><select id="fRisk" title="개인정보 분류에 따른 위험도로 거릅니다 (A 고유식별정보·B 금융·인증정보·C 일반 개인정보)"><option value="">모든 위험도</option>${RISK_OPTS.map(([v, l]) => `<option value="${v}" ${S.pane.risk === v ? "selected" : ""}>${l}</option>`).join("")}</select>
    <label class="sr" for="fGrade">등급</label><select id="fGrade"><option value="">모든 등급</option>${["sure", "likely", "suspect"].map((g) => `<option value="${g}" ${S.pane.grade === g ? "selected" : ""}>${GRADE[g][0]} ${GRADE[g][1]}</option>`).join("")}</select>
    <label class="sr" for="fReview">검토</label><select id="fReview" title="사람이 검토한 결과로 거릅니다"><option value="">모든 검토 결과</option>${[["todo", "검토 전"], ["ok", "개인정보 맞음(확인함)"], ["fp", "오탐"]].map(([v, l]) => `<option value="${v}" ${S.pane.review === v ? "selected" : ""}>${l}</option>`).join("")}</select>
    <label class="sr" for="fText">검색</label><input id="fText" type="search" placeholder="파일·위치·가린 값·근거 검색" title="파일 이름·위치, 가린 값의 보이는 부분(예: 5678), 판정 근거 낱말로 찾습니다" value="${esc(S.pane.text)}">
    ${opt.noGroup ? "" : `<label class="check small" title="같은 파일·같은 항목·같은 값을 한 줄로 모읍니다"><input type="checkbox" id="fGroup" ${S.pane.group ? "checked" : ""}> 같은 값 묶어 보기</label>`}
    ${opt.byFile ? `<label class="check small" title="파일마다 머리줄을 두고 그 아래에 검출을 모읍니다. [파일 위치]는 파일마다 한 번 (끄면 위험도 순 한 줄 목록, [파일 위치]는 줄을 펼쳤을 때)"><input type="checkbox" id="fByFile" ${S.byFile !== false ? "checked" : ""}> 파일별로 묶기</label>` : ""}
    ${opt.foldAll ? `<button class="btn sm" data-foldall title="펼친 파일을 모두 접습니다">모두 접기</button>` : ""}</div>`;
}
function bindFilters(reload) {
  $("fGrade").onchange = () => { S.pane.grade = $("fGrade").value; reload(); };
  $("fRisk").onchange = () => {
    S.pane.risk = $("fRisk").value;
    if (S.sel === "summary") S.sumRisk = S.pane.risk;      // 요약에서 고른 위험도는 요약에 계속 (D-119 B3)
    if (S.pane.type && S.pane.risk && !S.pane.risk.includes(typeCat(S.pane.type))) S.pane.type = "";   // 범위 밖 항목은 풂
    renderPane();                         // 항목 단추도 위험도 범위에 맞게 다시 그림
  };
  if ($("fGroup")) $("fGroup").onchange = () => { S.pane.group = S.groupPref = $("fGroup").checked; S.pane.page = 1; reload(); };   // 고른 것은 다른 화면에서도 유지
  if ($("fSort")) $("fSort").onchange = () => { S.fileOrder = $("fSort").value; reload(); };   // 다른 파일로 가도 고른 정렬 유지
  if ($("fByFile")) $("fByFile").onchange = () => { S.byFile = $("fByFile").checked; S.pane.page = 1; renderPane(); };   // 표 머리도 바뀜
  $("fReview").onchange = () => { S.pane.review = $("fReview").value; reload(); };
  let t; $("fText").oninput = () => { clearTimeout(t); t = setTimeout(() => { S.pane.text = $("fText").value.trim(); reload(); }, 250); };
  // 파일 머리의 '민감정보 동반: 범죄경력' 을 누르면 그 표시가 붙은 검출만 (D-224). 다른 거름은 풀어 빠지는 것이 없게
  document.querySelectorAll("#pane [data-sens]").forEach((b) => { b.onclick = () => {
    Object.assign(S.pane, { text: "민감정보 동반: " + b.dataset.sens, type: "", grade: "", risk: "", review: "", page: 1 });
    renderPane();
  }; });
}
// ------------------------------------------------------------------ 쪽 나누기 (0.5.27, 사용자 결정 2026-12-02)
// 스크롤이 끝없이 길어지지 않게 [더 보기] 대신 게시판처럼 쪽 번호: '‹ 이전 1 2 3 … 23 다음 ›   1~100 / 2,215건'
const ROWS_PER_PAGE = 100, FILES_PER_PAGE = 20, ALL_PER_FILE = 10;
const SUM_FILES = 20, SUM_PER_FILE = 3, SUM_ROWS = 50;
function pageList(cur, last) {
  if (last <= 7) return Array.from({ length: last }, (_, i) => i + 1);
  const out = [1];
  for (let i = Math.max(2, cur - 1); i <= Math.min(last - 1, cur + 1); i++) out.push(i);
  if (cur <= 3) out.push(2, 3, 4);
  if (cur >= last - 2) out.push(last - 3, last - 2, last - 1);
  out.push(last);
  const u = [...new Set(out)].filter((n) => n >= 1 && n <= last).sort((a, b) => a - b), res = [];
  u.forEach((n, i) => { if (i && n - u[i - 1] > 1) res.push(0); res.push(n); });
  return res;
}
function pagerHtml(cur, last, from, to, total, unit, compact) {
  if (!total) return "";
  const nums = compact ? `<b class="pg-now">${fmt(cur)}/${fmt(last)}</b>`
    : pageList(cur, last).map((n) => n ? `<button class="pg${n === cur ? " on" : ""}" data-page="${n}" ${n === cur ? 'aria-current="page"' : ""}>${fmt(n)}</button>` : `<span class="pg-gap">…</span>`).join("");
  // 첫 쪽·끝 쪽 바로가기 (사용자 요청 2026-12-03): 기호 표기(왼쪽 목록)는 « », 한글 표기(결과 칸)는 '처음'·'마지막'
  return `<div class="pager${compact ? " compact" : ""}"><span></span><span class="pg-mid">
      <button class="pg" data-page="1" ${cur <= 1 ? "disabled" : ""} aria-label="첫 쪽" title="첫 쪽">${compact ? "«" : "« 처음"}</button>
      <button class="pg" data-page="${cur - 1}" ${cur <= 1 ? "disabled" : ""} aria-label="이전 쪽">‹${compact ? "" : " 이전"}</button>${nums}
      <button class="pg" data-page="${cur + 1}" ${cur >= last ? "disabled" : ""} aria-label="다음 쪽">${compact ? "" : "다음 "}›</button>
      <button class="pg" data-page="${last}" ${cur >= last ? "disabled" : ""} aria-label="끝 쪽" title="끝 쪽">${compact ? "»" : "마지막 »"}</button></span>
    <span class="pg-cnt">${fmt(from)}~${fmt(to)} / ${fmt(total)}${unit}</span></div>`;
}
// 파일 머리줄 펼침·접힘 (처음엔 첫 파일만 펼침)
function setFileOpen(fi, open) {
  document.querySelectorAll(`#pane [data-fhead="${fi}"]`).forEach((h) => {
    h.classList.toggle("open", open);
    const t = h.querySelector("[data-fhtoggle]"); t.setAttribute("aria-expanded", String(open)); t.textContent = open ? "▾" : "▸";
  });
  document.querySelectorAll(`#pane [data-fgrp="${fi}"]`).forEach((g) => (g.hidden = !open));
}
function openFirstFile() { const h = document.querySelector("#pane .fhead"); if (h) setFileOpen(h.dataset.fhead, true); }
// 전체 발견 위치·결과 상세: 지금 쪽(S.pane.page)만 그림. 파일별로 묶으면 파일 20개씩, 아니면 100줄씩
async function loadRows(fileIndex, all) {
  const byFile = all && S.byFile !== false;
  const seq = S.rowSeq = (S.rowSeq || 0) + 1;   // 큰 파일의 목록이 늦게 와서 그새 고른 다른 파일의 화면을 덮지 않게 (D-225)
  let page = Math.max(1, S.pane.page || 1), r;
  for (let tries = 0; tries < 2; tries++) {
    r = byFile
      ? await call("get_findings", null, S.pane.type, S.pane.grade, 0, FILES_PER_PAGE * ALL_PER_FILE, S.pane.text, !!S.pane.group, S.pane.risk || "", S.pane.review || "",
        "byfile", ALL_PER_FILE, (page - 1) * FILES_PER_PAGE, FILES_PER_PAGE)
      : await call("get_findings", fileIndex, S.pane.type, S.pane.grade, (page - 1) * ROWS_PER_PAGE, ROWS_PER_PAGE, S.pane.text, !!S.pane.group, S.pane.risk || "", S.pane.review || "",
        all ? "" : S.fileOrder === "risk" ? "risk" : "", 0);
    if (seq !== S.rowSeq || !$("rows")) return;
    const units = byFile ? r.total_files || 0 : r.total, last = Math.max(1, Math.ceil(units / (byFile ? FILES_PER_PAGE : ROWS_PER_PAGE)));
    if (page <= last) break;
    page = last;                                // 조치·거름으로 줄어 지금 쪽이 비면 마지막 쪽으로
  }
  S.pane.page = page;
  S.pane.lastFi = null;
  S.pageRows = r.items;                       // 확인 창에 항목 이름·건수를 보여 줄 때 씀
  $("rows").innerHTML = rowsHtml(r.items, all, byFile, S.pane, byFile ? ALL_PER_FILE : 0) || `<div class="empty">조건에 맞는 검출이 없습니다</div>`;
  if (byFile) openFirstFile();
  const per = byFile ? FILES_PER_PAGE : ROWS_PER_PAGE, units = byFile ? r.total_files || 0 : r.total;
  const last = Math.max(1, Math.ceil(units / per)), from = units ? (page - 1) * per + 1 : 0, to = Math.min(units, page * per);
  const unit = byFile ? `개 파일 (${r.grouped ? "같은 값 묶음 " : "검출 "}${fmt(r.total_all || 0)}${r.grouped ? "줄" : "건"})` : r.grouped ? "줄(같은 값 묶음)" : "건";
  $("pgTop").innerHTML = $("pgBot").innerHTML = pagerHtml(page, last, from, to, units, unit);
  stickHead("#pane .filters.sticky");
  applyCols();
  if (S.rv) paintReview();
}
// 표 제목도 거름 상자 바로 아래에 고정 (거름 상자는 위에 고정, 0.5.27·D-123)
function stickHead(sel) {
  const fl = document.querySelector(sel), th = document.querySelector("#pane .tbl .th");
  if (fl && th) th.style.cssText = `position:sticky;top:${fl.offsetHeight - 16}px;z-index:5`;
}

async function renderAllPane() {
  const s = S.summary;
  $("pane").innerHTML = `<div class="pane-head"><div class="ttl"><button class="link" id="backSum">← 전체 결과 요약</button>
      <div style="margin-top:6px"><strong>전체 발견 위치</strong></div><div class="path">${fmt(s.files_total)}개 파일 · 검출 ${fmt(s.findings_total)}건 · 파일 머리줄의 [파일 위치]로 탐색기에서 파일을 찾습니다</div></div></div>
    ${typeChips(s.by_type, S.pane.type, null, true)}
    ${filtersHtml({ byFile: true, foldAll: S.byFile !== false, sticky: true })}
    <div class="tbl all"><div id="pgTop"></div>${tableHead(true)}<div id="rows"></div><div id="pgBot"></div>
      <div class="foot"><span class="grow">줄을 누르면 판단 근거·근거 조문·검출 값 확인이 펼쳐집니다${S.byFile !== false ? " · 파일 머리줄을 누르면 펼치고 다시 누르면 접습니다" : ""}</span></div></div>`;
  $("backSum").onclick = () => { S.sel = "summary"; renderFileList(); renderPane(); };
  bindPane();
  S.pane.loadPage = () => loadRows(null, true);
  bindFilters(() => { S.pane.page = 1; return loadRows(null, true); });     // 거름을 바꾸면 1쪽부터
  await loadRows(null, true);                                               // 조치 뒤 다시 그릴 때는 보던 쪽 그대로
}

async function renderFilePane(index) {
  const f = fileOf(index);
  if (!f) { S.sel = "summary"; return renderPane(); }
  const st = { detected: "검출", need_check: "확인 필요", cannot: "검사 못함", clean: "미검출", excepted: "예외", removed: "조치 완료" }[f.status] || "";   // 3차 검토 B-1
  const tags = (f.is_pii_file ? `<span class="tag warn" title="${esc(f.pii_file_reason || "")}">개인정보파일 가능성</span>` : "") +
    (f.sensitive.length ? `<span class="tag danger">민감정보 동반: ${f.sensitive.map((c) => f.total ? `<button class="link" data-sens="${esc(c)}" title="이 표시가 붙은 검출만 아래 목록에 보여 줍니다">${esc(c)}</button>` : esc(c)).join(", ")}</span>` : "");
  const head = `<div class="pane-head"><div class="ttl">
      <div class="row wrap"><strong>${esc(f.name)}</strong><span class="badge b-${f.status}">${st}${f.total ? ` ${fmt(f.total)}건` : ""}</span>${tags}</div>
      <div class="path">${esc(f.path)} · ${esc(f.format || "")} · ${fmt(Math.ceil((f.size || 0) / 1024))}KB</div>
      ${f.real_path ? `<div class="path" title="고른 폴더 안의 연결 폴더를 따라가 찾은 파일입니다. 조치하면 실제 위치의 파일이 바뀝니다">실제 위치: ${esc(f.real_path)}</div>` : ""}
      ${f.pieces ? `<div class="path" title="같은 폴더의 나머지 조각까지 이어 읽었습니다. 조치하면 이 조각만 처리되고 나머지 조각은 남습니다">여러 조각으로 나눈 압축 — 조각 ${fmt(f.pieces)}개를 함께 검사함</div>` : ""}</div>
      ${f.total && !S.scanning ? `<button class="btn" id="btnReview" title="한 건씩 보며 글쇠로 맞음·오탐을 고릅니다 (O 맞음 · X 오탐 · ↓ 건너뛰기 · Ctrl+Z 되돌리기)">연속 검토</button>` : ""}
      <button class="btn" data-open="${esc(f.path)}">파일 열기</button>
      <button class="btn loc" data-folder="${esc(f.path)}">파일 위치</button>
      ${f.status !== "removed" ? `<div class="menu-wrap"><button class="btn primary" id="btnFileAct" aria-haspopup="true" aria-expanded="false">조치 ▾</button>
        <div class="menu right" id="fileActMenu" role="menu" hidden>${actionMenu(f.status === "excepted", f.total ? f.index : undefined)}</div></div>` : ""}</div>`;
  if (f.status === "excepted" || f.status === "removed") {
    const extra = f.status === "removed" ? "파일을 조치했습니다. 조치 내용은 엑셀 '조치 이력' 시트에 남습니다."
      : "예외로 표시한 파일이라 검사하지 않았습니다. 파일 내용이 바뀌면 다음 검사에서 다시 검사합니다. [조치 ▾] › 예외 해제로 되돌릴 수 있습니다.";
    $("pane").innerHTML = head + `<div class="notice"><strong>${esc(f.message)}</strong><br><span class="muted">${extra}</span></div>`;
    bindPane();
    return;
  }
  // 이름과 까닭은 200개까지만 받으므로 수는 안내 글에서 읽는다 (D-261)
  const zipMissed = Number((/(?:안 파일 중|건너뛴 파일) (\d+)개/.exec(f.message || "") || [])[1] || 0);
  // 압축 파일: 안에서 검사하지 못한 파일 목록 (D-50). 보여 줄 검출이 없으면 펼쳐 둔다 — 하나도 읽지 못한 압축에서도 (D-248)
  const zipNote = f.zip_skipped && f.zip_skipped.length ? `<details class="notice info zipskip"${f.total ? "" : " open"}><summary>압축 안에서 검사하지 못한 파일 ${fmt(Math.max(zipMissed, f.zip_skipped.length))}개${zipMissed > f.zip_skipped.length ? ` (이름은 ${fmt(f.zip_skipped.length)}개까지)` : ""}</summary>
      <ul>${f.zip_skipped.map((z) => `<li><b>${esc(z.name)}</b> — ${msgHtml(z.reason)}</li>`).join("")}</ul></details>` : "";
  if (f.status === "cannot" || f.status === "clean") {
    const drm = "<br><br>DRM(Fasoo 등)이 걸린 문서는 허용된 프로그램만 내용을 열 수 있습니다. 정보보안 담당자에게 PI-Scan을 DRM 허용(보안) 프로그램으로 등록해 달라고 요청하면 검사할 수 있습니다.";
    const note = f.status === "clean" ? esc(f.message || "이 파일에서는 개인정보가 발견되지 않았습니다.")
      : `<strong>검사하지 못했습니다</strong><br>${msgHtml(f.message)}${f.protected ? drm : ""}`;
    $("pane").innerHTML = head + `<div class="notice ${f.status === "cannot" ? "info" : ""}">${note}</div>` + zipNote;
    bindPane();
    return;
  }
  const byType = (S.summary ? S.summary.by_type : S.info.catalog.map((t) => ({ id: t.id, name: t.name, category: t.category, count: 0 })));
  const list = byType.filter((t) => f.counts[t.id]).map((t) => ({ id: t.id, name: t.name, category: t.category, count: f.counts[t.id] }));
  const partNote = f.partial ? `<div class="notice warnbox"><b>⚠ 일부만 검사했습니다</b> — ${esc(partialLong(f.partial))}</div>` : "";
  const vidNote = partNote + (f.video_report && f.video_report.length ? `<div class="notice info small"><b>동영상 검사</b> — ${f.video_report.map(esc).join(" · ")}</div>` : "");
  $("pane").innerHTML = head + `<div class="rvbar" id="rvBar" hidden></div>` + zipNote + vidNote + typeChips(list, S.pane.type, f.counts, true) +
    filtersHtml({ sort: true, sticky: true }) +
    `<div class="tbl"><div id="pgTop"></div>${tableHead(false)}<div id="rows"></div><div id="pgBot"></div>
      <div class="foot"><span class="grow">${f.truncated ? `${f.cut_total ? "상세를 앞쪽 일부만 기록 — 나눠서 검사하면 나머지도 볼 수 있음" : f.cut_files ? `안의 파일 ${fmt(f.cut_files)}개는 상세를 앞쪽 ${fmt(S.settings.max_findings_per_file)}건씩만 기록` : `상세는 앞쪽 ${fmt(S.settings.max_findings_per_file)}건만 기록`} (건수는 전체 집계) · ` : ""}줄을 누르면 판단 근거·근거 조문·검출 값 확인이 펼쳐집니다</span></div></div>`;
  bindPane();
  S.pane.loadPage = () => loadRows(index, false);
  bindFilters(() => { S.pane.page = 1; return loadRows(index, false); });
  if ($("btnReview")) $("btnReview").onclick = startReview;
  await loadRows(index, false);
}

// ------------------------------------------------------------------ 연속 검토 (D-201)
// 한 건씩 글쇠로 고르고 바로 다음 건으로. 고른 것은 그때그때 저장하고, 파일은 [검토 마침] 때 한 번만 다시 검사해 건수에 반영한다
async function startReview() {
  if (S.scanning) return;
  S.rv = { fi: S.sel, i: 0, marks: new Map(), hist: [], q: Promise.resolve(), was: S.pane.review || "", busy: true };
  S.pane.review = "todo"; S.pane.page = 1;
  try { await renderPane(); } finally { if (S.rv) S.rv.busy = false; }
}
const rvRows = () => [...document.querySelectorAll("#rows [data-row]")];
const rvCount = (v) => S.rv.hist.reduce((n, h) => n + (h.v === v ? h.seqs.length : 0), 0);
function paintReview() {
  const rv = S.rv, bar = $("rvBar"), rows = rvRows();
  if (!bar) return;
  rv.i = Math.max(0, Math.min(rv.i, rows.length - 1));
  bar.hidden = false;
  bar.innerHTML = `<strong>연속 검토</strong><span class="rvkeys"><kbd>O</kbd> 맞음 <kbd>X</kbd> 오탐 <kbd>↓</kbd> 건너뛰기 <kbd>↑</kbd> 이전 <kbd>Enter</kbd> 자세히 <kbd>Ctrl+Z</kbd> 되돌리기 <kbd>Esc</kbd> 마침</span>
    <span class="grow"></span><span id="rvCnt">맞음 ${fmt(rvCount("ok"))} · 오탐 ${fmt(rvCount("fp"))}</span>
    <button class="btn sm" data-rv="ok">맞음</button><button class="btn sm" data-rv="fp">오탐</button><button class="btn sm" data-rv="undo" ${rv.hist.length ? "" : "disabled"}>되돌리기</button><button class="btn sm primary" data-rv="end">검토 마침</button>`;
  bar.querySelectorAll("[data-rv]").forEach((b) => (b.onclick = (e) => { e.stopPropagation(); reviewKey(b.dataset.rv); }));
  rows.forEach((r, n) => {
    const x = (S.pageRows || [])[n], v = x && rv.marks.get(x.seq);
    r.classList.toggle("rvcur", n === rv.i);
    const old = r.querySelector(".rvmark"); if (old) old.remove();
    if (v) r.firstElementChild.insertAdjacentHTML("afterbegin", `<span class="rvmark ${v}">${v === "ok" ? "맞음" : "오탐"}</span> `);
  });
  if (rows[rv.i]) rows[rv.i].scrollIntoView({ block: "center" });
}
async function reviewKey(k) {
  const rv = S.rv; if (!rv || rv.busy) return;
  if (k === "end") return finishReview();
  if (k === "undo") return reviewUndo();
  const rows = rvRows(), x = (S.pageRows || [])[rv.i];
  if (rows.length !== (S.pageRows || []).length) return;       // 화면을 다시 그리는 중 — 보이지 않는 줄에 적지 않게
  if (k === "open") { if (rows[rv.i]) rows[rv.i].click(); return; }
  if (k === "prev") { if (rv.i > 0) { rv.i--; paintReview(); } else if (S.pane.page > 1) { S.pane.page--; rv.i = 1e9; rv.busy = true; try { await S.pane.loadPage(); } finally { rv.busy = false; } } return; }
  if (!x) return;
  if (k === "ok" || k === "fp") {
    const seqs = x.group_seqs && x.group_seqs.length ? x.group_seqs : [x.seq];      // 묶은 줄은 이 파일의 같은 값 모두
    const h = { v: k, seqs, key: x.seq, page: S.pane.page, i: rv.i, was: rv.marks.get(x.seq) };
    rv.marks.set(x.seq, k); rv.hist.push(h);
    rv.q = rv.q.then(async () => {
      if (rv.stop) return;                                     // 파일이 바뀐 것을 안 뒤에 밀려 있던 답 — 새 내용에 적지 않게 (D-228)
      let r; try { r = await call("review_mark", rv.fi, seqs, k); } catch (_) { r = { error: "저장하지 못했습니다" }; }
      if (r && r.ok) { h.saved = true; return; }
      rv.hist = rv.hist.filter((y) => y !== h); h.was ? rv.marks.set(h.key, h.was) : rv.marks.delete(h.key);
      if (r && r.changed) return stopReview(rv, r);
      if (S.rv === rv) paintReview();
      toast((r && r.error) || "저장하지 못했습니다", 5000);
    });
  }
  if (rv.i < rows.length - 1) { rv.i++; return paintReview(); }
  const pg = document.querySelector(`#pgBot [data-page="${(S.pane.page || 1) + 1}"]`);
  if (pg && !pg.disabled) { S.pane.page++; rv.i = 0; rv.busy = true; try { await S.pane.loadPage(); } finally { rv.busy = false; } return; }
  paintReview(); toast("마지막 건입니다 — [검토 마침]을 누르면 건수에 반영합니다", 4000);
}
// 검토하던 파일이 검사한 뒤에 바뀜: 검토를 멈추고 다시 검사할지 묻는다 (D-228)
async function stopReview(rv, r) {
  rv.stop = true;
  if (S.rv === rv) { S.rv = null; if (S.sel === rv.fi) { S.pane.review = rv.was; await renderPane(); } }
  const n = rv.hist.filter((h) => h.saved).length;
  askRescan([r], "review", { tail: n ? `이번 검토에서 앞서 적은 맞음·오탐 ${fmt(n)}건은 파일 내용이 달라졌으면 적용되지 않습니다. ` : "" });
}
async function reviewUndo() {
  const rv = S.rv;
  if (!rv.hist.length) return toast("이번 검토에서 되돌릴 것이 없습니다", 2500);
  rv.busy = true;
  try {
    await rv.q;
    const h = rv.hist.pop(); if (!h) return;
    const r = await call("undo_review");
    if (!r || r.error) { rv.hist.push(h); return toast((r && r.error) || "되돌리지 못했습니다", 5000); }
    h.was ? rv.marks.set(h.key, h.was) : rv.marks.delete(h.key);
    rv.i = h.i;
    if (S.pane.page !== h.page) { S.pane.page = h.page; await S.pane.loadPage(); } else paintReview();
  } finally { rv.busy = false; }
}
async function finishReview() {
  const rv = S.rv; if (!rv) return;
  S.rv = null;
  const n = rv.hist.length;
  if (S.sel === rv.fi) S.pane.review = rv.was;          // 보던 거름으로
  if (n) toast("검토 결과를 반영하는 중…", 60000);
  await rv.q;
  if (rv.stop) return;                                  // 검토하던 파일이 바뀌어 다시 검사할지 묻는 창이 떠 있음 (D-228)
  if (n) {
    const r = await call("review_done");
    if (!r || r.error) return toast((r && r.error) || "반영하지 못했습니다", 5000);
    S.summary = r.summary;
    const ok = rv.hist.filter((h) => h.v === "ok").length;
    toast(`검토를 반영했습니다 — 맞음 ${fmt(ok)} · 오탐 ${fmt(rv.hist.length - ok)}`, 4000);
    await refreshFiles(true); renderSummaryBar();
  } else if (S.sel === rv.fi) renderPane();
}
// 한글 입력 상태에서도 되도록 글쇠 자리(e.code)로 봄
const RV_KEYS = { KeyO: "ok", KeyX: "fp", ArrowDown: "next", Space: "next", ArrowUp: "prev", Enter: "open", NumpadEnter: "open", Escape: "end" };
document.addEventListener("keydown", (e) => {
  if (!S.rv || e.altKey || e.metaKey) return;
  if (/^(INPUT|SELECT|TEXTAREA)$/.test((e.target || {}).tagName || "") && e.target.type !== "checkbox") return;
  if ([...document.querySelectorAll(".scrim")].some((x) => !x.hidden) || [...document.querySelectorAll(".menu")].some((x) => !x.hidden)) return;
  const k = e.ctrlKey ? (e.code === "KeyZ" && !e.shiftKey ? "undo" : "") : RV_KEYS[e.code];
  if (!k) return;
  if (["Enter", "NumpadEnter", "Space"].includes(e.code) && e.target.closest && e.target.closest("button, a")) return;    // 단추에 초점이 있으면 단추 동작
  e.preventDefault();
  if (e.repeat && (k === "ok" || k === "fp")) return;           // 길게 눌러 여러 건이 처리되지 않게
  reviewKey(k);
});

// ------------------------------------------------------------------ 조치·오탐 (D-31)
const ACT = {
  encrypt: ["암호화 보관 (AES-256)", "파일을 AES-256 암호 압축 파일(zip)로 만들고, 같은 비밀번호로 다시 열어 내용이 같은지 확인한 뒤 원본을 완전 삭제합니다. 반디집·7-Zip 등에서 비밀번호를 넣어 열 수 있습니다. <span class=\"muted\">암호 구성요소는 KCMVP 검증필 암호모듈이 아닙니다 — 기관 기준상 검증필 암호화가 필요한 파일은 기관 PC 보안 제품으로 암호화하세요.</span>"],
  wipe: ["완전 삭제", "파일 내용을 0·1·0 으로 3번 덮어쓴 뒤 삭제합니다. <b>되돌릴 수 없습니다.</b>"],
  recycle: ["휴지통으로 보내기", "휴지통으로 옮깁니다. 휴지통을 비우기 전까지는 되살릴 수 있어 <b>파기로 보기 어렵습니다</b>(임시 조치). 네트워크 위치의 파일은 휴지통이 없어 건너뜁니다."],
  keep: ["예외: 보관 근거 있음", "법령·업무상 보관 근거가 있는 파일로 표시합니다. 내용이 바뀌지 않는 한 다음 검사부터 '예외'로 분류됩니다."],
  false_positive: ["예외: 파일 전체 오탐", "개인정보가 아닌 파일로 표시합니다. 내용이 바뀌지 않는 한 다음 검사부터 '예외'로 분류됩니다."],
  unexcept: ["예외 해제", "예외 표시를 지우고 다시 검사합니다."],
  rescan: ["다시 검사", "조치한 뒤 남은 개인정보가 있는지 다시 검사합니다."],
};
function actionMenu(excepted, fileIndex) {
  const items = excepted ? ["unexcept", "rescan"] : [...(!S.info || S.info.encrypt !== false ? ["encrypt"] : []), "wipe", "recycle", "keep", "false_positive", "rescan"];   // 기관이 끄면 숨김 (D-177)
  return items.map((a) => `<button role="menuitem" data-act="${a}">${ACT[a][0]}</button>`).join("") +
    (!excepted && fileIndex !== undefined ? `<button role="menuitem" data-ok="file" data-fi="${fileIndex}" data-seq="0">검토: 이 파일 전체 개인정보 맞음</button>` : "");
}
let actPending = null;
function openAct(title, bodyHtml, needReason, okLabel, danger, run) {
  $("actTitle").textContent = title; $("actBody").innerHTML = bodyHtml;
  $("actReasonLbl").hidden = $("actReason").hidden = !needReason; $("actReason").value = "";
  $("actOk").disabled = false;
  $("actOk").textContent = okLabel; $("actOk").className = "btn " + (danger ? "dangerfill" : "primary");
  $("actCancel").hidden = !run;                           // 알리기만 하는 창(run 없음)에는 [취소]를 두지 않음
  actPending = run; openScrim("actScrim", needReason ? "actReason" : run ? "actCancel" : "actOk");
}
$("actCancel").onclick = () => { actPending = null; closeScrim("actScrim"); };
$("actScrim").onclick = (e) => { if (e.target === $("actScrim")) { actPending = null; closeScrim("actScrim"); } };
$("actOk").onclick = async () => {
  const run = actPending, reason = $("actReason").value.trim();
  actPending = null; closeScrim("actScrim");
  if (run) { $("actOk").disabled = true; try { await run(reason); } finally { $("actOk").disabled = false; } }
};
const HAS_PII = (f) => f.status === "detected" || f.status === "need_check";
// 조치 확인 창의 대상 목록 (D-203): 전체를 보여 주고 그 자리에서 뺀다. 위험도 높은 순, 100개씩 쪽, 12개가 넘으면 찾기 칸.
// 개인정보가 검출되지 않은 파일(미검출·검사 못함)이 섞여 있으면 onlyPii 일 때 처음부터 빼 둔다. skip: 이 조치를 할 수 없는 파일(고를 수 없음)
const TG_PER = 100;
const ONLY_SUSPECT = (f) => f.status === "need_check" && (f.total || 0) > 0;      // '확실'·'가능성 높음'도, 사람이 '맞음'으로 적은 것도 없음
function targetPicker(files, { onlyPii = false, skip = null, onChange = null } = {}) {
  const can = (f) => !(skip && skip.has(f.index));
  const usable = files.filter(can), pii = usable.filter(HAS_PII);
  const mixed = onlyPii && pii.length && pii.length < usable.length;
  const weak = onlyPii ? pii.filter(ONLY_SUSPECT) : [], weakBox = weak.length && weak.length < files.length;      // '의심'만 있는 파일 (D-212)
  const order = files.slice().sort((a, b) => (can(b) - can(a)) || (HAS_PII(b) - HAS_PII(a)) || (b.a_count || 0) - (a.a_count || 0) || (b.total || 0) - (a.total || 0) || a.path.localeCompare(b.path));
  const on = new Set((mixed ? pii : usable).map((f) => f.index));
  let q = "", page = 1;
  const chosen = () => files.filter((f) => on.has(f.index));
  const shown = () => q ? order.filter((f) => pathTip(f).toLowerCase().includes(q)) : order;
  const html = `<div class="tgbox"><div class="tghead"><b id="tgCount" aria-live="polite"></b><span class="grow"></span>
      ${files.length > 12 ? `<input type="search" id="tgFind" placeholder="파일 이름·경로 찾기" aria-label="대상 파일 찾기">` : ""}
      ${files.length > 1 ? `<button type="button" class="btn sm" id="tgAll">모두 고르기</button><button type="button" class="btn sm" id="tgNone">모두 빼기</button>` : ""}</div>
    <div class="tglist" id="tgList" role="group" aria-label="조치할 파일"></div><div class="tgpage" id="tgPage"></div></div>
    ${mixed ? `<label class="check" style="margin-top:8px"><input type="checkbox" id="actOnlyPii" checked> 개인정보가 검출된 파일만 조치 (${fmt(pii.length)}개) — 미검출·검사 못함 파일 ${fmt(usable.length - pii.length)}개는 빼기</label>` : ""}
    ${weakBox ? `<label class="check" style="margin-top:8px"><input type="checkbox" id="actNoWeak"> '의심'만 나온 파일 ${fmt(weak.length)}개는 빼기 — 개인정보가 아닐 수 있어 먼저 확인하는 것이 좋습니다</label>` : ""}`;
  const count = () => {
    // 목록에서 따로 고르거나 뺐을 때 선택 상자가 실제와 다르게 보이지 않게
    if ($("actNoWeak")) $("actNoWeak").checked = !weak.some((f) => on.has(f.index));
    if ($("actOnlyPii")) $("actOnlyPii").checked = !usable.some((f) => !HAS_PII(f) && on.has(f.index));
    const c = chosen(), size = c.reduce((n, f) => n + (f.size || 0), 0), out = files.length - c.length;
    $("tgCount").textContent = `조치할 파일 ${fmt(c.length)}개 (${fmtBytes(size)})${out ? ` · 뺀 파일 ${fmt(out)}개` : ""}`;
    if (onChange) onChange(c);
  };
  const draw = () => {
    const l = shown(), last = Math.max(1, Math.ceil(l.length / TG_PER)); page = Math.min(page, last);
    $("tgList").innerHTML = l.slice((page - 1) * TG_PER, page * TG_PER).map((f) => `<label class="tg${can(f) ? "" : " off"}" title="${esc(pathTip(f))}"><input type="checkbox" data-tg="${f.index}" ${on.has(f.index) ? "checked" : ""} ${can(f) ? "" : "disabled"}>
        <span class="tgname">${esc(f.name)}</span><span class="tgpath">${f.real_path ? "실제 위치: " : ""}${esc((f.real_path || f.path).slice(0, -f.name.length))}</span>
        ${weakBox && ONLY_SUSPECT(f) ? `<span class="tgweak">'의심'만</span>` : ""}<span class="tgn">${can(f) ? (HAS_PII(f) ? esc(topTypes(f).slice(0, 2).map(([k, v]) => `${typeName(k)} ${fmt(v)}`).join(" · ")) : esc(f.status_label || "")) : "네트워크 위치 — 건너뜀"}</span></label>`).join("") || `<div class="muted small" style="padding:8px">찾는 파일이 없습니다</div>`;
    $("tgPage").innerHTML = last > 1 ? `<button type="button" class="btn sm" data-tgp="-1" ${page <= 1 ? "disabled" : ""}>이전</button><span>${fmt(page)} / ${fmt(last)}쪽 (${fmt(l.length)}개)</span><button type="button" class="btn sm" data-tgp="1" ${page >= last ? "disabled" : ""}>다음</button>` : "";
  };
  const set = (list, yes) => { list.filter(can).forEach((f) => (yes ? on.add(f.index) : on.delete(f.index))); draw(); count(); };
  const bind = () => {
    $("tgList").onchange = (e) => { const c = e.target.closest("[data-tg]"); if (c) { c.checked ? on.add(+c.dataset.tg) : on.delete(+c.dataset.tg); count(); } };
    $("tgPage").onclick = (e) => { const b = e.target.closest("[data-tgp]"); if (b) { page += +b.dataset.tgp; draw(); $("tgList").scrollTop = 0; } };
    if ($("tgFind")) $("tgFind").oninput = () => { q = $("tgFind").value.trim().toLowerCase(); page = 1; draw(); const t = q ? "찾은 파일 " : "모두 "; $("tgAll").textContent = t + "고르기"; $("tgNone").textContent = t + "빼기"; };
    if ($("tgAll")) { $("tgAll").onclick = () => set(shown(), true); $("tgNone").onclick = () => set(shown(), false); }
    if ($("actNoWeak")) $("actNoWeak").onchange = (e) => set(weak, !e.target.checked);
    if ($("actOnlyPii")) $("actOnlyPii").onchange = (e) => set(usable.filter((f) => !HAS_PII(f)), !e.target.checked);
    draw(); count();
  };
  return { html, bind, chosen };
}
// 덮어써도 내용이 남을 수 있는 곳 안내. kinds: 파일 번호 → ssd·hdd·network (암호화 보관도 원본을 덮어써 지우므로 짧은 안내를 둠, D-228)
function wipeNote(list, kinds) {
  const nNet = list.filter((f) => kinds.get(f.index) === "network").length, hasSsd = list.some((f) => kinds.get(f.index) === "ssd");
  return `<div class="warnbox">${linkedNote(list, "wipe") && `${linkedNote(list, "wipe")}<br>`}${hasSsd ? "<b>SSD에 있는 파일이 있습니다.</b> SSD는 저장 위치를 내부에서 옮겨 쓰기 때문에 덮어쓰기만으로 이전 내용이 완전히 지워진다고 보장할 수 없습니다. " : "SSD에 있는 파일은 덮어쓰기만으로 완전 삭제가 보장되지 않습니다. "}장비를 폐기·반납할 때는 전체 디스크 암호화(BitLocker 등)나 전용 파기 절차를 함께 쓰세요.`
    + (nNet ? `<br><b>네트워크 위치의 파일 ${fmt(nNet)}개</b>는 파일 서버의 백업·이전 버전(스냅숏)에 내용이 남아 있을 수 있습니다. 서버 관리자에게 백업 보존 정책을 확인하세요.` : "")
    + (sharedNote(list, kinds) && `<br>${sharedNote(list, kinds)}`)
    + `<br>근거: 개인정보 보호법 시행령 제16조, 안전성 확보조치 기준 제13조</div>`;
}
async function pathKinds(files) {
  let r = {};
  try { r = await call("path_kinds", files.map((f) => f.path)); } catch (_) { /* 모름 */ }
  const kinds = new Map(files.map((f, i) => [f.index, (r.kinds || [])[i] || ""]));
  kinds.shared = new Set((r.shared || []).map((i) => files[i].index));
  return kinds;
}
// 연결 폴더로 이어진 곳의 파일은 고른 폴더 밖에 있을 수 있다 — 어디의 파일이 처리되는지 누르기 전에 알린다 (D-247)
// 조각으로 나눈 압축은 고른 조각만 처리된다 — 나머지 조각에도 내용이 들어 있음을 함께 알린다 (D-254)
const DOES = { wipe: "지워집니다", recycle: "휴지통으로 갑니다", encrypt: "암호 압축 파일로 바뀝니다" };
function linkedNote(list, what) {
  const n = list.filter((f) => f.real_path).length, parts = list.filter((f) => f.pieces).length;
  return [n ? `<b>파일 ${fmt(n)}개는 연결 폴더로 이어진 다른 곳에 있습니다.</b> 목록에 적은 실제 위치의 파일이 ${DOES[what]}.` : "",
    parts ? `<b>파일 ${fmt(parts)}개는 여러 조각으로 나눈 압축입니다.</b> 고른 조각만 ${DOES[what]}. 같은 폴더의 나머지 조각에도 내용이 들어 있으니 함께 정리하세요.` : ""].filter(Boolean).join("<br>");
}
// 고른 이름만 없어지고 내용은 다른 파일에 남는 것을 누르기 전에 알린다 (D-239)
function sharedNote(list, kinds) {
  const n = kinds.shared ? list.filter((f) => kinds.shared.has(f.index)).length : 0;
  return n ? `<b>파일 ${fmt(n)}개는 내용을 고르지 않은 다른 파일과 함께 씁니다.</b> 이 파일은 고른 이름만 없애고 내용은 덮어쓰지 않습니다. 어느 파일에 남았는지는 끝난 뒤에 알려 드립니다.` : "";
}
// 검사한 뒤 바뀐 파일은 프로그램이 조치하지 않고 남겨 둔다 (D-228). 무엇이 남았는지 보여 주고 바로 다시 검사할 수 있게 한다
const LEFT = { wipe: "지우지 않고", recycle: "휴지통으로 보내지 않고", keep: "예외로 표시하지 않고", false_positive: "예외로 표시하지 않고", review: "맞음·오탐을 적지 않고" };
function askRescan(list, what, { lead = "", tail = "", after = "" } = {}) {
  const n = list.length;
  const names = list.slice(0, 50).map((x) => { const f = fileOf(x.index) || {}; return `<div class="tg still" title="${esc(f.path || x.name)}"><span class="tgname">${esc(x.name)}</span><span class="tgpath">${esc((f.path || "").slice(0, -x.name.length))}</span></div>`; }).join("");
  openAct(`검사한 뒤에 바뀐 파일 ${fmt(n)}개`, `<p>${lead}아래 ${fmt(n)}개는 검사한 뒤에 바뀌어(크기나 고친 시각이 다름) <b>${LEFT[what]} 그대로 두었습니다.</b> 지금 내용에 어떤 개인정보가 있는지는 아직 검사하지 않았습니다.</p>
    <div class="tgbox"><div class="tglist">${names}${n > 50 ? `<div class="tg still muted">그 밖에 ${fmt(n - 50)}개</div>` : ""}</div></div>
    <p>${tail}다시 검사해 결과를 확인한 뒤 어떻게 할지 정하세요.</p>${after}`, false, `다시 검사 (${fmt(n)}개)`, false, async () => {
    toast("다시 검사하는 중…", 600000);
    const files = list.map((x) => fileOf(x.index)).filter(Boolean);
    const r = await call("act_files", files.map((f) => f.index), "rescan", "", files.map((f) => f.path));
    if (r.error) return toast(r.error, 5000);
    S.summary = r.summary; await refreshFiles(true); renderSummaryBar();
    toast(`파일 ${fmt(n)}개를 다시 검사했습니다. 결과를 확인하세요`, 6000);
  });
}
// 내용을 다른 파일과 함께 쓰는 이름(링크)은 고른 이름만 처리한다 (D-239). 내용이 어디에 남아 있는지 보여 준다
const KEPT = { wipe: "고른 이름만 지우고 내용은 덮어쓰지 않았습니다", recycle: "고른 이름만 휴지통으로 보냈습니다", encrypt: "암호 압축 파일을 만든 뒤 고른 이름만 지웠습니다" };
function sharedHtml(list, what) {
  const n = list.length;
  const rows = list.slice(0, 50).map((x) => {
    const s = x.shared, where = s.names.length ? s.names.join(", ") : `같은 내용의 파일 ${fmt(s.n)}개 (위치는 알 수 없음)`;
    return `<div class="tg still kept"><span class="tgname">${esc(x.name)}</span><span class="tgpath">${s.kind === "sym" ? "원본: " : s.names.length ? "같은 내용의 파일: " : ""}${esc(where)}</span></div>`;
  }).join("");
  return `<p><b>${fmt(n)}개</b>는 내용을 다른 파일과 함께 쓰고 있어 <b>${KEPT[what]}.</b>${what === "recycle" ? "" : " 덮어쓰면 고르지 않은 파일의 내용도 없어지기 때문입니다."}</p>
    <div class="tgbox"><div class="tglist">${rows}${n > 50 ? `<div class="tg still muted">그 밖에 ${fmt(n - 50)}개</div>` : ""}</div></div>
    <p>오른쪽에 적힌 파일에는 <b>내용이 그대로 있습니다.</b> 거기 있는 개인정보도 정리하려면 그 파일이 있는 폴더를 검사하세요.</p>`;
}
const tellShared = (list, what) => openAct("내용이 다른 파일에 남아 있습니다", sharedHtml(list, what), false, "확인", false, null);
async function confirmAction(action, indices) {
  const files = indices.map((i) => fileOf(i)).filter(Boolean);
  if (!files.length) return;
  if (action === "encrypt") return confirmEncrypt(files);
  const scanNo = S.scanNo;
  let warn = () => "", netIdx = new Set();
  if (action === "wipe" || action === "recycle") {
    const kinds = await pathKinds(files);
    files.forEach((f) => { if (kinds.get(f.index) === "network") netIdx.add(f.index); });
    if (action === "wipe") {
      warn = (list) => wipeNote(list, kinds);
    } else {
      const net = netIdx.size ? `<b>네트워크 위치의 파일 ${fmt(netIdx.size)}개는 휴지통으로 보내지 않고 건너뜁니다.</b> Windows는 네트워크 드라이브·공유 폴더의 파일을 휴지통에 넣지 않고 바로 영구 삭제합니다. 이 파일들은 [완전 삭제]나 [암호화 보관]을 쓰세요.` : "";
      warn = (list) => { const t = [linkedNote(list, "recycle"), net, sharedNote(list, kinds)].filter(Boolean).join("<br>"); return t && `<div class="warnbox">${t}</div>`; };
    }
  }
  if (scanNo !== S.scanNo) return toast("그사이 새 검사를 시작해 조치를 멈췄습니다. 파일을 다시 골라 주세요", 5000);
  const t = ACT[action];
  const okText = action === "wipe" ? "완전 삭제" : t[0];
  const pick = targetPicker(files, { onlyPii: ["wipe", "recycle"].includes(action), skip: action === "recycle" ? netIdx : null, onChange: (c) => {
    $("actTitle").textContent = `${t[0]} — ${fmt(c.length)}개 파일`; $("actWarn").innerHTML = warn(c);
    $("actOk").textContent = files.length > 1 ? `${okText} (${fmt(c.length)}개)` : okText; $("actOk").disabled = !c.length;
  } });
  openAct(t[0], `<p>${t[1]}</p>${pick.html}<div id="actWarn"></div>`, ["keep", "false_positive", "wipe", "recycle"].includes(action),
    okText, action === "wipe", async (reason) => {
      const targets = pick.chosen();           // 네트워크 위치는 휴지통이 없어 목록에서 고를 수 없음 (D-56)
      if (!targets.length) return toast("고른 파일이 없습니다", 4000);
      const r = await call("act_files", targets.map((f) => f.index), action, reason, targets.map((f) => f.path));
      if (r.error) return toast(r.error, 5000);
      const ok = r.results.filter((x) => x.ok).length, moved = r.results.filter((x) => x.changed), bad = r.results.filter((x) => !x.ok && !x.changed), kept = r.results.filter((x) => x.shared);
      // 휴지통에서 건너뛴 네트워크 위치 파일은 선택을 남겨 두어 바로 [완전 삭제]·[암호화 보관]을 고를 수 있게 한다
      const skipped = action === "recycle" ? files.filter((f) => netIdx.has(f.index)) : [];
      S.summary = r.summary; S.picked = new Set(skipped.concat(moved).map((f) => f.index));
      await refreshFiles(true); renderSummaryBar();
      const skipMsg = skipped.length ? ` · 네트워크 위치 ${fmt(skipped.length)}개는 휴지통이 없어 건너뜀(선택 유지 — 완전 삭제나 암호화 보관을 고르세요)` : "";
      if (moved.length) askRescan(moved, action, { lead: ok ? `고른 파일 가운데 ${fmt(ok)}개는 ${{ wipe: "완전 삭제했습니다", recycle: "휴지통으로 보냈습니다" }[action] || "예외로 표시했습니다"}. ` : "", after: kept.length ? sharedHtml(kept, action) : "" });
      else if (kept.length) tellShared(kept, action);
      if (moved.length && !bad.length && !skipMsg) return;
      toast((bad.length ? `${t[0]}: ${fmt(ok)}개 완료, ${fmt(bad.length)}개 실패 — ${bad[0].name}: ${bad[0].error}` : `${t[0]}: ${fmt(ok)}개 완료${action === "rescan" || action === "keep" || action === "false_positive" || action === "unexcept" ? " (다시 검사함)" : ""}`) + skipMsg, skipped.length ? 9000 : 6000);
    });
  pick.bind();
}
$("btnSelAct").onclick = (e) => {
  e.stopPropagation();
  const anyExc = [...S.picked].some((i) => (fileOf(i) || {}).status === "excepted");
  $("selActMenu").innerHTML = actionMenu(false) + (anyExc ? `<button role="menuitem" data-act="unexcept">${ACT.unexcept[0]}</button>` : "");
  toggleMenu("btnSelAct", "selActMenu");
};
$("selActMenu").onclick = (e) => { const b = e.target.closest("[data-act]"); if (b) { document.querySelectorAll(".menu").forEach((m) => (m.hidden = true)); confirmAction(b.dataset.act, [...S.picked]); } };
const NOT_KEY = /[^\x20-\x7e]/;          // 자판의 영문·숫자·기호가 아닌 글자
function confirmEncrypt(files) {
  let pwOk = false;
  const ready = () => { $("actOk").disabled = !pwOk || !pick.chosen().length; };
  let kinds = new Map();
  const note = () => {
    const w = $("encWipe"), c = pick.chosen(), nNet = c.filter((f) => kinds.get(f.index) === "network").length; if (!w) return;
    w.innerHTML = `${linkedNote(c, "encrypt") && `${linkedNote(c, "encrypt")}<br>`}${c.some((f) => kinds.get(f.index) === "ssd") ? "<b>SSD에 있는 파일이 있습니다.</b> 원본을 덮어써 지워도 SSD에는" : "원본을 덮어써 지워도 SSD에 있던 파일이면"} 이전 내용이 남을 수 있습니다. 장비를 폐기·반납할 때는 전체 디스크 암호화(BitLocker 등)나 전용 파기 절차를 함께 쓰세요.`
      + (nNet ? ` <b>네트워크 위치의 원본 ${fmt(nNet)}개</b>는 파일 서버의 백업·이전 버전에 내용이 남아 있을 수 있습니다.` : "") + " " + sharedNote(c, kinds);
  };
  const pick = targetPicker(files, { onlyPii: true, onChange: (c) => {
    $("actTitle").textContent = `암호화 보관 — ${fmt(c.length)}개 파일`; note();
    if (files.length > 1) $("actOk").textContent = `암호화 보관 (${fmt(c.length)}개)`;
    ready();
  } });
  const body = `<p>${ACT.encrypt[1]}</p><div class="encpick">${pick.html}</div>
    <p class="small" id="encWipe"></p>
    <label class="lbl" for="encPw">비밀번호 (8자 이상, 영문·숫자·특수문자 중 2종류 이상)</label>
    <div class="pwrow"><input type="password" id="encPw" autocomplete="new-password"><button type="button" class="btn sm" id="encShow" aria-pressed="false">비밀번호 보기</button></div>
    <label class="lbl" for="encPw2">비밀번호 확인</label>
    <input type="password" id="encPw2" autocomplete="new-password">
    <p class="capsmsg small" id="encCaps" role="alert" hidden>Caps Lock이 켜져 있습니다 — 영문 대문자로 입력됩니다</p>
    <p class="muted small" id="encMsg" role="alert"></p>
    ${files.length > 1 ? `<fieldset class="encmode"><legend>압축 파일 만드는 방식</legend>
      <label class="check"><input type="radio" name="encMode" value="each" checked><span><b>파일마다 따로</b> (기본) — 각 파일 옆에 <code>파일이름_암호화.zip</code></span></label>
      <label class="check"><input type="radio" name="encMode" value="bundle" id="encBundle"><span><b>하나로 묶기</b> — 첫 파일의 폴더에 <code>PI-Scan_암호화보관_날짜_시각.zip</code> 1개. 폴더가 달라도 한곳에 모이고, 같은 이름은 (2)를 붙입니다</span></label>
    </fieldset>` : ""}
    <div class="warnbox"><b>비밀번호를 잊으면 아무도 열 수 없습니다.</b> PI-Scan은 비밀번호를 저장하지 않습니다. 기관의 비밀번호 관리 절차에 따라 따로 보관하세요.<br>근거: 안전성 확보조치 기준 제7조제5항(업무용 PC 저장 시 암호화)</div>`;
  openAct(`암호화 보관 — ${fmt(files.length)}개 파일`, body, true, "암호화 보관", false, async (reason) => {
    const pw = $("encPw").value, pw2 = $("encPw2").value, bundle = $("encBundle") ? $("encBundle").checked : false;
    $("encPw").value = $("encPw2").value = "";
    if (pw !== pw2) return toast("비밀번호와 확인이 다릅니다. 다시 시도하세요", 4000);
    const targets = pick.chosen();
    if (!targets.length) return toast("고른 파일이 없습니다", 4000);
    const st = await call("start_encrypt", targets.map((f) => f.index), pw, bundle, reason, targets.map((f) => f.path));
    if (st.error) return toast(st.error, 5000);
    const r = await watchEncrypt(targets.length);
    if (!r || r.error) return toast((r && r.error) || "암호화 보관 결과를 받지 못했습니다", 6000);
    const ok = r.results.filter((x) => x.ok), cancelled = r.results.filter((x) => x.cancelled),
      bad = r.results.filter((x) => !x.ok && !x.cancelled);
    S.summary = r.summary; S.picked.clear();
    await refreshFiles(true); renderSummaryBar();
    const parts = [];
    if (ok.length) parts.push(`${fmt(ok.length)}개 완료${ok.length ? ` → ${baseName(ok[0].zip)}${ok.length > 1 && !bundle ? " 등" : ""}` : ""}`);
    if (cancelled.length) parts.push(`${fmt(cancelled.length)}개 취소(원본 그대로)`);
    if (bad.length) parts.push(`${fmt(bad.length)}개 실패 — ${bad[0].name}: ${bad[0].error}`);
    toast(`암호화 보관: ${parts.join(", ")}`, 8000);
    const kept = r.results.filter((x) => x.shared);
    if (kept.length) tellShared(kept, "encrypt");
  });
  // 확인 단계에서 규칙 미리 알려 주기 (값은 보내지 않고 길이·종류만 화면에서 판단)
  const msg = () => {
    const v = $("encPw").value, kinds = [/[A-Za-z]/, /\d/, /[^A-Za-z0-9]/].filter((r) => r.test(v)).length;
    $("encMsg").textContent = !v ? "" : NOT_KEY.test(v) || NOT_KEY.test($("encPw2").value) ? "한글이나 특수한 문자가 들어 있습니다 — 한/영 키를 확인하세요. 다른 압축 프로그램에서 열리지 않을 수 있어 쓸 수 없습니다" : v.length < 8 ? "8자 이상이어야 합니다" : kinds < 2 ? "영문·숫자·특수문자 중 2종류 이상을 섞어야 합니다"
      : $("encPw2").value && $("encPw2").value !== v ? "비밀번호 확인이 다릅니다" : "사용할 수 있는 비밀번호입니다";
    pwOk = v.length >= 8 && !NOT_KEY.test(v) && kinds >= 2 && $("encPw2").value === v; ready();     // 틀린 채 닫혀 고른 대상을 다시 고르지 않게 (D-203)
  };
  $("encPw").oninput = msg; $("encPw2").oninput = msg;
  // 비밀번호 보기·Caps Lock 알림 (D-212): 잘못 친 비밀번호가 두 칸에 똑같이 들어가면 보관본을 열 수 없음
  $("encShow").onclick = () => {
    const show = $("encPw").type === "password";
    $("encPw").type = $("encPw2").type = show ? "text" : "password";
    $("encShow").textContent = show ? "비밀번호 숨기기" : "비밀번호 보기"; $("encShow").setAttribute("aria-pressed", String(show));
    $("encPw").focus();
  };
  for (const id of ["encPw", "encPw2"]) $(id).onkeydown = $(id).onkeyup = $(id).onmousedown = (e) => {
    if (e.getModifierState) $("encCaps").hidden = !e.getModifierState("CapsLock");
  };
  pick.bind();
  const box = $("encWipe");
  pathKinds(files).then((k) => { kinds = k; if (box.isConnected) note(); });      // 저장 장치를 알아내는 동안 창을 기다리게 하지 않음
  setTimeout(() => $("encPw").focus(), 30);
}
// 암호화 보관 진행 창 (BACKLOG B-02): 뒤에서 도는 작업을 0.25초마다 확인한다
function fmtBytes(n) { return n >= 1073741824 ? (n / 1073741824).toFixed(1) + "GB" : n >= 1048576 ? (n / 1048576).toFixed(1) + "MB" : Math.max(0, Math.round(n / 1024)) + "KB"; }
function fmtSec(s) { s = Math.max(0, Math.round(s)); return s >= 60 ? `${Math.floor(s / 60)}분 ${s % 60}초` : `${s}초`; }
function watchEncrypt(nFiles) {
  const order = ["compress", "verify", "wipe"];
  $("encTitle").textContent = `암호화 보관 중 — ${fmt(nFiles)}개 파일`;
  $("encCancel").disabled = false; $("encCancel").textContent = "취소";
  $("encFile").textContent = "준비 중…"; $("encCount").textContent = ""; $("encTime").textContent = "";
  $("encBar").querySelector("i").style.width = "0%"; $("encPct").textContent = "0%";
  openScrim("encScrim", "encCancel");
  S.encBusy = true;
  $("encCancel").onclick = async () => {
    const r = await call("cancel_encrypt");
    if (r && r.error) return toast(r.error, 4500);
    $("encCancel").disabled = true; $("encCancel").textContent = "취소하는 중…";
  };
  return new Promise((resolve) => {
    const tick = async () => {
      let s;
      try { s = await call("get_encrypt_status"); } catch (e) { s = null; }
      if (s && s.info) {
        const i = s.info, pct = Math.min(100, Math.floor((i.done / Math.max(1, i.total)) * 100));
        $("encBar").querySelector("i").style.width = pct + "%"; $("encBar").setAttribute("aria-valuenow", String(pct));
        $("encPct").textContent = pct + "%";
        const mult = i.steps || 4;              // 원본 크기의 몇 배 작업인지는 엔진이 알려 줌 (3차 검토 B-3 — D-123 뒤 3으로 나누던 회귀)
        $("encCount").textContent = `파일 ${fmt(i.files_done)} / ${fmt(i.files_total)} · 작업량 ${fmtBytes(i.done / mult)} / ${fmtBytes(i.total / mult)}`;
        const k = order.indexOf(i.stage);
        document.querySelectorAll("#encSteps span").forEach((sp, j) => { sp.classList.toggle("on", j === k); sp.classList.toggle("past", k >= 0 && j < k); });
        $("encFile").textContent = i.name ? `${i.stage_label}: ${i.name}` : (i.stage_label || "");
        if (pct > 2 && pct < 100 && s.elapsed > 2) $("encTime").textContent = `남은 시간 약 ${fmtSec(s.elapsed * (100 - pct) / pct)}`;
        if (i.stage === "wipe" && !s.cancelling) { $("encCancel").disabled = true; $("encCancel").textContent = "원본 삭제 중(취소 불가)"; }
        else if (!s.cancelling && i.stage !== "wipe") { $("encCancel").disabled = false; $("encCancel").textContent = "취소"; }
      }
      if (s && !s.running) { S.encBusy = false; closeScrim("encScrim"); return resolve(s.result); }
      setTimeout(tick, 250);
    };
    tick();
  });
}
// 확인 창에 대상(파일 이름·항목·건수)을 보여 주기 위한 도움 함수 (3차 검토 ①)
function rowOf(fi, seq) {      // 지금 화면의 줄부터 — 요약의 옛 줄을 먼저 찾아 처리 전 건수가 나오던 것 (D-201)
  const now = S.sel === "summary" ? [S.rows, S.pageRows] : [S.pageRows, S.rows];
  return (now[0] || []).concat(now[1] || []).find((r) => r.file_index === fi && r.seq === seq);
}
function typeName0(fi, seq) { const r = rowOf(fi, seq); return r ? r.type_name : "같은 항목"; }
function typeCount0(fi, seq, withFp) {
  // 오탐: 아직 오탐이 아닌 검출 수, 맞음: 오탐 처리한 것까지 (D-127 N-1 — 오탐을 맞음으로 바꿀 때 '0건'으로 보이던 것)
  const f = fileOf(fi), r = rowOf(fi, seq);
  if (!f || !r) return 0;
  return ((f.counts || {})[r.type_id] || 0) + (withFp ? (f.fp_types || {})[r.type_id] || 0 : 0);
}
function fileName0(fi) { return (fileOf(fi) || {}).name || ""; }
// 한 곳·한 파일의 같은 값은 확인 창 없이 바로 처리하고 [되돌리기]를 보여 줌. 넓은 범위(항목·열·모든 파일)는 대상을 보여 주고 확인 (D-201)
async function markNow(fn, scope, fi, seq, reason = "") {
  const r = await call(fn, fi, seq, scope, reason);
  if (r.changed) return askRescan([r], "review");
  if (r.error) return toast(r.error, 5000);
  S.summary = r.summary;
  await refreshFiles(true); renderSummaryBar();
  toastUndo(`${fn === "mark_finding" ? "오탐으로 처리했습니다" : "개인정보 맞음으로 적었습니다"}${scope === "value" ? ` (파일 ${fmt(r.rescanned)}개 다시 검사)` : ""}`);
}
const NO_ASK = ["location", "file_value"];
function colAskHtml(fi, seq, kind) {
  const x = rowOf(fi, seq) || {};
  return `<p><b>이 파일의 ${esc(colName(x.col))}</b>에서 나온 '${esc(x.type_name || "")}' 검출 <b>${colCount(x, kind)}</b>을 모두 ${kind === "ok" ? "개인정보가 맞다고 적습니다" : "오탐으로 처리합니다"}.</p>
    <p class="muted small">대상: ${esc(fileName0(fi))} · 다른 열·다른 항목·다른 파일은 그대로입니다. 파일 내용이 바뀌면 풀립니다.</p>`;
}
function confirmFp(scope, fi, seq) {
  if (NO_ASK.includes(scope)) return markNow("mark_finding", scope, fi, seq);
  if (scope === "file_col") return openAct("오탐: 이 열 모두", colAskHtml(fi, seq, "fp"), true, "오탐 처리", false, (reason) => markNow("mark_finding", scope, fi, seq, reason));
  const tname = typeName0(fi, seq);
  const title = scope === "value" ? "오탐: 이 값은 항상 제외" : scope === "file_value" ? "오탐: 이 파일의 같은 값 모두"
    : scope === "file_type" ? `오탐: 이 파일의 ${tname} 모두` : "오탐: 이 위치만";
  const body = scope === "file_type"
    ? `<p><b>이 파일 안에서</b> '${esc(tname)}'(으)로 검출된 위치 <b>${fmt(typeCount0(fi, seq))}건</b>을 모두 오탐으로 처리합니다.</p><p class='muted small'>대상: ${esc(fileName0(fi))} · 다른 항목·다른 파일은 그대로 검출됩니다. 파일 내용이 바뀌면 다시 검사합니다. 설정 › 예외·오탐에서 한 줄로 보이며 [해제] 한 번으로 되돌릴 수 있습니다.</p>`
    : scope === "value"
    ? "<p>이 값을 허용 목록에 넣어 <b>모든 파일에서</b> 검출하지 않습니다. 회사 대표번호·공용 메일·시험용 번호처럼 개인정보가 아닌 값에만 쓰세요.</p>" + keptHow()
    : scope === "file_value"
    ? "<p><b>이 파일 안에서</b> 같은 값으로 검출된 위치를 모두 오탐으로 처리합니다. 다른 파일의 같은 값은 그대로 검출됩니다. 파일 내용이 바뀌면 다시 검사합니다.</p>"
    : "<p>이 파일의 이 위치에 있는 검출만 오탐으로 처리합니다. 파일 내용이 바뀌면 다시 검사합니다.</p>";
  openAct(title, body, true, "오탐 처리", false, (reason) => markNow("mark_finding", scope, fi, seq, reason));
}
// 값으로 정한 규칙을 무엇으로 저장하는지 (D-240). 지문을 만든 비밀키가 있으면 되짚을 수 있으므로 '복원할 수 없다'고 하지 않는다
function keptHow() {
  return `<p class='muted small'>원문은 저장하지 않고 가린 값과 지문(같은 값인지 알아보는 표시)만 이 PC에 저장합니다. ${S.info.data_locked
    ? "지문을 만드는 비밀키는 지금 로그인한 Windows 계정으로 잠가 둡니다." : "이 PC에서는 지문을 만드는 비밀키를 계정으로 잠그지 못해 파일 권한으로만 지킵니다."}</p>`;
}
function confirmOk(scope, fi, seq) {
  if (NO_ASK.includes(scope)) return markNow("confirm_finding", scope, fi, seq);
  if (scope === "file_col") return openAct("개인정보 맞음: 이 열 모두", colAskHtml(fi, seq, "ok"), true, "개인정보 맞음으로 적기", false, (reason) => markNow("confirm_finding", scope, fi, seq, reason));
  const tname = typeName0(fi, seq);
  const title = scope === "value" ? "개인정보 맞음: 이 값은 어디서나" : scope === "file_value" ? "개인정보 맞음: 이 파일의 같은 값 모두"
    : scope === "file_type" ? `개인정보 맞음: 이 파일의 ${tname} 모두`
    : scope === "file" ? "개인정보 맞음: 이 파일 전체" : "개인정보 맞음: 이 위치만";
  const body = (scope === "file_type"
    ? `<p><b>이 파일 안에서</b> '${esc(tname)}'(으)로 검출된 위치 <b>${fmt(typeCount0(fi, seq, true))}건</b>을 모두 개인정보가 맞다고 적습니다(오탐 처리한 것 포함).</p><p class='muted small'>대상: ${esc(fileName0(fi))} · 다른 항목·다른 파일은 그대로입니다. 파일 내용이 바뀌면 확인이 풀립니다. 설정 › 예외·오탐에서 한 번에 취소할 수 있습니다.</p>`
    : scope === "value"
    ? "<p>이 값은 <b>모든 파일에서</b> 사람이 확인한 개인정보로 적습니다.</p>" + keptHow()
    : scope === "file_value" ? "<p><b>이 파일 안에서</b> 같은 값으로 검출된 위치를 모두 개인정보가 맞다고 적습니다.</p>"
    : scope === "file" ? "<p>이 파일의 검출(오탐 처리한 것 빼고)을 <b>모두</b> 개인정보가 맞다고 적습니다. 파일 내용이 바뀌면 확인이 풀립니다.</p>"
    : "<p>이 파일의 이 위치에 있는 검출을 개인정보가 맞다고 적습니다. 파일 내용이 바뀌면 확인이 풀립니다.</p>") +
    "<p class='muted small'>프로그램이 매긴 등급은 그대로 두고 '검토 결과'만 적습니다. '의심'만 있던 파일은 '검출'로 바뀝니다. 같은 대상의 오탐 처리는 풀립니다. 설정 › 예외·오탐에서 취소할 수 있습니다.</p>";
  openAct(title, body, true, "개인정보 맞음으로 적기", false, (reason) => markNow("confirm_finding", scope, fi, seq, reason));
}
async function loadExceptions() {
  const ex = await call("list_exceptions");
  if (ex.error) return toast(ex.error, 5000);
  const typeName = (id) => (S.info.catalog.find((t) => t.id === id) || {}).name || id;
  const row = (title, sub, kind, ident) => `<div class="exrow"><div class="t"><b>${esc(title)}</b><span>${esc(sub)}</span></div>
      <button class="btn sm" data-unex="${kind}" data-ident="${esc(ident)}">해제</button></div>`;
  $("exValCount").textContent = `${fmt(ex.values.length)}개`;
  // 다른 PC·다른 Windows 계정에서 정해 이제 맞춰 볼 수 없는 것 (D-240·D-250)
  const dead = (v) => v.dead ? "적용 안 됨 · " : "";
  const deadHow = (list) => (list || []).some((v) => v.dead) ? `<p class="muted small">'적용 안 됨'은 다른 PC나 다른 Windows 계정에서 정해, 이 PC에서는 같은 값이나 같은 파일인지 알아볼 수 없는 것입니다. 필요하면 검사 결과에서 다시 정하세요.</p>` : "";
  $("exValues").innerHTML = deadHow(ex.values) + (ex.values.map((v) => row(`${typeName(v.type_id)} ${v.masked}`, `${dead(v)}${v.reason || "사유 없음"} · ${v.at} · ${v.user || ""}`, "values", v.hash)).join("") || `<p class="muted small">없음</p>`);
  // 이 파일의 이 항목 모두(D-127)는 위치 단위 오탐 목록 맨 위에 한 줄씩
  const fts = (ex.file_types || []).map((v) => row(`이 파일의 ${typeName(v.type_id)} 모두 — ${baseName(v.path)}`, `${dead(v)}${v.path} · ${v.reason || "사유 없음"} · ${v.at}`, "file_types", `${v.sha}|${v.type_id}`))
    .concat((ex.file_cols || []).map((v) => row(`${colName(v.col)}의 ${typeName(v.type_id)} 모두 — ${baseName(v.path)}`, `${dead(v)}${v.path} · ${v.reason || "사유 없음"} · ${v.at}`, "file_cols", `${v.sha}|${v.type_id}|${v.col}`)));
  $("exLocCount").textContent = `${fmt(ex.locations.length + fts.length)}개`;
  $("exLocs").innerHTML = deadHow([].concat(ex.locations, ex.file_types || [], ex.file_cols || [])) + (fts.concat(ex.locations.map((v) => row(`${typeName(v.type_id)} ${v.masked} — ${v.location}`, `${dead(v)}${v.path} · ${v.reason || "사유 없음"} · ${v.at}`, "locations", `${v.sha}|${v.type_id}|${v.location}`))).join("") || `<p class="muted small">없음</p>`);
  $("exFileCount").textContent = `${fmt(ex.files.length)}개`;
  const oks = [].concat(
    (ex.ok_values || []).map((v) => row(`이 값은 어디서나: ${typeName(v.type_id)} ${v.masked}`, `${dead(v)}${v.reason || "사유 없음"} · ${v.at} · ${v.user || ""}`, "ok_values", v.hash)),
    (ex.ok_file_types || []).map((v) => row(`이 파일의 ${typeName(v.type_id)} 모두: ${baseName(v.path)}`, `${dead(v)}${v.path} · ${v.reason || "사유 없음"} · ${v.at}`, "ok_file_types", `${v.sha}|${v.type_id}`)),
    (ex.ok_file_cols || []).map((v) => row(`${colName(v.col)}의 ${typeName(v.type_id)} 모두: ${baseName(v.path)}`, `${dead(v)}${v.path} · ${v.reason || "사유 없음"} · ${v.at}`, "ok_file_cols", `${v.sha}|${v.type_id}|${v.col}`)),
    (ex.ok_locations || []).map((v) => row(`이 위치: ${typeName(v.type_id)} ${v.masked} — ${v.location}`, `${dead(v)}${v.path} · ${v.reason || "사유 없음"} · ${v.at}`, "ok_locations", `${v.sha}|${v.type_id}|${v.location}`)),
    (ex.ok_files || []).map((v) => row(`파일 전체: ${baseName(v.path)}`, `${dead(v)}${v.path} · ${v.reason || "사유 없음"} · ${v.at}`, "ok_files", v.sha)));
  $("exOkCount").textContent = `${fmt(oks.length)}개`;
  $("exOks").innerHTML = deadHow([].concat(ex.ok_values || [], ex.ok_file_types || [], ex.ok_file_cols || [], ex.ok_locations || [], ex.ok_files || [])) + (oks.join("") || `<p class="muted small">없음</p>`);
  $("exFiles").innerHTML = deadHow(ex.files) + (ex.files.map((v) => row(`${baseName(v.path)} — ${v.status === "keep" ? "보관 근거 있음" : "파일 전체 오탐"}`, `${dead(v)}${v.path} · ${v.reason || "사유 없음"} · ${v.at}`, "files", v.sha)).join("") || `<p class="muted small">없음</p>`);
}
$("setBody").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-unex]"); if (!b) return;
  const r = await call("remove_exception", b.dataset.unex, b.dataset.ident);
  if (r.error) return toast(r.error);
  if (r.summary) { S.summary = r.summary; await refreshFiles(true); renderSummaryBar(); }
  // 실제로 다시 검사했을 때만 그렇게 알림 (3차 검토 B-2)
  const label = String(b.dataset.unex || "").startsWith("ok_") ? "'개인정보 맞음' 확인을 해제했습니다" : "예외를 해제했습니다";
  toast(label + (S.scanning ? " (지금 검사가 끝난 뒤 다음 검사부터 적용됩니다)" : r.rescanned ? ` — 파일 ${fmt(r.rescanned)}개를 다시 검사했습니다` : ""), 3500);
  loadExceptions();
});

// ------------------------------------------------------------------ 저장
async function doExport(fmtName) {
  document.querySelectorAll(".menu").forEach((m) => (m.hidden = true));
  const r = await call("export", fmtName);
  if (r && r.error) toast(r.error, 4500); else if (r && r.ok) toast("저장했습니다: " + r.path, 5000);
}
$("btnPdf").onclick = () => doExport("pdf");          // 요약 보고서는 바로 보이게 (사용자 요청 2026-12-01)
$("menuSave").onclick = (e) => { const b = e.target.closest("[data-fmt]"); if (b) doExport(b.dataset.fmt); };

// ------------------------------------------------------------------ 설정 서랍
const GROUPS = [["A", ["A"]], ["B", ["B"]], ["C", ["C"]], ["D·E", ["D", "E"]], ["X", ["X"]]];
let lastFocus = null;
function openScrim(id, focusId) { lastFocus = document.activeElement; $(id).hidden = false; if (focusId) $(focusId).focus(); }
function closeScrim(id) { $(id).hidden = true; if (lastFocus && lastFocus.focus) lastFocus.focus(); }
function showSetTab(tab) {
  if (tab === "except") loadExceptions();
  document.querySelectorAll("#setTabs button").forEach((b) => { const on = b.dataset.tab === tab; b.classList.toggle("on", on); b.setAttribute("aria-selected", String(on)); });
  document.querySelectorAll("#setBody [data-panel]").forEach((p) => (p.hidden = p.dataset.panel !== tab));
  $("setBody").scrollTop = 0;
}
$("setTabs").onclick = (e) => { const b = e.target.closest("[data-tab]"); if (b) showSetTab(b.dataset.tab); };
function fillSettings(s) {
  const cats = S.info.categories;
  $("typeGroups").innerHTML = GROUPS.map(([label, cs]) => {
    const items = S.info.catalog.filter((t) => cs.includes(t.category));
    const title = cs.map((c) => cats[c].name).join("·"), risk = cs.map((c) => cats[c].risk).join("·");
    return `<div class="group" data-group="${label}"><div class="group-h">
        <label class="check"><input type="checkbox" class="gall"> <b>${label} ${esc(title)}</b></label><span class="risk">위험도 ${esc(risk)}</span></div>
      <div class="group-items">${items.map((t) => `<label class="check"><input type="checkbox" class="ti" value="${t.id}" ${s.enabled_types.includes(t.id) ? "checked" : ""}> ${esc(t.name)}${t.category === "X" ? ' <span class="badge-ref">참고</span>' : ""}</label>`).join("")}</div>
      ${cs.includes("X") ? `<p class="hint">사업자·법인등록번호는 원칙적으로 개인정보가 아니라 기본으로 꺼 둡니다. 검증번호가 맞는 값만 잡습니다(사업자는 대표자 성명과 같은 줄이면 '가능성 높음'). 주민·외국인 검증식에도 맞는 번호는 개인정보로 판정합니다.</p>` : ""}</div>`;
  }).join("");
  document.querySelectorAll("#typeGroups .group").forEach((g) => {
    const all = g.querySelector(".gall"), boxes = [...g.querySelectorAll(".ti")];
    const sync = () => { const on = boxes.filter((b) => b.checked).length; all.checked = on === boxes.length; all.indeterminate = on > 0 && on < boxes.length; };
    all.onchange = () => boxes.forEach((b) => (b.checked = all.checked));
    boxes.forEach((b) => (b.onchange = sync)); sync();
  });
  $("setSens").checked = !!s.sensitive_tags;
  $("setGrade").value = s.min_grade; $("setMaxMb").value = s.max_file_mb; $("setPiiRows").value = s.pii_file_min_rows; $("setCap").value = s.max_findings_per_file;
  $("setExclude").value = (s.exclude_dirs || []).join("\n");
  $("setNeg").value = (s.neg_keywords || []).join("\n");
  $("setReveal").checked = s.allow_reveal !== false;
  $("setKeep").checked = s.keep_last_result !== false;
  $("setReuse").checked = s.reuse_unchanged !== false;
  if ($("setSniff")) $("setSniff").checked = s.sniff_content !== false;     // 내용으로 형식 판별 (D-149·D-154)
  renderFileTypes(s.file_groups);
  $("csvDelim").value = s.csv.delimiter; $("csvHeader").value = s.csv.header; $("csvEnc").value = s.csv.encoding;
  $("setWorkers").value = String(s.workers); $("setOcr").checked = !!s.ocr_enabled;
  document.querySelectorAll('input[name="setTheme"]').forEach((r) => (r.checked = r.value === (s.theme || "auto")));
}
function openSettings(tab) { fillSettings(S.settings); showSetTab(tab || "types"); openScrim("setScrim", "setClose"); }
$("btnSettings").onclick = () => openSettings("types");
$("setClose").onclick = () => closeScrim("setScrim");
$("setCancel").onclick = () => closeScrim("setScrim");
$("setScrim").onclick = (e) => { if (e.target === $("setScrim")) closeScrim("setScrim"); };
$("setDefault").onclick = () => fillSettings(Object.assign({}, S.info.defaults, { theme: S.settings.theme }));
$("setSave").onclick = async () => {
  const types = [...document.querySelectorAll("#typeGroups .ti:checked")].map((b) => b.value);
  if (!types.length) { showSetTab("types"); return toast("검사할 항목을 하나 이상 고르세요"); }
  const w = $("setWorkers").value;
  const theme = (document.querySelector('input[name="setTheme"]:checked') || {}).value || "auto";
  const s = Object.assign({}, S.settings, {
    enabled_types: types, sensitive_tags: $("setSens").checked, min_grade: $("setGrade").value,
    max_file_mb: Math.max(1, parseInt($("setMaxMb").value, 10) || 500),
    pii_file_min_rows: Math.max(2, parseInt($("setPiiRows").value, 10) || 10),
    max_findings_per_file: Math.max(100, parseInt($("setCap").value, 10) || 2000),
    exclude_dirs: $("setExclude").value.split(/\n/).map((x) => x.trim()).filter(Boolean),
    neg_keywords: $("setNeg").value.split(/\n/).map((x) => x.trim()).filter(Boolean),
    allow_reveal: $("setReveal").checked,
    keep_last_result: $("setKeep").checked,
    reuse_unchanged: $("setReuse").checked,
    sniff_content: $("setSniff") ? $("setSniff").checked : true,
    file_groups: readFileTypes(),
    image_meta: $("imgMeta") ? $("imgMeta").checked : true,
    video_meta: $("vidMeta") ? $("vidMeta").checked : true,
    video_subs: $("vidSubs") ? $("vidSubs").checked : true,
    video_frames: $("vidFrames") ? $("vidFrames").checked : true,
    video_frame_interval: $("vidInterval") ? +$("vidInterval").value : 2,
    video_max_frames: !$("vidMaxMode") ? 0 : $("vidMaxMode").value === "n" ? Math.max(10, parseInt($("vidMax").value, 10) || 600) : +$("vidMaxMode").value,
    video_adaptive: $("vidAdaptive") ? $("vidAdaptive").checked : true,
    csv: { delimiter: $("csvDelim").value, header: $("csvHeader").value, encoding: $("csvEnc").value },
    workers: w === "auto" ? "auto" : parseInt(w, 10), ocr_enabled: $("setOcr").checked, theme,
  });
  const inc = S.settings.include_subfolders;
  S.settings = await call("save_settings", s);
  S.settings.include_subfolders = inc;
  applyTheme(S.settings.theme); renderSetSummary(); closeScrim("setScrim");
  if (!S.settings.keep_last_result) renderLastBox(null);
  toast("설정을 저장했습니다. 다음 검사부터 적용됩니다.");
};

// ------------------------------------------------------------------ 도움말·개인정보 처리 방식
function renderHelp() {
  const info = S.info, cats = info.categories;
  $("helpCats").innerHTML = `<table class="plain"><tr><th>분류</th><th>이름</th><th>위험도</th><th>근거</th></tr>` +
    Object.entries(cats).map(([k, c]) => `<tr><td>${k}</td><td>${esc(c.name)}</td><td>${esc(c.risk)}</td><td>${esc(c.basis)}</td></tr>`).join("") + "</table>";
  $("helpTypes").innerHTML = `<table class="plain"><tr><th>항목</th><th>분류</th><th>기본</th><th>근거 조문 요지</th></tr>` +
    info.catalog.map((t) => `<tr><td>${esc(t.name)}</td><td>${t.category}</td><td>${t.default_on ? "켜짐" : "꺼짐(참고)"}</td><td>${esc(info.type_basis[t.id])}</td></tr>`).join("") + "</table>";
  $("helpDisclaimer").textContent = info.disclaimer;
  $("helpLaw").textContent = `법령 기준일 ${info.law_base_date}: ${info.law_versions}`;
  $("helpLicenses").textContent = info.licenses || "라이선스 고지 파일을 찾지 못했습니다.";
}
$("btnHelp").onclick = () => openScrim("helpScrim", "helpClose");
$("helpClose").onclick = () => closeScrim("helpScrim");
$("helpScrim").onclick = (e) => { if (e.target === $("helpScrim")) closeScrim("helpScrim"); };
$("btnPrivacy").onclick = () => openScrim("privacyScrim", "privClose");
$("privClose").onclick = () => closeScrim("privacyScrim");
$("privacyScrim").onclick = (e) => { if (e.target === $("privacyScrim")) closeScrim("privacyScrim"); };
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  if (!$("encScrim").hidden) return;          // 암호화 진행 창은 Esc로 닫지 않는다(취소 버튼만)
  if (!$("ocrScrim").hidden) return ocrDecide("skip");   // Esc = 기본(응답 없는 파일만 건너뛰고 계속, 이미 그렇게 검사 중) (D-121)
  const openMenu = [...document.querySelectorAll(".menu")].some((m) => !m.hidden);
  if (openMenu) { document.querySelectorAll(".menu").forEach((m) => (m.hidden = true)); return; }
  if (!$("actScrim").hidden) { actPending = null; return closeScrim("actScrim"); }
  for (const id of ["privacyScrim", "helpScrim", "setScrim"]) if (!$(id).hidden) return closeScrim(id);
});

// ------------------------------------------------------------------ 시작
const bootFail = (e) => { $("bootMsg").textContent = "시작하지 못했습니다: " + (e && e.message ? e.message : e) + " — 프로그램을 다시 실행해 주세요"; reportErr("시작 실패: " + (e && e.message ? e.message : e)); };
// 화면 스크립트 오류를 프로그램 로그에 (D-170) — 빈 창·멈춤 때 원인을 알 수 있게. 실패해도 조용히
function reportErr(m) { try { const p = call("client_error", String(m).slice(0, 500)); if (p && p.catch) p.catch(() => {}); } catch (_) { /* 무시 */ } }
window.addEventListener("error", (e) => reportErr(`${e.message} @${(e.filename || "").split("?")[0].split(/[\\/]/).filter(Boolean).pop() || ""}:${e.lineno || ""}`));
window.addEventListener("unhandledrejection", (e) => reportErr("처리되지 않은 약속: " + (e.reason && e.reason.message ? e.reason.message : e.reason)));
if (TOKEN) init().catch(bootFail);
else if (window.pywebview && window.pywebview.api) init().catch(bootFail);
else window.addEventListener("pywebviewready", () => init().catch(bootFail));
