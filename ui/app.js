/* PI-SCAN 화면 동작. Python 과는 pywebview js_api(데스크톱) 또는 로컬 API(개발용 브라우저 모드)로 통신한다. */
"use strict";
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmt = (n) => Number(n || 0).toLocaleString("ko-KR");
const GRADE = { sure: ["●", "확실"], likely: ["◐", "가능성 높음"], suspect: ["○", "의심"] };
const gradeSym = (g) => `<span class="g-${g}" title="${GRADE[g][1]}">${GRADE[g][0]}<span class="sr"> ${GRADE[g][1]}</span></span>`;
const baseName = (p) => String(p).split(/[\\/]/).pop();

// ------------------------------------------------------------------ 통신
const TOKEN = new URLSearchParams(location.search).get("t");
async function call(method, ...args) {
  if (window.pywebview && window.pywebview.api) return await window.pywebview.api[method](...args);
  const r = await fetch("/api/" + method, { method: "POST", headers: { "Content-Type": "application/json", "X-Token": TOKEN || "" }, body: JSON.stringify(args) });
  if (!r.ok) throw new Error("응답 오류 " + r.status);
  return await r.json();
}
function toast(msg, ms = 2800) {
  const t = $("toast"); t.textContent = msg; t.classList.add("show");
  clearTimeout(toast.t); toast.t = setTimeout(() => t.classList.remove("show"), ms);
}

const S = { info: null, settings: null, summary: null, files: [], fileShown: 100, detail: null, poll: null, view: "vStart", lastView: "vStart" };

// ------------------------------------------------------------------ 화면 전환
function show(view) {
  for (const v of ["vStart", "vProgress", "vResult", "vDetail", "vHelp"]) $(v).hidden = v !== view;
  if (view !== "vHelp") S.lastView = view;
  S.view = view;
  $("main").scrollTop = 0;
  const help = view === "vHelp";
  $("tabScan").classList.toggle("on", !help); $("tabScan").setAttribute("aria-selected", String(!help));
  $("tabHelp").classList.toggle("on", help); $("tabHelp").setAttribute("aria-selected", String(help));
}
$("tabScan").onclick = () => show(S.lastView);
$("tabHelp").onclick = () => show("vHelp");
document.addEventListener("click", (e) => { if (e.target.closest("[data-goto-help]")) show("vHelp"); });

// ------------------------------------------------------------------ 초기화
async function init() {
  const info = S.info = await call("init");
  S.settings = info.settings;
  $("verText").textContent = `${info.app} ${info.version} · 법령 기준일 ${info.law_base_date}` + (info.mode === "browser" ? " · 개발용 브라우저 모드" : "");
  $("optSub").checked = !!S.settings.include_subfolders;
  $("csvDelim").value = S.settings.csv.delimiter; $("csvHeader").value = S.settings.csv.header; $("csvEnc").value = S.settings.csv.encoding;
  const ws = $("setWorkers"); const auto = Math.max(1, Math.min(8, info.cpu - 1));
  ws.innerHTML = `<option value="auto">자동 (작업자 ${auto}개)</option>` + [1, 2, 4, 8].filter((n) => n <= Math.max(8, info.cpu)).map((n) => `<option value="${n}">작업자 ${n}개${n === 1 ? " (PC 부담 최소)" : ""}</option>`).join("");
  $("startItems").textContent = info.catalog.filter((t) => t.default_on).map((t) => t.name).join(", ") + ` 등 ${info.catalog.filter((t) => t.default_on).length}종 (사업자등록번호는 설정에서 켤 수 있음)`;
  $("ocrNote").textContent = info.ocr_ready ? "이미지 글자 인식 준비됨" : "글자 인식 프로그램을 찾지 못했습니다. 이미지 파일은 '검사 못함'으로 표시됩니다. 다시 설치해 주세요.";
  renderHelp();
  renderSetSummary();
  show("vStart");
}

function renderSetSummary() {
  const s = S.settings, n = s.enabled_types.length, all = S.info.catalog.length;
  const grade = { suspect: "의심까지 모두", likely: "가능성 높음까지", sure: "확실만" }[s.min_grade];
  const speed = s.workers === "auto" ? "자동" : `작업자 ${s.workers}개`;
  $("setSummary").innerHTML = [["결과에 남길 등급", grade], ["이미지 속 글자 읽기", s.ocr_enabled ? "켬" : "끔"],
    ["검사할 항목", `${n}종${n === all ? " 모두" : ` / ${all}종`}`], ["검사 속도", speed]]
    .map(([k, v]) => `<dt>${k}</dt><dd>${esc(v)}</dd>`).join("");
}

// ------------------------------------------------------------------ 설정 (펼쳐서 변경)
const GROUPS = [["A", ["A"]], ["B", ["B"]], ["C", ["C"]], ["D·E", ["D", "E"]], ["X", ["X"]]];
function fillSettings(s) {
  $("setGrade").value = s.min_grade; $("setWorkers").value = String(s.workers); $("setMaxMb").value = s.max_file_mb;
  $("setOcr").checked = !!s.ocr_enabled; $("setSens").checked = !!s.sensitive_tags;
  $("setExclude").value = (s.exclude_dirs || []).join("\n");
  const cats = S.info.categories;
  $("typeGroups").innerHTML = GROUPS.map(([label, cs]) => {
    const items = S.info.catalog.filter((t) => cs.includes(t.category));
    const title = cs.map((c) => cats[c].name).join("·");
    const risk = cs.map((c) => cats[c].risk).join("·");
    return `<div class="group" data-group="${label}">
      <div class="group-h"><label class="check" style="margin:2px 0"><input type="checkbox" class="gall" aria-label="${label} ${title} 전체 선택"> ${label} ${esc(title)}</label><span class="risk">위험도 ${esc(risk)}</span></div>
      ${items.map((t) => `<label class="check"><input type="checkbox" class="ti" value="${t.id}" ${s.enabled_types.includes(t.id) ? "checked" : ""}> ${esc(t.name)}${t.category === "X" ? ' <span class="badge-ref">참고</span>' : ""}</label>` +
        (t.category === "X" ? `<p class="hint">사업자등록번호는 원칙적으로 개인정보가 아닙니다. 개인사업자의 번호는 대표자 성명 등과 함께 있으면 개인을 알아볼 수 있어, 켜면 성명과 같은 줄에 있을 때 '가능성 높음'으로 올립니다.</p>` : "")).join("")}
    </div>`;
  }).join("");
  document.querySelectorAll("#typeGroups .group").forEach((g) => {
    const all = g.querySelector(".gall"), boxes = [...g.querySelectorAll(".ti")];
    const sync = () => { const on = boxes.filter((b) => b.checked).length; all.checked = on === boxes.length; all.indeterminate = on > 0 && on < boxes.length; };
    all.onchange = () => { boxes.forEach((b) => (b.checked = all.checked)); };
    boxes.forEach((b) => (b.onchange = sync)); sync();
  });
}
function openSettings(open) {
  $("setPanel").hidden = !open; $("btnSettings").setAttribute("aria-expanded", String(open));
  $("btnSettings").textContent = open ? "설정 접기" : "설정 바꾸기";
  if (open) fillSettings(S.settings);
}
$("btnSettings").onclick = () => openSettings($("setPanel").hidden);
$("setCancel").onclick = () => openSettings(false);
$("typesDefault").onclick = () => fillSettings(Object.assign({}, S.settings, { enabled_types: S.info.defaults.enabled_types }));
$("setSave").onclick = async () => {
  const types = [...document.querySelectorAll("#typeGroups .ti:checked")].map((b) => b.value);
  if (!types.length) return toast("검사할 항목을 하나 이상 고르세요");
  const w = $("setWorkers").value;
  const s = Object.assign({}, S.settings, {
    min_grade: $("setGrade").value, workers: w === "auto" ? "auto" : parseInt(w, 10),
    max_file_mb: Math.max(1, parseInt($("setMaxMb").value, 10) || 500),
    ocr_enabled: $("setOcr").checked, sensitive_tags: $("setSens").checked, enabled_types: types,
    exclude_dirs: $("setExclude").value.split(/\n/).map((x) => x.trim()).filter(Boolean),
  });
  S.settings = await call("save_settings", s);
  renderSetSummary(); openSettings(false); toast("설정을 저장했습니다. 다음 검사부터 적용됩니다.");
};
async function persistQuick() {
  S.settings = Object.assign({}, S.settings, { include_subfolders: $("optSub").checked, csv: { delimiter: $("csvDelim").value, header: $("csvHeader").value, encoding: $("csvEnc").value } });
  S.settings = await call("save_settings", S.settings);
}
["optSub", "csvDelim", "csvHeader", "csvEnc"].forEach((id) => ($(id).onchange = persistQuick));

// ------------------------------------------------------------------ 검사 시작
function busy(b) { ["btnFiles", "btnFolder"].forEach((id) => ($(id).disabled = b)); }
async function startScan(paths) {
  if (!paths || !paths.length) return;
  if (paths.error) return toast(paths.error, 4000);
  await persistQuick();
  const r = await call("start_scan", paths, S.settings);
  if (r && r.error) return toast(r.error, 4500);
  busy(true);
  show("vProgress");
  $("pTitle").textContent = "파일 목록을 만드는 중…"; $("pState").textContent = "검사 준비 중"; $("pCur").textContent = "";
  $("pBar").classList.add("ind");
  if (!window.pywebview) { clearInterval(S.poll); S.poll = setInterval(pollEvents, 200); }
}
async function pollEvents() {
  const evs = await call("poll_events");
  for (const [name, payload] of evs) App[name](payload);
}
$("btnFiles").onclick = async () => startScan(await call("pick_files"));
$("btnFolder").onclick = async () => startScan(await call("pick_folder"));
$("drop").onclick = () => $("btnFiles").click();
$("drop").onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); $("btnFiles").click(); } };
$("btnCancel").onclick = async () => { await call("cancel_scan"); $("pState").textContent = "멈추는 중… 진행 중인 파일이 끝나면 멈춥니다"; };
$("btnAgain").onclick = () => show("vStart");

// 끌어놓기: 데스크톱은 pywebview 가 실제 경로(pywebviewFullPath)를 App.onDropPaths 로 넘겨준다
const drop = $("drop");
["dragenter", "dragover"].forEach((ev) => document.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); }));
["dragleave", "drop"].forEach((ev) => document.addEventListener(ev, (e) => { e.preventDefault(); if (ev === "drop" || !e.relatedTarget) drop.classList.remove("over"); }));
let lastNativeDrop = 0;
document.addEventListener("drop", () => {
  setTimeout(() => { if (Date.now() - lastNativeDrop > 1500 && S.info && S.info.mode !== "desktop") toast("개발용 브라우저 모드에서는 끌어놓기 대신 [파일 고르기]를 써 주세요", 4000); }, 600);
});

// ------------------------------------------------------------------ 콜백 (Python → 화면)
const App = (window.App = {
  onDropPaths(paths) { lastNativeDrop = Date.now(); startScan(paths); },
  onProgress(p) {
    if (S.view !== "vProgress" && p.state !== "done" && p.state !== "cancelled") show("vProgress");
    const bar = $("pBar");
    if (p.state === "listing") {
      bar.classList.add("ind"); $("pState").textContent = "검사 준비 중";
      $("pTitle").textContent = `검사할 파일을 찾는 중… (${fmt(p.listed)}개)`;
    } else {
      bar.classList.remove("ind");
      const pct = p.total ? Math.round((p.done / p.total) * 100) : 100;
      bar.querySelector("i").style.width = pct + "%"; bar.setAttribute("aria-valuenow", String(pct));
      if (!$("pState").textContent.startsWith("멈추는")) $("pState").textContent = `검사 중 · ${pct}%`;
      $("pTitle").textContent = `${fmt(p.total)}개 파일 중 ${fmt(p.done)}개 검사 · 개인정보 ${fmt(p.findings)}건 발견`;
    }
    $("pCur").textContent = p.current ? "현재: " + baseName(p.current) : "";
    $("pDone").textContent = fmt(p.done); $("pTotal").textContent = fmt(p.total); $("pFound").textContent = fmt(p.findings);
    $("pTime").textContent = p.elapsed < 60 ? `${p.elapsed}초` : `${Math.floor(p.elapsed / 60)}분 ${Math.round(p.elapsed % 60)}초`;
  },
  async onDone(summary) { clearInterval(S.poll); busy(false); await renderResult(summary); },
  onError(e) { clearInterval(S.poll); busy(false); toast(e.message || "오류가 발생했습니다", 5000); },
});

// ------------------------------------------------------------------ 결과 요약 (6.3-3)
async function renderResult(s) {
  S.summary = s; S.files = await call("get_files"); S.fileShown = 100;
  const cancelled = s.state === "cancelled";
  $("rEyebrow").textContent = cancelled ? "검사 중지됨 — 멈춘 시점까지의 결과" : "검사 완료";
  const found = s.files_detected + s.files_need_check;
  $("rTitle").textContent = s.files_total === 0 ? "검사할 수 있는 파일이 없었습니다"
    : found ? `${fmt(s.files_total)}개 파일 중 ${fmt(found)}개에서 개인정보가 검출됐습니다`
    : `${fmt(s.files_total)}개 파일에서 개인정보가 검출되지 않았습니다`;
  $("rSub1").textContent = s.by_type.length ? "많이 나온 항목: " + s.by_type.slice(0, 4).map((t) => `${t.name} ${fmt(t.count)}건`).join(", ") : "검출된 항목이 없습니다.";
  const sec = s.elapsed < 60 ? `${s.elapsed}초` : `${Math.floor(s.elapsed / 60)}분 ${Math.round(s.elapsed % 60)}초`;
  $("rSub2").textContent = `검사 시간 ${sec} · 대상 ${s.targets.slice(0, 2).map(baseName).join(", ")}${s.targets.length > 2 ? ` 외 ${s.targets.length - 2}곳` : ""}`;
  $("sTotal").innerHTML = `${fmt(s.files_total)}<small>개</small>`;
  $("sDet").innerHTML = `${fmt(s.files_detected)}<small>개</small>`;
  $("sNeed").innerHTML = `${fmt(s.files_need_check)}<small>개</small>`;
  $("sSkip").innerHTML = `${fmt(s.files_skipped)}<small>개</small>`;
  $("sFind").textContent = s.findings_total ? `개인정보 검출 ${fmt(s.findings_total)}건` : "개인정보 검출 없음";
  $("sFind").classList.toggle("zero", !s.findings_total);
  $("sA").textContent = s.a_total ? `고유식별정보(주민·외국인등록·여권·운전면허번호) ${fmt(s.a_total)}건` : "";
  $("sA").hidden = !s.a_total;
  $("typeChips").innerHTML = s.by_type.map((t) => `<button class="chip cat-${t.category}" data-type="${t.id}" title="이 항목만 상세 보기">${esc(t.name)}<b>${fmt(t.count)}</b></button>`).join("");
  document.querySelectorAll("#typeChips .chip").forEach((c) => (c.onclick = () => openDetail(null, c.dataset.type)));
  const extra = [];
  if (s.masked_total) extra.push(`가려진 값 ${fmt(s.masked_total)}건 (조치 완료로 보임, 검출 건수 제외)`);
  if (s.pii_files) extra.push(`개인정보파일 가능성 ${fmt(s.pii_files)}개`);
  if (s.sensitive_files) extra.push(`민감정보 동반 파일 ${fmt(s.sensitive_files)}개 (${s.sensitive_tags.join(", ")})`);
  if (s.truncated_files) extra.push(`상세 기록 상한에 걸린 파일 ${fmt(s.truncated_files)}개 (건수는 전체 집계)`);
  $("sExtra").textContent = extra.join(" · ");
  // 발견 위치 20건
  const top = await call("get_top_findings", 20);
  $("topNote").textContent = s.files_total === 1 ? "· 앞 20건" : "· 위험도 높은 순 20건";
  $("topBody").innerHTML = top.length ? top.map((f, i) => `<tr>
      <td class="item">${gradeSym(f.grade)} ${esc(f.type_name)}</td>
      <td class="loc"><span class="f" title="${esc(f.path)}">${esc(f.file_name)}</span>${esc(f.location)}</td>
      <td class="val"><code>${esc(f.masked)}</code></td>
      <td class="act"><button class="abtn sm" data-copy="${i}">위치 복사</button></td></tr>`).join("")
    : `<tr><td colspan="4" class="note" style="text-align:center;padding:20px">표시할 검출이 없습니다</td></tr>`;
  S.top = top;
  renderNext(s);
  renderFiles();
  show("vResult");
}
$("topBody").onclick = (e) => { const b = e.target.closest("[data-copy]"); if (b) copyLoc(S.top[+b.dataset.copy]); };
async function copyLoc(f) {
  const text = `${f.path} | ${f.location}`;
  try { await navigator.clipboard.writeText(text); } catch (_) { const t = document.createElement("textarea"); t.value = text; document.body.appendChild(t); t.select(); document.execCommand("copy"); t.remove(); }
  toast("위치를 복사했습니다");
}

function renderNext(s) {
  const G = S.info.guidance, items = [];
  const add = (key, lab, info) => items.push(`<li><span class="lab${info ? " l-info" : ""}">${lab}</span><span>${esc(G[key][0])}${G[key][1] ? ` <span class="law">(${esc(G[key][1])})</span>` : ""}</span></li>`);
  if (s.rrn_total) add("rrn", "주민등록번호");
  if (s.ab_total) add("ab", "암호화 대상");
  if (s.sensitive_files) add("sensitive", "민감정보");
  if (s.findings_total && !s.by_grade.sure && !s.by_grade.likely) add("suspect_only", "의심", true);
  if (!s.findings_total) add("clean", "미검출", true);
  if (s.findings_total) items.push(`<li><span class="lab l-info">조치</span><span>업무에 필요 없는 파일은 지우고, 보관해야 하면 개인정보를 가리거나 암호를 걸고 접근 권한을 줄이세요. 조치 뒤 같은 폴더를 다시 검사해 확인하세요.</span></li>`);
  if (s.pii_files) items.push(`<li><span class="lab l-info">개인정보파일</span><span>같은 항목이 여러 행에 반복되는 표 파일 ${fmt(s.pii_files)}개는 체계적으로 정리된 개인정보 모음(개인정보파일)일 수 있습니다. <span class="law">(개인정보 보호법 제2조제4호)</span></span></li>`);
  if (s.files_skipped && s.findings_total) items.push(`<li><span class="lab l-info">검사 못함</span><span>암호·손상·압축 등으로 검사하지 못한 파일 ${fmt(s.files_skipped)}개는 직접 확인하세요.</span></li>`);
  $("nextBody").innerHTML = items.join("");
}

function renderFiles() {
  const types = S.summary.by_type.map((t) => t);
  $("fileHead").innerHTML = `<tr><th scope="col">파일 이름</th><th scope="col">상태</th>${types.map((t) => `<th scope="col" class="num">${esc(t.name)}</th>`).join("")}<th scope="col">등급</th></tr>`;
  const rows = S.files.slice(0, S.fileShown);
  $("fileBody").innerHTML = rows.map((f) => {
    const g = f.grade_counts;
    const tags = (f.is_pii_file ? `<span class="tag pii" title="${esc(f.pii_file_reason || "")}">개인정보파일 가능성</span>` : "") + (f.sensitive.length ? `<span class="tag sens">민감정보 동반: ${esc(f.sensitive.join(", "))}</span>` : "");
    const clickable = f.total > 0;
    return `<tr class="${clickable ? "clickable" : ""}" ${clickable ? `tabindex="0" data-file="${f.index}" aria-label="${esc(f.name)} 상세 보기"` : ""}>
      <td><div class="fname">${esc(f.name)}${tags}</div><div class="fpath" title="${esc(f.path)}">${esc(f.path)}</div>${f.message ? `<div class="note">${esc(f.message)}</div>` : ""}</td>
      <td><span class="st st-${f.status}">${esc(f.status_label)}</span></td>
      ${types.map((t) => `<td class="num">${f.counts[t.id] ? fmt(f.counts[t.id]) : "—"}</td>`).join("")}
      <td class="gcount">${f.total ? `<span class="g-sure" title="확실">● ${fmt(g.sure)}</span><span class="g-likely" title="가능성 높음">◐ ${fmt(g.likely)}</span><span class="g-suspect" title="의심">○ ${fmt(g.suspect)}</span>` : "—"}</td></tr>`;
  }).join("") || `<tr><td colspan="${types.length + 3}" class="note" style="text-align:center;padding:20px">검사한 파일이 없습니다</td></tr>`;
  $("fileInfo").textContent = `${fmt(Math.min(S.fileShown, S.files.length))} / ${fmt(S.files.length)}개`;
  $("fileMore").hidden = S.fileShown >= S.files.length;
}
$("fileMore").onclick = () => { S.fileShown += 100; renderFiles(); };
$("fileBody").onclick = (e) => { const r = e.target.closest("tr[data-file]"); if (r) openDetail(+r.dataset.file); };
$("fileBody").onkeydown = (e) => { const r = e.target.closest("tr[data-file]"); if (r && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); openDetail(+r.dataset.file); } };
$("btnAllDetail").onclick = () => openDetail(null);

// ------------------------------------------------------------------ 저장
async function doExport(f) {
  $("menuOther").hidden = true; $("btnOther").setAttribute("aria-expanded", "false");
  const r = await call("export", f);
  if (r && r.error) toast(r.error, 4500); else if (r && r.ok) toast("저장했습니다: " + r.path, 5000);
}
$("btnXlsx").onclick = () => doExport("xlsx");
$("btnOther").onclick = (e) => { e.stopPropagation(); const m = $("menuOther"); m.hidden = !m.hidden; $("btnOther").setAttribute("aria-expanded", String(!m.hidden)); if (!m.hidden) m.querySelector("button").focus(); };
$("menuOther").onclick = (e) => { const b = e.target.closest("[data-fmt]"); if (b) doExport(b.dataset.fmt); };
document.addEventListener("click", () => { $("menuOther").hidden = true; });
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  $("menuOther").hidden = true;
  if (!$("privacyModal").hidden) { $("privacyModal").hidden = true; $("btnPrivacy").focus(); }
});

// ------------------------------------------------------------------ 상세 보기 (6.3-4)
async function openDetail(fileIndex, type = "") {
  S.detail = { file: fileIndex, offset: 0 };
  const f = fileIndex === null ? null : S.files.find((x) => x.index === fileIndex);
  $("dTitle").textContent = f ? f.name : "전체 검출 상세";
  $("dSub").textContent = f ? `${f.path} · ${f.status_label} · 검출 ${fmt(f.total)}건${f.truncated ? " (상세는 앞쪽 일부만 기록)" : ""}` : `${fmt(S.summary.files_total)}개 파일 · 검출 ${fmt(S.summary.findings_total)}건`;
  $("dActions").hidden = !f;
  const types = f ? S.summary.by_type.filter((t) => f.counts[t.id]) : S.summary.by_type;
  $("fType").innerHTML = `<option value="">모든 항목</option>` + types.map((t) => `<option value="${t.id}">${esc(t.name)} (${fmt(f ? f.counts[t.id] : t.count)})</option>`).join("");
  $("fType").value = type; $("fGrade").value = ""; $("fText").value = "";
  $("cardGrid").innerHTML = "";
  show("vDetail");
  await loadCards(true);
}
async function loadCards(reset) {
  const d = S.detail;
  if (reset) { d.offset = 0; $("cardGrid").innerHTML = ""; }
  const r = await call("get_findings", d.file, $("fType").value, $("fGrade").value, d.offset, 60, $("fText").value.trim());
  d.offset += r.items.length;
  const html = r.items.map((x) => {
    const sens = x.sensitive_tags.length ? `<span class="tag sens">민감정보 동반: ${esc(x.sensitive_tags.join(", "))}</span>` : "";
    const same = x.same_record.length ? x.same_record.map((y) => `${esc(y.type_name)} <code>${esc(y.masked)}</code>`).join(", ") : "없음";
    return `<button class="fcard" aria-expanded="false">
      <span class="top"><span class="name">${gradeSym(x.grade)} ${esc(x.type_name)}</span><span class="valchip">${esc(x.masked)}</span></span>
      <span class="loc" title="${esc(x.location)}">${esc(x.location)}</span>
      ${d.file === null ? `<span class="file" title="${esc(x.path)}">${esc(x.file_name)}</span>` : ""}
      <span class="ev">근거: ${esc(x.evidence.join(", "))}</span>
      <span class="more"><b>등급</b> ${GRADE[x.grade][1]} · <b>분류</b> ${esc(x.category)} ${esc(S.info.categories[x.category].name)} · <b>위험도</b> ${esc(x.risk)}<br>
        <b>근거 조문</b> ${esc(S.info.type_basis[x.type_id] || "")}<br>
        <b>같은 줄·행의 다른 검출</b> ${same}${x.combo ? " → 결합 식별 가능" : ""}<br>${sens}</span>
    </button>`;
  }).join("");
  $("cardGrid").insertAdjacentHTML("beforeend", html || (reset ? `<p class="note">조건에 맞는 검출이 없습니다.</p>` : ""));
  $("dCount").textContent = `${fmt(Math.min(d.offset, r.total))} / ${fmt(r.total)}건`;
  $("btnMore").hidden = d.offset >= r.total;
}
$("cardGrid").onclick = (e) => { const c = e.target.closest(".fcard"); if (c) c.setAttribute("aria-expanded", c.getAttribute("aria-expanded") === "true" ? "false" : "true"); };
$("btnMore").onclick = () => loadCards(false);
["fType", "fGrade"].forEach((id) => ($(id).onchange = () => loadCards(true)));
let tmr; $("fText").oninput = () => { clearTimeout(tmr); tmr = setTimeout(() => loadCards(true), 250); };
$("btnBack").onclick = () => show("vResult");
$("dOpenFile").onclick = async () => { const f = S.files.find((x) => x.index === S.detail.file); const r = await call("open_file", f.path); if (r.error) toast(r.error); };
$("dOpenFolder").onclick = async () => { const f = S.files.find((x) => x.index === S.detail.file); const r = await call("open_folder", f.path); if (r.error) toast(r.error); };

// ------------------------------------------------------------------ 도움말·개인정보 처리 방식
function renderHelp() {
  const info = S.info, cats = info.categories;
  $("helpCats").innerHTML = `<table class="plain"><tr><th>분류</th><th>이름</th><th>위험도</th><th>근거</th></tr>` +
    Object.entries(cats).map(([k, c]) => `<tr><td>${k}</td><td>${esc(c.name)}</td><td>${esc(c.risk)}</td><td>${esc(c.basis)}</td></tr>`).join("") + "</table>";
  $("helpTypes").innerHTML = `<table class="plain"><tr><th>항목</th><th>분류</th><th>기본</th><th>근거 조문 요지</th></tr>` +
    info.catalog.map((t) => `<tr><td>${esc(t.name)}</td><td>${t.category}</td><td>${t.default_on ? "켜짐" : "꺼짐(참고)"}</td><td>${esc(info.type_basis[t.id])}</td></tr>`).join("") + "</table>";
  $("helpDisclaimer").textContent = info.disclaimer;
  $("helpLaw").textContent = `법령 기준일 ${info.law_base_date}: ${info.law_versions}`;
  $("helpLicenses").textContent = info.licenses || "라이선스 고지 파일(licenses/THIRD_PARTY_NOTICES.md)을 찾지 못했습니다.";
}
$("btnPrivacy").onclick = () => { $("privacyModal").hidden = false; $("privClose").focus(); };
$("privClose").onclick = () => { $("privacyModal").hidden = true; $("btnPrivacy").focus(); };
$("privacyModal").onclick = (e) => { if (e.target === $("privacyModal")) $("privacyModal").hidden = true; };

// pywebview 는 API 준비 이벤트 뒤에, 브라우저 모드는 바로 초기화
if (TOKEN) init().catch((e) => toast("초기화 실패: " + e.message, 6000));
else if (window.pywebview && window.pywebview.api) init();
else window.addEventListener("pywebviewready", () => init());
