/*
 * token と URL の置き場。
 *
 * 拡張機能の Origin をここに表示するのは、それを serve 側の許可リストへ
 * 写してもらう必要があるため。ID は開発版と署名版で変わるので、
 * 決め打ちで書いておくことができない。
 */

"use strict";

const api = globalThis.browser ?? globalThis.chrome;

const DEFAULTS = {
  url: "http://127.0.0.1:8765",
  token: "",
  length: "short",
  panelWidth: 420,
  panelHeight: 420,
  panelFontSize: 14,
  panelTheme: "auto",
};

//: 数の設定。名前 → [最小, 最大]
const NUMBERS = {
  panelWidth: [220, 2000],
  panelHeight: [120, 2000],
  panelFontSize: [10, 32],
};

const urlField = document.getElementById("url");
const tokenField = document.getElementById("token");
const lengthField = document.getElementById("length");
const themeField = document.getElementById("theme");
const status = document.getElementById("status");

document.getElementById("origin").textContent = location.origin;

function load() {
  return api.storage.local.get(DEFAULTS).then((stored) => {
    urlField.value = stored.url;
    tokenField.value = stored.token;
    lengthField.value = stored.length;
    themeField.value = stored.panelTheme;
    for (const name of Object.keys(NUMBERS)) {
      document.getElementById(name).value = stored[name];
    }
  }).then(refreshPermissionRow);
}

load();

// 宛先を書き換えたら、その宛先への許可を持っているか見直す
urlField.addEventListener("change", refreshPermissionRow);

// 枠のつまみで大きさを変えると background が保存する。開いたままの設定画面にも反映する
api.storage.onChanged.addListener((changes, area) => {
  if (area !== "local") return;
  for (const name of Object.keys(NUMBERS)) {
    if (changes[name]) document.getElementById(name).value = changes[name].newValue;
  }
});

function say(message, ok) {
  status.textContent = message;
  status.className = "status " + (ok ? "ok" : "ng");
}

/*
 * 接続先への許可。
 *
 * Chrome は manifest の host_permissions を導入時に与えるが、
 * **Firefox MV3 では既定で与えない。** 利用者が明示的に許可するまで、
 * 127.0.0.1 への fetch は全部失敗する。設定画面から求められるようにしておく。
 */

function originPattern(raw) {
  try {
    const parsed = new URL(raw);
    return `${parsed.protocol}//${parsed.host}/*`;
  } catch (error) {
    return null;
  }
}

async function hasPermission(pattern) {
  if (!pattern || !api.permissions || !api.permissions.contains) return true;
  try {
    return await api.permissions.contains({ origins: [pattern] });
  } catch (error) {
    // 判定できない環境では、持っている前提で進む（実際の失敗はその場で出る）
    return true;
  }
}

async function refreshPermissionRow() {
  const row = document.getElementById("permissionRow");
  const pattern = originPattern(urlField.value.trim());
  row.hidden = await hasPermission(pattern);
}

document.getElementById("grant").addEventListener("click", async () => {
  const status = document.getElementById("grantStatus");
  const pattern = originPattern(urlField.value.trim());
  if (!pattern) {
    status.textContent = "URL の形になっていません";
    status.className = "status ng";
    return;
  }
  try {
    // 押した流れの中で呼ぶ必要がある。ここ以外から求めても断られる
    const granted = await api.permissions.request({ origins: [pattern] });
    if (granted) {
      status.textContent = "許可されました";
      status.className = "status ok";
      await refreshPermissionRow();
    } else {
      status.textContent = "許可されませんでした";
      status.className = "status ng";
    }
  } catch (error) {
    status.textContent =
      "許可を求められませんでした。about:addons の「権限」からも与えられます。";
    status.className = "status ng";
  }
});

function loopbackOnly(raw) {
  let parsed;
  try {
    parsed = new URL(raw);
  } catch (error) {
    return "URL の形になっていません";
  }
  if (parsed.protocol !== "http:") return "http:// で指定してください";
  if (parsed.hostname !== "127.0.0.1") {
    // ここを緩めない。外へ本文を送る設定を作れないようにしておく
    return "127.0.0.1 以外は指定できません";
  }
  return "";
}

document.getElementById("save").addEventListener("click", async () => {
  const problem = loopbackOnly(urlField.value.trim());
  if (problem) {
    say(problem, false);
    return;
  }
  const values = {
    url: urlField.value.trim().replace(/\/+$/, ""),
    token: tokenField.value,
    length: lengthField.value,
    panelTheme: themeField.value,
  };

  for (const [name, [low, high]] of Object.entries(NUMBERS)) {
    const value = Number(document.getElementById(name).value);
    if (!Number.isFinite(value) || value < low || value > high) {
      say(`${name} は ${low}〜${high} の数で指定してください`, false);
      return;
    }
    values[name] = Math.round(value);
  }

  await api.storage.local.set(values);
  say("保存しました", true);
});

document.getElementById("pair").addEventListener("click", async () => {
  const problem = loopbackOnly(urlField.value.trim());
  const pairStatus = document.getElementById("pairStatus");
  if (problem) {
    pairStatus.textContent = problem;
    pairStatus.className = "status ng";
    return;
  }
  pairStatus.textContent = "求めています…";
  pairStatus.className = "status";

  // 既に通っているなら、やり直す必要は無い。
  // 押しても断られる（窓が閉じている）ので、それを失敗と読ませない
  if (tokenField.value) {
    try {
      const already = await fetch(
        urlField.value.trim().replace(/\/+$/, "") + "/health",
        { headers: { authorization: `Bearer ${tokenField.value}` } }
      );
      if (already.ok) {
        pairStatus.textContent = "既に繋がっています。ペアリングし直す必要はありません。";
        pairStatus.className = "status ok";
        return;
      }
    } catch (ignored) { /* 繋がらないなら、下の手順で診断する */ }
  }

  try {
    // token は付けない。これが受け取りに行く相手だから
    const response = await fetch(urlField.value.trim().replace(/\/+$/, "") + "/pair", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: "{}",
    });
    const payload = await response.json().catch(() => null);
    if (!response.ok) {
      const detail = payload && payload.error ? payload.error : {};
      pairStatus.textContent = [detail.message, detail.hint].filter(Boolean).join(" / ")
        || `HTTP ${response.status}`;
      pairStatus.className = "status ng";
      return;
    }
    await api.storage.local.set({ token: payload.token });
    tokenField.value = payload.token;
    pairStatus.textContent = "つながりました。token を受け取って保存しました。";
    pairStatus.className = "status ok";
  } catch (error) {
    // fetch が投げる理由は「落ちている」だけではない。
    // プリフライトを断られたときも、接続が壊れたときも同じ例外になる。
    // /health を叩いて切り分ける（こちらはペアリングの窓と無関係に応答する）
    pairStatus.className = "status ng";
    pairStatus.textContent = await diagnose(urlField.value.trim().replace(/\/+$/, ""));
  }
});

/** ペアリングが例外で落ちたとき、何が起きているのかを言い当てる */
async function diagnose(base) {
  // Firefox では、許可が無いと接続そのものが起きない。まずそこを見る
  if (!(await hasPermission(originPattern(base)))) {
    return "この宛先へ接続する許可がありません。上の「接続を許可する」を押してください。";
  }

  let response;
  try {
    response = await fetch(base + "/health", { headers: { authorization: "Bearer probe" } });
  } catch (error) {
    return "ctrans serve に繋がりません。画面でサービスが動作中か確認してください。";
  }
  // 応答が返るなら、繋がってはいる。断られたのはペアリングのほう
  if (response.status === 401 || response.ok) {
    return "サービスには繋がっています。ctrans の画面で「拡張機能を追加」を"
      + "押してから、60 秒以内にもう一度ここを押してください。";
  }
  if (response.status === 403) {
    return "この拡張機能の Origin がまだ許可されていません。"
      + "ctrans の画面で「拡張機能を追加」を押してから、もう一度ここを押してください。";
  }
  return `サービスは応答しましたが、ペアリングに失敗しました（HTTP ${response.status}）。`;
}

document.getElementById("test").addEventListener("click", async () => {
  const problem = loopbackOnly(urlField.value.trim());
  if (problem) {
    say(problem, false);
    return;
  }
  say("試しています…", true);
  try {
    const response = await fetch(urlField.value.trim().replace(/\/+$/, "") + "/health", {
      headers: { authorization: `Bearer ${tokenField.value}` },
    });
    const payload = await response.json().catch(() => null);
    if (response.status === 401) return say("token が違います", false);
    if (response.status === 403) {
      return say(`Origin が許可されていません。${location.origin} を登録してください`, false);
    }
    if (!response.ok) {
      const detail = payload && payload.error ? payload.error : {};
      return say([detail.message, detail.hint].filter(Boolean).join(" / ")
        || `HTTP ${response.status}`, false);
    }
    if (!payload.model_loaded) {
      return say(`繋がりました。ただし ${payload.problem || "モデルが使えません"}`, false);
    }
    // model が "auto" のときは、実際に使われる名前を出す。
    // 「自動」の訳し先は ctrans 側の設定なので、それも見せる
    const languages = { ja: "日本語", en: "英語", zh: "中国語（簡体）",
                        "zh-Hant": "中国語（繁体）", ko: "韓国語",
                        ru: "ロシア語", es: "スペイン語" };
    const target = languages[payload.target_language] || payload.target_language;
    say(`繋がりました。使うモデル: ${payload.resolved_model}`
        + `／「自動」は ${target} へ訳します（ctrans の画面で変えられます）`, true);
  } catch (error) {
    say("繋がりません。ctrans serve が動いているか確認してください", false);
  }
});
