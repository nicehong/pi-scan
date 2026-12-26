/* PI-Scan 화면 (0.6.0, D-259).
   그리는 일은 runtime.js, 틀은 index.html, 찾고 판단하고 지우는 일은 모두 프로그램(app.py · pii/tidy.py)이 한다.
   화면은 프로그램이 준 자료를 보여 주고 누른 것을 프로그램에 전하기만 한다. 화면마다 파일이 하나씩 있고, 저마다 Main 에 함수를 더한다.
     app.js 바탕·검사할 곳·검사하는 동안 | list.js 파일 정리 | file.js 파일 하나 | table.js 찾은 것 모두 | run.js 실행·마침 | settings.js 설정·도움말
   Python 과는 pywebview js_api(프로그램 창) 또는 로컬 API(개발용 브라우저 화면)로 주고받는다. */
"use strict";
const $ = (id) => document.getElementById(id);
const N = (n) => Number(n || 0).toLocaleString("ko-KR");
// 칸에 들어가는 데까지 적는 글 (runtime.js parts). all 은 다 적은 글이다. amounts 는 [항목 이름, 수]를 적고 못 적은 것은 '그 밖에 N'으로 줄인다.
// 민감정보는 찾은 값에 붙는 표시라 이미 센 것이다. 그래서 '그 밖에'에는 세지 않고, 그것만 못 적었으면 이름만 적는다
const words = (L, x = {}) => { const list = L.filter(Boolean); return { pre: x.pre, post: x.post, brief: x.brief, tail: x.tail || (() => ""), list, all: `${x.pre || ""}${list.join(" · ")}${x.post || ""}` }; };
const amounts = (L, x = {}) => {
  const rest = (k) => L.slice(k).reduce((a, [t, n]) => a + (t.startsWith("민감정보(") ? 0 : n), 0);
  return L.length ? words(L.map(([a, n]) => `${a} ${N(n)}`), { pre: x.pre, post: x.post, tail: (k) => (rest(k) ? ` · 그 밖에 ${N(rest(k))}` : " · 민감정보") }) : words([x.had]);
};
const baseName = (p) => String(p).replace(/[\\/]+$/, "").split(/[\\/]/).pop() || p;
const dirName = (p) => { const s = String(p), i = Math.max(s.lastIndexOf("\\"), s.lastIndexOf("/")); return i > 0 ? s.slice(0, i) : s; };
const secText = (t) => {
  t = Math.round(t || 0);
  return t < 60 ? `${t}초` : t < 3600 ? `${Math.floor(t / 60)}분${t % 60 ? ` ${t % 60}초` : ""}` : `${Math.floor(t / 3600)}시간 ${Math.floor((t % 3600) / 60)}분`;
};
// 1767000000 → '12월 24일 오후 2시 10분' (해가 다르면 해도)
const whenText = (t) => {
  const d = new Date(t * 1000), h = d.getHours(), y = d.getFullYear();
  return `${y === new Date().getFullYear() ? "" : y + "년 "}${d.getMonth() + 1}월 ${d.getDate()}일 ${h < 12 ? "오전" : "오후"} ${h % 12 || 12}시${d.getMinutes() ? ` ${d.getMinutes()}분` : ""}`;
};
// 받침에 맞는 조사: josa("주소", "이/가") → '주소가'
const josa = (w, pair) => {
  const [a, b] = pair.split("/"), c = w.charCodeAt(w.length - 1) - 0xac00, t = c >= 0 && c < 11172 ? c % 28 : 0;
  return w + (t && !(a === "으로" && t === 8) ? a : b);
};
const S = { info: null, settings: null };             // 프로그램 정보와 설정
let app = null;                                       // 화면 하나 (Main)

// ------------------------------------------------------------------ 프로그램과 주고받기
const TOKEN = new URLSearchParams(location.search).get("t");
async function call(method, ...args) {
  if (window.pywebview && window.pywebview.api) return await window.pywebview.api[method](...args);
  const r = await fetch("/api/" + method, { method: "POST", headers: { "Content-Type": "application/json", "X-Token": TOKEN || "" }, body: JSON.stringify(args) });
  if (!r.ok) throw new Error("응답 오류 " + r.status);
  return await r.json();
}
function toast(msg, ms = 4000) {
  const t = $("toast");
  t.textContent = msg; t.classList.add("show");
  clearTimeout(toast.t); toast.t = setTimeout(() => t.classList.remove("show"), ms);
}
async function saveSettings(change) {
  S.settings = await call("save_settings", Object.assign({}, S.settings, change));
  if (app) app.setState({});
}
function applyTheme() {
  const t = S.settings.theme;
  if (t === "light" || t === "dark") document.documentElement.setAttribute("data-theme", t); else document.documentElement.removeAttribute("data-theme");
}
const normPath = (p) => (S.info && S.info.os === "Windows" ? p.toLowerCase() : p);
const canLock = () => !S.info || S.info.encrypt !== false;       // 암호 보관을 기관이 끌 수 있다 (D-177)
const canSee = () => S.settings.allow_reveal !== false;           // 설정 › 결과 기준에서 원래 값 보기를 끌 수 있다
const keeps = () => S.settings.keep_last_result !== false;     // 결과를 이 PC에 보관하는지 (설정 › 결과 기준)
const NOSEE = "원래 값 보기가 꺼져 있습니다 (설정 › 결과 기준).";

// ------------------------------------------------------------------ 화면
class Main extends View {
  constructor() {
    super();
    this.no = {};                                     // 부른 일마다 차례 번호: 늦게 온 답이 새 답을 덮지 않게
    this.marks = {};                                  // 되돌릴 것마다 그때 고른 것 (undone)
    this.setRoot = (el) => { this.root = el; };
    this.state = {
      scr: "start", has: false, sum: null, msg: "", again: false, undo: null, box: "", opt: "", text: "",
      targets: [], known: [], drives: null, sub: true, same: false, fresh: null, last: S.info.last_result, news: null, drag: false,
      on: false, paused: false, stopping: false, p: null, calm: 0,
      ...this.blank()
    };
  }
  // 검사를 새로 시작하거나 지난 결과를 열 때 비우는 것
  blank() {
    return { tab: "todo", sort: "risk", q: "", dir: "", from: 0, multi: false, pick: {}, L: null, f: -1, F: null, T: null, shown: null, ...(this.blankFile ? this.blankFile() : {}), ...(this.blankTable ? this.blankTable() : {}), ...(this.blankRun ? this.blankRun() : {}) };
  }
  anew() { this.lastCounts = null; this.marks = {}; }
  componentDidMount() {
    window.addEventListener("blur", () => this.cover());
    document.addEventListener("visibilitychange", () => { if (document.hidden) this.cover(); });
  }
  // 창이 뜨면 초점을 창 안으로 옮기고, 닫으면 누르던 단추로 돌려놓는다. 누른 단추가 사라져도 자판(O·X·Esc·Ctrl+Z)이 이어지게 초점을 화면에 둔다
  componentDidUpdate() {
    const s = this.state, root = this.root, at = document.activeElement, box = s.box || null, had = this.had || null;
    if (box !== had) {
      this.had = box;
      if (box && !had) this.from = at;
      if (box) root.querySelector("[role=dialog]").focus({ preventScroll: true });
      else { const b = this.from; this.from = null; if (b && b.isConnected && root.contains(b)) b.focus({ preventScroll: true }); }
    }
    if (!document.activeElement || document.activeElement === document.body) ((box && root.querySelector("[role=dialog]")) || root.querySelector("[data-home]") || root).focus({ preventScroll: true });
    if (this.keepSeen) this.keepSeen();
  }

  // ---------------------------------------------------------------- 부르고 받기
  // 같은 일을 거듭 부르면 마지막 것의 답만 쓴다. 프로그램이 대답하지 못하면 알리고 null
  async late(kind, name, ...args) {
    const n = (this.no[kind] = (this.no[kind] || 0) + 1);
    try {
      const r = await call(name, ...args);
      return n === this.no[kind] ? r : null;
    } catch (e) {
      if (n === this.no[kind]) toast("프로그램이 대답하지 않았습니다. 잠시 뒤에 다시 해 주세요.");
      return null;
    }
  }
  // 무엇을 하라고 시키기: 할 수 없으면 까닭을 알리고 null
  async ask(name, ...args) {
    let r = null;
    try { r = await call(name, ...args); } catch (e) { toast("프로그램이 대답하지 않았습니다. 잠시 뒤에 다시 해 주세요."); return null; }
    if (r && r.error) { toast(r.error, 6000); if (r.gone) this.load(); return null; }
    return r;
  }
  // 화면 옮기기: 자료를 받은 뒤에 바꾼다 (빈 화면이 깜박이지 않게)
  async go(scr, x = {}) {
    const n = (this.no.go = (this.no.go || 0) + 1);
    this.moving = true;
    const d = await this.data(scr, x);
    if (n !== this.no.go) return false;
    this.moving = false;
    if (!d) return false;
    this.hide();
    if ((scr === "list" || scr === "table") && !x.back && S.settings.last_view !== scr) saveSettings({ last_view: scr });          // 다음에 지난 결과를 열 때 같은 보기로
    this.setState({ scr, box: "", ...(this.state.again ? { msg: "", again: false } : {}), ...(this.state.scr === "run" && scr !== "run" ? { pw: "", pw2: "", rule: null, show: false } : {}), ...x, ...d });
    return true;
  }
  // 지금 화면의 자료를 새로 받는다
  async load() {
    const scr = this.state.scr;
    if (this.moving) return;
    const d = await this.data(scr, {});
    if (d && this.state.scr === scr) this.setState(d);
  }
  data(scr, x) { const s = { ...this.state, ...x }, get = { list: this.getList, file: this.getFile, table: this.getTable, run: this.getRun, done: this.getDone }[scr]; return get ? get.call(this, s) : {}; }
  tell(msg) { this.setState({ msg, again: true }); }
  // 답하거나 정한 뒤: 아래 막대에 알리고 화면을 새로 받는다. toggle 이면 같은 단추로 취소할 수 있으므로 [되돌리기]를 보이지 않는다
  async after(r, msg, toggle, x) {
    const { scr, f, tab, multi, pick, many, sel, pin, ask, cur, scope, sig } = this.state;
    if (r.undo && r.id === undefined && !this.marks[r.undo.id]) this.marks[r.undo.id] = { scr, f, tab, multi, pick, many, sel, pin, ask, cur, scope, sig };      // 되돌릴 때 고른 것까지 돌려놓게 적어 둔다
    const d = await this.data(scr, x || {});
    this.setState({ msg, again: !!toggle, undo: r.undo || null, ...x, ...(this.state.scr === scr ? d : {}) });
  }
  async undo() {
    if (this.state.on && !this.state.undo) return;
    const r = await this.ask("tidy", "undo"); if (!r) return;
    this.hide();
    await this.after(r, `되돌렸습니다: ${r.label}`, true, this.undone(this.marks[r.id]));
  }
  // 되돌리면 답한 것과 정한 것뿐 아니라 그때 고른 것과 [여러 개 고르기]까지 돌아온다. 그사이 다른 화면으로 옮겼으면 고른 것만 푼다
  undone(w) {
    const s = this.state, here = !!w && w.scr === s.scr;
    if (s.scr === "file") return here && w.f === s.f ? { sel: w.sel, pin: w.pin, many: w.many, ask: w.ask, ...(w.sig === s.sig ? {} : { sig: w.sig, opened: [], shows: {}, skip: {} }) } : { sel: [], ask: "", many: false };        // 그 답으로 적힌 줄이 달라졌으면 펼친 것은 푼다
    if (s.scr === "table") return here && w.cur ? { cur: w.cur, scope: w.scope } : {};
    return here && w.multi && w.tab === s.tab ? { multi: true, pick: w.pick } : {};
  }

  // ---------------------------------------------------------------- 원래 값 (15초 동안만, D-230)
  async reveal(f, i, asked) {
    if (!canSee()) return asked ? toast(NOSEE, 5000) : undefined;                         // 설정에서 꺼 두었으면 줄을 눌러도 가린 값 그대로
    const s = this.state, sig = s.scr === "file" ? s.sig : ((s.T ? s.T.rows : []).find((x) => x.i === f && x.s === i) || {}).sig;
    const r = await this.late("eye", "reveal_value", f, i, sig || ""); if (!r) return undefined;
    if (r.error) { toast(r.error, 6000); return r.gone ? this.load() : undefined; }
    clearTimeout(this.hush);
    this.setState({ shown: { f, i, ...r } });
    this.hush = setTimeout(() => this.hide(), (r.secs || 15) * 1000);
    return undefined;
  }
  hide() { clearTimeout(this.hush); this.no.eye = (this.no.eye || 0) + 1; if (this.state.shown) this.setState({ shown: null }); }
  // 다른 창으로 가면 보고 있던 원래 값과 비밀번호를 바로 가린다
  cover() { this.hide(); if (this.state.show) this.setState({ show: false }); }

  // ---------------------------------------------------------------- 자판
  onKey(e) {
    const s = this.state, w = e.target, k = e.key, c = e.code || "", typing = /^(INPUT|SELECT|TEXTAREA)$/.test(w.tagName || "") && !/checkbox|radio/.test(w.type || "");
    if (e.isComposing) return undefined;
    if (s.box) { if (k === "Escape" && !e.defaultPrevented) (this.edited(s) ? toast("바꾼 것이 있습니다. [저장]이나 [취소]를 눌러 주세요.") : this.shut()); if (k === "Tab") this.loop(e); return undefined; }
    if ((e.ctrlKey || e.metaKey) && c === "KeyZ" && !typing) { e.preventDefault(); return this.undo(); }
    if (typing || e.ctrlKey || e.metaKey || e.altKey) return undefined;
    // 글자 하나로 된 단축키는 설정에서 끌 수 있다. 한글 자판에서도 되게 글쇠의 자리(code)로 본다
    const on = S.settings.shortcuts !== false, key = on ? { KeyO: "ok", KeyX: "no", KeyV: "eye" }[c] || (/^(Digit|Numpad)[1-5]$/.test(c) ? c.slice(-1) : "") : "";
    const act = this["key_" + s.scr];
    return act ? act.call(this, key || k, e, w) : undefined;
  }
  // 창이 떠 있는 동안 Tab 은 창 안에서만 돈다
  loop(e) {
    const L = [...this.root.querySelectorAll("[role=dialog] button:not([disabled]),[role=dialog] input:not([disabled]),[role=dialog] select:not([disabled]),[role=dialog] textarea")].filter((x) => x.offsetParent);
    const i = L.indexOf(document.activeElement), to = e.shiftKey ? (i < 1 ? L.length - 1 : -1) : i === L.length - 1 ? 0 : -1;
    if (L[to]) { e.preventDefault(); L[to].focus(); }
  }
  shut() { this.setState({ box: "", opt: "", text: "" }); }

  // ---------------------------------------------------------------- 화면 자료
  // 쪽 번호: 처음 · 이전 · 1 … 4 5 6 … 23 · 다음 · 마지막 (사용자 결정 2026-12-02). 번호 칸의 수가 늘 같아서, 넘기는 동안 [다음]의 자리가 움직이지 않는다
  pages(offset, size, total, go) {
    const last = Math.ceil(total / size), cur = Math.floor(offset / size) + 1; if (last < 2) return null;
    const a = last < 8 ? [1, last] : cur < 5 ? [1, 5] : cur > last - 4 ? [last - 4, last] : [cur - 1, cur + 1], L = [], to = (n) => () => go((n - 1) * size);
    for (let n = a[0]; n <= a[1]; n++) L.push(n);
    if (a[0] > 1) L.unshift(1, 0);
    if (a[1] < last) L.push(-1, last);
    return { list: L.map((n) => ({ key: n, gap: n < 1, no: n > 0, n: N(n), name: `${N(n)}쪽`, cur: n === cur ? "page" : "false", go: to(n) })), text: `${N(cur)} / ${N(last)}쪽`, top: cur === 1, end: cur === last, first: to(1), prev: to(cur - 1), next: to(cur + 1), last: to(last) };
  }
  renderVals() {
    const s = this.state, is = {};
    ["start", "file", "table", "run", "done"].forEach((k) => { is[k] = s.scr === k; });
    is.files = s.scr === "list"; is.scan = is.files && s.on; is.list = is.files && !s.on; is.bar = is.files || is.file || is.table;
    const on = (x) => (x ? "page" : "false"), any = s.has || !!(s.last && s.last.exists), busy = this.running && this.running(s), panel = s.box === "set" || s.box === "help";
    const to = (scr, x) => async () => { if (!busy && (s.has || (await this.openLast(true)))) this.go(scr, x); };
    return {
      keys: S.settings.shortcuts !== false ? "on" : "off", is, setRoot: this.setRoot, onKey: (e) => this.onKey(e), hold: (e) => e.stopPropagation(), undo: () => this.undo(),
      nav: [["파일 정리", is.files || is.file || is.run, to("list", { tab: "todo" })], ["찾은 것 모두", is.table, to("table", this.freshTable ? this.freshTable(s) : {})], ["마침과 보고서", is.done, to("done")]].map((x) => ({ name: x[0], cur: on(x[1]), go: x[2], off: !any || busy })),
      goStart: () => { if (!busy) this.toStart(); }, startCur: on(is.start), goList: to("list", { tab: "todo" }), goRun: () => this.go("run"),
      openSet: () => this.openSet(), openHelp: () => this.openHelp(), openWay: () => this.openHelp("priv"),
      bar: is.bar ? this.vBar(s, is) : {}, st: is.start ? this.vStart(s) : {}, sc: is.scan ? this.vScan(s) : {}, L: is.files ? this.vList(s, is) : {},
      F: is.file && this.vFile ? this.vFile(s) : {}, T: is.table && this.vTable ? this.vTable(s) : {}, R: is.run && this.vRun ? this.vRun(s) : {}, D: is.done && this.vDone ? this.vDone(s) : {},
      box: s.box && !panel, B: s.box && !panel ? this.vBox(s) : {}, P: panel ? this.vPanel(s) : null, shut: () => this.shut(), drop: s.drag && !is.start ? (s.on || busy ? "검사하거나 실행하는 동안에는 넣을 수 없습니다" : "여기에 놓으면 검사할 곳에 넣습니다") : ""
    };
  }
  // 아래 막대: 방금 한 일과 [되돌리기], 정한 일의 수와 [확인하고 실행하기]
  vBar(s, is) {
    const c = this.counts(s), n = c.del + c.lock, eye = !!s.shown && (is.file || is.table) && (!s.msg || s.again), msg = eye ? "" : s.msg;
    const tip = eye ? "원래 값을 보고 있습니다. 15초 뒤에 가려지고, 다른 창으로 옮겨 가면 바로 가려집니다."
      : is.scan ? (keeps() ? "그만두거나 창을 닫아도 다음에 이어서 검사할 수 있습니다." : "결과를 보관하지 않도록 해 두어서, 창을 닫으면 찾은 것이 사라집니다.") + " 검사하는 동안에는 파일이 바뀌지 않습니다."
      : is.file ? "정하거나 답한 것은 실행하기 전까지 언제든 바꿀 수 있습니다."
      : is.table ? (canSee() ? "줄을 누르면 원래 값이 15초 동안 보입니다. 화면에만 보이고 어디에도 기록하지 않습니다." : "줄을 누르면 근거와 관련 법이 아래에 나옵니다. " + NOSEE)
      : s.tab === "unread" ? "PI-Scan이 암호를 건 보관본은 정상이므로 여기에 넣지 않고 ‘끝낸 파일’에 보여 줍니다."
      : s.tab === "fin" ? "그대로 두기로 한 것은 언제든 취소할 수 있습니다. 실행을 마친 것은 되돌릴 수 없습니다."
      : `${s.sum && s.sum.finished_at ? whenText(s.sum.finished_at) + "에 검사 · " : ""}파일 ${N(c.files)}개 가운데 ${N(c.none + c.empty)}개는 나온 것 없음`;
    return { icon: msg ? "ok" : "i", msg: msg || tip, undo: !!s.undo && !s.again && !!msg, can: !s.on, n: n ? `정한 일 ${N(n)}개` : "", plan: n ? ` · 지우기 ${N(c.del)}${canLock() ? ` · 암호 보관 ${N(c.lock)}` : ""}` : "아직 정한 일이 없습니다",
      main: n > 0 && (is.files || c.planned === c.todo), off: !n };
  }
  counts(s) {
    const d = (s.scr === "file" ? s.F : s.scr === "table" ? s.T : s.L) || {};
    if (d.counts) this.lastCounts = d.counts;
    return d.counts || this.lastCounts || { files: 0, todo: 0, planned: 0, unread: 0, fin: 0, none: 0, empty: 0, unread_set: 0, del: 0, lock: 0 };
  }

  // ---------------------------------------------------------------- 1. 검사할 곳
  vStart(s) {
    const has = (p) => s.targets.some((t) => normPath(t.path) === normPath(p)), flip = (p) => () => (has(p) ? this.drop(p) : this.add([p]));
    const places = s.known.map((p) => ({ key: p.path, name: p.name, at: p.path, on: has(p.path), off: false, pick: flip(p.path) }))
      .concat((s.drives || []).map((d) => ({ key: d.path, name: d.kind === "폴더" ? d.label : `${d.name} 드라이브 전체`, on: has(d.path), off: !d.ready && !has(d.path), pick: flip(d.path),
        at: !d.ready ? (d.kind === "응답 없음" ? "대답하지 않는 드라이브입니다. 연결을 확인해 주세요" : "준비되지 않았습니다") : d.system ? "Windows와 프로그램 폴더는 빼고 검사합니다" : d.kind === "폴더" ? d.path : [d.label, d.kind, d.size].filter(Boolean).join(" · ") })));
    const shown = places.map((p) => normPath(p.key)), mine = s.targets.filter((t) => !shown.includes(normPath(t.path))), n = s.targets.length, set = S.settings, all = (S.info.file_groups || []).length;
    return {
      same: s.same && n ? "지난번에 검사한 곳은 미리 골라 두었습니다. " : "", news: this.vNews ? this.vNews(s) : null, left: this.vLeft(s), places, wait: s.drives === null,
      drop: s.drag, dropText: s.drag ? "여기에 놓으면 넣습니다" : "여기에 끌어다 놓거나", addTitle: mine.length ? `직접 고른 곳 ${N(mine.length)}개` : "직접 고른 곳", any: mine.length > 0, empty: !mine.length,
      none: () => this.setState({ targets: s.targets.filter((t) => !mine.includes(t)) }), addFile: () => this.pickPaths("pick_files"), addDir: () => this.pickPaths("pick_folder"),
      added: mine.map((t) => ({ key: t.path, name: t.kind === "드라이브" ? t.path : baseName(t.path), dir: t.kind === "드라이브" ? "드라이브 전체" : dirName(t.path), at: { 파일: "파일", 드라이브: "" }[t.kind] ?? "폴더 · 압축 파일 안까지", label: `${t.path} 빼기`, fresh: !!(s.fresh && s.fresh.has(normPath(t.path))), drop: () => this.drop(t.path) })),
      sum: s.on ? "지금 검사하고 있습니다" : n ? `${N(n)}곳을 검사합니다` : "검사할 곳을 골라 주세요", sub: s.sub, setSub: () => this.setState({ sub: !s.sub }),
      what: `찾는 항목 ${set.enabled_types.length}종 · 그림 속 글자${set.ocr_enabled && S.info.ocr_ready ? "도 읽습니다" : "는 읽지 않습니다"}${set.file_groups ? ` · 파일 형식 ${set.file_groups.length}/${all}종` : ""}`,
      off: !n && !s.on, main: !this.leftMain(s), goName: s.on ? "검사 보기" : this.leftMain(s) ? "새로 검사 시작" : "검사 시작", go: () => (s.on ? this.go("list") : this.wantScan())
    };
  }
  // 지난 검사를 이어 갈 것이 있으면 그것이 이 화면의 으뜸 단추다
  leftMain(s) { const l = s.last; return !s.on && (this.cut(s) || (s.has ? this.counts(s).todo > 0 : !!(l && l.exists && l.left && l.left.todo > 0))); }
  // 끝까지 하지 않은 검사: 그 자리에서든 다음에 켰을 때든 이어서 할 수 있다
  cut(s) { const l = s.last; return !!l && l.exists && (s.has ? !!s.sum && s.sum.state !== "done" && l.state !== "done" : l.state !== "done"); }
  vLeft(s) {
    const l = s.last || {}, B = (name, go, main) => ({ key: name, name, go, main: !!main }), forget = B("지난 결과 지우기", () => this.setState({ box: "forget" })), c = this.counts(s);
    if (s.on) return null;
    if (s.has && !this.cut(s)) {                     // 이미 열려 있는 결과
      const plan = c.del + c.lock, when = s.sum && s.sum.finished_at ? `${whenText(s.sum.finished_at)}에 검사한 결과입니다. ` : "";
      if (c.todo) return { title: plan ? `정해 두고 아직 실행하지 않은 파일이 ${N(plan)}개 있습니다` : `정리하다 만 파일이 ${N(c.todo)}개 있습니다`, sub: `${when}${plan ? "파일은 모두 아직 그대로입니다." : "답한 것과 정한 것은 그대로 남아 있습니다."}`, btns: [B("이어서 정리하기", () => this.go("list", { tab: "todo" }), true), forget] };
      return c.files ? { calm: true, title: "앞의 검사를 모두 정리했습니다", sub: `${when}새로 검사하면 앞의 결과는 지워집니다.`, btns: [B("지난 결과 보기", () => this.go("list", { tab: "todo" })), forget] } : null;
    }
    if (l.locked) return { calm: true, title: "지난 결과를 열 수 없습니다", sub: l.no_lock
      ? "이번 실행에서는 Windows 계정 잠금을 쓸 수 없습니다. 지난 결과와 답은 그대로 두었으니 Windows에 로그인한 상태에서 다시 켜면 열립니다. 이번에 검사한 결과와 답은 보관하지 않습니다."
      : `다른 PC나 다른 Windows 계정에서 보관했거나, 계정 암호를 초기화했거나, 보관 파일이 깨졌습니다. 다시 검사하면 새로 보관합니다.${l.lost_rules ? ` 전에 답한 ${N(l.lost_rules)}개도 적용되지 않으니 필요하면 다시 답해 주세요.` : ""}`, btns: l.no_lock ? [] : [forget] };
    if (!l.exists) return null;
    const T = l.targets || [], at = `${T.slice(0, 2).map(baseName).join(", ")}${T.length > 2 ? ` 외 ${T.length - 2}곳` : ""}`, open = B(l.state === "done" ? "이어서 정리하기" : "찾은 것만 보기", () => (s.has ? this.go("list", { tab: "todo" }) : this.openLast()), l.state === "done");
    if (l.state !== "done") return { title: s.has ? "검사를 끝까지 하지 않았습니다" : "지난번 검사가 끝나지 않았습니다", btns: [B("이어서 검사", () => this.resume(), true), open, forget],
      sub: `${whenText(l.saved_at)} · ${at} · ${{ paused: "잠시 멈춘 채 꺼짐", cancelled: "그만둠" }[s.has ? s.sum.state : l.state] || "검사하다가 꺼짐"} · 파일 ${N(l.files_total)}개를 읽어 ${N(l.files_found)}개에서 찾음${l.partials ? ` · 읽다 만 큰 파일 ${N(l.partials)}개는 멈춘 곳부터` : ""}` };
    const left = l.left || {}, sub = `${whenText(l.saved_at)}에 검사한 결과입니다. ${at}, 파일 ${N(l.files_total)}개.`;
    if (l.left ? left.todo : l.files_found) return { title: left.planned ? `정해 두고 아직 실행하지 않은 파일이 ${N(left.planned)}개 있습니다` : `정리하다 만 파일이 ${N(l.left ? left.todo : l.files_found)}개 있습니다`, sub: `${sub} ${left.planned ? "파일은 모두 아직 그대로입니다." : "답한 것과 정한 것은 그대로 남아 있습니다."}`, btns: [open, forget] };
    return { calm: true, title: "지난번 검사는 모두 정리했습니다", sub, btns: [B("지난 결과 보기", () => this.openLast()), forget] };
  }
  async toStart() {
    this.hide();
    this.setState({ scr: "start", box: "", drag: false, ...(this.state.again ? { msg: "", again: false } : {}) });
    if (!this.state.on) { const l = await this.late("last", "last_result_info"); if (l) this.setState({ last: l }); }
  }
  async pickPaths(how) { const r = await this.ask(how); if (r) this.add(Array.isArray(r) ? r : r.paths || []); }
  async add(paths, quiet) {
    const list = (paths || []).filter(Boolean); if (!list.length) return;
    if (this.state.on) return toast("검사하는 동안에는 검사할 곳을 바꿀 수 없습니다. 끝나거나 그만둔 뒤에 넣어 주세요.");
    const desc = await this.ask("describe_paths", list); if (!desc) return;
    const have = this.state.targets, ok = desc.filter((d) => d.kind !== "없음"), plus = ok.filter((d, i) => !have.concat(ok.slice(0, i)).some((t) => normPath(t.path) === normPath(d.path))), miss = desc.length - ok.length;
    this.setState({ targets: this.state.targets.concat(plus), ...(quiet ? { same: plus.length > 0 } : { fresh: new Set(ok.map((d) => normPath(d.path))) }) });
    clearTimeout(this.fade); this.fade = setTimeout(() => this.setState({ fresh: null }), 1800);
    if (miss) toast(`${miss}곳은 찾을 수 없어 넣지 않았습니다.`);
  }
  drop(path) { this.setState({ targets: this.state.targets.filter((t) => normPath(t.path) !== normPath(path)) }); }
  // 새 검사: 정해 두고 실행하지 않은 것이 있으면 한 번 묻는다
  wantScan() {
    const s = this.state, c = this.counts(s), n = s.has ? c.del + c.lock : s.last && s.last.left ? s.last.left.planned : 0;
    if (n) return this.setState({ box: "again", opt: String(n) });
    return this.startScan();
  }
  async startScan() {
    const s = this.state;
    if (!s.targets.length) return toast("검사할 곳을 먼저 골라 주세요.");
    const r = await this.ask("start_scan", s.targets.map((t) => t.path), Object.assign({}, S.settings, { include_subfolders: s.sub }));
    if (r) this.began();
  }
  async resume() {
    const r = await this.ask("resume_last", false); if (!r) return;
    this.setState({ targets: await call("describe_paths", r.targets || []), sub: r.include_subfolders !== false });
    this.began();
    toast(r.missing ? `지난번에 검사한 곳 가운데 ${r.missing}곳은 찾을 수 없어 빼고 검사합니다.` : "읽은 파일은 건너뛰고 나머지를 검사합니다.", 5000);
  }
  began() {
    this.anew(); this.order = []; this.seenAt = 0; this.cost = 0; this.lastDone = -1; this.flips = 0;
    this.setState({ ...this.blank(), scr: "list", has: true, on: true, paused: false, stopping: false, p: null, calm: 0, sum: null, msg: "", undo: null, box: "", opt: "" });
    this.load();
    if (!window.pywebview) { clearInterval(this.poll); this.poll = setInterval(pollEvents, 250); }
  }
  async openLast(quiet) {
    const r = await this.ask("open_last_result"); if (!r) return false;
    this.anew();
    this.setState({ ...this.blank(), has: true, sum: r.summary, msg: "", undo: null });
    if (!quiet) await this.go(S.settings.last_view === "table" ? "table" : "list", { tab: "todo" });
    return true;
  }
  async forget() {
    const r = await this.ask("forget_last_result"); if (!r) return;
    this.anew();
    this.setState({ ...this.blank(), scr: "start", has: false, sum: null, last: null, msg: "", undo: null, box: "", targets: [], same: false });
    toast("지난 결과를 지웠습니다.");
  }

  // ---------------------------------------------------------------- 2. 검사하는 동안
  vScan(s) {
    const p = s.p || {}, find = !s.p || p.state === "listing", files = this.running8(p, s), part = (p.current_files || []).reduce((a, f) => a + (typeof f.frac === "number" ? f.frac : 0), 0);
    const pct = p.total && !p.listing && !find ? Math.min(100, ((p.done + part) / p.total) * 100) : 0, slow = files.filter((f) => f.state === "slow").length, stuck = files.filter((f) => f.state === "stuck").length, open = !!S.settings.progress_files_open;
    const some = [p.eta > 3 && !s.paused ? `남은 시간 약 ${secText(p.eta)}` : "", p.elapsed ? `걸린 시간 ${secText(p.elapsed)}` : "", p.unreadable_dirs ? `열지 못한 폴더 ${N(p.unreadable_dirs)}곳` : ""].filter(Boolean).map((x) => " · " + x).join("");
    const what = find ? (p.listed ? `지금까지 파일 ${N(p.listed)}개를 찾았습니다` : "고른 곳을 살펴보고 있습니다") : p.listing ? `파일 ${N(p.done)}개를 마쳤습니다 · 더 찾는 중 (지금까지 ${N(p.total)}개)` : `파일 ${N(p.total)}개 가운데 ${N(p.done)}개를 마쳤습니다`;
    const one = files.find((f) => !f.queued) || null, more = files.filter((f) => !f.queued).length - 1, at = one ? one.where || dirName(one.path || "") : dirName(p.current || "");
    return {
      title: s.stopping ? "검사를 그만두고 있습니다" : s.paused ? (p.pause_settling ? "멈추고 있습니다" : "잠시 멈추었습니다") : find ? "검사할 파일을 찾고 있습니다" : "검사하고 있습니다",
      sub: s.stopping ? "읽던 파일을 끊고 멈추는 중입니다. 끝까지 읽지 못한 파일은 결과에 넣지 않습니다." : s.paused && p.pause_settling ? `읽던 파일 ${N(p.pause_settling)}개가 멈추는 중입니다. 그림 속 글자를 읽던 파일은 그 그림을 마친 뒤에 멈춥니다.` : what + some + (s.paused ? " · 이어서 검사하면 멈춘 곳부터 읽습니다" : ""),
      now: Math.floor(pct), ind: !s.paused && (find || !!p.listing), bar: `width: ${pct.toFixed(1)}%`, busy: s.stopping, toggleName: s.paused ? "이어서 검사" : "잠시 멈추기", toggle: () => this.flipPause(), stop: () => this.stopScan("cancel_scan"),
      lead: s.paused ? "읽다가 멈춘 것: " : "지금 읽는 것: ", doc: one ? one.name : p.current ? baseName(p.current) : "", at: (at ? `(${at})` : "") + (more > 0 ? ` 외 ${N(more)}개` : ""), path: one ? one.tip : p.current || "",
      warn: s.paused ? "" : stuck ? `${N(stuck)}개는 2분 넘게 나아가지 않습니다` : slow ? `${N(slow)}개가 잠시 나아가지 않습니다` : "", can: files.length > 0, open: open && files.length > 0, flipName: open ? "접기" : "파일별로 보기", flip: () => saveSettings({ progress_files_open: !open }), files,
      stuck: p.ocr_alert && !p.ocr_off && !s.stopping && p.ocr_alert.files >= s.calm ? N(p.ocr_alert.files) : 0, stay: () => this.setState({ calm: p.ocr_alert.files + 3 }), noOcr: async () => { if (await this.ask("ocr_decision", "off")) { this.setState({ calm: 1e9 }); this.tell("남은 파일은 글자 인식 없이 검사합니다. 읽지 못한 그림은 보고서에 그대로 적습니다."); } }
    };
  }
  // 파일별 진행 (D-97·D-114): 줄의 차례를 지켜 다른 파일의 막대로 바뀌어 보이지 않게 한다
  running8(p, s) {
    const L = p.state === "scanning" || p.state === "paused" ? p.current_files || [] : [], id = (f) => f.path || f.name, keep = (this.order || []).filter((k) => L.some((f) => id(f) === k));
    L.forEach((f) => { if (!keep.includes(id(f))) keep.push(id(f)); });
    this.order = keep;
    return keep.map((k) => {
      const f = L.find((x) => id(x) === k), known = typeof f.frac === "number", pct = known ? Math.min(100, Math.floor(f.frac * 100)) : 0;
      const state = f.queued ? "queued" : s.paused ? "pause" : !known && !f.text ? "wait" : f.ago <= 20 ? "live" : f.ago < 120 ? "slow" : "stuck";
      const say = { queued: "차례를 기다리는 중", pause: f.held ? "멈춤" : "지금 하던 글자 인식이 끝나면 멈춤", wait: "준비하는 중", live: "읽는 중", slow: `${secText(f.ago)} 동안 나아가지 않음`, stuck: `${secText(f.ago)} 동안 나아가지 않음. 작업 관리자에서 tesseract.exe가 ‘일시 중단됨’인지 확인해 주세요` }[state];
      return { ...f, key: k, state, tip: f.name + (f.where ? ` › ${f.where}` : "") + (f.path ? `\n${f.path}` : ""), note: f.queued ? say : `${say} · ${secText(f.secs)}째${f.text ? ` · ${f.text}` : ""}`, now: pct, bar: `width: ${pct}%`, pct: known ? pct + "%" : "" };
    });
  }
  async flipPause() { const r = await this.ask(this.state.paused ? "resume_scan" : "pause_scan"); if (r) { this.flips = r.flips; this.setState({ paused: !!r.paused, p: { ...this.state.p, pause_settling: r.paused ? 1 : 0 } }); } }
  async stopScan(how) { if (await this.ask(how)) this.setState({ stopping: true }); }
  onProgress(p) {
    const s = this.state; if (!s.on || p.flips < this.flips) return;               // 단추를 누르기 전에 떠난 소식이 늦게 온 것
    this.setState({ p, paused: p.state === "paused" });
    // 목록은 1초에 한 번까지만, 받는 데 오래 걸리면 더 드물게 새로 받는다
    if (s.scr === "list" && p.done !== this.lastDone && Date.now() - (this.seenAt || 0) > Math.max(1000, (this.cost || 0) * 5)) {
      this.lastDone = p.done; this.seenAt = Date.now();
      this.load().then(() => { this.cost = Date.now() - this.seenAt; });
    }
  }
  async onDone(sum) {
    clearInterval(this.poll);
    const s = this.state, cut = sum.state === "cancelled", n = N(sum.files_total);
    this.setState({ on: false, paused: false, stopping: false, p: null, sum, again: true, msg: cut ? `검사를 그만두었습니다. 읽은 파일은 ${n}개입니다.${keeps() ? " [새로 검사]를 누르면 이어서 할 수 있습니다." : ""}` : `검사를 마쳤습니다. 파일 ${n}개를 ${secText(sum.elapsed)} 만에 읽었습니다.${sum.unreadable_dirs_total ? ` 열지 못한 폴더 ${N(sum.unreadable_dirs_total)}곳은 ‘읽지 못한 파일’에서 볼 수 있습니다.` : ""}` });
    await this.load();
  }

  // ---------------------------------------------------------------- 창
  vBox(s) {
    const f = this["box_" + s.box];
    return f ? f.call(this, s, { name: "취소", go: () => this.shut() }, (name, go, off) => ({ name, go, off: !!off, main: true })) : { title: "", btns: [] };
  }
  box_forget(s, no, main) {
    return { title: "지난 결과를 지울까요?", sub: "찾은 것의 목록과 정해 둔 것이 이 PC에서 지워집니다. 검사한 파일과, 맞음·아님으로 답한 기록은 그대로 있습니다. 지운 결과는 되살릴 수 없습니다.", btns: [no, main("지난 결과 지우기", () => this.forget())] };
  }
  box_again(s, no, main) {
    return { title: "정해 둔 것을 두고 새로 검사할까요?", sub: `파일 ${N(s.opt)}개를 어떻게 할지 정했지만 아직 실행하지 않았습니다. 새로 검사하면 정해 둔 것이 지워집니다. 파일은 그대로입니다.`, btns: [no, main("새로 검사", () => { this.shut(); this.startScan(); })] };
  }
}

// ------------------------------------------------------------------ 끌어놓기 (D-101 · D-102 · D-106)
// 파일을 끌 때만 놓는 칸을 강조하고, 끄는 동안 이어지는 dragover 가 0.4초 끊기면 지운다. 끄는 동안에는 마우스 이동·글쇠 신호가 오지 않으므로
// 그런 신호가 오면 끌기는 이미 끝난 것이다 (창 밖에서 놓으면 끝났다는 신호가 오지 않아 강조가 남던 것)
let lastDrop = 0, dragTimer = 0;
const isFileDrag = (e) => !!(e.dataTransfer && Array.from(e.dataTransfer.types || []).includes("Files"));
function dragOff() { clearTimeout(dragTimer); if (app && app.state.drag) app.setState({ drag: false }); }
function dragOn(e) { if (!isFileDrag(e)) return; e.preventDefault(); if (app && !app.state.drag) app.setState({ drag: true }); clearTimeout(dragTimer); dragTimer = setTimeout(dragOff, 400); }
document.addEventListener("dragenter", dragOn);
document.addEventListener("dragover", dragOn);
["dragend", "mousemove", "mousedown", "pointerdown", "wheel", "keydown", "visibilitychange"].forEach((ev) => document.addEventListener(ev, dragOff, { passive: true }));
["blur", "focus"].forEach((ev) => window.addEventListener(ev, dragOff));
document.addEventListener("drop", (e) => {
  e.preventDefault(); dragOff();
  if (!isFileDrag(e)) return;
  setTimeout(() => {                                   // 놓은 것의 위치는 프로그램 쪽에서 온다 (onDropPaths)
    if (Date.now() - lastDrop > 3000) toast(S.info.mode === "desktop" ? "끌어다 놓은 것의 위치를 받지 못했습니다. [파일 고르기]나 [폴더 고르기]로 넣어 주세요." : "개발용 브라우저 화면에서는 [파일 고르기]나 [폴더 고르기]로 넣어 주세요.", 5000);
  }, 1500);
});
// 프로그램이 화면에 알리는 것
window.App = {
  onDropPaths(paths) { lastDrop = Date.now(); if (app.state.on || (app.running && app.running(app.state))) return toast("검사하거나 실행하는 동안에는 넣을 수 없습니다."); if (app.state.scr !== "start") app.toStart(); return app.add(paths); },
  onDropFailed() { lastDrop = Date.now(); toast("끌어다 놓은 것의 위치를 받지 못했습니다. [파일 고르기]나 [폴더 고르기]로 넣어 주세요.", 5000); },
  onProgress(p) { app.onProgress(p); },
  onDone(sum) { return app.onDone(sum); },
  onError(e) { toast((e && e.message) || "검사하다가 오류가 났습니다.", 8000); }
};
async function pollEvents() { try { for (const [name, x] of await call("poll_events")) window.App[name](x); } catch (_) { /* 다음 차례에 다시 */ } }
// 개발용 브라우저 화면에서는 창 닫기를 막을 수 없어 브라우저의 확인 창을 띄운다 (프로그램 창은 Python 이 묻는다)
window.addEventListener("beforeunload", (e) => { if (!window.pywebview && app && (app.state.on || (app.running && app.running(app.state)))) { e.preventDefault(); e.returnValue = ""; } });

// ------------------------------------------------------------------ 시작
// 드라이브·새 버전은 화면을 연 뒤에 뒤에서 알아본다 — 대답 없는 드라이브 때문에 시작 화면이 멈추지 않게 (D-169)
async function init() {
  S.info = await call("init");
  S.settings = S.info.settings;
  applyTheme();
  app = window.mount(new Main());
  const boot = $("boot"); boot.classList.add("done"); setTimeout(() => boot.remove(), 300);
  if (!window.pywebview) setInterval(() => { call("ping").catch(() => {}); }, 30000);        // 브라우저 화면이 열려 있음을 알림 (D-172)
  const l = S.info.last_result;
  if (l && l.targets && l.targets.length) app.add(l.targets, true);
  call("known_places").then((d) => app.setState({ known: d || [] }), () => {});
  call("list_drives").then((d) => app.setState({ drives: d || [] }), () => app.setState({ drives: [] }));
  if (app.news) setTimeout(() => app.news(), 1500);
  if (S.settings.open_last && l && l.exists && l.state === "done" && (await app.openLast(true))) app.go(S.settings.last_view === "table" ? "table" : "list", { tab: "todo" });
}
// 화면 스크립트 오류를 프로그램 로그에 남긴다 (D-170) — 빈 창·멈춤의 까닭을 알 수 있게. 주소의 접속 값(?t=)은 남기지 않는다
function reportErr(m) { try { const p = call("client_error", String(m).slice(0, 500)); if (p && p.catch) p.catch(() => {}); } catch (_) { /* 무시 */ } }
const bootFail = (e) => { const m = e && e.message ? e.message : e; $("boot").classList.add("bad"); $("bootMsg").textContent = `시작하지 못했습니다: ${m}. 프로그램을 다시 실행해 주세요.`; reportErr("시작 실패: " + m); };
window.addEventListener("error", (e) => reportErr(`${e.message} @${(e.filename || "").split("?")[0].split(/[\\/]/).filter(Boolean).pop() || ""}:${e.lineno || ""}`));
window.addEventListener("unhandledrejection", (e) => reportErr("처리되지 않은 약속: " + (e.reason && e.reason.message ? e.reason.message : e.reason)));
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => { if (app) app.setState({}); });
window.addEventListener("DOMContentLoaded", () => {
  if (TOKEN || (window.pywebview && window.pywebview.api)) init().catch(bootFail);
  else window.addEventListener("pywebviewready", () => init().catch(bootFail));
});
