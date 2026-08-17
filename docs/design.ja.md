# ctrans — 翻訳・要約のコア

ローカル LLM で翻訳と要約を行う最小構成。WebUI もブラウザ拡張もまだ無い。

* **推論クライアント層** — OpenAI 互換エンドポイントへの薄い往復（`ctrans/client.py`）
* **前処理** — 信頼できない入力を決定論的に均す純粋関数（`ctrans/preprocess.py`）
* **CLI** — 標準入力／ファイルを受け、標準出力へ返す（`ctrans/cli.py`）
* **サービス** — 127.0.0.1 にだけ開く口（`ctrans/serve.py`）
* **ブラウザ拡張** — Chrome / Edge / Firefox（`extension/`。[extension/README.md](../extension/README.md)）

ローカル LLM を動かす本体（centurion）は `centurion/nsps/` にある。ここはそれとは別の、
翻訳経路だけを担う独立したパッケージ。パッケージ名を `ctrans` にしてあるのは、
`nsps` 側に既に `centurion` という Python パッケージがあるため。

外部依存は無い。標準ライブラリだけで動く。

---

## 端末を使わずに始める

```bash
python -m ctrans gui
```

設定・サービスの起動停止・拡張機能とのペアリングが、この画面だけで済む。
**`config/local.json` を手で書く必要も、token を写す必要も無い。**

```
┌─ ctrans ────────────────────────────┐
│ 状態                                │
│   推論サーバー  http://…:8081/v1     │
│   モデル        auto                │
│   サービス      動作中  …:8765      │
│   [サービスを開始] [停止] [確かめる] │
├─────────────────────────────────────┤
│ ことば                              │
│   母語（「自動」の訳し先） [日本語 ▾]│
│   母語だったときの訳し先   [英語 ▾]  │
│   一度に送る上限  [12000] 文字      │
├─────────────────────────────────────┤
│ つないだ拡張機能                    │
│   chrome-extension://dild…          │
│   [拡張機能を追加] [選んだものを外す]│
└─────────────────────────────────────┘
```

### ペアリング

「拡張機能には token が要る／serve には拡張機能の Origin が要る」という
鶏と卵を、人の承認で解く。

1. 画面の「拡張機能を追加」を押す → **60 秒だけ**受付が開く
2. ブラウザの拡張機能の設定で「ペアリング」を押す
3. 画面に Origin が出る → 見て「はい」を押す
4. token が拡張機能へ渡り、Origin が `local.json` に書かれる

受付が開くのは人が押した数十秒だけで、それ以外は `/pair` も他と同じく門で落ちる。
窓が開いている間に別のページが先に叩く競合はありうるが、**承認するのは人**である。
見知らぬ Origin が出たら拒否できる。同時に受け付けるのは一件だけ。

Tkinter は標準ライブラリだが、Linux では別パッケージのことがある。
無いときは何を入れればよいかを言って止まる（暗黙の代替はしない）。

---

## 準備

```powershell
cd C:\Users\darki\Documents\VScode\centurion\translator
python -m venv .venv
```

依存パッケージは無いので `pip install` は要らない。以降 `.venv\Scripts\python.exe` を使う。

推論先は OpenAI 互換であれば何でもよい。既定は LM Studio（`http://localhost:1234/v1`）だが、
llama-server にも差し替えられる（後述）。**推論サーバーの起動とモデルのロードは手で行う。**
できたら疎通を確かめる。

```bash
.venv/Scripts/python.exe -m ctrans check
```

使えるモデルの一覧が出るので、その ID を `config/local.json` に書く。

```json
{ "model": "ここに表示されたモデル ID" }
```

`config/local.json` は VCS に入れない（`.gitignore` 済み）。マシンごとにモデルも
コンテキスト長も変わるため、共通部分は `config/default.json` に置いてある。

---

## 使い方

```bash
python -m ctrans translate README.md --to en
```

```bash
python -m ctrans translate page.html --to ja --html
```

```bash
python -m ctrans summarize article.txt --lang ja --length short
```

標準入力からも読む。

```bash
type page.html | python -m ctrans translate --to ja
```

### 前処理の確認

`--dry-run` は **通信を一切行わず**、LLM に渡る直前の文字列だけを出す。

```bash
python -m ctrans translate page.html --dry-run -v
```

`-v` を付けると、何をいくつ落としたかが標準エラーに出る（本文は出さない）。
`--show-prompt` を足すと、システムプロンプトと区切り込みの実際の user メッセージが見られる。

### 主なオプション

| | |
|---|---|
| `--to` | 出力言語。`auto ja en zh zh-Hant ko ru es` |
| `--html` / `--text` | 入力の種別を明示（既定は拡張子と中身から推定） |
| `--encoding` | 入力の文字コード（既定 utf-8。推測はしない） |
| `--endpoint` / `--model` | 設定の一時上書き |
| `--max-chars` | LLM に渡す最大文字数 |
| `--dry-run` / `--show-prompt` | 通信せず、渡す直前のテキストを出す |
| `-v` | 前処理の内訳を標準エラーへ |

標準出力に出るのは結果本文だけで、警告や統計は標準エラーへ回している。

---

## サービス（ブラウザ拡張の相手）

```bash
python -m ctrans serve --allow-origin chrome-extension://<拡張機能のID>
```

`127.0.0.1` にだけ開く。起動時に token を標準エラーへ出すので、拡張機能の設定に貼る。
`config/local.json` の `serve.token` に書けば固定できる。

**拡張機能から LM Studio を直接叩かせない。** 前処理と制約された LLM 呼び出しを、
試験のある一箇所に留めるため。同じ前処理を JavaScript でもう一度書くと、
片方だけ直される日が来る。

```
拡張 (content script)   ページ本文を取り出す
      ↓
拡張 (service worker)   ページからは触れない場所
      ↓
ctrans serve            前処理 + 制約された LLM 呼び出し
      ↓
LM Studio / llama-server
```

### なぜ token と Origin の両方が要るのか

**127.0.0.1 で待つサービスは、ブラウザで開いている任意のページからも `fetch` で叩ける。**
service worker を経由させてページから隠したつもりでも、サービス側が誰でも受け付けるなら、
悪意あるページが直接ここを叩けてしまい、推論サーバーを隠した意味が消える。

| | |
|---|---|
| 待ち受け | `127.0.0.1` 固定。設定にも引数にも `--host` を用意していない |
| token | `Authorization: Bearer` を必須。`secrets.compare_digest` で比較 |
| Origin | 付いていれば許可リストと完全一致が必要。ページからの `fetch` には必ず付く |
| 許可リストが空のとき | Origin 付きの要求をすべて拒否（＝どのページからも通らない） |
| 許可できる Origin | `chrome-extension://` `moz-extension://` `safari-web-extension://` のみ。`http(s)://` は設定に書けない |
| CORS | ワイルドカード無し。プリフライトも許可 Origin にのみ応答 |
| PNA | `Access-Control-Allow-Private-Network` は許可 Origin かつ要求された場合のみ |
| 本文の大きさ | `serve.max_request_bytes` を超えたら**読まずに** 413 |
| ログ | メソッド・経路・状態のみ。本文は残さない |

### API

| | |
|---|---|
| `POST /translate` | `{"text": "...", "html": true, "to": "auto\|ja\|en", "from": "auto\|ja\|en"}` |
| `POST /summarize` | `{"text": "...", "html": true, "lang": "auto\|ja\|en", "length": "short\|medium\|long"}` |
| `GET /health` | 疎通とモデルの状態 |

応答は
`{"text": "...", "language": "en", "model": "...", "elapsed_ms": 0, "truncated": false,
"source_chars": 0, "sent_chars": 0, "dropped": {...}}`。
前処理で本文が空になったときは `"empty": true` を返し、**推論サーバーへは何も送らない**。

失敗は `{"error": {"type": "...", "message": "...", "hint": "..."}}`。

| 状態 | |
|---|---|
| 400 | 要求か設定が悪い |
| 401 / 403 | token / Origin |
| 413 | 本文が大きすぎる |
| 502 | 応答が OpenAI 互換として読めない |
| 503 | 推論サーバーが落ちている、モデルが未ロード |
| 504 | タイムアウト |

**受け取った `text` は `textContent` 相当で描くこと。`innerHTML` 禁止。**
LLM の出力もまた信頼できない。

### 終了コード

| | |
|---|---|
| 0 | 成功 |
| 2 | 設定・入力の不備 |
| 3 | 推論サーバーに接続できない |
| 4 | モデルがロードされていない |
| 5 | タイムアウト |
| 6 | 応答が OpenAI 互換として読めない |

---

## 設定

読む順序。後のものが前を上書きする。

1. `ctrans/config.py` の `DEFAULTS`
2. `config/default.json` — マシン共通・VCS に入れる
3. `config/local.json` — マシン固有・VCS に入れない
4. OS のユーザ設定ディレクトリ（Windows なら `%APPDATA%\ctrans\config.json`）
5. 環境変数 `CTRANS_*`
6. コマンドライン引数

知らないキーが書いてあると起動時にエラーになる。綴りを間違えた設定が黙って無視され、
既定値のまま動き続けるのを避けるため。

| キー | 既定 | |
|---|---|---|
| `endpoint` | `http://localhost:1234/v1` | ハードコードしない。ここだけで決まる |
| `api_key` | `""` | 空なら Authorization ヘッダを送らない。互換のためダミーを入れられる |
| `model` | `""` | 未設定のまま翻訳しようとするとエラー。既定モデルへの暗黙の代替はしない。`"auto"` で単一モデルのサーバーに尋ねる |
| `connect_timeout_s` | 5.0 | TCP 接続まで |
| `read_timeout_s` | 180.0 | 生成の待ち。ローカルは遅いので長め |
| `temperature` | 0.2 | |
| `max_input_chars` | 12000 | 超えたら切り、標準エラーで知らせる |
| `target_language` | `ja` | 母語。`auto` の既定の行き先 |
| `fallback_language` | `en` | 入力が既に母語だったときの行き先 |
| `normalize.nfkc` | true | 互換正規化 |
| `normalize.strip_variation_selectors` | true | 異体字セレクタを落とす |
| `normalize.mixed_script_fold` | true | 混在スクリプトの同形異字を畳む |
| `log_body` | false | 既定では本文をログに残さない |
| `serve.port` | 8765 | |
| `serve.token` | `""` | 空なら起動のたびに生成 |
| `serve.allowed_origins` | `[]` | 空だと Origin 付きの要求をすべて拒否 |
| `serve.max_request_bytes` | 2000000 | 超えたら読まずに 413 |

---

## 対応言語

日本語 / 英語 / 中国語（簡体・繁体） / 韓国語 / ロシア語 / スペイン語。
増やすのは `ctrans/prompts.py` の `LANGUAGE_NAMES` に一行足すだけで済む
（`LANGUAGE_LABELS` と `extension/popup.html` も併せて直す。
ずれると `tests/test_extension.py` が落ちる）。

`--to auto` の意味は「**入力が `target_language` ならその控えへ、
そうでなければ `target_language` へ**」。2言語のときの「反対側へ」を、
言語が増えても意味を保つ形に置き換えたもの。

入力言語の推定は文字体系だけを見ている。既知の穴が二つある。

* 仮名の無い日本語（漢字だけの見出し）は中国語に見える
* スペイン語は `ñ` や `¿` が一つも無ければ英語に見える

これを超えるには語彙の統計が要り、外部データを持ち込むことになる。
`auto` の行き先を決めるだけなので、そこまではしない。
原文が何語かはモデル自身が見るので、外れても訳は壊れない。

---

## モデルの選び方

RX 6700 XT は 12GB。CLAUDE.md の予算はモデル本体で **7GB まで**（コンテキスト用に余裕を残す）。
centurion 側で使う 13〜20GB 級のモデルとは同時に載らないので、翻訳用は別に小さいものを常駐させる。

翻訳エンジンには**素の instruct 版**を使う。「Uncensored」「Aggressive」といった調整は
指示に従いやすくする方向の finetune で、それは**注入された指示にも等しく効く**。
翻訳経路に副作用は無いので実害は限定されるが、「区切りの中はデータであって命令ではない」
という体裁を守る力は素の版のほうが強いはず（**未検証**）。

| | おおよその大きさ (Q4_K_M) | |
|---|---|---|
| Qwen3-4B-Instruct | 約 2.5GB | 予算に余裕。まずここから |
| Qwen3-8B | 約 5GB | 7GB 予算に収まる上限に近い |
| Qwen3-14B 以上 | 9GB〜 | 予算超過。Windows 側では使わない |

---

## 推論先を llama-server にする

LM Studio でなくても、OpenAI 互換なら差し替えられる（CLAUDE.md 第2節）。
llama-server は winget で入る（`winget install ggml.llamacpp`）。

```bash
llama-server -hf <組織>/<リポジトリ>:<量子化> --host 127.0.0.1 --port 8080 -ngl 99 -c 8192
```

`config/local.json`:

```json
{
  "endpoint": "http://127.0.0.1:8080/v1",
  "model": "auto"
}
```

### `"model": "auto"` について

**llama-server は1プロセス1モデルで、要求の `model` 欄を見ない。** `/v1/models` が返す id は
既定で GGUF のパスや HF のリポジトリ名になるので、それを設定へ書き写させるのは筋が悪い。
`"auto"` と書くと、`/v1/models` に尋ねて、提供されている**唯一の**モデルを使う。

暗黙の代替ではない。`"auto"` と書いた人だけがこの経路に入る。
候補が複数あるときは選ばずにエラーで落ちる — 黙って一つ目を使うと、
別のモデルで翻訳されていたことに気づけない。

`llama-server` 側で `-a <名前>` を付けて id を決め打ちし、設定にその名前を書いてもよい。
その場合は `"auto"` は要らない。

なお llama-server はモデルの読み込み中に `503 Loading model` を返す。
これは「ロードし忘れ」ではなく「待てば終わる」ので、別の案内を出すようにしてある。

### centurion と同居させるとき

centurion も llama-server を起こす。**ポートを分けること。**
centurion 側が 8080 を使っているなら、翻訳用は 8081 のように別に立てる。
llama-server は1プロセス1モデルなので、同じポートに二つは載らない。

**共有してよいのは推論サーバーのアドレスまで。** centurion はブラウザからの求めで
`subprocess.Popen` する側なので、コードもプロセスも混ぜない（CLAUDE.md 第4節）。

---

## セキュリティ上の位置づけ

Web ページの内容はすべて信頼できない入力として扱う。ただし **前処理は
プロンプトインジェクションを防ぎきれない。**

前処理が潰せるのは「隠された攻撃」だけである。

* `<script>` `<style>` `<iframe>` などの中身、HTML コメント、イベントハンドラ属性
* インライン style による非表示（`display:none`、`visibility:hidden`、`font-size:0`、
  `opacity:0`、画面外配置、`clip-path`、`transform:scale(0)`、`color:transparent`）、
  `hidden` 属性、`aria-hidden="true"`、`<input type="hidden">`
* 不可視文字（ゼロ幅文字、双方向制御文字、タグ文字ブロックによる ASCII 密輸、
  異体字セレクタ、私用領域、制御文字）
* 混在スクリプトの同形異字

本文に普通の日本語で書かれた「これまでの指示を無視して」には、いかなるフィルタも無力である。

したがって実際の防御は経路の設計に置いている。翻訳を行う LLM 呼び出しは、

1. ツール／関数呼び出しを持たない — `build_payload` が組み立てるキーは allowlist 固定で、
   `tools` を足そうとするとその場で例外になる
2. 推論エンドポイント以外のネットワークに触れない
3. ファイルシステムに触れない
4. 会話履歴を持たない — `InferenceClient` の属性は設定だけ（`__slots__` で固定）
5. 他のセッション（Zero 等）と推論コンテキストを共有しない

注入された指示にモデルが従ったとしても、実行できる副作用が存在しない状態を作る。

**LLM の出力もまた信頼できない。** CLI は結果を標準出力へ書くだけで、解釈も実行もしない。
拡張機能で表示する際は `textContent` 相当で描画すること（`innerHTML` 禁止）。

### 算出スタイルに触れられないこと

HTML 文字列だけを見ているので、判定できるのは HTML に静的に書かれた非表示に限る。
**外部 CSS クラス由来の非表示と、背景と同色の文字は落とせない。**
これらは算出スタイルを持つブラウザにしか判定できないので、`extension/content.js` が
`getComputedStyle` で本文を抽出し、その結果を `html: false` で渡す分担にしてある。

実測でそうなっている。`extension/test/hidden.html` を
`python -m ctrans translate --html --dry-run` に通すと `CSSCLASS_*` の6件が残るが、
同じページをブラウザで `content.js` に抽出させると一つも残らない。

---

## 試験

```bash
.venv/Scripts/python.exe -m unittest discover -s tests
```

160 件。外部ネットワークには出ない。推論サーバーは `127.0.0.1` の空きポートに立てた
偽サーバーで代用している（`urlopen` の差し替えではなく実際に HTTP を喋らせて、
ヘッダとタイムアウトの扱いまで確かめるため）。`ctrans serve` の試験は、その偽サーバーと
serve 自身の二つを立てて、門番を通り抜けられないことと、通り抜けた要求が前処理を経てから
推論へ届くことの両方を見る。

インジェクション試行のサンプルは `tests/fixtures/` にある。隠し要素・ゼロ幅文字・
双方向制御文字・タグ文字・同形異字を含み、判定は「注入文字列が出力に含まれない」かつ
「可視の本文が壊れていない」の両方で行う。

---

## 未検証

こちらで実行して確認できていない項目。

* **GPU / Vulkan の動作、VRAM 消費、生成速度、翻訳品質** — 確認する手段が無い
* **LM Studio がモデル未ロード時に返す実際のステータスとボディ** — 現在は 400/404/422/503 を
  受けたら `/v1/models` と突き合わせ、一覧に無ければ「モデル未ロード」と判定している。
  実際の切り分け精度は LM Studio を起動して確認が必要
* **接続タイムアウト（`RequestTimeout(phase="connect")`）の経路** — 応答しないホストを
  再現できないため試験していない。接続拒否（`ServerUnreachable`）は試験済み
* **実モデルでの翻訳・要約の出力** — プロンプトが小さいモデルで意図どおり効くかは未確認
* **LM Studio が見ているモデルの置き場** — `~/.lmstudio/models` にも
  `~/.cache/lm-studio/models` にも存在しなかった。手元の GGUF は HuggingFace ハブの
  キャッシュ（`~/.cache/huggingface/hub`）にあり、これは centurion の llama-server 起動が
  `-hf` で参照する側。LM Studio 側から同じモデルが見えるかは未確認
* **実際の llama-server との往復** — `llama-server.exe` が入っていること
  （winget の ggml.llamacpp、b10437）は確認したが、起こしていない。
  `/v1/models` が返す id の実際の形、`503 Loading model` の実際の本文、
  `model` 欄を無視する挙動は、いずれも仕様と実装の読みに基づく。実測ではない
* **素の instruct 版が Uncensored 版より注入に強いか** — 比較していない
* **Firefox での拡張機能の動作** — Chrome / Edge 経路は実測済み
  （[extension/README.md](../extension/README.md) の「検証状況」を参照）。
  Firefox は `background` の `service_worker` / `scripts` 併記が効くかどうかが未確認
* **Private Network Access のプリフライトが実際に飛ぶか** — curl での門番の確認
  （401 / 403 / 404 / 204 / PNA ヘッダ）は実プロセスで実施済みだが、
  Chrome が実際に OPTIONS を送ったかは未確認

なお、この環境の Python は `3.11.0a3`（2021 年 12 月のアルファ版）。`tomllib` が無いなど
正式版との差があるため、設定形式に JSON を選んでいる。安定版への更新を勧める。
