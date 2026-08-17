/*
 * ページからは触れない場所。token を持ち、ctrans serve と話すのはここだけ。
 *
 * 仕事の順序:
 *   1. popup から「翻訳して」と言われる
 *   2. 対象のタブに content.js を流し込む
 *   3. content.js に本文を取り出させる（ページの算出スタイルを見て、隠れたものを落とす）
 *   4. ctrans serve へ送る
 *   5. 返ってきた文字列を content.js に textContent で描かせる
 *
 * 本文をここで加工しない。前処理は二箇所に持たない —
 * 片方だけ直される日が必ず来るので、判断は Python 側に寄せてある。
 */

"use strict";

const api = globalThis.browser ?? globalThis.chrome;

const DEFAULTS = {
  url: "http://127.0.0.1:8765",
  token: "",
  to: "auto",
  length: "short",
  // 枠の見た目。content.js には storage を触らせず、show のたびに渡す
  panelWidth: 420,
  panelHeight: 420,
  panelFontSize: 14,
  panelTheme: "auto",
};

async function settings() {
  const stored = await api.storage.local.get(DEFAULTS);
  return { ...DEFAULTS, ...stored };
}

function viewOf(config) {
  return {
    width: config.panelWidth,
    height: config.panelHeight,
    fontSize: config.panelFontSize,
    theme: config.panelTheme,
  };
}

/** ctrans serve へ一往復。失敗は人が読める一文にして返す */
async function ask(config, task, text) {
  const path = task === "summarize" ? "/summarize" : "/translate";
  const body = task === "summarize"
    ? { text, html: false, lang: config.to, length: config.length }
    : { text, html: false, to: config.to };

  let response;
  try {
    response = await fetch(config.url.replace(/\/+$/, "") + path, {
      method: "POST",
      headers: {
        "content-type": "application/json",
        "authorization": `Bearer ${config.token}`,
      },
      body: JSON.stringify(body),
    });
  } catch (error) {
    // Firefox では、宛先への許可が無いと接続そのものが起きない。
    // service worker からは許可を求められない（押した流れの中でしか通らない）ので、
    // 設定画面へ誘導する
    throw new Error(
      `ctrans serve に繋がりません (${config.url})。`
      + "ctrans の画面でサービスが動作中か確認してください。"
      + "Firefox の場合は、この拡張機能の設定を開いて「接続を許可する」も確認してください。"
    );
  }

  let payload = null;
  try {
    payload = await response.json();
  } catch (error) {
    throw new Error(`応答を読めませんでした (HTTP ${response.status})`);
  }

  if (!response.ok) {
    const detail = payload && payload.error ? payload.error : {};
    if (response.status === 401 || response.status === 403) {
      throw new Error(
        (detail.message || "断られました") +
        "。拡張機能の設定で token を確認し、serve 側の --allow-origin に " +
        `${location.origin} を登録してください。`
      );
    }
    throw new Error([detail.message, detail.hint].filter(Boolean).join(" / ")
      || `HTTP ${response.status}`);
  }
  return payload;
}

async function inject(tabId) {
  await api.scripting.executeScript({ target: { tabId }, files: ["content.js"] });
}

function talk(tabId, message) {
  return api.tabs.sendMessage(tabId, message);
}

async function run(request) {
  const config = await settings();
  if (!config.token) {
    throw new Error(
      "token が未設定です。ctrans の画面で「拡張機能を追加」を押してから、"
      + "この拡張機能の設定で「ペアリング」を押してください。"
    );
  }

  // 右クリックから来たときは対象のタブが分かっている
  let tab = request.tab;
  if (!tab || tab.id === undefined) {
    [tab] = await api.tabs.query({ active: true, currentWindow: true });
  }
  if (!tab || tab.id === undefined) throw new Error("対象のタブが見つかりません");

  await inject(tab.id);

  const extracted = await talk(tab.id, { type: "extract", scope: request.scope });
  if (!extracted || !extracted.ok) {
    throw new Error(extracted ? extracted.error : "本文を取り出せませんでした");
  }

  await talk(tab.id, {
    type: "show",
    title: request.task === "summarize" ? "要約中…" : "翻訳中…",
    meta: `${extracted.text.length} 文字`,
    text: "",
    note: "ローカルモデルの応答を待っています。",
    view: viewOf(config),
  });

  const result = await ask(config, request.task, extracted.text);

  const notes = [];
  if (result.truncated) notes.push("入力が上限を超えたため切り詰めました");
  if (result.empty) notes.push("前処理の結果、送る本文がありませんでした");
  if (result.substituted) {
    notes.push(`要求は ${result.requested_model} でしたが ${result.model} が答えました`);
  }
  if (result.model) notes.push(`${result.model} / ${result.elapsed_ms} ms`);

  await talk(tab.id, {
    type: "show",
    title: request.task === "summarize" ? "要約" : "翻訳",
    meta: result.language ? `→ ${result.language}` : "",
    text: result.text,
    note: notes.join(" · "),
    view: viewOf(config),
  });

  return { ok: true };
}

// --------------------------------------------------------------------------
// 右クリックから
// --------------------------------------------------------------------------

const MENUS = [
  { id: "ctrans-translate-selection", title: "ctrans で選択範囲を翻訳",
    contexts: ["selection"], task: "translate", scope: "selection" },
  { id: "ctrans-translate-page", title: "ctrans でページ全体を翻訳",
    contexts: ["page"], task: "translate", scope: "page" },
  { id: "ctrans-summarize-page", title: "ctrans でページを要約",
    contexts: ["page"], task: "summarize", scope: "page" },
];

/*
 * Chrome はコールバック、Firefox は Promise を返す。
 * Firefox にコールバックを渡すと呼ばれないまま終わり、
 * メニューが一つも作られない。両方を受け止める。
 */
function removeAllMenus() {
  return new Promise((resolve) => {
    try {
      const maybe = api.contextMenus.removeAll(() => resolve());
      if (maybe && typeof maybe.then === "function") maybe.then(resolve, resolve);
    } catch (error) {
      resolve();
    }
  });
}

async function buildMenus() {
  // 作り直す前に消す。再読み込みのたびに増えていくのを防ぐ
  await removeAllMenus();
  for (const menu of MENUS) {
    try {
      api.contextMenus.create({
        id: menu.id, title: menu.title, contexts: menu.contexts,
      });
    } catch (error) {
      // 既にあるなら、それでよい
    }
  }
}

api.runtime.onInstalled.addListener(buildMenus);
// service worker（Firefox では event page）が寝て起きたあとにも要る
api.runtime.onStartup.addListener(buildMenus);

api.contextMenus.onClicked.addListener((info, tab) => {
  const menu = MENUS.find((each) => each.id === info.menuItemId);
  if (!menu) return;
  // 右クリックで押されたこと自体が activeTab の付与になる
  run({ task: menu.task, scope: menu.scope, tab }).catch(async (error) => {
    try {
      await talk(tab.id, {
        type: "show", title: "ctrans",
        text: String(error.message || error), note: "失敗しました",
        view: viewOf(await settings()),
      });
    } catch (ignored) { /* タブが閉じた等 */ }
  });
});

// --------------------------------------------------------------------------

api.runtime.onMessage.addListener((message, sender, sendResponse) => {
  // つまみで変えた寸法を覚える。storage を触るのはこちらだけ
  if (message && message.type === "panelResized") {
    api.storage.local.set({
      panelWidth: message.width,
      panelHeight: message.height,
    });
    sendResponse({ ok: true });
    return true;
  }

  if (!message || message.type !== "run") return false;
  // popup が閉じても走り切る。sendResponse は届かないことがある
  run(message)
    .then((value) => sendResponse(value))
    .catch(async (error) => {
      const text = String(error.message || error);
      try {
        const [tab] = await api.tabs.query({ active: true, currentWindow: true });
        if (tab && tab.id !== undefined) {
          await talk(tab.id, {
            type: "show", title: "ctrans", text, note: "失敗しました",
            view: viewOf(await settings()),
          });
        }
      } catch (ignored) { /* タブが閉じた等。握りつぶす */ }
      sendResponse({ ok: false, error: text });
    });
  return true;   // 非同期で返す
});
