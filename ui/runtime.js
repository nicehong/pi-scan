/* 화면을 그리는 작은 실행기 (0.6.0, D-259). 밖에서 받아 오는 구성요소 없이 이 파일 하나로 그린다.
   index.html 의 틀(<script type="text/x-template" id="body">)을 읽어 화면 자료(renderVals)와 맞추고, 바뀐 곳만 고친다 —
   글자를 적던 칸, 스크롤 자리, 초점이 그대로 남는다. 자료는 글자로만 넣으므로(HTML 로 읽지 않음) 파일에서 온 값이 화면을 바꿀 수 없다.

   틀에서 쓰는 표시:
     {{길.이름}}                     자료를 그 자리에 넣는다. 계산은 하지 않는다
     <sc-if value="{{x}}">           x 가 있을 때만
     <sc-for list="{{목록}}" as="r">  목록만큼 되풀이. 항목에 key 가 있으면 그것으로, 없으면 차례로 같은 줄인지 알아본다
     onClick="{{함수}}" · onChange    onChange 는 글자를 적는 칸에서는 적을 때마다
     ref="{{함수}}"                   만들어진 요소를 받아 둔다
   속성의 값이 없거나 false 이면 속성을 뺀다(aria-*·data-* 의 false 는 적는다). */
"use strict";
(function () {
  const SVG = "http://www.w3.org/2000/svg", VOID = new Set(["input", "br", "hr", "img"]);
  const NAME = /(?<![\w\\/])PI-Scan(?![\w\\/])/g;        // 프로그램 이름이 붙임표에서 줄이 바뀌지 않게 (경로 안의 것은 그대로 둔다)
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

  function attr(v, k, raw, ctx) {
    const m = raw.match(whole), x = m ? look(ctx, m[1]) : fill(raw, ctx);
    if (k === "ref") v.ref = x;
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
      [...el.attributes].forEach((a) => { if (!(a.name in v.at) && a.name !== "disabled") el.removeAttribute(a.name); });
      Object.entries(v.at).forEach(([k, x]) => { if (el.getAttribute(k) !== x) el.setAttribute(k, x); });
      const text = v.tag === "textarea" || (v.tag === "input" && !/checkbox|radio/.test(v.at.type || ""));
      Object.entries(v.on).forEach(([k, f]) => {
        const type = k === "change" ? (text ? "input" : "change") : k;
        if (!(type in el.__on)) el.addEventListener(type, (e) => el.__on[type] && el.__on[type](e));
        el.__on[type] = f;
      });
      patch(el, v.kids);
      if (v.ref) v.ref(el);
      Object.entries(v.prop).forEach(([k, x]) => { if (el[k] !== x) el[k] = x; });
    });
    old.forEach((x) => x.remove());
  }

  let live = null, tree = null, host = null;
  function draw() {
    patch(host, build(tree.kids, live.renderVals(), "", false, []));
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
    if (live.componentDidMount) live.componentDidMount();
    // 초점이 화면 밖(body)에 있을 때 누른 글쇠도 받는다. 화면 안에서 누른 것은 화면이 스스로 받는다.
    // 그 글쇠로 창이 닫히면 누른 자리가 이미 없어졌으므로, 지금 어디에 있는지가 아니라 지나온 길을 본다
    document.addEventListener("keydown", (e) => { if (!e.composedPath().includes(host)) live.onKey(e); });
    return view;
  };
})();
