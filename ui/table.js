/* PI-Scan 화면: 찾은 것 모두 (표). 거르기·차례·쪽은 프로그램(tidy table)이 정하고 여기서는 한 쪽(50줄)만 그린다.
   아무 줄이나 누르면 원래 값이 그 자리에 15초 동안 보이고, 고른 줄의 근거·관련 법·답하는 단추가 아래에 나온다. */
"use strict";
const NOF = { text: "", type: "", grade: "", sens: "", answer: "", file: "" };       // 거르기 없음
const COLS = ["f", "at", "ty", "v", "g", "near"];                                       // 너비를 바꿀 수 있는 칸 (칸 제목의 data-col). 나머지는 적힌 글에 맞춘다

Object.assign(Main.prototype, {
  blankTable() { return { T: null, RW: null, back: null, ...this.freshTable({}) }; },
  freshTable(s) { return { t: { ...NOF }, page: 0, cur: null, scope: "one", back: null, order: s.order || "file", group: !!s.group }; },
  async getTable(s) {
    const r = await this.late("T", "tidy", "table", { ...s.t, file: s.t.file === "" ? null : s.t.file, group: s.group, sort: s.order }, s.page, s.cur && s.cur[1] >= 0 ? s.cur : null);
    if (!r) return null;
    if (r.error) { toast(r.error); return null; }
    const at = r.rows.find((x) => s.cur && x.i === s.cur[0] && x.s === s.cur[1]) || r.rows[0], row = at ? await this.late("R", "tidy", "row", at.i, at.s, s.group) : {};
    if (!row || row.error) return null;
    this.held = null;                                 // 끌어서 바꾼 칸의 왼쪽을 붙들어 두던 것을 푼다
    return { T: r, RW: at ? row : null, cur: at ? [at.i, at.s] : null, page: r.offset, scope: at && row.scopes.some((x) => x.v === s.scope) ? s.scope : "one" };
  },
  async scan_(x) { this.hide(); const d = await this.getTable({ ...this.state, ...x }); if (d && this.state.scr === "table") this.setState({ ...x, ...d }); return d; },
  sieve(x) { return this.scan_({ t: { ...this.state.t, ...x }, page: 0, cur: null, scope: "one" }); },
  async turnTo(page, last) { const d = await this.scan_({ page, cur: null, scope: "one" }); if (d && last && d.T.rows.length) { const x = d.T.rows[d.T.rows.length - 1]; await this.scan_({ cur: [x.i, x.s] }); } const b = this.root.querySelector("[data-scroll]"); if (b && !last) b.scrollTop = 0; },
  async choose(x, eye) {
    this.hide();
    if (eye && x.open) this.reveal(x.i, x.s);
    const r = await this.late("R", "tidy", "row", x.i, x.s, this.state.group); if (r && !r.error) this.setState({ RW: r, cur: [x.i, x.s], scope: "one" });
  },
  // 이 줄의 파일을 연다. 표를 연 바로 그 파일이면 목록에서 온 것으로 친다 ([‹ 표]가 되풀이되지 않게)
  look(x) { const b = this.state.back, same = !!b && b.f === x.i; return this.enter(x.i, { first: false, to: x.s, pin: x.s, sig: x.sig, up: same ? b.up : "table", ...(same ? { back: null } : {}) }); },
  // 아래의 [맞음]·[아님]: 고른 범위에 답하고 아직 답하지 않은 다음 줄로 간다
  async mark(v) {
    const s = this.state; if (!s.cur) return;
    const eye = s.shown && s.shown.i === s.cur[1] && s.shown.f === s.cur[0], x = s.T.rows.find((y) => y.i === s.cur[0] && y.s === s.cur[1]), r = await this.ask_("answer_row", s.cur[0], s.cur[1], v, s.scope, s.group, x ? x.sig : ""); if (!r) return;
    this.hide();
    await this.after(r, this.said(r, v), false, { cur: r.next || r.at, scope: "one" });
    const c = this.state.cur; if (eye && r.next && c && c[0] === r.next[0] && c[1] === r.next[1]) this.reveal(c[0], c[1]);
  },
  async say1(x, v) { const r = await this.ask_("answer_row", x.i, x.s, x.a === v ? "" : v, "one", this.state.group, x.sig); if (r) { this.hide(); await this.after(r, this.said(r, x.a === v ? "" : v), !(r.moved || []).length, { cur: r.at }); } },
  async bulk(v) { const s = this.state, r = await this.ask_("answer_table", { ...s.t, file: s.t.file === "" ? null : s.t.file, group: s.group, sort: s.order }, v); if (r) await this.after(r, this.said(r, v), false, { box: "" }); },

  key_table(k, e, w) {
    const s = this.state, r = s.T; if (!r) return undefined;
    if (k === "Escape") return this.leave();
    const j = r.rows.findIndex((x) => s.cur && x.i === s.cur[0] && x.s === s.cur[1]), x = r.rows[j]; if (!x) return undefined;
    if (k === "eye") return x.open ? this.eyeRow(x) : undefined;
    if (k === "ok" || k === "no") return this.mark(k);
    if (k === "Enter" && w.tagName !== "BUTTON") return this.look(x);
    if (k === "ArrowDown" || k === "ArrowUp") {
      e.preventDefault();
      const to = r.rows[j + (k === "ArrowDown" ? 1 : -1)];
      if (to) return this.choose(to);
      if (k === "ArrowDown" && r.offset + r.size < r.total) return this.turnTo(r.offset + r.size);
      if (k === "ArrowUp" && r.offset) return this.turnTo(r.offset - r.size, true);
    }
    return undefined;
  },
  eyeRow(x) { const s = this.state; return s.shown && s.shown.f === x.i && s.shown.i === x.s ? this.hide() : this.reveal(x.i, x.s, true); },

  // ---------------------------------------------------------------- 칸 너비 (D-208): 칸 제목의 오른쪽 끝을 끌어 바꾸고 두 번 누르면 내용에 맞춘다
  // 정하지 않은 칸은 runtime.js 의 fit 이 적힌 글에 맞춘다. 끄는 동안에는 왼쪽 칸들을 그대로 붙들어(held), 경계가 끄는 자리를 따라오고 오른쪽 칸들만 늘고 준다
  widths() { return { ...(this.cols || S.settings.col_widths || {}), ...(this.held || {}) }; },
  setCol(th, v) {
    const name = (x) => (x.querySelector(".cg") || { dataset: {} }).dataset.col, px = (x) => Math.round(x.getBoundingClientRect().width), L = [...th.parentElement.children].filter(px), at = L.indexOf(th), mine = this.cols || S.settings.col_widths || {};
    const spare = L.slice(at + 1).reduce((a, x) => a + (mine[name(x)] ? 0 : Math.max(0, px(x) - x.__least)), 0);          // 오른쪽 칸들이 내줄 수 있는 만큼까지만 넓어진다
    this.held = Object.fromEntries(L.slice(0, at).map((x) => [name(x), px(x)]));
    this.saveCols({ ...mine, [name(th)]: Math.round(Math.max(60, Math.min(v, px(th) + spare))) });
  },
  saveCols(c) {
    this.cols = c; this.setState({});
    clearTimeout(this.colT); this.colT = setTimeout(() => saveSettings({ col_widths: c }).then(() => { if (this.cols === c) this.cols = null; }), 300);
  },
  gripDown(e) {
    if (e.button) return; e.preventDefault(); e.stopPropagation();
    const g = e.currentTarget, th = g.parentElement, x0 = e.clientX, w0 = th.getBoundingClientRect().width; let moved = false;
    g.setPointerCapture(e.pointerId);
    const move = (ev) => { if (!moved && Math.abs(ev.clientX - x0) < 3) return; moved = true; this.setCol(th, w0 + ev.clientX - x0); };
    const up = () => { g.removeEventListener("pointermove", move); g.removeEventListener("pointerup", up); g.removeEventListener("pointercancel", up); };
    g.addEventListener("pointermove", move); g.addEventListener("pointerup", up); g.addEventListener("pointercancel", up);
  },
  gripFit(e) { const th = e.currentTarget.parentElement; this.setCol(th, th.__wide); },
  gripKey(e) {
    if (e.key === "Home") { e.preventDefault(); e.stopPropagation(); this.held = null; e.currentTarget.closest("table").__fit = null; return this.saveCols({}); }         // 모든 칸을 다시 적힌 글에 맞춘다
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return undefined;
    e.preventDefault(); e.stopPropagation();
    const th = e.currentTarget.parentElement;
    return this.setCol(th, th.getBoundingClientRect().width + (e.shiftKey ? 60 : 20) * (e.key === "ArrowRight" ? 1 : -1));
  },

  // ---------------------------------------------------------------- 화면 자료
  vTable(s) {
    const r = s.T, t = s.t, R = s.RW, blind = !canSee(), on = Object.keys(NOF).some((k) => t[k] !== ""), one = t.file !== "", only = one && Object.keys(NOF).every((k) => k === "file" || t[k] === ""), eyeOf = (x) => !!s.shown && s.shown.f === x.i && s.shown.i === x.s;
    const cur = s.cur && r.rows.find((x) => x.i === s.cur[0] && x.s === s.cur[1]), eye = !!cur && eyeOf(cur), name = one ? ((r.files.find((f) => f.i === t.file) || (r.rows[0] && { name: r.rows[0].file }) || {}).name || "고른 파일") : "";
    const pick = (k, label, by, opts, v, go) => ({ key: k, label: `${label}${by} 거르기`, value: v === undefined ? String(t[k]) : v, set: (e) => (go ? go(e.target.value) : this.sieve({ [k]: k === "file" && e.target.value !== "" ? Number(e.target.value) : e.target.value })), opts: opts.map((o) => ({ key: o[0], v: String(o[0]), n: o[1] })) });
    const files = r.files.map((f) => [f.i, `${f.name} (${N(f.n)})`]); if (one && !r.files.some((f) => f.i === t.file)) files.unshift([t.file, name]);
    const w = this.widths(), W = Object.fromEntries(COLS.map((k) => [k, w[k] || null]));
    const at = R ? R.at.replace(/ \(열 '[^']*'\)$/, "") : "", col = R ? (R.at.match(/ \(열 '[^']*'\)$/) || [""])[0] : "";
    const more = r.found > r.base, kept = more ? "적어 둔 것" : "찾은 것";          // 많이 나온 파일은 앞쪽만 적어 둔다: 찾은 수와 표의 수를 함께 말한다
    return {
      eye, one, all: !one, back: !!s.back, goBack: () => this.leave(), on, clear: () => this.sieve(NOF), W, down: (e) => this.gripDown(e), fit: (e) => this.gripFit(e), keys: (e) => this.gripKey(e), hold: (e) => e.stopPropagation(),
      who: only ? name : "", title: only && s.group ? `에서 ${r.one > r.hits ? "적어 둔 것" : "찾은 것"} ${N(r.hits)}건을 ${N(r.total)}줄로 묶음` : only ? `에서 찾은 것 ${N(r.one)}건${r.one > r.hits ? ` 가운데 앞쪽 ${N(r.hits)}건` : ""}` : on ? `${kept} ${N(r.base)}건 가운데 ${N(r.hits)}건을 ${s.group ? `${N(r.total)}줄로 묶음` : "보고 있습니다"}` : s.group ? `${kept} ${N(r.base)}건을 같은 값끼리 묶어 ${N(r.total)}줄로 봅니다` : `찾은 것 ${N(r.found)}건${more ? ` 가운데 ${N(r.base)}건` : ""}`,
      front: more && !on && !s.group ? `많이 나온 파일 ${N(r.cut)}개는 앞쪽만 적었습니다` : "",
      q: this.tq === undefined ? t.text : this.tq, setQ: (e) => { this.tq = e.target.value; this.setState({}); clearTimeout(this.typing); this.typing = setTimeout(() => { const q = this.tq; this.sieve({ text: q }).then(() => { if (this.tq === q) this.tq = undefined; }); }, 250); },
      types: [{ key: "all", name: "모두", n: N(r.all_types), on: !t.type && !t.sens, go: () => this.sieve({ type: "", sens: "" }) }].concat(r.types.map((x) => ({ key: x.id, name: x.name, n: N(x.n), on: t.type === x.id, go: () => this.sieve({ type: t.type === x.id ? "" : x.id }) })), r.tags.map((x) => ({ key: "s" + x.id, name: `민감정보(${x.id})`, n: N(x.n), on: t.sens === x.id, go: () => this.sieve({ sens: t.sens === x.id ? "" : x.id }) }))),
      sures: r.grades.map((x) => ({ key: x.g, g: GR[x.g], name: x.name, n: N(x.n), on: t.grade === x.g, go: () => this.sieve({ grade: t.grade === x.g ? "" : x.g }) })),
      sels: [pick("answer", "답", "으로", [["", "답: 모두"], ["yet", "확인 안 함"], ["ok", "맞음"], ["no", "아님"]]), pick("file", "파일", "로", [["", `파일: 모두 (${N(r.n_files)}개)`], ...files]),
        { ...pick("order", "", "", [["file", "파일 차례로"], ["risk", "위험한 것부터"]], s.order, (v) => this.scan_({ order: v, page: 0, cur: null })), label: "차례" }],
      group: s.group, setGroup: () => this.scan_({ group: !s.group, page: 0, cur: null, scope: "one" }), pg: this.pages(r.offset, r.size, r.total, (n) => this.turnTo(n)),
      bulk: on && r.yet > 0, bulkText: !r.total ? "" : !on ? "항목이나 파일로 거르면 한꺼번에 답할 수 있습니다" : r.yet ? `아직 답하지 않은 ${N(r.yet)}건에 한꺼번에 답하기` : "보고 있는 것에 모두 답했습니다", allOk: () => this.bulk("ok"), allNo: () => (r.yet_files > 1 || r.yet > r.size || r.yet_sure ? this.setState({ box: "bulkno" }) : this.bulk("no")),
      rows: r.rows.map((x) => { const c = !!cur && x === cur, e = eyeOf(x); return { key: `${x.i}/${x.s}`, on: c, cur: String(c), pick: () => (e ? this.hide() : this.choose(x, true)), file: x.file, at: [x.doc, x.at, x.col].filter(Boolean).join(" · "), tip: x.tip, type: x.type, sens: x.sens, t: e ? s.shown.value : x.t, x: x.n > 1 ? `×${N(x.n)}` : "", eye: e, g: GR[x.g], sure: x.sure, near: x.near.join(" · ") || "없음", few: { list: x.near.length ? x.near : ["없음"], first: 2, brief: x.near.length ? x.kin : null, more: x.beside > x.near.length, tail: (n) => ` 외 ${N(x.beside - n)}` }, why: x.why, main: x.main,
        ok: x.a === "ok", no: x.a === "no", dead: !x.open, yes: (ev) => { ev.stopPropagation(); this.say1(x, "ok"); }, nope: (ev) => { ev.stopPropagation(); this.say1(x, "no"); } }; }), none: !r.total, noneText: on ? "조건에 맞는 것이 없습니다. 거르기를 지우면 모두 나옵니다." : s.on ? "아직 찾은 것이 없습니다. 나오는 대로 보여 드립니다." : "찾은 것이 없습니다.",
      cur: cur && R ? at : "", col, val: cur ? (eye ? s.shown.value : cur.t) : "", why: R ? `근거: ${R.why}` : "", law: R ? (eye ? `앞뒤 글: ${s.shown.before}${s.shown.value}${s.shown.after}` : `관련 법: ${R.law}`) : "", dead: !cur || !cur.open, shut: !cur || !cur.open || blind, seeName: blind ? "볼 수 없음" : eye ? "지금 가리기" : "원래 값 보기", seeTip: blind ? NOSEE : "", scope: s.scope, setScope: (e) => this.setState({ scope: e.target.value }), scopes: R ? R.scopes.map((x) => ({ key: x.v, v: x.v, n: x.name })) : [],
      ok: () => this.mark("ok"), no: () => this.mark("no"), reveal: () => this.eyeRow(cur), open: () => this.look(cur)
    };
  },
  box_bulkno(s, no, main) {
    const r = s.T, more = r.yet_files - r.yet_list.length;
    return { title: `${N(r.yet)}건에 모두 ‘아님’으로 답할까요?`, sub: `${r.yet_files > 1 ? `파일 ${N(r.yet_files)}개에 걸쳐 있습니다. ` : ""}답한 값은 파일 내용이 바뀌기 전까지 다시 묻지 않습니다.`, warn: r.yet_sure ? `‘확실’인 것이 ${N(r.yet_sure)}건 들어 있습니다.` : "",
      list: r.yet_list.map((x) => ({ key: x.name, a: x.name, b: `${N(x.n)}건` })).concat(more > 0 ? [{ key: "more", a: "그 밖에", b: `파일 ${N(more)}개` }] : []), btns: [no, main(`${N(r.yet)}건 모두 아님`, () => this.bulk("no"))] };
  }
});
