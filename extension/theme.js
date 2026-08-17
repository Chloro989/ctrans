/*
 * 拡張機能の画面（popup と設定）に配色を適用する。
 *
 * 結果を出す枠だけを設定どおりにして、設定画面そのものは OS 任せ、
 * というのは通らない。「明るい」を選んだのに目の前が暗いままなら、
 * 設定が効いていないと読むのが当たり前である。同じ設定で揃える。
 *
 * 色そのものは各ページの CSS 変数で持ち、ここは data-theme を差すだけ。
 */

"use strict";

{
  const api = globalThis.browser ?? globalThis.chrome;
  const media = matchMedia("(prefers-color-scheme: dark)");

  const resolve = (choice) =>
    (choice === "light" || choice === "dark")
      ? choice
      : (media.matches ? "dark" : "light");

  function apply(choice) {
    const resolved = resolve(choice);
    document.documentElement.dataset.theme = resolved;
    // 入力欄やドロップダウンの見た目も揃える
    document.documentElement.style.colorScheme = resolved;
  }

  // 素のページで開いたときにも壊れないようにしておく（見た目を確かめるため）
  if (!api || !api.storage) {
    apply("auto");
  } else {
    api.storage.local.get({ panelTheme: "auto" }).then((stored) => apply(stored.panelTheme));

    // 設定画面で選び直した瞬間に反映する
    api.storage.onChanged.addListener((changes, area) => {
      if (area === "local" && changes.panelTheme) apply(changes.panelTheme.newValue);
    });

    // 「自動」のときは OS の切り替えにも追随する
    media.addEventListener("change", () => {
      api.storage.local.get({ panelTheme: "auto" }).then((stored) => {
        if (stored.panelTheme === "auto") apply("auto");
      });
    });
  }

  // 確かめる用。拡張機能の外からでも配色を切り替えられる
  window.__ctransApplyTheme = apply;
}
