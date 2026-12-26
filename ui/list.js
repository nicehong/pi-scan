/* PI-Scan 화면: 파일 정리 (정리할 파일 · 읽지 못한 파일 · 끝낸 파일).
   목록의 차례·거르기·쪽은 프로그램(tidy files)이 정하고, 여기서는 받은 한 쪽(100개)만 그린다. */
"use strict";
const LIST = 100;                                      // 목록 한 쪽
const BARS = { "매우 높음": 4, 높음: 3, 보통: 2, 낮음: 1, 참고: 0 };      // 위험한 정도의 막대 수
const WAY = { del: ["지우기", "지울 예정"], lock: ["암호 보관", "암호 보관 예정"] };
const UNSET = { no: "확인함", yes: "그대로 둠", keep: "그대로 둠" };        // 읽지 못한 파일에서 정한 것

Object.assign(Main.prototype, {
  async getList(s) {
    const r = await this.late("L", "tidy", "files", s.tab, s.sort, s.q, s.dir, s.from, LIST);
    if (!r) return null;
    if (r.error) { toast(r.error); return null; }
    if (!r.rows.length && r.total && s.from) return this.getList({ ...s, from: Math.floor((r.total - 1) / LIST) * LIST });      // 보던 쪽이 없어짐
    if (s.dir && r.folders && !r.folders.some((d) => d.path === s.dir)) return this.getList({ ...s, dir: "", from: 0 });       // 고른 폴더의 파일을 모두 끝냄
    return { L: r, from: r.offset, dir: s.dir };
  },
  // 목록의 차례나 거르는 것을 바꾼다: 첫 쪽부터
  async sift(x) { this.setState(x); const d = await this.getList({ ...this.state, from: 0, ...x }); if (d) this.setState(d); },

  vList(s, is) {
    const r = s.L || { tab: s.tab, total: 0, offset: 0, rows: [] }, c = this.counts(s), tab = r.tab, n = c.todo, multi = !s.on && s.multi && tab !== "fin", pick = Object.keys(s.pick).filter((k) => s.pick[k]).map(Number), dirs = tab === "todo" ? r.folders || [] : [];
    const head = {
      todo: [c.planned === n && n ? `정리할 파일 ${N(n)}개를 모두 정했습니다` : c.planned ? `정리할 파일 ${N(n)}개 가운데 ${N(c.planned)}개를 정했습니다` : n ? `정리할 파일이 ${N(n)}개 있습니다` : "정리할 파일이 없습니다",
        c.planned === n && n ? "아래의 [확인하고 실행하기]를 누르면 바뀔 파일을 한 번 더 보여 드립니다. 아직 파일은 그대로입니다." : canLock() ? "계속 쓸 파일은 ‘암호 보관’, 다 쓴 파일은 ‘지우기’로 정해 주세요." : "다 쓴 파일은 ‘지우기’로 정하고, 계속 쓸 파일은 열어서 그대로 두기로 정해 주세요.", c.planned < n],
      unread: [c.unread ? `읽지 못한 파일 ${N(c.unread)}${c.unread_set === c.unread ? "개를 모두 정했습니다" : c.unread_set ? `개 가운데 ${N(c.unread_set)}개를 정했습니다` : "개"}` : "읽지 못한 파일이 없습니다", "이 파일들 안에 개인정보가 있는지 PI-Scan은 알지 못합니다. 정한 것은 [할 일] 칸의 파란 단추를 눌러 바꿀 수 있습니다."],
      fin: [`끝낸 파일 ${N(c.fin)}개`, "실행을 마쳤거나, 고쳐서 없앴거나, 그대로 두기로 한 파일입니다. 그대로 둔 파일은 내용이 바뀌지 않으면 다음 검사에서도 다시 묻지 않습니다."]
    }[tab];
    const empty = r.rows.length || !s.L ? ["", ""] : s.q || s.dir ? [`${s.q ? `이름이나 폴더에 ‘${s.q}’${josa(s.q, "이/가").slice(s.q.length)} 들어간` : "이 폴더에 정리할"} 파일이 없습니다`, r.other || "다른 폴더를 골라 보세요."]
      : tab === "todo" ? (s.on ? ["아직 개인정보가 나온 파일이 없습니다", "나오는 대로 여기에 보여 드립니다."] : !c.files ? ["검사할 파일이 없었습니다", "고른 곳이 비어 있거나, 설정에서 뺀 폴더와 형식만 들어 있습니다."] : c.fin ? ["모두 정리했습니다", "[마침과 보고서]에서 결과를 저장할 수 있습니다."] : ["개인정보가 나온 파일이 없습니다", `파일 ${N(c.files)}개를 검사했습니다. [마침과 보고서]에서 결과를 저장할 수 있습니다.`])
      : tab === "unread" ? ["읽지 못한 파일이 없습니다", s.on ? "읽지 못한 파일이 나오면 여기에 보여 드립니다." : "검사한 파일을 모두 읽었습니다."] : ["끝낸 파일이 아직 없습니다", "정한 대로 실행하거나, 그대로 두기로 한 파일이 여기에 모입니다."];
    const all = pick.length > 0 && pick.length >= r.total;
    return {
      title: head[0], sub: head[1], calm: !!head[2], facts: this.facts(r.facts), found: tab === "todo" && !multi && c.found ? `찾은 것 ${N(c.found)}건을 표로 보기` : "", toTable: () => this.go("table", this.freshTable(s)), plain: !multi, walk: tab === "todo" && !multi && r.next !== null && r.next !== undefined, goWalk: () => this.enter(r.next),
      tabs: [["todo", s.on ? "먼저 찾은 파일" : "정리할 파일", n], ["unread", "읽지 못한 파일", c.unread], ...(s.on && !c.fin ? [] : [["fin", "끝낸 파일", c.fin]])].map((x) => ({ key: x[0], name: x[1], n: N(x[2]), on: tab === x[0], go: () => this.go("list", { tab: x[0], from: 0, multi: false, pick: {} }) })),
      wait: s.on && !dirs.length && !s.q, dirs: dirs.length ? dirs.map((d) => ({ key: d.path, path: d.path, name: `${dirs.some((x) => x !== d && baseName(x.path) === baseName(d.path)) ? d.name : baseName(d.path)} (${N(d.n)})` })) : null, dir: s.dir, setDir: (e) => this.sift({ dir: e.target.value }),
      tools: tab === "todo" && n > 1, find: (tab === "todo" && n > 1) || r.total > 10 || !!s.q, sort: s.sort, setSort: (e) => this.sift({ sort: e.target.value }), q: s.q, setQ: (e) => { const q = e.target.value; this.setState({ q }); clearTimeout(this.typing); this.typing = setTimeout(() => this.sift({ q }), 200); },
      multi, canMulti: !s.on && tab !== "fin" && (tab === "todo" ? n : c.unread) > 1, multiName: multi ? "고르기 끝내기" : "여러 개 고르기", setMulti: () => this.setState({ multi: !multi, pick: {} }),
      pickText: pick.length ? `파일 ${N(pick.length)}개를 골랐습니다` : "함께 정할 파일을 골라 주세요", pickSub: tab === "unread" ? "다시 검사하거나 한꺼번에 정할 수 있습니다." : "실행하기 전에는 파일이 바뀌지 않습니다.", pickNone: !pick.length, pickAllName: all ? "모두 빼기" : "모두 고르기", pickAllOn: all,
      pickAll: async () => { const ids = all ? [] : await this.ask("tidy", "ids", tab, s.q, s.dir); if (ids) this.setState({ pick: Object.fromEntries(ids.map((i) => [i, 1])) }); },
      pickWays: tab === "unread" ? [{ key: "again", name: "다시 검사", go: () => this.again(pick) }, { key: "set", name: "정하기", go: () => this.setState({ box: "unread", opt: "" }) }]
        : [...(canLock() ? [{ key: "lock", name: "암호 보관으로", go: () => this.decide(pick, "lock", true) }] : []), { key: "del", name: "지우기로", go: () => this.decide(pick, "del", true) }, { key: "keep", name: "그대로 두기", go: () => this.wantKeep(pick) }, { key: "none", name: "개인정보 아님", go: () => this.wantNone(pick) }, { key: "again", name: "다시 검사", go: () => this.again(pick) }],
      rowsOn: tab === "todo" && r.rows.length > 0, rows: tab === "todo" ? r.rows.map((x) => this.vRow(x, s, multi)) : [],
      unread: tab === "unread" && r.rows.length > 0, un: tab === "unread" ? r.rows.map((x) => this.vUnread(x, s, multi)) : [], unWays: tab === "unread" && !s.on && r.total < 6 ? this.unWays() : null,
      fin: tab === "fin" && r.rows.length > 0, ...(tab === "fin" ? this.vFin(r) : {}),
      empty: empty[0], emptySub: empty[1], pg: this.pages(r.offset, LIST, r.total, (from) => this.turn(from))
    };
  },
  async turn(from) { const d = await this.getList({ ...this.state, from }); if (d) { this.setState(d); const p = this.root.querySelector(".pg"); if (p) p.scrollTop = 0; } },

  // 정리할 파일 한 줄. 줄 어디를 눌러도 파일이 열린다
  vRow(x, s, multi) {
    const risk = !!x.risk, pick = () => this.setState({ pick: { ...this.state.pick, [x.i]: !this.state.pick[x.i] } });
    const cut = x.partial ? "일부만 읽음" : "", top = amounts(x.top), low = !risk ? words([cut, "누르면 맞는지 보고 답할 수 있습니다"]) : x.low.length ? amounts(x.low, { post: cut && ` · ${cut}` }) : words([cut]);
    return {
      key: x.i, name: x.name, pre: x.docs ? "압축 파일 · " : "", at: (x.docs ? `문서 ${N(x.docs)}개 중 ${N(x.hit)}개에서 ${N(x.n)}건` : x.at) + (x.answered ? ` · ${N(x.answered)}건 답함` : ""), tip: x.path, on: multi && !!s.pick[x.i], pickName: `${x.name} 고르기`, pick,
      row: multi ? pick : () => this.enter(x.i), openName: `${x.name} ${multi ? "고르거나 빼기" : "살펴보기"}`, top, low: low.list.length ? low : null,
      risk, bars: BARS[x.risk], riskName: x.risk, weight: BARS[x.risk] > 2 ? "font-weight: 600" : "", check: !risk, mod: x.day || "", ago: x.ago || "",
      ways: (canLock() ? ["lock", "del"] : ["del"]).map((w) => ({ key: w, name: WAY[w][x.plan === w ? 1 : 0], on: x.plan === w, label: `${x.name} ${WAY[w][0]}`, tip: x.plan === w ? "한 번 더 누르면 취소합니다" : "", go: () => this.decide([x.i], x.plan === w ? "" : w) }))
    };
  },
  vUnread(x, s, multi) {
    const set = x.plan ? WAY[x.plan][1].replace("암호 ", "") : UNSET[x.said] || "", pick = () => this.setState({ pick: { ...this.state.pick, [x.i]: !this.state.pick[x.i] } });
    return { key: x.i, name: x.name, at: x.at, tip: x.path, why: x.why, short: x.short, how: x.how, skips: x.skips ? `안의 파일 ${N(x.skips)}개 보기` : "", seeSkips: (e) => { e.stopPropagation(); this.seeSkips(x.i); }, on: multi && !!s.pick[x.i], pickName: `${x.name} 고르기`, pick, row: multi ? pick : null, openName: `${x.name} 파일 열기`, open: () => this.ask("open_file", x.path), againName: `${x.name} 다시 검사`, again: () => this.again([x.i]),
      set: !!set, setName: set || "정하기", decideName: `${x.name} 정하기`, decide: () => this.setState({ box: "unread", pick: {}, multi: false, one: x, opt: x.plan || x.said || "" }) };
  },
  // 검사하며 알게 된 것 (열지 못한 폴더, 끈 형식 …): 한 줄씩 적고, 누르면 자세히 보여 준다
  facts(L) { return L && L.length ? L.map((x) => ({ key: x.k, t: x.t, warn: !!x.warn, go: () => this.setState({ box: "note", note: x }) })) : null; },
  // 압축 안에서 읽지 못한 파일마다 까닭을 보여 준다 (D-248)
  async seeSkips(i) { const r = await this.ask("tidy", "file", i, {}), n = r && r.notes.find((x) => /안에서 검사하지 못한/.test(x.t) && x.more.length); if (n) this.setState({ box: "note", note: n }); },
  unWays() {
    return [["직접 확인한 결과 적기", "열어서 본 결과를 적습니다. 보고서에 ‘검사하지 못함 · 사용자가 확인’으로 남습니다."], ...(canLock() ? [["암호 보관", "계속 쓸 파일일 때 고릅니다. 비밀번호는 실행할 때 정합니다."]] : []), ["지우기", "다 쓴 파일일 때 고릅니다. 다른 파일과 함께, 실행할 때 한 번 더 확인합니다."], ["그대로 두기", "확인하지 않고 둡니다. 보고서에 ‘검사하지 못함’으로 남습니다."]].map((x) => ({ name: x[0], sub: x[1] }));
  },
  // 끝낸 파일: 실행을 마쳤거나 고쳐서 없앤 것(되돌릴 수 없음)과 그대로 두기로 한 것(취소할 수 있음)
  vFin(r) {
    const did = r.rows.filter((x) => x.ran), kept = r.rows.filter((x) => !x.ran), rest = (x) => (x.rest ? ` ${x.rest}` : "");
    const now = { wipe: "PC에 없습니다. 되돌릴 수 없습니다.", recycle: "휴지통에 있습니다. 비우기 전까지 되살릴 수 있습니다.", encrypt: "PI-Scan이 만든 보관본입니다. 비밀번호로 열 수 있습니다.", fix: "다시 검사해 개인정보가 나오지 않았습니다.", gone: "다시 검사할 때 그 자리에 없었습니다." };
    return {
      didName: `실행을 마쳤거나 고쳐서 없앤 파일 ${N(r.ran)}개`, keptName: `그대로 두기로 한 파일 ${N(r.total - r.ran)}개`,
      did: did.length ? did.map((x) => ({ key: x.i, name: x.name, at: x.at, tip: x.path, what: x.what, day: x.day, now: now[x.did] + rest(x), spotName: `${x.name} 위치 열기`, spot: x.spot ? () => this.ask("open_folder", x.spot) : null, none: x.spot ? "" : x.did === "recycle" ? "휴지통에서 되살리기" : "없음" })) : null,
      kept: kept.length ? kept.map((x) => ({ key: x.i, name: x.name, at: x.at, tip: x.path, what: x.what, ans: x.ans, why: x.why || "까닭을 적지 않음", redoName: `${x.name} 정한 것 취소`, redo: () => this.reopen(x.i) })) : null
    };
  },

  // ---------------------------------------------------------------- 정하기
  // way: del 지우기 · lock 암호 보관 · 빈 글자 취소. 파일은 [실행]할 때만 바뀐다
  async decide(ids, way, many) {
    const r = await this.ask("tidy", "decide", ids, way); if (!r) return;
    this.hide();
    await this.after(r, way ? `${josa(r.who, "을/를")} ‘${WAY[way][0]}’${way === "del" ? "로" : "으로"} 정했습니다. ${this.state.on ? "실행은 검사가 끝난 뒤에 합니다." : "아직 실행 전이어서 파일은 그대로입니다."}` : `${josa(r.who, "을/를")} 어떻게 할지 정한 것을 취소했습니다.`,
      !many, { pick: {}, box: "", opt: "", ...(this.settled ? this.settled() : {}) });
  },
  // 그대로 두기(keep) · 직접 확인함(seen)
  async finish(ids, how, reason, say, opt) {
    const r = await this.ask("tidy", "finish", ids, how, reason, opt || ""); if (!r) return;
    this.hide();
    await this.after(r, `${josa(r.who, "을/를")} ${say}${r.once ? " 열 수 없는 파일이어서 다음 검사에서는 다시 묻습니다." : ""}`, false, { pick: {}, box: "", opt: "", text: "", ...(this.settled ? this.settled() : {}) });
    if (r.bad && r.bad.length) toast(`${N(r.bad.length)}개는 검사한 뒤에 바뀌어 정하지 못했습니다. 다시 검사한 뒤에 정해 주세요.`, 6000);
  },
  async reopen(i) {
    const r = await this.ask("tidy", "reopen", i); if (!r) return;
    await this.after(r, `${r.name} 파일을 다시 정할 수 있게 되돌려 놓았습니다.`, false);
  },
  // 다시 검사. 정리할 파일은 그 자리에 있던 것이라 건수만 알리고, 읽지 못한 파일은 읽었는지부터 알린다
  async again(ids) {
    if (this.state.on) return toast("검사가 끝난 뒤에 다시 검사할 수 있습니다.");
    toast(ids.length > 1 ? `파일 ${N(ids.length)}개를 다시 검사하고 있습니다.` : "다시 검사하고 있습니다.", 60000);
    const r = await this.ask("tidy", ids.length > 1 ? "recheck" : "check", ids.length > 1 ? ids : ids[0]); if (!r) return;
    toast("", 0);
    const here = this.state.scr === "file" || this.state.tab === "todo";
    const say = ids.length > 1 ? `파일 ${N(r.n)}개를 다시 검사했습니다. ${here ? "결과가 달라진 파일은 맞는 곳으로" : "읽은 파일은 결과에 따라"} 옮겼습니다.` : here && r.place === "todo" ? `${r.name} 파일을 다시 검사했습니다. 찾은 것은 ${N(r.n)}건입니다.` : r.gone ? `${r.name} 파일이 그 자리에 없습니다. ‘끝낸 파일’로 옮겼습니다.` : r.place === "unread" ? `${r.name} 파일을 다시 읽어 보았지만 아직 읽지 못한 것이 있습니다.` : r.place === "todo" ? `${r.name} 파일을 읽어 ${N(r.n)}건을 찾았습니다. ‘정리할 파일’로 옮겼습니다.` : `${r.name} 파일을 읽었습니다. 개인정보가 나오지 않았습니다.`;
    await this.after(r, say, true, { pick: {} });
  },
  // 답을 모두 적용하려면 다시 읽어야 하는 파일을 읽고, 읽지 못했던 답 기록이 있으면 적용한다 (알림 창의 [지금 다시 읽기]·[다시 적용])
  async catchUp() {
    if (this.state.on) return toast("검사가 끝난 뒤에 할 수 있습니다.");
    this.shut(); toast("답을 적용하고 있습니다.", 60000);
    const r = await this.ask_("refresh"); if (!r) return undefined;
    toast("", 0);
    return this.after(r, r.unread ? "답을 적어 둔 파일을 아직 읽지 못합니다. 잠시 뒤에 다시 해 주세요." : r.left ? `파일 ${N(r.left)}개는 검사한 뒤에 바뀌었거나 지금 읽을 수 없어 그대로 두었습니다. 그 파일을 열어 [다시 검사]해 주세요.` : "답을 모두 적용했습니다.", true);
  },
  // 정하는 창이 다룰 파일: 목록에서 고른 것이 있으면 그것, 없으면 지금 파일
  picked(s) { const L = Object.keys(s.pick).filter((k) => s.pick[k]).map(Number); return L.length ? L : s.scr === "file" ? [s.f] : s.one ? [s.one.i] : []; },

  // 그대로 두기 전에, 암호화해야 하는 정보가 들어 있는지 프로그램에 물어 창에 함께 적는다
  async wantKeep(ids) { const r = await this.ask("tidy", "hard", ids); if (r) this.setState({ box: "keep", text: "", hard: r.text }); },
  box_keep(s, no, main) {
    const ids = this.picked(s), one = ids.length === 1, x = one && ((s.scr === "file" && s.F) || (s.L && s.L.rows.find((r) => r.i === ids[0]))), hard = s.hard;
    return {
      title: `${one ? `${x ? x.name : "이"} 파일을` : `파일 ${N(ids.length)}개를`} 그대로 둘까요?`, sub: "파일은 바뀌지 않습니다. 끝낸 파일로 옮기고, 보고서에 그대로 두었다고 적습니다. 언제든 취소하고 다시 정할 수 있습니다.",
      warn: hard, why: "그대로 두는 까닭 (적지 않아도 됩니다)", text: s.text, setText: (e) => this.setState({ text: e.target.value }),
      btns: [no, ...(hard && canLock() ? [{ name: "암호 보관으로 바꾸기", go: () => this.decide(ids, "lock", !one) }] : []), main("그대로 두기", () => this.finish(ids, "keep", s.text.trim(), "그대로 두기로 했습니다. 끝낸 파일로 옮겼습니다."))]
    };
  },
  // 고른 파일을 한꺼번에 개인정보가 아닌 파일로: 찾은 것 모두에 ‘아님’으로 답한다
  async wantNone(ids) { const r = await this.ask("tidy", "about", ids); if (r) this.setState({ box: "nones", about: r }); },
  box_nones(s, no, main) {
    const a = s.about, more = a.files - a.list.length;
    return {
      title: `${a.files > 1 ? `파일 ${N(a.files)}개를` : `${a.list[0].name} 파일을`} 개인정보가 아닌 파일로 표시할까요?`, sub: `찾은 ${N(a.n)}건에 모두 ‘아님’으로 답하고 끝낸 파일로 옮깁니다. 파일 내용이 바뀌기 전까지 다시 묻지 않습니다.`,
      warn: a.firm ? `‘확실’하거나 ‘가능성 높음’인 것이 ${a.files > 1 ? `파일 ${N(a.firm_files)}개에 ` : ""}${N(a.firm)}건 있습니다. 하나라도 개인정보이면 그 파일은 빼 주세요.` : "", list: a.list.map((x, i) => ({ key: i, a: x.name, b: `${N(x.n)}건` })).concat(more > 0 ? [{ key: "more", a: "그 밖에", b: `파일 ${N(more)}개` }] : []),
      btns: [no, main("모두 ‘아님’으로 답하기", async () => { const r = await this.ask("tidy", "answer_files", this.picked(s), "no"); if (r) await this.after(r, this.said(r, "no"), false, { pick: {}, box: "" }); })]
    };
  },
  box_unread(s, no, main) {
    const ids = this.picked(s), x = ids.length === 1 ? s.one && s.one.i === ids[0] ? s.one : ((s.L && s.L.rows) || []).find((r) => r.i === ids[0]) : null, w = (o, name, sub) => ({ key: o, name, sub, on: s.opt === o, pick: () => this.setState({ opt: o }) });
    const done = { no: ["seen", "직접 열어 보니 개인정보가 없음", "직접 확인했고 개인정보가 없다고 적었습니다."], yes: ["keep", "직접 열어 보니 개인정보가 있음", "직접 확인했고 그대로 두기로 했습니다."], keep: ["keep", "확인하지 않음", "확인하지 않고 그대로 두기로 했습니다."] };
    return {
      title: x ? `${x.name} 파일을 어떻게 할까요?` : `읽지 못한 파일 ${N(ids.length)}개를 어떻게 할까요?`, sub: x ? `PI-Scan이 내용을 읽지 못했습니다. (${x.why})` : "PI-Scan이 내용을 읽지 못한 파일입니다. 고른 파일 모두에 똑같이 적습니다.",
      opts: [w("no", "직접 열어 보니 개인정보가 없음", "확인한 결과를 보고서에 적습니다."), w("yes", "직접 열어 보니 개인정보가 있지만 그대로 둠", "보관할 까닭이 있을 때."), ...(canLock() ? [w("lock", "계속 쓸 파일 — 암호 보관", "비밀번호는 실행할 때 정합니다.")] : []), w("del", "다 쓴 파일 — 지우기", "실행할 때 한 번 더 확인합니다."), w("keep", "확인하지 않고 그대로 두기", "보고서에 검사하지 못했다고 남습니다.")],
      btns: [no, ...(x && (x.plan || x.said) ? [{ name: "정한 것 취소", go: () => { this.shut(); if (x.said) this.reopen(x.i); else this.decide([x.i], ""); } }] : []), main("정하기", () => (done[s.opt] ? this.finish(ids, ...done[s.opt], s.opt) : this.decide(ids, s.opt, true)), !s.opt)]
    };
  },
  key_list(k) { if (k === "Escape" && this.state.multi) this.setState({ multi: false, pick: {} }); }
});
