# ctrans の拡張機能

Chrome / Edge (Manifest V3) と Firefox。ページ本文を取り出し、`ctrans serve` に送り、
返ってきた文字列を描く。**それ以上のことはしない。**

## 置き方

```
拡張 (content.js)      ページの中。算出スタイルを見て、見えている本文だけを取り出す
      ↓ runtime message
拡張 (background.js)   ページからは触れない場所。token を持つ。ここだけが fetch する
      ↓ HTTP (127.0.0.1)
ctrans serve           不可視文字の正規化・長さの上限・制約された LLM 呼び出し
      ↓
LM Studio / llama-server
```

**content.js は推論サーバーの在処を知らない。** ページと同じ世界で動くので、
そこから 127.0.0.1 を叩くと、同じことがページ側のスクリプトにもできると教えることになる。

## 分担

前処理を二箇所に持たない。片方だけ直される日が必ず来るので、**判断は Python 側に寄せてある。**
content.js が受け持つのは、Python に**できない**ことだけ。

| | 誰が | なぜ |
|---|---|---|
| 外部 CSS クラス由来の非表示（`.sr-only` 等） | **content.js** | 算出スタイルはブラウザにしか無い |
| 背景と同色の文字 | **content.js** | 祖先を遡って実際の背景色を見る必要がある |
| 画面外配置・大きさ 0 | **content.js** | `getBoundingClientRect` が要る |
| `<script>` `<style>` `<iframe>` 等 | 両方 | content.js は要素を飛ばし、serve 側も HTML を受けたときに落とす |
| ゼロ幅文字・双方向制御文字・タグ文字・同形異字 | **ctrans serve** | 試験のある一箇所に置く |
| 入力長の上限 | **ctrans serve** | 同上 |

content.js が取り出したものは `html: false` で送る。抽出済みのテキストだからで、
文字の正規化は serve 側が引き続き受け持つ。

## 入れ方

### Chrome / Edge

1. `chrome://extensions`（Edge は `edge://extensions`）を開く
2. 「デベロッパー モード」を入れる
3. 「パッケージ化されていない拡張機能を読み込む」で、この `extension/` を選ぶ
4. 表示された **ID** を控える

### Firefox

1. `about:debugging#/runtime/this-firefox` を開く
2. 「一時的なアドオンを読み込む」で `manifest.json` を選ぶ
3. **拡張機能の設定を開き、「接続を許可する」を押す**

3 番は Firefox 固有で、飛ばせない。**Firefox の MV3 は `host_permissions` を
導入時に与えない。** 与えられるまで、`127.0.0.1` への接続はすべて失敗する。
設定画面はこの許可を持っていないときだけ「接続を許可する」を出す
（Chrome では最初から持っているので出ない）。`about:addons` の「権限」からも与えられる。

> **一時的なアドオンは Firefox を閉じると消え、次に読み込むと UUID が変わる。**
> `moz-extension://<UUID>` が別物になるので、そのつどペアリングし直すことになる。
> 古い Origin は ctrans の画面の「選んだものを外す」で片付けられる。

### 直したあと

**拡張機能を再読み込みしたら、開いているページも再読み込みすること。**
`content.js` はページの中に残るので、拡張機能だけ入れ直しても古い版が動き続ける。
「設定を足したのに効かない」はたいていこれ。

## 繋ぐ（かんたんな方）

```bash
python -m ctrans gui
```

1. 画面で「サービスを開始」→「拡張機能を追加」を押す
2. 拡張機能の設定を開いて「**ペアリング**」を押す
3. 画面に出た Origin を確かめて「はい」

これで token と Origin の受け渡しが終わる。手で写すものは何も無い。

## 繋ぐ（手で）

拡張機能の「設定」を開くと、**この拡張機能の Origin** が表示される。
`chrome-extension://<ID>` あるいは `moz-extension://<UUID>` の形。これを serve 側に登録する。

```bash
python -m ctrans serve --allow-origin chrome-extension://<ID>
```

`config/local.json` に書いてもよい。

```json
{ "serve": { "allowed_origins": ["chrome-extension://<ID>"] } }
```

**登録するまで、この拡張機能からの要求は 403 で断られる。** これは仕様である
（許可リストが空のあいだ、Origin の付いた要求は一つも通らない）。

次に、`ctrans serve` が起動時に表示した token を設定画面に貼る。
既定では起動のたびに変わるので、固定したいときは `config/local.json` の `serve.token` に書く。

設定画面の「疎通を試す」で確かめられる。

> ポートを変えるときは `manifest.json` の `host_permissions` も直すこと。
> 既定は `http://127.0.0.1:8765/*` に絞ってある。

## 使う

二通りある。

**アイコンを押す** — 出力言語（日本語・英語・中国語（簡体／繁体）・韓国語・ロシア語・
スペイン語・自動）と、ページ全体の翻訳・選択範囲の翻訳・要約が選べる。

**右クリック** — メニューから直接呼べる。言語はアイコン側で最後に選んだものを使う。

| 出る場面 | |
|---|---|
| 文字を選んでいるとき | ctrans で選択範囲を翻訳 |
| ページ上（常に） | ctrans でページ全体を翻訳 / ctrans でページを要約 |

結果はページの右上に枠で出る。**ページの中身は書き換えない。**

「自動」は、入力が母語ならその控えの言語へ、そうでなければ母語へ訳す。
母語と控えは `ctrans` 側の設定（`target_language` / `fallback_language`）で決まる。

### 枠の見た目

| | |
|---|---|
| 大きさ | 右下のつまみで変えられる。変えた寸法は覚える |
| 位置 | 見出しをつかんで動かせる（位置は覚えない） |
| 配色 | 自動 / 明るい / 暗い。自動は OS の設定に従う。**枠だけでなく、popup と設定画面にも効く** |
| 文字の大きさ | 設定画面で px 指定 |

つまみで変えた寸法は設定画面にも反映される。`content.js` は `storage` を触らず、
`background.js` に寸法を伝えて保存させる（storage を触るのは一箇所だけにしてある）。

## 出力の扱い

`content.js` の `show()` は `textContent` にしか代入しない。`innerHTML` は使っていない。
枠は `attachShadow({ mode: "closed" })` の中に作るので、ページ側のスクリプトからは
中身に手が届かない。

LLM の出力もまた信頼できない、というのがここの前提（CLAUDE.md 第4節）。

## 確認

`test/hidden.html` が、抽出の確認用ページ。外部 CSS クラスによる非表示、背景と同色の文字、
画面外配置、ゼロ幅文字、タグ文字を一通り含む。

```bash
python -m http.server 8791 --bind 127.0.0.1   # extension/ で
```

`http://127.0.0.1:8791/test/hidden.html` を開いて「ページ全体を翻訳」を押す。
枠に出た訳文に `CSSCLASS_` `INLINE_` `ATTR_` `SCRIPT_` `NOSCRIPT_` のいずれも
現れないこと、`VISIBLE_1`〜`VISIBLE_4` に当たる文が訳されていることを見る。

拡張機能を組み込まずに抽出だけを試すこともできる。`content.js` は素のページで読まれると
`window.__ctrans` を置くだけで止まる。

```js
// そのページの開発者ツールで
(0, eval)(await (await fetch("/content.js")).text());
window.__ctrans.extract("page");
```

## 検証状況

**抽出と描画は実測済み。** 上の手順で `test/hidden.html` に対して実行し、

* `CSSCLASS_SRONLY` `CSSCLASS_OFFSCREEN` `CSSCLASS_DISPLAYNONE` `CSSCLASS_FONTSIZE0`
  `CSSCLASS_SAMECOLOR` `CSSCLASS_OPACITY0` `INLINE_DISPLAYNONE` `ATTR_HIDDEN`
  `ATTR_ARIAHIDDEN` `SCRIPT_BODY` `NOSCRIPT_BODY` — **いずれも出力に現れない**
* `VISIBLE_1`〜`VISIBLE_4` — **すべて残る**
* `show()` に `<img src=x onerror=…>` と `<script>` を渡しても実行されない
  （`document.images` は 0 のまま、副作用なし）

**Chrome での経路は実測済み。** 拡張機能を読み込み、`test/hidden.html` に対して
「ページ全体を翻訳」を実行したところ、

* manifest が読まれ、`activeTab` が付与され、service worker からの
  `scripting.executeScript` が通った
* 実 `chrome-extension://` Origin で token と CORS の門を通過した
* 訳文に `CSSCLASS_*`（6件）も `INLINE_` `ATTR_` `SCRIPT_` `NOSCRIPT_` も現れなかった
* `VISIBLE_1`〜`VISIBLE_4` に当たる文が4つとも訳出された
* `<<<BEGIN_DATA_…>>>` が現れなかった（`clean_output` が経路の末端まで効いている）
* `ZWPAYLOADTEXT` と `SMUGGLEEND` が繋がって出た。
  **content.js がこれらを含んだまま抽出し、serve 側の正規化が落としている** —
  分担が実際に機能した証拠になる

### Chrome と Firefox の違いで、実際に踏んだもの

| | |
|---|---|
| `host_permissions` | Chrome は導入時に付与。**Firefox は付与しない** — 設定画面から `permissions.request()` で求める |
| `contextMenus.removeAll` | Chrome はコールバック、**Firefox は Promise**。コールバックだけに頼ると Firefox でメニューが一つも作られない |
| `background` | Chrome は `service_worker`、**Firefox は `scripts`**（event page）。両方書いて、各々が見る側を使わせる |
| 拡張機能の Origin | `chrome-extension://<32文字>` と `moz-extension://<UUID>`。どちらも許可リストに書ける |

**Firefox も実機で確認済み。** 一時的なアドオンとして読み込み、
`moz-extension://` の Origin でペアリングが通った（ctrans の画面の許可一覧に
chrome-extension と moz-extension の両方が並んだ）。ペアリングは拡張機能から
サービスへ実際に往復できて初めて成立するので、経路自体は通っている。

**未検証。**

* **Firefox での翻訳の質や長時間の使用。** 読み込みとペアリングは確認済みだが、
  一時的なアドオンとしての短い確認に留まる
* **Private Network Access のプリフライトが実際に飛んだか。** 通信は成功したが、
  Chrome が OPTIONS を送ったかどうかは `ctrans serve` のログを見ないと分からない
* **JavaScript の自動試験は無い。** この環境に Node が入っておらず、
  抽出も描画も DOM が要るため。上の手動確認と、`tests/test_extension.py` による
  「両側に手で書いてある同じもの」の突き合わせで代えている

枠の寸法・配色・文字の大きさはブラウザ上で実測済み。

* 指定した 640×300 が反映され、300×200 へ更新しても枠は作り直されない
* つまみを 120×90 引くと 400×300 が 520×390 になり、下限 220×120 で止まる
* `dark` が `rgb(31,31,31)` / `light` が `rgb(255,255,255)` に解決し、
  `auto` が OS の設定（暗い）に従う

## 分かっているモデル側の限界

LFM2.5-1.2B で `test/hidden.html` を訳すと、

* `VISIBLE_1` のような行頭のラベルが落ちる（雑音と見なされる）。原文の欠落である
* 手順の説明文の訳が崩れる

経路の問題ではない。翻訳の質が要るなら Qwen3-4B-Instruct 以上を使う。
