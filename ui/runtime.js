/* 화면을 그리는 작은 실행기 (0.6.0, D-259). 밖에서 받아 오는 구성요소 없이 이 파일 하나로 그린다.
   index.html 의 틀(<script type="text/x-template" id="body">)을 읽어 화면 자료(renderVals)와 맞추고, 바뀐 곳만 고친다 —
   글자를 적던 칸, 스크롤 자리, 초점이 그대로 남는다. 자료는 글자로만 넣으므로(HTML 로 읽지 않음) 파일에서 온 값이 화면을 바꿀 수 없다.

   틀에서 쓰는 표시:
     {{길.이름}}                     자료를 그 자리에 넣는다. 계산은 하지 않는다
     <sc-if value="{{x}}">           x 가 있을 때만
     <sc-for list="{{목록}}" as="r">  목록만큼 되풀이. 항목에 key 가 있으면 그것으로, 없으면 차례로 같은 줄인지 알아본다
     onClick="{{함수}}" · onChange    onChange 는 글자를 적는 칸에서는 적을 때마다
     ref="{{함수}}"                   만들어진 요소를 받아 둔다
     mid="{{이름}}"                   긴 이름의 가운데를 줄인다(앞부분…끝부분). data-tail 은 남길 끝부분의 길이(한글 글자 수)
     parts="{{나열}}"                 여럿을 늘어놓은 글. 칸에 들어가는 데까지 적고 나머지는 수만 적는다 {list, tail(적은 수), first, brief, pre, post}
     data-fit="이름"                  표의 칸 너비를 적힌 글에 맞춘다 (아래 '표의 칸 너비')
   속성의 값이 없거나 false 이면 속성을 뺀다(aria-*·data-* 의 false 는 적는다). */
"use strict";
(function () {
  const SVG = "http://www.w3.org/2000/svg", VOID = new Set(["input", "br", "hr", "img"]);
  const NAME = /(?<![\w\\/])PI-Scan(?![\w\\/])/g;        // 프로그램 이름이 붙임표에서 줄이 바뀌지 않게 (경로 안의 것은 그대로 둔다)
  const small = matchMedia("(max-width: 999px)");         // 작은 창에서는 긴 이름의 끝부분을 짧게 남긴다
  let uid = 0;

  function parse(src) {
    const root = { tag: "#", kids: [] }, stack = [root];
    const re = /<!--[\s\S]*?-->|<\/([\w-]+)\s*>|<([\w-]+)((?:\s+[\w:-]+(?:="[^"]*")?)*)\s*(\/?)>|[^<]+/g;
    for (let m; (m = re.exec(src));) {
      const top = stack[stack.length - 1];
      if (m[1]) {
        if (top.tag !== m[1]) throw new Error("닫는 표시가 맞지 않음: " + m[1] + " / " + top.tag);
        stack.pop();
      } else if (m[2]) {
        const at = [];
        (m[3] || "").replace(/([\w:-]+)(?:="([^"]*)")?/g, (_, k, v) => at.push([k, v === undefined ? "" : v]));
        const n = { id: ++uid, tag: m[2], at, kids: [] };
        top.kids.push(n);
        if (!VOID.has(m[2]) && !m[4]) stack.push(n);
      } else if (!m[0].startsWith("<!--") && (m[0].trim() || !/\n/.test(m[0]))) {
        top.kids.push({ id: ++uid, text: m[0].replace(/\s*\n\s*/g, " ") });
      }
    }
    if (stack.length !== 1) throw new Error("닫히지 않은 표시: " + stack[stack.length - 1].tag);
    return root;
  }

  const look = (ctx, path) => path.trim().split(".").reduce((o, k) => (o == null ? undefined : o[k]), ctx);
  const whole = /^\{\{([^{}]*)\}\}$/;
  const fill = (s, ctx) => s.replace(/\{\{([^{}]*)\}\}/g, (_, p) => { const v = look(ctx, p); return v == null || v === false ? "" : v; });

  // 긴 파일 이름의 끝에는 판 번호·날짜·확장자가 있다. 거기가 잘리면 비슷한 이름의 파일을 구분할 수 없어 잘못 지울 수 있다
  function halves(s, room) {
    const c = [...s];
    let i = c.length;
    for (let w = 0; i > 0 && (w += c[i - 1] < "\u1100" ? 0.56 : 1) <= room;) i--;
    while (i > 0 && /[\u0300-\u036f\u1160-\u11ff\u200d\ufe00-\ufe0f]/.test(c[i])) i--;         // 나뉘어 적힌 글자의 가운데에서 끊지 않게
    i = Math.max(i, c.lastIndexOf("›"));                                                      // 압축 안 문서의 위치는 통째로: '…› 3번째 줄'
    while (c[i] === " ") i++;                                                                 // 줄임표 뒤가 벌어지지 않게
    return i < 4 || i >= c.length ? [s] : [c.slice(0, i).join(""), c.slice(i).join("")];
  }

  function attr(v, k, raw, ctx) {
    const m = raw.match(whole), x = m ? look(ctx, m[1]) : fill(raw, ctx);
    if (k === "ref") v.ref = x;
    else if (k === "mid") v.mid = x == null ? "" : String(x);
    else if (k === "parts") { v.parts = x || { list: [] }; v.at["data-parts"] = ""; }
    else if (/^on[A-Z]/.test(k)) v.on[k.slice(2).toLowerCase()] = x;
    else if (k === "checked" || k === "disabled" || k === "indeterminate") v.prop[k] = !!x;
    else if (k === "value") v.prop.value = x == null ? "" : String(x);
    else if (x != null && !(x === false && !/^(aria|data)-/.test(k))) v.at[k] = String(x);
  }

  function build(kids, ctx, key, svg, out) {
    kids.forEach((n) => {
      if (n.text !== undefined) return out.push({ key: key + n.id, text: fill(n.text, ctx).replace(NAME, "PI-\u2060Scan") });
      if (n.tag === "sc-if" || n.tag === "sc-for") {
        const at = Object.fromEntries(n.at);
        if (n.tag === "sc-if") {
          if (look(ctx, at.value.match(whole)[1])) build(n.kids, ctx, key, svg, out);
          return undefined;
        }
        (look(ctx, at.list.match(whole)[1]) || []).forEach((it, i) => {
          const id = it != null && it.key !== undefined ? it.key : i;
          build(n.kids, Object.assign(Object.create(ctx), { [at.as]: it }), key + n.id + ":" + id + "/", svg, out);
        });
        return undefined;
      }
      const v = { key: key + n.id, tag: n.tag, svg: svg || n.tag === "svg", at: {}, on: {}, prop: {}, kids: [] };
      n.at.forEach(([k, raw]) => attr(v, k, raw, ctx));
      build(n.kids, ctx, key, v.svg, v.kids);
      if (v.mid !== undefined) {
        v.at["data-mid"] = "";
        v.kids = halves(v.mid, +v.at["data-tail"] || (small.matches ? 5.5 : 7.5)).map((t, i) => ({ key: `${v.key}m${i}`, tag: "span", at: {}, on: {}, prop: {}, kids: [{ key: `${v.key}t${i}`, text: t }] }));
      }
      return out.push(v);
    });
    return out;
  }

  function make(v) {
    if (v.text !== undefined) return document.createTextNode(v.text);
    const el = v.svg ? document.createElementNS(SVG, v.tag) : document.createElement(v.tag);
    el.__on = {};
    return el;
  }

  function patch(box, list) {
    const old = new Map([...box.childNodes].map((x) => [x.__key, x]));
    let at = box.firstChild;
    list.forEach((v) => {
      let el = old.get(v.key);
      if (el) old.delete(v.key); else { el = make(v); el.__key = v.key; }
      if (el === at) at = at.nextSibling; else box.insertBefore(el, at);
      if (v.text !== undefined) { if (el.data !== v.text) el.data = v.text; return; }
      [...el.attributes].forEach((a) => { if (!(a.name in v.at) && a.name !== "disabled" && !(a.name === "style" && el.__own)) el.removeAttribute(a.name); });
      Object.entries(v.at).forEach(([k, x]) => { if (el.getAttribute(k) !== x) el.setAttribute(k, x); });
      const text = v.tag === "textarea" || (v.tag === "input" && !/checkbox|radio/.test(v.at.type || ""));
      Object.entries(v.on).forEach(([k, f]) => {
        const type = k === "change" ? (text ? "input" : "change") : k;
        if (!(type in el.__on)) el.addEventListener(type, (e) => el.__on[type] && el.__on[type](e));
        el.__on[type] = f;
      });
      if (v.parts) { const src = spell(v.parts); if (el.__src !== src) { el.__src = src; el.textContent = spell(v.parts, v.parts.first); } el.__parts = v.parts; } else patch(el, v.kids);
      if (v.ref) v.ref(el);
      Object.entries(v.prop).forEach(([k, x]) => { if (el[k] !== x) el[k] = x; });
    });
    old.forEach((x) => x.remove());
  }

  // ---------------------------------------------------------------- 표의 칸 너비 (D-260)
  // 칸마다 지금 적힌 글에 필요한 너비를 재어 그만큼 주고, 남는 너비는 글 뒤의 빈 곳이 고르게 되도록 나눈다(중요한 칸은 더 넓게). 비율로 정해 두면 짧은 칸은 비고 긴 칸은 잘린다.
  // 칸 제목에 적는 것 — data-up: 중요한 정도(빈 곳의 몫, 없으면 더 받지 않음) · data-min: 모자랄 때 여기까지는 좁혀도 되는 너비(없으면 좁히지 않음) ·
  // data-most: 모든 글을 다 적을 자리가 없을 때 드물게 긴 줄부터 줄여 적는 칸 · data-w: 사용자가 끌어서 정한 너비.
  // 짧게 적는 말(parts 의 brief)이 있는 칸은 긴 줄이 드물면 그 줄만 짧은 말로 적는다. 몇 줄 때문에 나머지 줄이 비어 보이지 않게
  // data-fit 이 같은 표들은 위아래로 칸이 맞는다. 표가 아니라 격자(.gr)로 그린 것은 --gr 에 적는다
  const width = (e) => e.getBoundingClientRect().width, sum = (L, f) => L.reduce((a, x, i) => a + f(x, i), 0), num = parseFloat;
  const pen = document.createElement("canvas").getContext("2d");
  const fonts = {}, inked = (e) => {                                      // 이 요소의 글씨로 적으면 얼마나 긴지
    const k = `${innerWidth} ${innerHeight} ${e.tagName} ${e.className} ${e.parentElement.className}`, s = !fonts[k] && getComputedStyle(e);
    pen.font = fonts[k] = fonts[k] || `${s.fontWeight} ${s.fontSize} ${s.fontFamily}`;
    return (t) => pen.measureText(t).width;
  };
  const spell = (p, n = p.list.length, L = p.list) => (p.pre || "") + L.slice(0, n).join(" · ") + (n < L.length || p.more ? p.tail(n) : "") + (p.post || "");
  const ways = (p) => [p.list, p.brief || []].flatMap((L) => L.map((_, k) => spell(p, L.length - k, L)));          // 긴 것부터: 다 적은 것 … 하나만 적은 것, 짧은 말로 적은 것

  // 너비 나누기. 칸마다 full: 모두 다 적히는 너비 · most: 대부분의 줄이 다 적히는 너비 · least: 좁혀도 되는 데까지 · usual: 보통 줄의 너비 · up: 중요한 정도
  function share(total, C) {
    const all = (k) => sum(C, (c) => c[k]), fill = (a, b) => (g) => C.map((c) => Math.min(c[b], c[a] + Math.max(c.up, 0.5) ** 2 * g));
    if (all("least") > total) return C.map((c) => (c.least * total) / all("least"));
    // 다 적고도 남으면 보통 줄의 글 뒤에 남는 빈 곳을 고르게, 모자라면 대부분의 줄이 적히는 데서(그것도 모자라면 좁힌 데서) 시작해 중요한 칸이 먼저 차게.
    // 어느 쪽이든 수 하나를 키워 가며 전체 너비에 꼭 맞는 데를 찾는다
    const at = all("full") <= total ? (g) => C.map((c) => Math.max(c.full, c.usual + c.up * g)) : all("most") <= total ? fill("most", "full") : fill("least", "most");
    let lo = 0, hi = total * 4;
    for (let k = 0; k < 40; k++) { const g = (lo + hi) / 2; if (sum(at(g), (x) => x) > total) hi = g; else lo = g; }
    return at(lo);
  }

  function fit(L) {
    const a = L[0], grid = !a.tHead, lines = (t) => [...(grid ? t.querySelectorAll(".gr") : t.rows)], heads = L.map((t) => [...lines(t)[0].children]);
    const box = grid ? lines(a)[0] : a.parentElement, b = getComputedStyle(box), on = heads[0].map((h, i) => i).filter((i) => getComputedStyle(heads[0][i]).display !== "none"), H = on.map((i) => heads[0][i]);
    const total = box.clientWidth - num(b.paddingLeft) - num(b.paddingRight) - (grid ? num(b.columnGap) * (on.length - 1) : 2), text = () => L.map((t) => t.textContent).join("\n");
    if (total < 1) return;
    const old = a.__fit, size = `${total}/${on}`, set = H.map((h) => h.dataset.w || "").join(), now = text(), P = L.flatMap((t) => [...t.querySelectorAll("[data-parts]")]);
    if (old && old.size === size && old.set === set && old.text === now) return;
    let need = old && old.size === size ? old.need : null;                 // 칸마다 {full, most, usual, wide: 가장 긴 글}
    if (!need || (old.text !== now && !L.some((t) => t.querySelector('[data-eye="true"]')))) {       // 원래 값을 보는 동안에는 다시 재지 않는다 (누를 때마다 칸이 움직이지 않게)
      const pg = a.closest(".pg, [data-scroll]"), top = pg && pg.scrollTop;
      P.forEach((e) => { e.textContent = spell(e.__parts, e.__parts.first); });
      L.forEach((t) => t.setAttribute("data-m", ""));
      need = on.map((i, j) => {
        const cells = L.flatMap((t) => lines(t).slice(1).map((r) => r.children[i])), all = cells.map(width), title = Math.max(...heads.map((h) => width(h[i])));
        const s = getComputedStyle(H[j]), pad = num(s.paddingLeft) + num(s.paddingRight), steps = []; let short = 0;          // steps: 줄마다 적을 수 있는 글들의 너비
        if (cells.some((c) => c.querySelector("[data-parts]"))) cells.forEach((c) => c.querySelectorAll("[data-parts], .sm").forEach((e) => {
          const p = e.__parts, long = inked(e);
          steps.push((p ? ways(p) : [e.textContent]).map((t) => pad + long(t)));
          if (p && p.brief) short = Math.max(short, pad + long(spell(p, p.first, p.brief)));
        }));
        all.sort((x, y) => x - y);
        const within = (part) => Math.ceil(Math.max(title, all[Math.ceil(all.length * part) - 1] || 0)), wide = within(1), most = Math.min(wide, Math.max(within(0.85), Math.ceil(short)));
        return { wide, full: short ? most : wide, most: "most" in H[j].dataset ? most : wide, usual: all[Math.ceil(all.length * 0.6) - 1] || 0, title, steps };
      });
      L.forEach((t) => t.removeAttribute("data-m"));
      if (pg && pg.scrollTop !== top) pg.scrollTop = top;
    }
    const C = H.map((h, j) => {
      const s = getComputedStyle(h), w = +h.dataset.w, title = Math.ceil(inked(h)(h.textContent.trim()) + num(s.paddingLeft) + num(s.paddingRight));
      h.__wide = need[j].wide; h.__least = h.dataset.min ? Math.min(need[j].full, Math.max(+h.dataset.min, title)) : need[j].most;
      return w ? { full: w, most: w, least: w, usual: w, up: 0, set: true } : { ...need[j], most: Math.max(need[j].most, h.__least), least: h.__least, up: +h.dataset.up || 0 };
    });
    let w = share(total, C), at = 0, to = 0;
    if (sum(C, (c) => c.full) > total) {                                  // 늘어놓은 글은 들어가는 데까지만 적으므로 칸이 다 차지 않는다. 그렇게 남는 것은 잘리는 칸에 준다
      w = share(total, C.map((c, j) => {
        const used = c.steps && c.steps.length ? Math.ceil(Math.max(c.title, ...c.steps.map((s) => s.find((x) => x <= w[j] + 0.5) || w[j]))) : Infinity;
        return { ...c, full: Math.min(c.full, used), most: Math.min(c.most, used), least: Math.min(c.least, used) };
      }));
    }
    w = w.map((x) => { const from = to; at += x; to = Math.round(at); return to - from; });
    // 쪽을 넘기거나 검사 중에 줄이 늘 때 칸이 조금씩 흔들리지 않게: 잘리는 것이 없고 차이가 작으면 그대로
    if (old && old.size === size && C.every((c, j) => (c.set ? old.w[j] === c.full : Math.abs(w[j] - old.w[j]) < 32 && (w[j] <= old.w[j] || c.full <= old.w[j])))) w = old.w;
    const top = Math.max(...C.map((c) => c.up)), slack = C.map((c) => c.up).lastIndexOf(top);               // 가장 중요한 칸은 나머지를 모두 갖는다 (스크롤 막대가 생겨도 넘치지 않게)
    if (grid) L.forEach((t) => { t.__own = true; t.style.setProperty("--gr", w.map((x, j) => (j === slack ? "minmax(0,1fr)" : `${x}px`)).join(" ")); });
    else heads.forEach((h) => on.forEach((i, j) => { h[i].__own = true; h[i].style.width = j === slack ? "" : `${w[j]}px`; }));
    P.map((e) => [e, e.clientWidth]).forEach(([e, room]) => {
      const L = ways(e.__parts), long = inked(e), t = L.find((x) => long(x) <= room) || L[L.length - 1] || "";
      if (e.textContent !== t) e.textContent = t;
    });
    a.__fit = { size, set, text: text(), need, w };
  }
  function fitAll() {
    const sets = {};
    host.querySelectorAll("[data-fit]").forEach((t) => { if (t.tHead || t.querySelector(".gr")) (sets[t.dataset.fit] = sets[t.dataset.fit] || []).push(t); });
    Object.values(sets).forEach(fit);
  }

  let live = null, tree = null, host = null;
  function draw() {
    patch(host, build(tree.kids, live.renderVals(), "", false, []));
    fitAll();
    if (live.componentDidUpdate) live.componentDidUpdate();
  }
  // 화면 하나. setState 로 바꾼 것은 모아서 한 번에 그린다
  window.View = class {
    setState(x) {
      this.state = { ...this.state, ...(typeof x === "function" ? x(this.state) : x) };
      if (this.wait) return;
      this.wait = true;
      queueMicrotask(() => { this.wait = false; if (live === this) draw(); });
    }
  };
  window.mount = function (view) {
    host = document.getElementById("host");
    tree = tree || parse(document.getElementById("body").textContent);
    live = view;
    host.textContent = "";
    draw();
    small.addEventListener("change", () => live.setState({}));
    let soon = 0; addEventListener("resize", () => { cancelAnimationFrame(soon); soon = requestAnimationFrame(fitAll); });
    if (live.componentDidMount) live.componentDidMount();
    // 초점이 화면 밖(body)에 있을 때 누른 글쇠도 받는다. 화면 안에서 누른 것은 화면이 스스로 받는다.
    // 그 글쇠로 창이 닫히면 누른 자리가 이미 없어졌으므로, 지금 어디에 있는지가 아니라 지나온 길을 본다
    document.addEventListener("keydown", (e) => { if (!e.composedPath().includes(host)) live.onKey(e); });
    return view;
  };
})();
