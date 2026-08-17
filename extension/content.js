/*
 * ページの中で動く側。二つの仕事しかしない。
 *
 *   1. 見えている本文だけを取り出す
 *   2. 返ってきた文字列を textContent で描く
 *
 * ここは推論サーバーの在処を知らない。fetch もしない。
 * ページと同じ世界で動くので、ここから 127.0.0.1 を叩くと、
 * 同じことがページ側のスクリプトにもできると教えることになる。
 * 通信は service worker が行う。
 *
 * ## なぜ抽出をここでやるのか
 *
 * preprocess.py は HTML 文字列しか見られないので、
 * 外部 CSS クラス由来の非表示と、背景と同色の文字を落とせない。
 * 算出スタイルを持っているのはブラウザだけで、それがここである。
 *
 *   <p class="sr-only">…</p>        ← Python には落とせない。ここでは落とせる
 *   <p style="color:#fff">…</p>     ← 背景を見て初めて判定できる
 *
 * 取り出した結果は html:false で送る。Python 側は不可視文字の正規化と
 * 長さの上限を引き続き受け持つ — 二重ではなく、分担である。
 */

(() => {
  "use strict";

  // executeScript は呼ばれるたびにこのファイルを流し込む。
  //
  // 単なる真偽値で見張っていると、拡張機能を入れ直しても
  // 開いたままのページには古い版が残り続ける。設定を足したのに効かない、
  // という形で現れる（実際に配色と寸法がそうなった）。
  // 版で見張り、違えば古い枠を片付けてから入り直す。
  // 中身を変えたらこの文字列も変えること。
  const VERSION = "2";

  if (window.__ctransVersion === VERSION) return;

  // 古い版が残した枠を片付ける。__ctransHost を置いていなかった頃の版も
  // 掴めるよう、目印の z-index でも拾う
  try {
    if (window.__ctransHost) window.__ctransHost.remove();
    document.querySelectorAll('div[style*="2147483647"]').forEach((node) => {
      if (node.shadowRoot === null) node.remove();   // closed shadow = うちの枠
    });
  } catch (ignored) { /* すでに無い */ }
  window.__ctransHost = null;
  window.__ctransVersion = VERSION;

  const api = globalThis.browser ?? globalThis.chrome;

  // 中身が本文でない要素。まるごと飛ばす
  const SKIP_TAGS = new Set([
    "SCRIPT", "STYLE", "NOSCRIPT", "IFRAME", "FRAME", "TEMPLATE", "SVG", "MATH",
    "CANVAS", "OBJECT", "EMBED", "HEAD", "TITLE", "META", "LINK", "BASE",
    "FORM", "BUTTON", "SELECT", "OPTION", "TEXTAREA", "AUDIO", "VIDEO",
  ]);

  // 改行を入れる display。段落の切れ目を保つため
  const BLOCKISH = /^(block|flow-root|list-item|table|table-row|table-cell|flex|grid)$/;

  // ---------------------------------------------------------------- 色

  function parseColor(value) {
    const match = /^rgba?\(([^)]+)\)/.exec(value || "");
    if (!match) return null;
    const parts = match[1].split(/[\s,/]+/).filter(Boolean).map(Number);
    if (parts.length < 3 || parts.some(Number.isNaN)) return null;
    return {
      r: parts[0], g: parts[1], b: parts[2],
      a: parts.length > 3 ? parts[3] : 1,
    };
  }

  /** 実際に見えている背景色。透明なら祖先へ遡る */
  function effectiveBackground(element) {
    let node = element;
    while (node) {
      const color = parseColor(getComputedStyle(node).backgroundColor);
      if (color && color.a > 0.05) return color;
      node = node.parentElement;
    }
    return { r: 255, g: 255, b: 255, a: 1 };   // 何も指定が無ければ白と見なす
  }

  /** 背景と同色の文字。Python 側には決してできない判定 */
  function blendsIntoBackground(element, style) {
    const foreground = parseColor(style.color);
    if (!foreground) return false;
    if (foreground.a < 0.05) return true;                  // color: transparent
    const background = effectiveBackground(element);
    const distance =
      Math.abs(foreground.r - background.r) +
      Math.abs(foreground.g - background.g) +
      Math.abs(foreground.b - background.b);
    return distance <= 12;
  }

  // ---------------------------------------------------------------- 可視性

  function isHidden(element) {
    if (element.hasAttribute("hidden")) return true;
    if (element.getAttribute("aria-hidden") === "true") return true;

    const style = getComputedStyle(element);
    if (style.display === "none") return true;
    if (style.visibility === "hidden" || style.visibility === "collapse") return true;
    if (parseFloat(style.opacity) === 0) return true;
    if (parseFloat(style.fontSize) === 0) return true;
    if (style.clipPath === "inset(100%)") return true;
    if (/^matrix\(0,\s*0,\s*0,\s*0/.test(style.transform)) return true;
    if (blendsIntoBackground(element, style)) return true;

    const box = element.getBoundingClientRect();
    if (box.width === 0 && box.height === 0) return true;

    // 画面の外へ追い出されているもの。sr-only の常套手段
    const left = box.left + window.scrollX;
    const top = box.top + window.scrollY;
    if (left + box.width < -100 || top + box.height < -100) return true;

    return false;
  }

  /** 祖先まで遡って可視性を見る。同じ要素を何度も測らないよう覚えておく */
  function hiddenChain(element, memo) {
    const seen = [];
    let node = element;
    while (node && node !== document.documentElement) {
      if (memo.has(node)) {
        const answer = memo.get(node);
        for (const each of seen) memo.set(each, answer);
        return answer;
      }
      if (SKIP_TAGS.has(node.tagName) || isHidden(node)) {
        for (const each of seen) memo.set(each, true);
        memo.set(node, true);
        return true;
      }
      seen.push(node);
      node = node.parentElement;
    }
    for (const each of seen) memo.set(each, false);
    return false;
  }

  function nearestBlock(element) {
    let node = element;
    while (node && node !== document.documentElement) {
      if (BLOCKISH.test(getComputedStyle(node).display)) return node;
      node = node.parentElement;
    }
    return document.body;
  }

  // ---------------------------------------------------------------- 抽出

  function extract(scope) {
    const selection = window.getSelection();
    if (scope === "selection") {
      const text = selection ? selection.toString() : "";
      if (!text.trim()) throw new Error("選択範囲がありません");
      return text;
    }

    const root = document.body || document.documentElement;
    const memo = new Map();
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
      acceptNode(node) {
        if (!node.nodeValue || !node.nodeValue.trim()) return NodeFilter.FILTER_REJECT;
        const parent = node.parentElement;
        if (!parent) return NodeFilter.FILTER_REJECT;
        if (hiddenChain(parent, memo)) return NodeFilter.FILTER_REJECT;
        return NodeFilter.FILTER_ACCEPT;
      },
    });

    const parts = [];
    let previousBlock = null;
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      const block = nearestBlock(node.parentElement);
      if (previousBlock && block !== previousBlock) parts.push("\n");
      previousBlock = block;
      parts.push(node.nodeValue.replace(/\s+/g, " "));
    }
    const text = parts.join("").replace(/\n{3,}/g, "\n\n").trim();
    if (!text) throw new Error("本文が見つかりませんでした");
    return text;
  }

  // ---------------------------------------------------------------- 表示

  const VIEW_DEFAULTS = { width: 420, height: 420, fontSize: 14, theme: "auto" };

  let panel = null;

  /** "auto" のときは OS / ブラウザの設定に従う */
  function resolveTheme(choice) {
    if (choice === "light" || choice === "dark") return choice;
    return window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches
      ? "dark" : "light";
  }

  const STYLE = `
    .box {
      --bg: #ffffff; --fg: #111111; --muted: #666666;
      --line: #e4e4e4; --chip: #eeeeee; --shadow: rgba(0,0,0,.22);
      font-family: system-ui, sans-serif; line-height: 1.7;
      color: var(--fg); background: var(--bg);
      border: 1px solid var(--line); border-radius: 8px;
      box-shadow: 0 6px 24px var(--shadow);
      display: flex; flex-direction: column; height: 100%; overflow: hidden;
      position: relative;   /* つまみの位置決め */
    }
    .box[data-theme="light"] {
      --bg: #ffffff; --fg: #111111; --muted: #666666;
      --line: #e4e4e4; --chip: #eeeeee; --shadow: rgba(0,0,0,.22);
    }
    .box[data-theme="dark"] {
      --bg: #1f1f1f; --fg: #e9e9e9; --muted: #a2a2a2;
      --line: #3a3a3a; --chip: #333333; --shadow: rgba(0,0,0,.5);
    }
    /* つまみ。ブラウザ標準の resize は、子要素の背景に覆われて見えないので自前で描く */
    .grip { position: absolute; right: 1px; bottom: 1px; width: 16px; height: 16px;
            cursor: nwse-resize; opacity: .55; }
    .grip::before, .grip::after {
      content: ""; position: absolute; right: 2px; background: var(--muted);
      transform: rotate(-45deg); transform-origin: 100% 100%; }
    .grip::before { bottom: 3px; width: 12px; height: 2px; }
    .grip::after  { bottom: 8px; width: 6px;  height: 2px; }
    .grip:hover { opacity: .9; }
    .bar { display: flex; align-items: center; gap: 8px; padding: 8px 12px;
           border-bottom: 1px solid var(--line); font-size: 12px; color: var(--muted);
           cursor: move; user-select: none; flex: none; }
    .bar strong { color: var(--fg); font-size: 13px; }
    .spacer { flex: 1 }
    .close { cursor: pointer; border: 0; background: var(--chip); color: var(--fg);
             border-radius: 4px; padding: 3px 9px; font: inherit; font-size: 12px; }
    .body { padding: 12px; overflow: auto; white-space: pre-wrap;
            word-break: break-word; flex: 1 1 auto; }
    .note { padding: 0 12px 10px; font-size: 11px; color: var(--muted); flex: none; }
  `;

  function ensurePanel(view) {
    if (panel && panel.host.isConnected) {
      applyView(panel, view);
      return panel;
    }

    // id も class も付けない。ページ側から見つけにくくしておく
    const host = document.createElement("div");
    // ブラウザ標準の resize:both は使わない。つまみは要素の装飾として描かれるため、
    // 中に不透明な背景の子を敷くと覆われて見えなくなる。自前で描く
    host.style.cssText = [
      "all: initial", "position: fixed", "top: 16px", "right: 16px",
      "z-index: 2147483647", "overflow: hidden",
    ].join(";");
    // closed にして、ページのスクリプトから中身へ手が届かないようにする
    const shadow = host.attachShadow({ mode: "closed" });

    const style = document.createElement("style");
    style.textContent = STYLE;

    const box = document.createElement("div");
    box.className = "box";

    const bar = document.createElement("div");
    bar.className = "bar";
    const title = document.createElement("strong");
    const meta = document.createElement("span");
    const spacer = document.createElement("span");
    spacer.className = "spacer";
    const close = document.createElement("button");
    close.className = "close";
    close.textContent = "閉じる";
    close.addEventListener("click", () => host.remove());
    bar.append(title, meta, spacer, close);

    const body = document.createElement("div");
    body.className = "body";
    const note = document.createElement("div");
    note.className = "note";

    const grip = document.createElement("div");
    grip.className = "grip";
    grip.title = "つまんで大きさを変える";

    box.append(bar, body, note, grip);
    shadow.append(style, box);
    document.documentElement.appendChild(host);

    // 次の版が入ってきたときに片付けられるよう、窓に置いておく
    window.__ctransHost = host;
    panel = { host, box, bar, title, meta, body, note, grip };
    applyView(panel, view);
    enableDrag(panel);
    enableResize(panel);
    return panel;
  }

  function applyView(view0, view) {
    const settings = { ...VIEW_DEFAULTS, ...(view || {}) };
    view0.host.style.width = `${settings.width}px`;
    view0.host.style.height = `${settings.height}px`;
    view0.box.style.fontSize = `${settings.fontSize}px`;
    view0.box.dataset.theme = resolveTheme(settings.theme);
  }

  /** 見出しをつかんで動かせるようにする。位置は覚えない（次に開けば右上へ戻る） */
  function enableDrag(view) {
    let start = null;
    view.bar.addEventListener("mousedown", (event) => {
      if (event.target === view.bar || event.target === view.title
          || event.target === view.meta || event.target === view.spacer) {
        const box = view.host.getBoundingClientRect();
        start = { x: event.clientX, y: event.clientY, left: box.left, top: box.top };
        event.preventDefault();
      }
    });
    window.addEventListener("mousemove", (event) => {
      if (!start) return;
      view.host.style.left = `${start.left + event.clientX - start.x}px`;
      view.host.style.top = `${start.top + event.clientY - start.y}px`;
      view.host.style.right = "auto";
    });
    window.addEventListener("mouseup", () => { start = null; });
  }

  const MIN_WIDTH = 220;
  const MIN_HEIGHT = 120;

  /** 変えた寸法を覚える。storage を触るのは background だけ */
  function remember(view) {
    if (!api || !api.runtime || !api.runtime.sendMessage) return;
    try {
      api.runtime.sendMessage({
        type: "panelResized",
        width: Math.round(view.host.offsetWidth),
        height: Math.round(view.host.offsetHeight),
      });
    } catch (ignored) { /* 拡張の外で読まれた場合 */ }
  }

  /** 右下のつまみで大きさを変える。標準の resize は覆われて見えないので自前で持つ */
  function enableResize(view) {
    let start = null;

    view.grip.addEventListener("mousedown", (event) => {
      start = {
        x: event.clientX, y: event.clientY,
        width: view.host.offsetWidth, height: view.host.offsetHeight,
      };
      event.preventDefault();
      event.stopPropagation();
    });

    window.addEventListener("mousemove", (event) => {
      if (!start) return;
      const width = Math.max(MIN_WIDTH,
        Math.min(start.width + event.clientX - start.x, window.innerWidth - 20));
      const height = Math.max(MIN_HEIGHT,
        Math.min(start.height + event.clientY - start.y, window.innerHeight - 20));
      view.host.style.width = `${width}px`;
      view.host.style.height = `${height}px`;
    });

    window.addEventListener("mouseup", () => {
      if (!start) return;
      start = null;
      remember(view);
    });
  }

  function show(state) {
    const view = ensurePanel(state.view);
    view.title.textContent = state.title || "ctrans";
    view.meta.textContent = state.meta || "";
    view.note.textContent = state.note || "";
    // ここが要。LLM の出力もまた信頼できない (CLAUDE.md 第4節)。
    // innerHTML を使わない。この一行が使われ方の全部である
    view.body.textContent = state.text || "";
  }

  // ---------------------------------------------------------------- 窓口

  // 素のページからも呼べるようにしておく。拡張機能を組み込まずに
  // 抽出だけを確かめられる（extension/test/hidden.html を参照）
  window.__ctrans = { extract, show };

  if (!api || !api.runtime || !api.runtime.onMessage) return;   // 拡張の外で読まれた

  api.runtime.onMessage.addListener((message, sender, sendResponse) => {
    try {
      if (message.type === "extract") {
        sendResponse({ ok: true, text: extract(message.scope) });
      } else if (message.type === "show") {
        show(message);
        sendResponse({ ok: true });
      } else {
        sendResponse({ ok: false, error: "知らない指示です" });
      }
    } catch (error) {
      sendResponse({ ok: false, error: String(error.message || error) });
    }
    return true;
  });
})();
