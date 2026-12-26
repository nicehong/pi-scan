/* PI-Scan 화면: 파일 하나 살피기. 왼쪽은 찾은 것(묶음마다 한 줄), 오른쪽은 지금 할 일(맞는지 답하기 · 이 파일을 어떻게 할까요).
   묶는 법, 물을 말, 다음에 물을 값은 프로그램(pii/review.py)이 정한다. */
"use strict";
const GR = { sure: "s", likely: "l", suspect: "q" }, SURE = { sure: "확실", likely: "가능성 높음", suspect: "의심" };
// 글자의 폭을 어림한다: 한글, 숫자·영문, 붙임표
const wide = (t, ko, en, dash) => [...String(t)].reduce((a, c) => a + (c > "~" ? ko : c === "-" || c === " " || c === "," ? dash : en), 0);

Object.assign(Main.prototype, {
  blankFile() { return { f: -1, F: null, up: "list", back: null, ...this.fresh() }; },
  fresh() { return { opened: [], shows: {}, sel: [], pin: -1, ask: "", skip: {}, many: false, fix: false, at: 0, next: null, first: false, to: null, sig: "" }; },
  async getFile(s) {
    // sig: 펼친 것과 고른 것의 번호를 받은 때의 표시. 그 뒤 적힌 줄이 달라졌으면(moved) 프로그램이 번호를 모두 버리므로 여기서도 버린다
    const r = await this.late("F", "tidy", "file", s.f, { sig: s.sig, opened: s.opened, show: s.shows, sel: s.sel, ask: s.ask, skip: Object.keys(s.skip).map((k) => (k[0] === "g" ? k.slice(1) : Number(k))), offset: s.at, enter: s.first, ...(s.to !== null && s.to !== undefined ? { to: s.to } : {}), ...(s.next ? { next: s.next } : {}) });
    if (!r) return null;
    if (r.error) { toast(r.error); if (r.gone) this.go("list", { tab: "todo" }); return null; }
    return { F: r, sel: r.sel, ask: r.ask, opened: r.opened, at: r.offset, next: null, first: false, to: null, sig: r.sig, ...(r.moved ? { shows: {}, skip: {}, many: false } : {}), ...(s.to !== null && s.to !== undefined && r.sel.length ? { pin: r.sel[0] } : {}) };
  },
  // 파일을 연다. 찾은 것이 모두 '의심'이면 맞는지부터 묻는다
  enter(f, x) { return this.go("file", { ...this.fresh(), f, first: true, up: this.state.scr === "table" ? "table" : this.state.scr === "file" ? this.state.up : "list", ...x }); },
  // 이 화면 안에서 고른 것·펼친 것을 바꾼다 (자료를 받은 뒤 한 번에)
  async peek(x) { const f = this.state.f, d = await this.getFile({ ...this.state, ...x }); if (d && this.state.scr === "file" && this.state.f === f) this.setState({ ...x, ...d }); return d; },
  leave() {
    const s = this.state;
    if (s.scr === "table" && s.back) { const { old, ...b } = s.back; return this.go("file", { ...this.fresh(), ...b, ...old, back: null }); }        // 표를 열기 전에 보던 표의 거르기도 되돌려 놓는다
    if (s.scr === "file" && s.up === "table") return this.go("table");
    return this.go("list", { tab: "todo" });
  },
  step(by) { const r = this.state.F, to = by > 0 ? r.next : r.prev; return to === null || to === undefined ? this.go("list", { tab: "todo" }) : this.enter(to); },
  // 정하거나 끝내면 고른 것을 푼다
  settled() { return { sel: [], ask: "", fix: false, many: false }; },
  shutLook() { this.hide(); return this.peek({ sel: [], ask: "" }); },
  // 고른 값이 칸 밖에 있으면 보이는 곳까지만 옮긴다
  keepSeen() {
    const s = this.state, key = `${s.scr}/${s.f}/${s.sel.join()}`; if (key === this.was) return; this.was = key;
    if (s.scr !== "file" || !s.sel.length) return;
    const box = this.root.querySelector(".fs"), el = box && box.querySelector(`[data-i="${s.sel.includes(s.pin) ? s.pin : s.sel[0]}"]`); if (!el) return;
    const o = box.getBoundingClientRect(), b = el.getBoundingClientRect(), low = b.bottom - o.bottom + 12, up = o.top - b.top + 48;
    if (low > 0) box.scrollTop += low; else if (up > 0) box.scrollTop -= up;
  },

  // ---------------------------------------------------------------- 답하기
  // what: {items:[…]} 고른 값 · {group, left} 묶음에서 아직 답하지 않은 것 · {all} 모두. next 가 있으면 다음 물음으로 넘어간다
  async answer(what, v, next, keep) {
    const s = this.state, eye = s.shown && s.shown.f === s.f && s.sel.length === 1 && s.shown.i === s.sel[0], key = s.ask, r = await this.ask_("answer_file", s.f, { ...what, sig: s.sig }, v); if (!r) return;
    this.hide();
    await this.after(r, this.said(r, v), false, { sel: keep ? s.sel : [], ask: "", next: next || null, box: "" });
    // 원래 값을 보며 답하고 있었으면 같은 묶음의 다음 값도 이어서 보인다 (D-237 결정 8)
    const t = this.state; if (eye && next && t.scr === "file" && t.sel.length === 1 && t.ask === key) this.reveal(t.f, t.sel[0]);
  },
  ask_(name, ...args) { return this.ask("tidy", name, ...args); },
  said(r, v) {
    const what = `${r.what ? r.what + " " : ""}${N(r.n)}건에 `, m = r.moved || [], bad = (r.bad || []).length;
    return (v ? `${what}${v === "ok" ? "맞다고" : "아니라고"} 답했습니다.` : `${what}답한 것을 지웠습니다.`) + (r.back > 0 ? ` 검사할 때 뺐던 같은 값 ${N(r.back)}건도 찾은 것에 넣었습니다.` : r.back < 0 ? ` 검사할 때 뺐던 값 ${N(-r.back)}건은 다시 뺐습니다.` : "") + (m.length ? ` ${m.length === 1 ? m[0] + " 파일은" : `파일 ${N(m.length)}개는`} 끝낸 파일로 옮겼습니다.` : "") + (bad ? ` 파일 ${N(bad)}개는 검사한 뒤에 바뀌어 답하지 못했습니다.` : "");
  },
  say(v) {
    const s = this.state, c = s.F.card; if (!c || !c.n || s.F.end) return undefined;
    const grp = !s.sel.length && s.ask;
    if (!v) return this.answer({ items: s.sel }, "", null, true);
    if (grp && v === "no") return this.allNo(s.ask);
    return this.answer(grp ? { group: s.ask, left: true, unseen: (s.F.groups.find((x) => x.k === s.ask) || {}).unseen } : { items: s.sel }, v, grp ? { key: s.ask } : c.one && c.doubt && !c.a ? { key: s.ask, after: s.sel[0] } : null);
  },
  // 묶음에 모두 '아님'. 아직 화면에 나오지 않은 값이 있으면 먼저 한 번 묻는다
  allNo(k, sure) {
    const g = this.state.F.groups.find((x) => x.k === k); if (!g) return undefined;
    if (!sure && g.unseen) return this.setState({ box: "unseen", hid: k });
    return this.answer({ group: k, left: true, unseen: g.unseen }, "no", g.doubt ? { key: k } : null);
  },
  // 모르는 값은 넘어간다. 답은 '확인 안 함'으로 남고, 아직 묻지 않은 다음 값으로 간다
  async pass() {
    const s = this.state, one = s.sel.length === 1, eye = one && s.shown && s.shown.i === s.sel[0], key = s.ask, skip = { ...s.skip };
    if (one) skip[s.sel[0]] = key; else skip["g" + key] = key;         // 값은 번호, 묶음은 g 를 붙여 따로 적는다
    this.hide();
    await this.peek({ skip, sel: [], ask: "", next: one ? { key, after: s.sel[0] } : { key } });
    const t = this.state; if (eye && t.sel.length === 1 && t.ask === key) this.reveal(t.f, t.sel[0]);
  },
  // [여러 개 고르기]를 켠 뒤에 값(또는 Ctrl·Shift 를 누른 채 값)을 누르면 고른 것에 더하거나 뺀다. Shift 는 먼저 고른 것과 그 사이를 모두 고른다
  more(i, L, span) {
    const s = this.state, a = L.indexOf(s.pin), b = L.indexOf(i), on = s.sel.includes(i), run = span && a >= 0;
    this.hide();
    return this.peek({ sel: run ? [...new Set(s.sel.concat(L.slice(Math.min(a, b), Math.max(a, b) + 1)))] : on ? s.sel.filter((x) => x !== i) : s.sel.concat(i), pin: i, ask: "", many: true });
  },
  async pick(g, c, L, e) {
    const s = this.state, r = s.F;
    if (s.many || e.ctrlKey || e.metaKey || e.shiftKey) return this.more(c.i, L, e.shiftKey);
    if (s.shown && s.shown.f === r.i && s.shown.i === c.i) return this.hide();
    this.hide();
    const eye = !(r.end && r.end.gone) && this.reveal(r.i, c.i);                           // 고르기와 원래 값 보기를 함께 부른다
    await this.peek({ sel: [c.i], pin: c.i, ask: g.doubt && !c.a && !r.end ? g.k : "" });
    return eye;
  },
  toggleEye(i) { const s = this.state; return s.shown && s.shown.f === s.f && s.shown.i === i ? this.hide() : this.reveal(s.f, i, true); },

  // ---------------------------------------------------------------- 이 파일을 어떻게 할까요
  ways(r) {
    const w = r.plan, again = "한 번 더 누르면 취소됩니다.", zip = r.docs;
    const two = [...(canLock() ? [["lock", "암호 보관", "계속 쓸 파일 — 암호 보관", "암호 압축 파일로 바꾸고 원본은 지웁니다.", "비밀번호는 실행할 때 정합니다.", `실행하면 ${r.name.replace(/\.[^.]+$/, "")}_암호화.zip 파일로 바뀝니다.`]] : []),
      ["del", "지우기", "다 쓴 파일 — 지우기", zip ? `안의 문서 ${N(zip)}개가 모두 지워집니다.` : "실행하면 되돌릴 수 없습니다.", zip ? `개인정보가 나온 것은 ${N(r.hit)}개입니다.` : "지우기 전에 한 번 더 확인합니다.", zip ? `실행하면 문서 ${N(zip)}개가 모두 지워집니다.` : "실행하면 이 파일이 지워집니다."]]
      .map((a) => { const on = w === a[0], set = WAY[a[0]][1]; return { key: a[0], short: a[1], on, say: on ? set : a[1], name: on ? `${a[2].split(" — ")[0]} — ${set}` : a[2], sub: on ? again : a[3], more: on ? a[5] : a[4], pick: () => this.decide([r.i], on ? "" : a[0]) }; });
    const three = [["keep", "그대로 두기", "까닭을 적어 둡니다.", r.hard ? "암호화할 정보가 있습니다." : "파일은 바뀌지 않습니다.", () => this.setState({ box: "keep", text: "", pick: {}, hard: r.hard })],
      ["none", "개인정보가 아닌 파일로 표시", "찾은 것이 모두 개인정보가 아닐 때.", "", () => (r.firm || r.unseen_total ? this.setState({ box: "none" }) : this.answer({ all: true }, "no"))],
      ["fix", "직접 고친 뒤 다시 검사", "개인정보만 직접 지우거나 가릴 때.", "", () => { this.hide(); this.peek({ fix: true, sel: [], ask: "", many: false }); }]].map((a) => ({ key: a[0], short: a[1], name: a[1], sub: a[2], more: a[3], pick: a[4] }));
    [...two, ...three].forEach((a, i) => { a.k = a.on ? "✓" : String(i + 1); });
    return [two, three];
  },
  async recheck() {
    const s = this.state, r = await this.ask_("check", s.f, true); if (!r) return;
    this.hide();
    if (r.same) return toast("파일이 앞에서 검사한 그대로입니다. 고친 것을 저장했는지, 같은 자리에 두었는지 확인해 주세요.", 7000);
    const x = { sel: [], ask: "", opened: [], shows: {}, at: 0, fix: r.place === "todo" && !r.clean };
    return this.after(r, r.gone ? "그 자리에 파일이 없어 끝낸 파일로 옮겼습니다." : r.clean ? "다시 검사했습니다. 개인정보가 나오지 않아 끝낸 파일로 옮겼습니다." : r.place === "unread" ? `다시 검사했지만 읽지 못한 것이 있습니다. (${r.message})` : `다시 검사했습니다. 아직 ${josa(r.now, "이/가")} 남아 있습니다.`, true, x);
  },
  toTable() { const s = this.state, r = s.F; return this.go("table", { ...this.freshTable(s), t: { ...NOF, file: r.i }, cur: r.listed ? [r.i, s.sel.length ? s.sel[0] : -1] : null, back: { f: r.i, sig: s.sig, opened: s.opened, shows: s.shows, at: s.at, up: s.up, old: { t: s.t, page: s.page, cur: s.cur } } }); },

  key_file(k) {
    const s = this.state, r = s.F; if (!r) return undefined;
    if (k === "Escape") return s.sel.length || s.ask ? this.shutLook() : s.many ? this.peek({ many: false }) : this.leave();
    if (k === "eye" && s.sel.length === 1) return this.toggleEye(s.sel[0]);
    if ((k === "ok" || k === "no") && (s.sel.length || s.ask) && !s.fix) return r.card && r.card.a ? undefined : this.say(k);
    if (/^[1-5]$/.test(k) && !r.end && !s.fix) { const w = this.ways(r).flat()[k - 1]; if (w) w.pick(); }
    return undefined;
  },

  // ---------------------------------------------------------------- 화면 자료
  vFile(s) {
    const r = s.F, end = r.end, eye = s.shown && s.shown.f === r.i ? s.shown.i : -1, only = r.only, c = !s.fix && r.card && r.card.n ? r.card : null, [two, three] = this.ways(r), last = r.next === null || r.next === undefined, spot = !(end && end.gone);
    const turn = (at) => { this.hide(); return this.peek({ at, sel: [], ask: "" }).then(() => { const p = this.root.querySelector(".fs"); if (p) p.scrollTop = 0; }); };
    const steps = r.docs ? ["위의 [파일 열기]를 눌러 압축을 풉니다.", `왼쪽에 적힌 문서 ${N(r.hit)}개에서 개인정보를 지우거나 가립니다. 줄을 누르면 자세한 위치가 나옵니다.`, "같은 이름으로 다시 압축해 제자리에 둡니다.", "아래 단추를 눌러 다시 검사합니다."]
      : ["위의 [파일 열기]를 누릅니다.", "왼쪽에 적힌 곳을 찾아 개인정보를 지우거나 가립니다. 줄을 누르면 자세한 위치가 나옵니다.", "저장하고 닫습니다.", "아래 단추를 눌러 다시 검사합니다."];
    const notes = (r.notes || []).map((x) => ({ key: x.t, t: x.t, warn: !!x.warn, go: x.more.length ? () => this.setState({ box: "note", note: x }) : null, flat: !x.more.length }));
    if (r.stale) notes.push({ key: "stale", t: "답을 모두 적용하려면 이 파일을 다시 읽어야 합니다", warn: true, go: () => this.again([r.i]) });
    return {
      name: r.name, at: r.at + (r.docs ? ` · 압축 파일 · 문서 ${N(r.docs)}개 중 ${N(r.hit)}개에서 ${N(r.n)}건` : ""), day: `${r.docs || !r.kind ? "" : ` · ${r.kind}`} · ${r.size}${r.day ? ` · ${r.day}에 마지막으로 고침` : ""}`, tip: r.path, lost: !spot, openFile: () => this.ask("open_file", r.path), openDir: () => this.ask("open_folder", r.path),
      leave: () => this.leave(), leaveName: s.up === "table" ? "‹ 표" : "‹ 목록", pos: r.pos ? `${N(r.of)}개 중 ${N(r.pos)}번째` : { unread: "읽지 못한 파일", none: "나온 것이 없는 파일", empty: "나온 것이 없는 파일" }[r.place] || "끝낸 파일", noPrev: r.prev === null || r.prev === undefined, noNext: last, prev: () => this.step(-1), next: () => this.step(1), go: () => this.step(1),
      count: `찾은 것 ${N(r.n)}건`, sures: r.grades.map((x) => ({ g: GR[x.g], name: SURE[x.g], n: N(x.n) })), notes: notes.length ? notes : null, canPick: !end && !s.fix && r.listed > 1, multi: s.many, multiName: s.many ? "고르기 끝내기" : "여러 개 고르기", toTable: () => this.toTable(), hasRows: r.listed > 0,
      setMulti: () => { this.hide(); this.peek({ many: !s.many, sel: [], ask: "", opened: s.many || s.opened.length || !r.groups.length ? s.opened : [r.groups[0].k] }); },
      hint: !r.listed ? (r.place === "unread" ? "읽지 못해 무엇이 들어 있는지 알 수 없습니다." : "이 파일에서는 개인정보가 나오지 않았습니다.") : s.many ? "함께 답할 값을 고르세요. 줄 앞의 네모를 누르면 그 줄에서 찾은 것을 모두 고릅니다." : (s.fix || !canSee() ? "줄을 누르면 자세한 위치가 나옵니다." : "줄을 누르면 원래 값이 보이고, 여러 건이면 먼저 펼쳐집니다.") + (!end && r.left ? " ‘의심’은 맞는지 답할 수 있습니다." : ""),
      groups: r.groups.map((g) => this.vGroup(g, s, r, eye)), rest: r.docs && r.docs > r.hit ? `나머지 문서 ${N(r.docs - r.hit)}개에서는 개인정보가 나오지 않았습니다. 지우기와 암호 보관은 압축 파일 전체에 적용됩니다.` : r.docs ? "지우기와 암호 보관은 압축 파일 전체에 적용됩니다." : "",
      pg: this.pages(r.offset, 100, r.n_groups, turn),
      look: c ? this.vLook(c, s, r, eye) : null, mini: c && !end ? (only && !r.plan ? "맞는지 따지지 않고 바로 정하려면" : "이 파일을 어떻게 할까요?") : "", toWays: () => this.shutLook(), two, three, one: two.length < 2 ? "grid-template-columns: 1fr" : "",
      choose: !c && !end && !s.fix, nextOn: !!r.plan, nextName: `${r.plan ? "" : "나중에 정하고 "}${last ? "목록 보기" : "다음 파일 보기"}`, goName: last ? "목록 보기" : "다음 파일 보기",
      fixing: s.fix && !end, fixTitle: r.docs ? "압축을 풀어 고친 뒤 다시 검사" : "직접 고친 뒤 다시 검사", steps: steps.map((t, i) => ({ i: i + 1, t })), unfix: () => this.peek({ fix: false }), recheck: () => this.recheck(),
      gone: end && !c ? `${end.what}${end.why ? ` — ${end.why}` : ""}` : "", canRedo: !!end && !end.ran, redo: () => this.reopen(r.i)
    };
  },
  // 묶음 한 줄. 값이 하나뿐인 줄은 펼치지 않는다: 누르면 바로 그 값이 골라지고 자세한 것은 오른쪽 칸에 보인다
  vGroup(g, s, r, eye) {
    const end = r.end, solo = g.i1 >= 0 && !s.fix, items = !solo && g.items ? g.items : null, c1 = { i: g.i1, a: g.left ? "" : g.ok ? "ok" : "no" }, L = items ? items.map((c) => c.i) : [g.i1], took = L.every((i) => s.sel.includes(i)), left = g.left, sure = !g.doubt || !left;
    const on = !s.many && (s.sel.length ? s.sel.length === 1 && L.includes(s.sel[0]) : !!s.ask && s.ask === g.k), lab = items ? Math.ceil(Math.max(...items.map((c) => wide(c.at, 12.6, 7.6, 4) + 1))) : 0, val = items ? Math.ceil(Math.max(...items.map((c) => wide(c.t, 13.6, 8.6, 6) + 2 + (c.n > 1 ? 16 + 8 * String(c.n).length : 0)))) : 0;
    const flip = (e) => {
      if (solo) return this.pick(g, c1, L, e);
      this.hide();
      if (items) return this.peek({ opened: s.opened.filter((k) => k !== g.k), ...(on ? { sel: [], ask: "" } : {}) });
      const ask = g.doubt && left && !end && !s.many && !s.fix, skip = Object.fromEntries(Object.entries(s.skip).filter(([, v]) => v !== g.k));
      return this.peek({ opened: s.opened.concat(g.k), ...(ask ? { sel: [], skip, next: { key: g.k } } : {}) });
    };
    return {
      key: g.k, label: `${g.type} ${N(g.n)}건`, open: !!items, opened: !!items, on, cur: String(on), i1: solo ? g.i1 : "", exp: String(solo ? !s.many && s.sel.includes(g.i1) : !!items), where: g.where, tip: g.tip ? `${g.tip} · ${g.where}` : g.where, type: g.type, n: N(g.n), first: solo && eye === g.i1 ? s.shown.value : g.first, eye: solo && eye === g.i1,
      rest: g.values > 1 ? `외 ${N(g.n - g.first_n)}` : g.first_n > 1 ? `×${N(g.first_n)}` : "", g: GR[g.g], sure: left === g.n && !g.doubt ? SURE[g.g] : "", doubt: g.doubt && left > 0, state: g.doubt && left ? "" : g.no && g.ok ? `맞음 ${N(g.ok)} · 아님 ${N(g.no)}` : g.no ? `아님 ${N(g.no)}` : g.ok ? `맞음 ${N(g.ok)}` : "", main: g.main,
      why: `근거: ${g.why}${g.why_rest ? ` (나머지 ${N(g.why_rest)}건은 값을 누르면 나옵니다)` : ""}`, ckName: `${g.where} ${g.type} ${N(g.n)}건 모두 고르기`, all: took, take: () => { this.hide(); this.peek({ sel: took ? s.sel.filter((i) => !L.includes(i)) : [...new Set(s.sel.concat(L))], pin: L[0], ask: "", opened: solo || items ? s.opened : s.opened.concat(g.k) }); }, flip,
      btns: end || !sure || s.many ? [] : left ? [{ name: left < g.n ? `나머지 ${N(left)}건도 아니에요` : g.n > 1 ? `${N(g.n)}건 모두 아니에요` : "아니에요", go: () => this.allNo(g.k) }] : [{ name: "답 지우기", go: () => this.answer({ group: g.k }, "") }],
      lab: `width: ${lab}px`, items: (items || []).map((c) => ({ key: c.i, i: c.i, at: c.at, g: GR[c.g], t: eye === c.i ? s.shown.value : c.t, eye: eye === c.i, x: c.n > 1 ? `×${N(c.n)}` : "", w: lab + val + (c.sens ? 60 : 0) > 156 ? "2" : "1", on: s.sel.includes(c.i), a: c.a, mark: c.g === g.g ? "" : GR[c.g], markName: SURE[c.g], sens: c.sens, ckName: `${c.at} ${c.t} 고르기`,
        tip: `${g.type} · ${SURE[c.g]} · ${c.tip}`, shift: (e) => { this.span = !!e.shiftKey; }, add: () => { this.more(c.i, L, this.span); this.span = false; }, pick: (e) => this.pick(g, c, L, e) })),
      more: items && items.length < g.values ? `${N(g.values)}개 가운데 ${s.shows[g.k] ? "앞에서부터" : "모양이 드문 것부터"} ${N(items.length)}개를 보여 줍니다.` : "", moreName: g.values <= 230 ? "모두 보기" : "200개 더 보기", allGo: () => this.peek({ shows: { ...s.shows, [g.k]: g.values <= 230 ? g.values : (s.shows[g.k] || 0) + 200 } })
    };
  },
  // 오른쪽 위 칸: 고른 값(하나·여럿)이나 묶음을 보여 주고 맞는지 묻는다
  vLook(c, s, r, eye) {
    const end = r.end, one = c.one, grp = !s.sel.length, see = one && eye === s.sel[0], gone = !!(end && end.gone) || !canSee(), asked = !!s.ask && (grp || (c.doubt && !c.a)), many = c.values > 6 ? 5 : 6, vals = one ? [] : c.vals.slice(0, many), rest = c.n - vals.reduce((a, x) => a + x.n, 0);
    const info = [["찾은 곳", c.where], ["근거", c.why], ...(one ? [["함께 있는 것", c.near || `같은 ${c.row}에 다른 개인정보 없음`, "lo"], ...(c.sens ? [["민감정보", c.sens, "lo"]] : []), ...(c.same ? [["같은 값", c.same, "lo", () => this.setState({ box: "same" }), c.spots.length ? "어디인지 보기" : "어느 파일인지 보기"]] : []), ...(asked ? [] : [["관련 법", c.law, "lo"]])] : [])];
    return {
      g: one ? GR[c.g] : grp ? "q" : "", cap: one ? (c.doubt ? `의심 ${c.of > 1 ? `${N(c.of)}개 가운데 ${N(c.nth)}번째` : "1건"}` : SURE[c.g]) : grp ? `의심 ${N(c.n)}건` : `${N(c.n)}건을 골랐습니다`, shutName: asked ? "모르겠어요, 넘어가기" : one ? "닫기" : "고른 것 풀기", shut: () => (asked ? this.pass() : this.shutLook()),
      one, calm: !c.doubt, eye: see, gone, val: see ? s.shown.value : one ? c.t : "", seeName: gone ? "볼 수 없음" : see ? "지금 가리기" : "원래 값 보기", see: () => this.toggleEye(s.sel[0]),
      // 고른 값 상자는 크기를 모두 같게 한다. 짧은 값은 한 줄에 3개, 긴 값은 2개
      vals: one ? null : vals.map((x) => ({ key: x.i, t: x.t, tip: grp ? "이 값만 보기" : "고른 것에서 빼기", go: () => { if (!grp) return this.peek({ sel: s.sel.filter((i) => i !== x.i) }); this.reveal(r.i, x.i); return this.peek({ sel: [x.i], pin: x.i }); } })), cols: `grid-template-columns: repeat(${vals.every((x) => wide(x.t, 14, 9, 6) < 90) ? 3 : 2}, minmax(0, 1fr))`, over: rest > 0 ? `외 ${N(rest)}건` : "",
      ask: end ? (one ? c.type : "") : c.a ? (c.a === "ok" ? "맞다고 답했습니다" : "아니라고 답했습니다") : c.ask, btns: end ? [] : c.a ? [{ key: "", name: "답 지우기", sub: "", go: () => this.say("") }]
        : [{ key: "O", name: one ? c.yes : `${N(c.n)}건 모두 ${c.yes}`, sub: "개인정보", go: () => this.say("ok") }, { key: "X", name: one ? c.no : `${N(c.n)}건 모두 ${c.no}`, sub: "개인정보 아님", go: () => this.say("no") }, ...(grp ? [{ key: "", name: "하나씩 보고 답하기", sub: "", go: () => this.peek({ sel: [], next: { key: s.ask, after: -1 } }) }] : [])],
      subC: !one && wide(`${N(c.n)}건 모두 ${c.no}`, 14, 8, 4) > 150 ? "sm xs" : "sm", around: see && !!(s.shown.before || s.shown.after), pre: see ? s.shown.before : "", post: see ? s.shown.after : "", dark: see ? (s.shown.before || s.shown.after ? "" : "앞뒤에 다른 글이 없습니다") : !canSee() ? "원래 값 보기를 꺼 두었습니다" : gone ? "지우거나 고친 파일이라 볼 수 없습니다" : "값을 누르면 15초 동안 보입니다", info: info.map((x) => ({ key: x[0], a: x[0], b: x[1], c: x[2] || (one ? "" : "s2"), go: x[3], see: x[4] })),
      note: end || !asked ? "" : r.only ? "모두 아니면 ‘개인정보가 아닌 파일’로 끝냅니다. 하나라도 맞으면 파일을 어떻게 할지 정합니다." : "모르면 넘어가도 됩니다. 보고서에는 ‘확인 안 함’으로 적습니다."
    };
  },

  // ---------------------------------------------------------------- 창
  box_unseen(s, no, main) {
    const g = s.F.groups.find((x) => x.k === s.hid) || {}, seen = g.values - g.unseen;
    return { title: `보지 않은 것도 모두 ‘아님’으로 답할까요?`, sub: `${g.type} ${N(g.left)}건 가운데 화면에 나온 것은 일부입니다. 아직 나오지 않은 ${N(g.unseen)}건에도 ‘아님’으로 답합니다. 그 안에 개인정보가 있으면 놓칠 수 있습니다.`, seen, btns: [no, { name: "모두 펼쳐 보기", go: () => { this.shut(); this.peek({ opened: [...new Set(s.opened.concat(s.hid))], shows: { ...s.shows, [s.hid]: Math.min(g.values, 200) } }); } }, main("모두 ‘아님’으로 답하기", () => this.allNo(s.hid, true))] };
  },
  box_none(s, no, main) {
    const r = s.F;
    return { title: "찾은 것이 모두 개인정보가 아닌가요?", sub: `${r.name} 파일에서 찾은 ${N(r.n)}건에 모두 ‘아님’으로 답하고 끝낸 파일로 옮깁니다. 파일 내용이 바뀌기 전까지 다시 묻지 않습니다.`, warn: r.firm ? `‘확실’하거나 ‘가능성 높음’인 것이 ${N(r.firm)}건 있습니다. 하나라도 개인정보이면 [취소]를 눌러 주세요.` : r.unseen_total ? "화면에 아직 나오지 않은 것도 있습니다." : "", btns: [no, main("모두 ‘아님’으로 답하기", () => this.answer({ all: true, unseen: r.unseen_total }, "no"))] };
  },
  // 같은 값이 있는 곳: 이 파일의 위치와 다른 파일. 파일을 누르면 그 파일의 같은 값이 열린다
  box_same(s) {
    const c = s.F.card, more = c.n_others - c.others.length, L = c.spots, both = !!(L.length && c.n_others);
    return { title: both ? "같은 값이 있는 곳" : L.length ? `이 파일에 같은 값이 ${N(c.n_here)}곳 있습니다` : `같은 값이 있는 다른 파일 ${N(c.n_others)}개`, sub: c.n_others ? "파일을 누르면 그 파일을 열어 같은 값을 보여 줍니다." : "", both,
      linesName: both ? `이 파일 ${N(c.n_here)}곳` : "", lines: L.length ? L.map((t, i) => ({ key: i, t })).concat(c.n_here > L.length ? [{ key: "more", t: `그 밖에 ${N(c.n_here - L.length)}곳이 더 있습니다.` }] : []) : null, filesName: both ? `다른 파일 ${N(c.n_others)}개` : "", files: !c.n_others ? null : c.others.map((x) => ({ key: x.i, a: x.name, tip: x.path, b: `${N(x.n)}곳`, go: () => { this.hide(); this.enter(x.i, { first: false, to: x.s, pin: x.s }); } })),
      rest: more > 0 ? `그 밖에 ${N(more)}개가 더 있습니다.` : "", btns: [{ name: "닫기", main: true, go: () => this.shut() }] };
  },
  box_note(s) { const x = s.note; return { title: x.t, sub: x.sub || "", lines: x.more.map((t, i) => ({ key: i, t })), btns: [{ name: "닫기", main: !x.act, go: () => this.shut() }, ...(x.act ? [{ name: x.act, main: true, go: () => this.catchUp() }] : [])] }; }
});
