/*
 * 押しボタンだけ。判断も通信もここではしない。
 * 実際の仕事は service worker が行う — popup は閉じると死ぬので、
 * 生成の完了を待つ役には向かない。
 */

"use strict";

const api = globalThis.browser ?? globalThis.chrome;
const status = document.getElementById("status");

async function start(task, scope) {
  status.textContent = "";
  const to = document.getElementById("to").value;
  await api.storage.local.set({ to });

  try {
    const result = await api.runtime.sendMessage({ type: "run", task, scope });
    if (result && !result.ok) {
      status.textContent = result.error;
      return;
    }
    window.close();       // 結果はページ側の枠に出る
  } catch (error) {
    // popup が先に閉じた場合など。仕事自体は service worker で続いている
    status.textContent = String(error.message || error);
  }
}

document.getElementById("translate-page")
  .addEventListener("click", () => start("translate", "page"));
document.getElementById("translate-selection")
  .addEventListener("click", () => start("translate", "selection"));
document.getElementById("summarize-page")
  .addEventListener("click", () => start("summarize", "page"));

document.getElementById("options").addEventListener("click", (event) => {
  event.preventDefault();
  api.runtime.openOptionsPage();
});

api.storage.local.get({ to: "auto" }).then((stored) => {
  document.getElementById("to").value = stored.to;
});
