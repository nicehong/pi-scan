/* PI-Scan 화면: 설정 · 도움말(개인정보 처리 방식 포함) · 새 버전 알림.
   설정은 고치는 동안 따로 적어 두었다가(draft) [저장]을 눌러야 적용된다. 칸의 모양은 body 의 목록으로 적고 index.html 의 틀 하나가 그린다. */
"use strict";
const SET_TABS = [["types", "탐지 항목"], ["result", "결과 기준"], ["folders", "폴더 제외"], ["ftypes", "파일 형식"], ["read", "CSV·글자 인식"], ["view", "화면"], ["except", "답한 기록"]];
const HELP_TABS = [["how", "사용 방법"], ["keys", "단축키"], ["grade", "확실한 정도·분류"], ["kinds", "찾는 항목"], ["cant", "읽지 못하는 파일"], ["ver", "새 버전"], ["priv", "개인정보 처리 방식"], ["about", "안내·고지"]];
// 설정 창에서 바꾸는 것. 나머지(칸 너비, 마지막에 본 화면, 새 버전 알림 등)는 건드리지 않는다
const FORM = ["enabled_types", "sensitive_tags", "min_grade", "max_file_mb", "pii_file_min_rows", "max_findings_per_file", "allow_reveal", "keep_last_result", "open_last", "reuse_unchanged", "exclude_dirs", "file_groups", "sniff_content",
  "image_meta", "video_meta", "video_subs", "video_frames", "video_frame_interval", "video_max_frames", "video_adaptive", "csv", "workers", "ocr_enabled", "theme", "shortcuts", "neg_keywords"];
const SLOW_GROUPS = ["image", "video", "subtitle"];          // [문서만 (빠르게)]로 끄는 것. 압축은 켜 둔다 — 안의 문서를 검사해야 한다
const lockHow = () => (S.info.data_locked ? "지금 로그인한 Windows 계정으로 잠가, 다른 계정이나 다른 PC에서는 열 수 없습니다. 다만 같은 계정으로 돌아가는 악성 프로그램까지 막지는 못합니다." : "이 PC에서는 계정으로 잠그지 못해 파일 권한으로만 지킵니다.");
// 답한 기록에 적힌 열 (예: "시트 '명단' C열 (열 '전화')") → 사람이 읽을 이름
const colName = (c) => { const m = /열 '(.*)'\)?$/.exec(c || ""); return m ? `‘${m[1]}’ 열` : String(c).split(" › ").pop(); };

Object.assign(Main.prototype, {
  // ---------------------------------------------------------------- 설정
  openSet(tab) { const d = this.formOf(S.settings); this.setState({ box: "set", stab: tab || "types", draft: d, saved: JSON.stringify(d), ex: null }); if (tab === "except") this.loadRules(); },
  formOf(x) { const d = {}; FORM.forEach((k) => { d[k] = x[k]; }); d.exclude_dirs = (x.exclude_dirs || []).join("\n"); d.neg_keywords = (x.neg_keywords || []).join("\n"); d.csv = { ...x.csv }; d.cap = x.video_max_frames > 0 ? x.video_max_frames : 600; return d; },
  put(k, v) { this.setState({ draft: { ...this.state.draft, [k]: v } }); },
  edited(s) { return s.box === "set" && JSON.stringify(s.draft) !== s.saved; },
  async saveSet() {
    const s = this.state, d = s.draft, bad = (tab, text) => { this.setState({ stab: tab }); toast(text); }, num = (k, least, most, plain) => Math.min(most, Math.max(least, parseInt(d[k], 10) || plain)), lines = (t) => t.split("\n").map((x) => x.trim()).filter(Boolean);
    if (!d.enabled_types.length) return bad("types", "찾을 항목을 하나 이상 골라 주세요.");
    if (d.file_groups && !d.file_groups.length) return bad("ftypes", "검사할 파일 형식을 하나 이상 골라 주세요.");
    const { cap, ...x } = d;
    try {
      await saveSettings({ ...x, max_file_mb: num("max_file_mb", 1, 10000, 500), pii_file_min_rows: num("pii_file_min_rows", 2, 100000, 10), max_findings_per_file: num("max_findings_per_file", 100, 1000000, 2000), exclude_dirs: lines(d.exclude_dirs), neg_keywords: lines(d.neg_keywords),
        video_max_frames: d.video_max_frames > 0 ? Math.max(10, parseInt(cap, 10) || 600) : d.video_max_frames });
    } catch (e) { return toast("설정을 저장하지 못했습니다. 잠시 뒤에 다시 해 주세요."); }
    applyTheme();
    if (!S.settings.keep_last_result) this.setState({ last: null });               // 보관을 끄면 프로그램이 보관한 결과도 지운다
    if (S.settings.allow_reveal === false) this.hide();
    this.shut();
    return toast("설정을 저장했습니다. 찾는 방법을 바꾼 것은 다음 검사부터 적용합니다.", 5000);
  },
  async loadRules() { const r = await this.ask("list_exceptions"); if (r) this.setState({ ex: r }); },
  async unsay(kind, ident) {
    const r = await this.ask("tidy", "unsay", kind, ident); if (!r) return;
    toast("취소했습니다. 이 값이나 파일을 다시 물어봅니다.", 4000);
    this.lastCounts = null;
    await Promise.all([this.loadRules(), ["list", "file", "table", "done"].includes(this.state.scr) ? this.load() : null]);
  },

  // ---------------------------------------------------------------- 창의 자료 (칸 하나는 k 로 모양을 고른다)
  vPanel(s) {
    const set = s.box === "set", tab = set ? s.stab : s.htab, edited = this.edited(s), out = () => { if (this.edited(this.state)) return toast("바꾼 것이 있습니다. [저장]이나 [취소]를 눌러 주세요."); return this.shut(); };
    return {
      title: set ? "설정" : "도움말", out, tabs: (set ? SET_TABS : HELP_TABS).map((x) => ({ key: x[0], name: x[1], on: tab === x[0], go: () => { this.setState(set ? { stab: x[0] } : { htab: x[0] }); if (x[0] === "except") this.loadRules(); const b = this.root.querySelector(".pc"); if (b) b.scrollTop = 0; } })),
      tabName: (set ? SET_TABS : HELP_TABS).find((x) => x[0] === tab)[1], body: this[(set ? "set_" : "help_") + tab](s, s.draft).map((x, i) => ({ key: `${tab}${i}`, ...x, ["is_" + x.k]: true })), set, note: edited ? "바꾼 것을 아직 저장하지 않았습니다." : "",
      plain: () => { const d = { ...this.formOf(S.info.defaults), theme: s.draft.theme }; this.setState({ draft: d }); toast("처음 설정으로 바꾸었습니다. [저장]을 눌러야 적용됩니다."); }, cancel: () => this.shut(), save: () => this.saveSet(), off: !edited
    };
  },
  // 자주 쓰는 칸
  tick(k, name, sub, x) { const d = this.state.draft; return { k: "check", name, sub, on: d[k] !== false && !!d[k], set: () => this.put(k, !d[k]), ...x }; },
  pickOne(k, name, opts, sub, set) { const d = this.state.draft; return { k: "sel", name, sub, value: String(d[k]), opts: opts.map((o) => ({ key: String(o[0]), v: String(o[0]), n: o[1] })), set: (e) => (set ? set(e.target.value) : this.put(k, e.target.value)) }; },
  number(k, name, pre, post, sub, min, max) { return { k: "num", name, pre, post, sub, value: this.state.draft[k], min, max, set: (e) => this.put(k, e.target.value) }; },

  set_types(s, d) {
    const cats = S.info.categories, G = [["A", ["A"]], ["B", ["B"]], ["C", ["C"]], ["D·E", ["D", "E"]], ["X", ["X"]]], flip = (ids, on) => this.put("enabled_types", S.info.catalog.map((t) => t.id).filter((t) => (ids.includes(t) ? on : d.enabled_types.includes(t))));
    return [{ k: "p", text: "켠 항목만 찾습니다. 묶음 이름 앞의 네모로 한꺼번에 켜고 끌 수 있습니다." }, ...G.map(([label, cs]) => {
      const L = S.info.catalog.filter((t) => cs.includes(t.category)), n = L.filter((t) => d.enabled_types.includes(t.id)).length;
      return { k: "grid", name: `${label} ${cs.map((c) => cats[c].name).join("·")}`, risk: `위험한 정도 ${cs.map((c) => cats[c].risk).join("·")}`, all: n === L.length, some: n > 0 && n < L.length, setAll: () => flip(L.map((t) => t.id), n < L.length),
        items: L.map((t) => ({ key: t.id, name: t.name, on: d.enabled_types.includes(t.id), set: () => flip([t.id], !d.enabled_types.includes(t.id)) })),
        note: label === "X" ? "사업자·법인등록번호는 원칙적으로 개인정보가 아니어서 처음에는 꺼 둡니다. 검증번호가 맞는 값만 찾습니다(사업자등록번호는 대표자 성명과 같은 줄이면 ‘가능성 높음’). 주민·외국인등록번호의 검증식에도 맞는 번호는 개인정보로 봅니다." : "" };
    }), this.tick("sensitive_tags", "S 민감정보 표지", "건강·노조·범죄경력 같은 낱말이 개인정보와 같은 줄에 있으면 표시합니다.")];
  },
  set_result(s, d) {
    return [this.pickOne("min_grade", "결과에 남길 것", [["suspect", "의심까지 모두"], ["likely", "가능성 높음까지"], ["sure", "확실만"]], "여기에서 뺀 것은 목록과 표, 보고서에 나오지 않습니다."),
      this.number("max_file_mb", "파일 크기 상한", "", "MB보다 큰 파일은 건너뜁니다", "", 1, 10000), this.number("pii_file_min_rows", "개인정보파일로 볼 기준", "같은 항목이", "행 이상이면 알립니다", "", 2, 100000), this.number("max_findings_per_file", "파일 하나에서 줄로 적을 수", "", "건까지", "압축 파일은 안의 문서마다 따로 셉니다. 건수는 끝까지 셉니다.", 100, 1000000),
      this.tick("allow_reveal", "원래 값 보기 허용", "값을 누르면 파일에서 다시 읽어 15초 동안 보여 줍니다. 저장하거나 기록하지 않습니다. 끄면 가린 값만 보입니다. 근거: 안전성 확보조치 기준 제12조(출력 항목 최소화)"),
      this.tick("keep_last_result", "마지막 검사 결과 보관", `프로그램을 다시 켜도 이어서 정리할 수 있습니다. 가린 값·위치·값 지문을 이 PC(%APPDATA%\\PI-SCAN)에 보관하며 원래 값은 넣지 않습니다. ${lockHow()} 끄면 보관한 결과도 지웁니다.`),
      this.tick("open_last", "켤 때 지난 결과 바로 열기", "검사할 곳을 고르는 화면을 거치지 않고, 마지막에 보던 [파일 정리]나 [찾은 것 모두]를 엽니다.", { off: !d.keep_last_result, on: !!d.open_last && !!d.keep_last_result }),
      this.tick("reuse_unchanged", "바뀌지 않은 파일은 다시 읽지 않기", "크기와 고친 시각이 같고 프로그램과 검사 설정이 그대로면 지난 결과를 다시 씁니다. 그 뒤에 한 답은 반영됩니다. 모두 새로 읽으려면 끄세요."),
      { k: "area", name: "이 낱말이 앞에 있는 번호는 찾지 않기", sub: "번호 바로 앞(20자 안)이나 표의 열 이름에 이 낱말이 있으면 찾지 않습니다. 한 줄에 하나씩, 예: 접수번호", rows: 4, value: d.neg_keywords, set: (e) => this.put("neg_keywords", e.target.value) }];
  },
  set_folders(s, d) { return [{ k: "p", text: "숨김 폴더와 시스템 폴더, 아래에 적은 이름의 폴더는 검사하지 않습니다. 한 줄에 하나씩 적어 주세요." }, { k: "area", name: "검사하지 않을 폴더 이름", rows: 16, value: d.exclude_dirs, set: (e) => this.put("exclude_dirs", e.target.value) }]; },
  set_ftypes(s, d) {
    const all = S.info.file_groups || [], ids = all.map((g) => g.id), on = d.file_groups || ids, put = (L) => this.put("file_groups", L.length === ids.length ? null : ids.filter((x) => L.includes(x)));       // 모두 켜면 null — 앞으로 형식이 더해져도 검사한다
    const img = on.includes("image"), vid = on.includes("video"), fr = vid && d.video_frames !== false, sub = (x) => ({ ...x, deep: true });
    return [{ k: "p", text: "켠 형식의 파일만 검사합니다. 건너뛴 파일의 수는 엑셀 ‘요약’에 적습니다. 직접 골라 넣은 파일은 형식과 관계없이 검사합니다." },
      { k: "btns", btns: [{ key: "a", name: "모두 켜기", go: () => put(ids) }, { key: "f", name: "문서만 (빠르게)", go: () => put(ids.filter((x) => !SLOW_GROUPS.includes(x))) }] },
      ...all.flatMap((g) => [{ k: "check", name: g.name, ext: g.exts.join(" "), sub: g.note, on: on.includes(g.id), set: () => put(on.includes(g.id) ? on.filter((x) => x !== g.id) : on.concat(g.id)) },
        ...(g.id === "image" ? [sub(this.tick("image_meta", "사진 부가 정보", "촬영 위치(GPS)·만든 사람·설명을 봅니다. 빠릅니다.", { off: !img }))] : []),
        ...(g.id === "video" ? [sub(this.tick("video_meta", "동영상 부가 정보", "제목·만든 사람·설명·촬영 위치(GPS)를 봅니다. 빠릅니다.", { off: !vid })), sub(this.tick("video_subs", "내장 자막", "영상 파일 안에 든 글자 자막을 봅니다. 빠릅니다.", { off: !vid })),
          sub(this.tick("video_frames", "화면 속 글자", "화면을 뽑아 글자를 인식합니다. 느립니다(1시간 영상에 약 3~10분). 말소리는 검사하지 않습니다.", { off: !vid })),
          sub({ ...this.pickOne("video_frame_interval", "화면 뽑는 간격", [1, 2, 3, 5, 10, 30].map((n) => [n, `${n}초마다${n === 2 ? " (처음 설정)" : n === 1 ? " (가장 꼼꼼, 가장 느림)" : n >= 10 ? " (빠름, 짧게 나온 화면은 놓칠 수 있음)" : ""}`]), "", (v) => this.put("video_frame_interval", Number(v))), off: !fr }),
          sub({ ...this.pickOne("video_max_frames", "영상 하나에서 읽을 화면", [[0, "자동 (영상 1시간에 600장, 적어도 600장)"], [-1, "제한 없음 (오래 걸릴 수 있음)"], [d.video_max_frames > 0 ? d.video_max_frames : d.cap || 600, "직접 정하기"]], "", (v) => this.put("video_max_frames", Number(v))), off: !fr }),
          ...(d.video_max_frames > 0 ? [sub({ ...this.number("cap", "직접 정한 수", "", "장까지", "", 10, 100000), off: !fr })] : []),
          sub(this.tick("video_adaptive", "같은 장면은 빨리 넘기기", "같은 장면이 이어지면 화면 뽑는 간격을 늘립니다(2초에서 32초까지). 화면의 큰 부분이 바뀌면 바로 읽습니다. 계속 보이던 같은 값은 처음 위치만 남깁니다. 작은 곳에 잠깐(32초 미만) 나온 글자는 놓칠 수 있습니다.", { off: !fr }))] : [])]),
      { k: "line" }, this.tick("sniff_content", "확장자가 아니라 내용으로 형식 알아보기", "확장자를 바꾼 파일, .dat·.bak, 확장자가 없는 파일도 검사합니다(압축·메일 첨부 안의 파일 포함). 끄면 확장자를 바꿔 숨긴 문서를 찾지 못합니다.")];
  },
  set_read(s, d) {
    const auto = Math.max(1, Math.min(8, S.info.cpu - 1)), csv = (k, name, opts) => ({ ...this.pickOne("csv", name, opts, "", (v) => this.put("csv", { ...d.csv, [k]: v })), value: String(d.csv[k]) });
    return [this.tick("ocr_enabled", "이미지·스캔 PDF 속 글자 읽기", S.info.ocr_ready ? "이미지, 스캔한 PDF, 동영상 화면 속 글자를 인식합니다. 끄면 빨라지지만 그 안의 개인정보는 찾지 못합니다." : "글자 인식 프로그램을 찾지 못했습니다. 이미지 파일은 ‘읽지 못한 파일’로 나옵니다. PI-Scan을 다시 설치해 주세요."),
      this.pickOne("workers", "검사 속도", [["auto", `자동 (한꺼번에 파일 ${auto}개)`], ...[1, 2, 4, 8].map((n) => [n, `한꺼번에 파일 ${n}개${n === 1 ? " (가장 느림, PC 부담 적음)" : ""}`])], "한꺼번에 많이 읽을수록 빠르지만 검사하는 동안 PC가 느려질 수 있습니다.", (v) => this.put("workers", v === "auto" ? "auto" : Number(v))),
      csv("delimiter", "CSV 구분자", [["auto", "자동"], ["comma", "쉼표 ( , )"], ["tab", "탭"], ["semicolon", "세미콜론 ( ; )"], ["pipe", "세로선 ( | )"]]), csv("header", "CSV 첫 줄이 열 이름인가", [["auto", "자동"], ["yes", "예"], ["no", "아니요"]]), csv("encoding", "CSV 글자 코드", [["auto", "자동"], ["utf-8", "UTF-8"], ["cp949", "CP949(EUC-KR)"]])];
  },
  set_view(s, d) {
    return [{ k: "h", text: "화면 밝기" }, { k: "opts", name: "화면 밝기", opts: [["auto", "Windows 설정 따르기", "Windows의 밝게·어둡게를 따릅니다"], ["light", "밝게", "밝은 바탕에 어두운 글자"], ["dark", "어둡게", "어두운 바탕에 밝은 글자"]].map((x) => ({ key: x[0], name: x[1], sub: x[2], on: (d.theme || "auto") === x[0], pick: () => this.put("theme", x[0]) })) },
      { k: "h", text: "단축키" }, this.tick("shortcuts", "글자 하나로 된 단축키 쓰기", "O·X·V·1~5로 답하고 정합니다. 끄면 잘못 눌러도 바뀌지 않습니다. 방향키·Enter·Esc·Ctrl+Z는 그대로 쓸 수 있습니다.")];
  },
  set_except(s, d) {
    const x = s.ex, name = (id) => (S.info.catalog.find((t) => t.id === id) || {}).name || id;
    const out = [{ k: "p", text: "살펴보며 답한 것입니다. [취소]를 누르면 바로 취소되고, 그 값이나 파일을 다시 물어봅니다." }];
    if (!x) return out.concat({ k: "p", text: "답한 기록을 읽고 있습니다." });
    const when = (v, path, kind) => [v.dead ? "적용 안 됨" : "", path || "", v.reason || (kind === "files" ? "까닭을 적지 않음" : ""), String(v.at || "").slice(0, 16)].filter(Boolean).join(" · "), one = (kind, id, a, v, path) => ({ key: kind + id, a, b: when(v, path, kind), dead: !!v.dead, label: `${a} 취소`, go: () => this.unsay(kind, id) });
    const rules = (pre) => [...(x[pre + "file_types"] || []).map((v) => one(pre + "file_types", `${v.sha}|${v.type_id}`, `${baseName(v.path)}의 ${name(v.type_id)} 모두`, v, v.path)), ...(x[pre + "file_cols"] || []).map((v) => one(pre + "file_cols", `${v.sha}|${v.type_id}|${v.col}`, `${baseName(v.path)} · ${colName(v.col)}의 ${name(v.type_id)} 모두`, v, v.path)),
      ...(x[pre + "locations"] || []).map((v) => one(pre + "locations", `${v.sha}|${v.type_id}|${v.location}`, `${name(v.type_id)} ${v.masked} · ${v.location}`, v, v.path))];
    const values = (pre) => (x[pre + "values"] || []).map((v) => one(pre + "values", v.hash, `${name(v.type_id)} ${v.masked} · 모든 파일`, v)), end = { keep: "그대로 두기로 함", false_positive: "개인정보가 아닌 파일", seen: "직접 확인함" };
    const parts = [["‘아님’으로 답한 것", [...values(""), ...rules("")]], ["‘맞음’으로 답한 것", [...values("ok_"), ...rules("ok_"), ...(x.ok_files || []).map((v) => one("ok_files", v.sha, `${baseName(v.path)} · 파일 전체`, v, v.path))]], ["그대로 두거나 개인정보가 아니라고 정한 파일", (x.files || []).map((v) => one("files", v.sha, `${baseName(v.path)} · ${end[v.status] || v.status}`, v, v.path))]];
    if (parts.some((p) => p[1].some((v) => v.dead))) out.push({ k: "p", text: "‘적용 안 됨’은 다른 PC나 다른 Windows 계정에서 답한 것이어서, 이 PC에서는 같은 값이나 같은 파일인지 알아볼 수 없습니다. 필요하면 검사 결과에서 다시 답해 주세요." });
    parts.forEach(([title, L]) => out.push({ k: "h", text: title, n: `${N(L.length)}개` }, L.length ? { k: "rows", rows: L.slice(0, 300) } : { k: "p", text: "없습니다." }, ...(L.length > 300 ? [{ k: "p", text: `그 밖에 ${N(L.length - 300)}개가 더 있습니다. 위의 것을 취소하면 나옵니다.` }] : [])));
    return out;
  },

  // ---------------------------------------------------------------- 도움말
  async openHelp(tab) { this.setState({ box: "help", htab: tab || "how", said: "" }); const r = await this.ask("update_status"); if (r && r.last && !this.state.upd) this.setState({ upd: r.last }); },
  help_how() {
    return [{ k: "ul", rows: [
      ["검사할 곳 고르기", "자주 쓰는 폴더나 드라이브를 누르거나, 파일과 폴더를 끌어다 놓고 [검사 시작]을 누릅니다. 검사하는 동안 잠시 멈추거나 그만둘 수 있고, 그만둔 검사는 다음에 이어서 할 수 있습니다. 먼저 찾은 파일은 검사가 끝나기 전에도 볼 수 있습니다."],
      ["파일마다 정하기", canLock() ? "[파일 정리]에서 계속 쓸 파일은 ‘암호 보관’, 다 쓴 파일은 ‘지우기’로 정합니다. 이때는 적어 두기만 하고 파일은 바뀌지 않습니다. 같은 단추를 한 번 더 누르면 취소합니다." : "[파일 정리]에서 다 쓴 파일은 ‘지우기’로 정합니다. 이때는 적어 두기만 하고 파일은 바뀌지 않습니다. 같은 단추를 한 번 더 누르면 취소합니다."],
      ["찾은 것 살펴보기", "파일 이름을 누르면 찾은 것이 묶음으로 나옵니다. 값을 누르면 원래 값과 앞뒤 글이 15초 동안 보입니다. ‘의심’은 개인정보가 맞는지 묻고, 모두 ‘아님’이면 그 파일은 끝낸 파일로 옮깁니다."],
      ["표로 보기", "[찾은 것 모두]에서 항목·확실한 정도·답·파일로 걸러 봅니다. 찾는 칸에는 파일 이름과 위치뿐 아니라 가린 값의 보이는 부분(예: 5678)도 적을 수 있습니다. 아래쪽에서 ‘이 문서의 같은 열’, ‘모든 파일의 같은 값’처럼 한꺼번에 답할 곳을 고릅니다."],
      ["표의 칸 너비", "적힌 글의 길이에 맞춰 저절로 정해집니다. [찾은 것 모두]에서는 칸 제목의 경계를 끌어 바꿀 수 있고, 두 번 누르면 그 칸의 가장 긴 글에 맞습니다. 경계를 고른 뒤 Home 을 누르면 모든 칸이 다시 저절로 정해집니다."],
      ["직접 고치기", "개인정보만 지우고 계속 쓰려면 파일을 열어 고친 뒤 [고친 뒤 다시 검사]를 누릅니다. 남은 것이 없으면 ‘고쳐서 없앰’으로 끝납니다. PI-Scan은 파일의 내용을 스스로 고치지 않습니다."],
      ["실행하기", `[확인하고 실행하기]를 누르면 바뀔 파일이 모두 나옵니다. 완전 삭제는 내용을 0·1·0 으로 세 번 덮어쓴 뒤 지우므로 되돌릴 수 없습니다. ${canLock() ? "암호 보관은 AES-256 암호 압축 파일을 만들고, 열리는지와 내용이 같은지 확인한 뒤 원본을 지웁니다. " : ""}검사한 뒤에 내용이 바뀐 파일은 건드리지 않고 알려 드립니다.`],
      ["결과 남기기", "[마침과 보고서]에서 엑셀·CSV·JSON·요약 보고서(PDF)로 저장합니다. 찾은 값은 가린 채로만 적고, 한 일은 엑셀 ‘조치 이력’에 남습니다."],
      ["다시 검사하기", "같은 곳을 다시 검사하면 바뀌지 않은 파일은 다시 읽지 않습니다. 그 뒤 개인정보가 새로 생긴 파일과 없어진 파일의 수는 [마침과 보고서]에 나옵니다. 끝까지 마친 지난 검사와 겹치는 곳만 비교합니다."],
      ["‘약 3쪽’처럼 적힌 위치", "워드·한글 문서의 ‘3쪽’은 그 문서를 마지막으로 저장할 때의 쪽이어서 글꼴이나 프린터가 다른 PC에서는 한두 쪽 어긋날 수 있습니다. ‘약 3쪽’은 쪽 정보가 없는 문서에서 글자 양으로 셈한 쪽입니다. 문단 번호와 함께 찾아보세요."],
      ["민감정보 표시", "이름·전화 같은 개인정보와 같은 줄에 건강·종교·범죄경력 등의 낱말이 있다는 뜻입니다. 어떤 낱말 때문인지는 ‘근거’에 나오고, [찾은 것 모두]의 항목 줄에서 [민감정보(범죄경력)]처럼 골라 그것만 볼 수 있습니다."]
    ].map((x) => ({ key: x[0], b: x[0], t: x[1] })) }];
  },
  help_keys() {
    return [{ k: "p", text: "마우스 없이도 할 수 있습니다. O·X·V·1~5는 [설정]의 ‘화면’에서 끌 수 있습니다." }, { k: "table", cols: [{ key: 1, name: "누르는 글쇠", w: "width: 30%" }, { key: 2, name: "하는 일", w: "" }],
      rows: [["O 또는 X", "맞음 또는 아님으로 답하기"], ["V", "원래 값 15초 동안 보기, 다시 누르면 가리기"], ["1 ~ 5", "파일을 어떻게 할지 고르기"], ["↑ 또는 ↓", "표에서 위아래로 옮기기"], ["Enter", "표에서 고른 줄의 파일 살펴보기"], ["Ctrl + Z", "방금 한 일 되돌리기"], ["Shift + 네모 누르기", "먼저 고른 값부터 그 값까지 고르기"], ["Esc", "창 닫기, 고른 것 풀기, 앞 화면으로 돌아가기"]].map((x) => this.line(x)) }];
  },
  line(x) { return { key: x[0], cells: x.map((t, i) => ({ key: i, t, b: i === 0 })) }; },
  help_grade() {
    return [{ k: "h", text: "확실한 정도" }, { k: "table", cols: [{ key: 1, name: "표시", w: "width: 18%" }, { key: 2, name: "뜻", w: "width: 36%" }, { key: 3, name: "예", w: "" }], rows: [
      ["● 확실", "형식과 검증식(검증번호·유효 날짜 등)이 모두 맞거나 형식이 매우 특이함", "검증번호가 맞는 주민등록번호, 붙임표가 있는 010 번호"], ["◐ 가능성 높음", "형식은 맞고 앞뒤 낱말이나 열 이름이 뒷받침함", "‘계좌’ 뒤의 숫자, 2020년 10월 뒤 체계의 주민등록번호, 글자 인식 결과를 바로잡은 값(근거 ‘글자 인식 보정’)"], ["○ 의심", "형식만 맞고 근거가 약해 사람이 확인해야 함", "앞뒤 낱말이 없는 차량번호, 사람과 이어지는 낱말이 없는 IP 주소"]].map((x) => this.line(x)) },
    { k: "h", text: "분류와 법적 근거" }, { k: "table", cols: [{ key: 1, name: "분류", w: "width: 26%" }, { key: 2, name: "위험한 정도", w: "width: 18%" }, { key: 3, name: "근거", w: "" }], rows: Object.entries(S.info.categories).map(([k, c]) => this.line([`${k} ${c.name}`, c.risk, c.basis])) }];
  },
  help_kinds() { return [{ k: "p", text: "처음에 꺼 둔 항목은 [설정]의 ‘탐지 항목’에서 켤 수 있습니다." }, { k: "table", cols: [{ key: 1, name: "항목", w: "width: 24%" }, { key: 2, name: "분류", w: "width: 10%" }, { key: 3, name: "처음", w: "width: 12%" }, { key: 4, name: "근거 조문", w: "" }], rows: S.info.catalog.map((t) => this.line([t.name, t.category, t.default_on ? "켜짐" : "꺼짐", S.info.type_basis[t.id] || ""])) }]; },
  help_cant() {
    return [{ k: "ul", rows: [
      ["DRM·암호가 걸린 문서", "허용된 프로그램만 내용을 열 수 있어 ‘읽지 못한 파일’에 나옵니다. 검사하려면 정보보안 담당 부서에 PI-Scan을 DRM 허용 프로그램으로 등록해 달라고 요청하세요."],
      ["열지 못한 폴더", "접근 권한이 없는 폴더는 건너뛰고 엑셀 ‘검사 못한 폴더’에 적습니다."],
      ["압축 파일과 전자우편 첨부", "zip·7z·rar·tar·tar.gz·tgz·gz 와 eml·msg 의 첨부 파일은 안의 파일을 꺼내 검사합니다. 압축 안의 압축은 8단계까지, 꺼내는 파일은 모두 합쳐 10만 개까지입니다. 암호가 걸렸거나 크기 상한을 넘거나 압축 폭탄으로 의심되는 것은 건너뛰고 까닭을 보여 줍니다. jar 는 안의 설정 파일만 검사합니다."],
      ["동영상", "부가 정보·내장 자막·화면 속 글자를 검사하고 말소리는 검사하지 않습니다. 화면을 다 읽지 못했으면 ‘일부만 읽음’으로 나옵니다. 같은 이름의 자막 파일(srt·smi·vtt·ass 등)도 검사합니다."]].map((x) => ({ key: x[0], b: x[0], t: x[1] })) },
    { k: "h", text: "알려진 한계" }, { k: "ul", rows: [["형식이 없는 개인정보", "자유롭게 적은 병력이나 별명처럼 정해진 형식이 없는 것은 놓칠 수 있습니다."], ["판단하지 않는 것", "살아 있는 사람의 것인지, 법령에 따라 보관해야 하는지는 판단하지 않습니다."], ["글자 인식", "그림의 품질에 따라 정확도가 다릅니다. 흔한 오인식(전화번호 첫 자리 0을 6·8로 읽음, 번호 안에 빈칸이 끼어듦 등)은 검증식이 맞을 때만 바로잡습니다. 숫자 자체를 잘못 읽으면 놓칠 수 있습니다."]].map((x) => ({ key: x[0], b: x[0], t: x[1] })) }];
  },
  help_ver(s) {
    const u = s.upd, last = u && u.checked_at ? `마지막 확인 ${whenText(u.checked_at)} · ${u.status === "new" ? `새 버전 ${u.version} 있음` : u.status === "latest" ? "최신 버전입니다" : "확인할 수 없었습니다"}` : "아직 확인하지 않았습니다.";
    return [{ k: "p", text: `지금 쓰는 버전은 ${S.info.version} 입니다. ${last}` }, { k: "check", name: "켤 때 새 버전 확인하기 (하루 한 번)", sub: "GitHub에서 버전 번호와 바뀐 점만 받아 옵니다. 검사 내용·파일·PC 정보는 보내지 않습니다(접속 기록에 이 PC의 인터넷 주소만 남음). 내려받기와 설치는 직접 합니다. 인터넷이 안 되는 PC에서도 검사에는 영향이 없습니다.", on: S.settings.update_check === true, set: () => this.wantNews(S.settings.update_check !== true) },
      { k: "btns", btns: [{ key: "n", name: "지금 확인", go: () => this.checkNow() }, { key: "v", name: "설치 파일 확인", go: () => this.checkFile() }, ...(u && u.status === "new" ? [{ key: "o", name: "내려받기 페이지 열기", go: () => call("open_release_page", u.page) }] : [])] },
      { k: "p", text: s.said || "[설치 파일 확인]은 내려받은 설치 파일이 릴리스에 적힌 것과 같은지 SHA-256으로 비교합니다." }, ...(u && u.status === "new" && (u.notes || []).length ? [{ k: "h", text: `${u.version} 에서 바뀐 점` }, { k: "ul", rows: u.notes.map((t, i) => ({ key: i, t })) }] : [])];
  },
  help_priv() {
    return [{ k: "ul", rows: [
      ["밖으로 보내지 않습니다", "검사 내용은 인터넷으로 보내지 않습니다. 화면 구성요소도 모두 프로그램 안에 들어 있습니다. 새 버전 알림을 켰을 때만 GitHub에서 버전 번호와 바뀐 점을 받아 오며, 보내는 정보는 없습니다."],
      ["검사하는 파일은 읽기만 합니다", "파일은 [정한 대로 실행]에서 지우거나 보관할 때만 바뀝니다."],
      ["원래 값은 남기지 않습니다", "찾은 원래 값은 메모리에서 판정에만 쓰고, 결과 파일·기록·설정에는 가린 값(예: 010-****-1234)과 위치만 남깁니다. 값을 누를 때만 파일에서 다시 읽어 15초 동안 보여 주고 저장하지 않습니다."],
      ["실행 기록", "%APPDATA%\\PI-SCAN\\logs 에는 파일 경로, 처리 시간, 오류의 종류만 남습니다."],
      ["임시 파일", "압축 파일과 전자우편 첨부는 대부분 메모리에서 읽습니다. 7z·rar·tar 와 100MB가 넘는 파일, 동영상 등은 임시 폴더(%TEMP%\\piscan_*)에 잠깐 꺼낸 뒤 무작위 값으로 덮어써 지웁니다. 덮어쓰지 못한 것은 적어 두었다가 다음에 켤 때 다시 정리합니다. SSD에서는 물리적으로 완전히 지워진다고 보장할 수 없습니다."],
      ["글자 인식", "그림을 학습하거나 밖으로 보내지 않습니다. 실패해서 다시 해 볼 때만 임시 폴더에 잠깐 쓰고 덮어써 지웁니다."],
      ["지난 검사 결과", `마지막 결과 하나를 이 PC(%APPDATA%\\PI-SCAN\\last_result.json.gz)에 보관합니다. 가린 값·위치와 값 지문(같은 값인지 알아보는 표시)이 들어 있고 원래 값은 없습니다. 이 결과와 지문을 만드는 비밀키는 ${lockHow()} [설정]의 ‘결과 기준’에서 끄면 보관한 결과도 지웁니다.`],
      ["답한 기록과 조치 이력", "이 PC(%APPDATA%\\PI-SCAN\\actions.json)에 남습니다. 원래 값 대신 가린 값과 지문만 적습니다. 파일을 완전히 지우면 그 파일에만 걸린 답과 이력의 가린 값도 지우고, 언제 무엇을 했는지만 남깁니다."]].map((x) => ({ key: x[0], b: x[0], t: x[1] })) }];
  },
  help_about() { const i = S.info; return [{ k: "p", text: i.disclaimer }, { k: "p", text: `법령 기준일 ${i.law_base_date}: ${i.law_versions}` }, { k: "h", text: "오픈소스 고지" }, { k: "pre", text: i.licenses || "라이선스 고지 파일을 찾지 못했습니다." }]; },

  // ---------------------------------------------------------------- 새 버전 (D-99): 처음에는 알림을 받을지 묻고, 받기로 했으면 켤 때 하루 한 번 알아본다
  async news() {
    try {
      if (S.settings.update_check === null || S.settings.update_check === undefined) this.setState({ news: { ask: true } });
      else if (S.settings.update_check) this.gotNews(await call("check_update", false), false);
    } catch (_) { /* 알림은 덧붙은 기능이라 실패해도 조용히 넘어간다 */ }
  },
  gotNews(r, byHand) {
    if (!r || r.status === "not_checked") return;
    this.setState({ upd: r });
    if (r.status !== "new" || (!byHand && r.skipped)) return;
    this.setState({ news: r });
    if (this.state.scr !== "start" && !byHand) toast(`${r.critical ? "중요한 것을 고친 " : ""}새 버전이 나왔습니다 (${r.version}). [도움말]의 ‘새 버전’에서 볼 수 있습니다.`, 8000);
  },
  async wantNews(on) {
    const r = await this.ask("set_update_pref", on); if (!r) return;
    S.settings = { ...S.settings, update_check: on }; this.setState({ news: null });
    if (on) this.gotNews(await this.ask("check_update", true), true); else toast("새 버전 알림을 받지 않습니다. [도움말]의 ‘새 버전’에서 다시 켤 수 있습니다.", 5000);
  },
  async checkNow() { this.setState({ said: "확인하고 있습니다." }); const r = await this.ask("check_update", true); if (!r) return this.setState({ said: "" }); this.gotNews(r, true); return this.setState({ said: r.status === "new" ? `새 버전 ${r.version} 이 있습니다. 내려받기 페이지에서 받아 설치해 주세요.` : r.status === "latest" ? `최신 버전입니다 (${r.version}).` : r.message || "확인할 수 없습니다. 인터넷 연결을 확인해 주세요." }); },
  async checkFile() {
    this.setState({ said: "내려받은 설치 파일을 골라 주세요." });
    const r = await this.ask("verify_installer"); if (!r || r.cancelled) return this.setState({ said: "" });
    return this.setState({ said: r.ok ? `같습니다. ${r.name} 파일은 최신 릴리스에 적힌 값과 같습니다. 내려받다 깨지지 않았음을 확인한 것이며, 배포 계정이 뚫린 경우까지 막지는 못합니다.` : `확인되지 않았습니다. ${r.name ? `${r.name}: ` : ""}${r.reason || ""}` });
  },
  vNews(s) {
    const n = s.news; if (!n) return null;
    if (n.ask) return { title: "새 버전 알림을 받을까요?", sub: "켜면 하루 한 번 GitHub에서 버전 번호와 바뀐 점만 받아 옵니다. 검사 내용과 PC 정보는 보내지 않고, 설치는 직접 합니다.", btns: [{ key: "n", name: "받지 않기", go: () => this.wantNews(false) }, { key: "y", name: "알림 받기", go: () => this.wantNews(true) }] };
    return { title: `${n.critical ? "중요한 것을 고친 " : ""}새 버전이 나왔습니다 (${n.version})`, sub: `지금 쓰는 버전은 ${n.current} 입니다. ${(n.notes || []).slice(0, 2).join(" · ")}`, btns: [{ key: "c", name: "닫기", go: () => this.setState({ news: null }) }, { key: "s", name: "이 버전 건너뛰기", go: async () => { await this.ask("skip_update", n.version); S.settings = { ...S.settings, update_skip: n.version }; this.setState({ news: null }); } },
      { key: "h", name: "바뀐 점 보기", go: () => this.openHelp("ver") }, { key: "o", name: "내려받기 페이지 열기", go: () => call("open_release_page", n.page) }] };
  }
});
