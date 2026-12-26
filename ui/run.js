/* PI-Scan 화면: 정한 대로 실행 · 마침과 보고서. 파일을 바꾸는 화면은 실행 화면 하나뿐이다.
   지우고 보관하는 일은 프로그램(tidy run_start)이 뒤에서 하고, 화면은 진행을 물어보기만 한다. */
"use strict";
Object.assign(Main.prototype, {
  blankRun() { return { R: null, RN: [], wipe: true, each: true, pw: "", pw2: "", rule: null, show: false, caps: false, cause: "", going: false, job: null, D: null, dfrom: 0, result: null }; },
  running(s) { return s.going; },
  async getRun() {
    const r = await this.late("run", "tidy", "run_info"); if (!r) return null;
    if (r.error) { toast(r.error); return null; }
    if (!r.n_del && !r.n_lock) { this.go("list", { tab: "todo" }); return null; }
    this.late("notes", "tidy", "run_notes").then((n) => { if (Array.isArray(n)) this.setState({ RN: n }); });       // 저장 장치를 알아보느라 늦을 수 있어 따로 받는다
    return { R: r };
  },
  // 비밀번호 규칙은 프로그램이 본다 (화면과 규칙이 어긋나지 않게)
  async setPw(pw) { this.setState({ pw }); const r = await this.late("rule", "check_password", pw); if (r) this.setState({ rule: { pw, text: r.message } }); },
  // 실행할 수 없는 까닭. 없으면 빈 글자
  hold_(s) {
    if (!s.R.n_lock) return "";
    if (!s.pw) return "비밀번호를 적으면 누를 수 있습니다.";
    if (/[^\x20-\x7e]/.test(s.pw + s.pw2)) return "한글이 들어 있습니다. 한/영 키를 확인해 주세요.";
    if (!s.rule || s.rule.pw !== s.pw) return "비밀번호를 확인하고 있습니다.";
    return s.rule.text ? `${s.rule.text}.` : s.pw !== s.pw2 ? "비밀번호를 한 번 더 똑같이 적어 주세요." : "";
  },
  async run() {
    const s = this.state; if (s.going || this.hold_(s)) return;
    let r = null; try { r = await call("tidy", "run_start", s.R.sig, s.wipe, s.each, s.pw, s.cause.trim()); } catch (e) { return toast("프로그램이 대답하지 않았습니다. 잠시 뒤에 다시 해 주세요."); }
    if (r.error) { toast(r.error, 8000); if (r.stale) this.load(); return; }
    this.hide();
    this.setState({ going: true, job: { total: r.total, k: 0, res: {}, now: null }, pw: "", pw2: "", rule: null, show: false, cause: "", msg: "", undo: null });
    this.watch();
  },
  async watch() {
    const r = await this.late("job", "tidy", "run_status");
    if (r && !r.running && r.result) { this.setState({ going: false, job: null, result: r.result, msg: "", undo: null }); return this.go("done", { dfrom: 0 }); }
    if (r && r.running) this.setState({ job: r });
    setTimeout(() => this.watch(), 250);
    return undefined;
  },
  key_run(k) { if (k === "Escape" && !this.state.going) this.go("list", { tab: "todo" }); },

  vRun(s) {
    const R = s.R, nd = R.n_del, nl = R.n_lock, g = s.going, J = s.job || { res: {}, k: 0, total: nd + nl }, wait = g ? "" : this.hold_(s);
    const row = (way) => (x) => {
      const has = amounts(x.kinds, x), r = J.res[x.i], did = { ok: way === "del" ? "지웠습니다" : "보관했습니다", chg: "바뀌어 그대로 두었습니다", err: "처리하지 못했습니다" }[r];
      return { key: x.i, name: x.name, at: x.real ? `실제 위치: ${x.real}` : x.at, tip: x.real || x.path, what: has, all: has.all, scope: x.docs ? `압축 파일 전체 · 문서 ${N(x.docs)}개` : x.unread ? "읽지 못한 파일" : `파일 1개 · ${N(x.n)}건${x.doubt ? " · 모두 의심" : ""}`, can: !g, act: g ? did || (J.now === x.i ? `하는 중입니다${J.part ? ` (${Math.floor(J.part * 100)}%)` : ""}` : "기다리는 중") : way === "lock" ? "암호 압축 파일로 바꿉니다" : s.wipe ? "덮어쓴 뒤 지웁니다" : "휴지통으로 보냅니다",
        to: g && r && r !== "ok" ? "파일은 그대로 있습니다" : way === "lock" ? (s.each || !R.bundle ? x.zipname : R.bundle) : s.wipe ? "되돌릴 수 없습니다" : "비우기 전까지 되살릴 수 있습니다", dropName: `${x.name} 빼기`, drop: () => this.decide([x.i], "") };
    };
    const pick = (k, v, name, pre, sub, red) => ({ key: name, name, pre, sub, red: !!red, on: s[k] === v, pick: () => this.setState({ [k]: v }) }), more = (n, L) => (n > L.length ? `그 밖에 ${N(n - L.length)}개가 더 있습니다. 모두 똑같이 합니다.` : "");
    return {
      going: g, ready: !g, title: g ? "정한 대로 실행하고 있습니다" : `정한 일 ${N(nd + nl)}개를 실행할까요?`, sub: g ? "파일을 하나씩 처리합니다. 실패하면 그 파일은 그대로 두고 까닭을 알려 드립니다." : `아래 파일 ${N(nd + nl)}개가 바뀝니다. ${nd && s.wipe ? "실행한 뒤에는 되돌릴 수 없으니, " : ""}대상과 범위를 확인해 주세요.`,
      foot: g ? "실행하는 동안 창을 닫지 마세요. 끝나면 한 일과 남은 일을 보여 드립니다." : "실행이 끝나면 한 일과 남은 일을 보여 드립니다. 실행 전까지는 정한 것을 언제든 뺄 수 있습니다.",
      notes: g ? [] : s.RN.map((x) => ({ key: x.t, t: x.t, more: x.more })), wide: g ? "" : "xs", doName: g ? "지금" : "실행하면", dropHead: g ? "" : "빼기", delTitle: `${s.wipe ? "완전히 지울" : "휴지통으로 보낼"} 파일 ${N(nd)}개`, lockTitle: `암호를 걸어 보관할 파일 ${N(nl)}개`, dels: nd ? R.del.map(row("del")) : null, locks: nl ? R.lock.map(row("lock")) : null, delMore: more(nd, R.del), lockMore: more(nl, R.lock), packs: nl > 1,
      delWays: [pick("wipe", true, "완전 삭제", "내용을 ", "덮어쓴 뒤 지웁니다. 되돌릴 수 없습니다.", true), pick("wipe", false, "휴지통으로 보내기", "휴지통을 ", "비울 때까지 PC에 남아 있습니다.")], lockWays: [pick("each", true, "파일마다 하나씩 만들기", "원래 폴더에 ", "‘이름_암호화.zip’으로 만듭니다."), pick("each", false, "하나로 묶기", "모두 담아 ", "첫 파일의 폴더에 만듭니다.")],
      pwTitle: `보관할 파일 ${N(nl)}개의 비밀번호`, pwType: s.show ? "text" : "password", pw: s.pw, pw2: s.pw2, same: nl > 0 && !wait, setPw: (e) => this.setPw(e.target.value), setPw2: (e) => this.setState({ pw2: e.target.value }), show: s.show, setShow: () => this.setState({ show: !s.show }), pwRule: S.info.pw_rule,
      law: s.wipe ? "근거: 개인정보 보호법 시행령 제16조, 안전성 확보조치 기준 제13조" : "휴지통을 비우기 전에는 파기한 것으로 보기 어렵습니다 (개인정보 보호법 시행령 제16조).",
      cause: s.cause, setCause: (e) => this.setState({ cause: e.target.value }),
      caps: s.caps, onCaps: (e) => { const on = !!(e.getModifierState && e.getModifierState("CapsLock")); if (on !== this.state.caps) this.setState({ caps: on }); }, noCaps: () => { if (this.state.caps) this.setState({ caps: false }); },
      sum: (nd ? `파일 ${N(nd)}개를 ${s.wipe ? `완전히 ${nl ? "지우고, " : "지웁니다."}` : `휴지통으로 ${nl ? "보내고, " : "보냅니다."}`}` : "") + (nl ? `파일 ${N(nl)}개를 암호 압축 파일로 바꿉니다.` : ""), sumC: wait ? "xh" : "", wait, off: !!wait, go: () => this.run(), goName: !nl && !s.wipe ? `${N(nd)}개 휴지통으로 보내기` : `${[nd ? `${N(nd)}개 지우` : "", nl ? `${N(nl)}개 보관하` : ""].filter(Boolean).join("고 ")}기`,
      total: J.total, k: J.k, stepText: `파일 ${N(J.total)}개 가운데 ${N(J.k)}개를 마쳤습니다`, bar: `width: ${(J.frac || 0) * 100}%`, now: Math.round((J.frac || 0) * 100), step: J.stopping ? "" : [J.stage, J.wait > 3 ? `남은 시간 약 ${secText(J.wait)}` : ""].filter(Boolean).join(" · "), nowText: J.stopping ? "그만두고 있습니다. 지금 하던 파일을 끝내는 중입니다." : J.name ? `지금 하는 파일: ${J.name}` : "마무리하는 중입니다.", stopping: !!J.stopping, stop: () => this.ask_("run_stop")
    };
  },

  // ---------------------------------------------------------------- 마침
  async getDone(s) { const r = await this.late("done", "tidy", "done", s.dfrom); if (!r) return null; if (r.error) { toast(r.error); return null; } return { D: r, dfrom: r.offset }; },
  async turnDone(dfrom) { const d = await this.getDone({ ...this.state, dfrom }); if (d) { this.setState(d); const p = this.root.querySelector(".pg"); if (p) p.scrollTop = 0; } },
  async save(fmt) { toast("저장하고 있습니다.", 60000); const r = await this.ask("export", fmt); if (!r) return; toast("", 0); if (r.path) this.tell(`저장했습니다: ${r.path}`); },
  async rescanChanged(L) { const r = await this.ask_("recheck", L.map((x) => x.i)); if (!r) return; await this.go("list", { tab: "todo", result: { ...this.state.result, changed: [] } }); this.tell(`바뀐 파일 ${N(r.n)}개를 다시 검사했습니다. 남은 것이 있으면 다시 정해 주세요.`); },
  key_done(k) { if (k === "Escape") this.go("list", { tab: "todo" }); },

  vDone(s) {
    const D = s.D, e = D.ends, rest = D.todo + D.unread, r = s.result || {}, cmp = s.sum && s.sum.compare, lines = (title, L) => () => this.setState({ box: "note", note: { t: title, more: L } });
    const part = (L) => L.filter((x) => x[1]).map((x) => `${x[0]} ${N(x[1])}`).join(" · ") || "없음", left = [D.todo ? `아직 끝내지 않은 ${N(D.todo)}개` : "", D.unread ? `읽지 못한 ${N(D.unread)}개` : ""].filter(Boolean);
    const chg = r.changed || [], bad = r.failed || [], sh = r.shared || [], names = (L) => (L.length < 3 ? L.map((x) => x.name).join(", ") : `${L[0].name} 등 ${N(L.length)}개`), bands = [];
    if (r.error) bands.push({ key: "e", title: r.error, sub: "끝내지 못한 파일은 정해 둔 대로 남아 있습니다. 다시 실행할 수 있습니다." });
    if (chg.length) bands.push({ key: "c", title: `${names(chg)} 파일은 건드리지 않았습니다`, sub: "검사한 뒤에 내용이 바뀌었습니다. 확인하지 않은 내용을 지우지 않으려고 그대로 두었습니다.", name: chg.length > 1 ? "이 파일들 다시 검사" : "이 파일 다시 검사", go: () => this.rescanChanged(chg) });
    if (bad.length) bands.push({ key: "f", title: `${names(bad)} 파일은 처리하지 못했습니다`, sub: bad.length > 1 ? "파일은 그대로 있습니다." : `${bad[0].error}. 파일은 그대로 있습니다.`, name: bad.length > 1 ? "까닭 보기" : "", go: lines("처리하지 못한 파일", bad.map((x) => `${x.name} — ${x.error}`)) });
    if (sh.length) bands.push({ key: "s", title: `${names(sh)} 파일의 내용은 다른 이름으로 남아 있습니다`, sub: "한 내용을 여러 이름으로 함께 쓰는 파일이어서 고른 이름만 없앴습니다.", name: "어디에 남았는지 보기", go: lines("내용이 남아 있는 곳", sh.map((x) => `${x.name} — ${x.text}`)) });
    if (r.stopped && r.left) bands.push({ key: "p", title: `실행을 그만두어 ${N(r.left)}개는 하지 않았습니다`, sub: "정해 둔 대로 남아 있습니다. 다시 실행할 수 있습니다." });
    const kinds = D.kinds || [], did = e.wipe + e.recycle + e.encrypt, kept = e.keep + e.fp + e.seen, fixed = e.fix + e.gone, tab = (t) => () => this.go("list", { tab: t });
    return {
      title: !D.files ? "아직 검사한 결과가 없습니다" : !D.all ? "개인정보가 나온 파일이 없습니다" : !D.end ? "아직 끝낸 파일이 없습니다" : rest ? `파일 ${N(D.end)}개를 끝냈고, ${N(rest)}개가 남았습니다` : `파일 ${N(D.end)}개를 모두 끝냈습니다`, sub: left.length ? `남은 것은 ${left.join("와 ")}입니다.` : D.all ? "" : `검사한 파일 ${N(D.files)}개를 모두 읽었고, 나온 것이 없습니다.`, left: rest > 0, goLeft: tab(D.todo ? "todo" : "unread"),
      past: cmp ? `지난 검사(${whenText(cmp.base_at).replace(/ 오[전후].*/, "")}) 뒤로 개인정보가 새로 생긴 파일은 ${N(cmp.new_files.length)}개, 없어진 파일은 ${N(cmp.gone_files.length)}개입니다.` : "", pastGo: cmp && cmp.new_files.length + cmp.gone_files.length + cmp.cannot_now.length ? lines("지난 검사와 달라진 파일", [...cmp.new_files.map((p) => `새로 생김 — ${p}`), ...cmp.gone_files.map((p) => `없어짐 — ${p}`), ...cmp.cannot_now.map((p) => `이번에는 읽지 못함 — ${p}`)]) : null, bands, facts: this.facts(D.facts),
      flat: [["실행을 마침", did, part([["완전 삭제", e.wipe], ["휴지통", e.recycle], ["암호 보관", e.encrypt]])], ["그대로 둠", kept, part([["그대로", e.keep], ["아님", e.fp], ["직접 확인", e.seen]])], ["고쳐서 없앰", fixed, e.gone ? part([["고침", e.fix], ["직접 지움", e.gone]]) : fixed ? "다시 검사해 나온 것 없음" : "없음"]].map((x) => ({ key: x[0], name: x[0], n: N(x[1]), sub: x[2] })),
      open: [["끝내지 않음", D.todo, D.todo ? part([["정한 것", D.planned], ["정하지 않은 것", D.todo - D.planned]]) : "모두 끝냈습니다", "todo"], ["읽지 못함", D.unread, D.unread ? part(kinds.slice(0, 3).map((x) => [x.name, x.n])) + (kinds.length > 3 ? " …" : "") : "모두 읽었습니다", "unread"]].map((x) => ({ key: x[0], yet: x[3] === "todo" ? "아직 " : "", name: x[0], n: N(x[1]), sub: x[2], am: x[1] ? "cd am" : "cd", go: tab(x[3]) })),
      any: D.rows.length > 0, rows: D.rows.map((x) => { const has = amounts(x.kinds, x); return { key: x.i, name: x.name, dir: x.real ? `실제 위치: ${x.at}` : x.at, at: x.path, what: x.what && words([x.did, x.more], { brief: x.more ? [x.did] : null }), tip: x.what, wait: x.wait, had: has, all: has.all, ans: x.ans }; }), pg: this.pages(D.offset, LIST, D.all, (n) => this.turnDone(n)),
      icon: s.msg ? "ok" : "i", note: s.msg || "읽지 못한 파일과 ‘확인 안 함’도 그대로 적습니다.", more: s.msg ? "" : " ‘개인정보 없음’으로 바꿔 적지 않으며, 찾은 값은 가린 채로만 저장합니다.", saves: [["엑셀", "xlsx"], ["CSV", "csv"], ["JSON", "json"], ["요약 보고서 (PDF 한 장)", "pdf"]].map((x) => ({ key: x[1], name: x[0], off: s.on || !D.files, go: () => this.save(x[1]) }))
    };
  }
});
