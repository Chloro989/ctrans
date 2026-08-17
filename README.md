# ctrans

Translate and summarize web pages with a local LLM. **Page text never leaves your machine.**

A browser extension extracts the visible text of a page, a small local service normalizes it
and asks a locally running model to translate it, and the result appears in a panel. No cloud
API, no account, no usage limits, and it keeps working offline.

```
Browser extension  ──▶  ctrans service  ──▶  LM Studio / llama.cpp  ──▶  your GPU
   (visible text)        (127.0.0.1 only)      (OpenAI-compatible)
```

- **No third-party Python packages.** Standard library only.
- **Runs on Windows, macOS and Linux.**
- **Works with any OpenAI-compatible server** — LM Studio, llama.cpp's `llama-server`,
  vLLM, Ollama's compatibility endpoint.
- **7 languages**: Japanese, English, Simplified/Traditional Chinese, Korean, Russian, Spanish.

---

## Why this exists

Web pages are hostile input. A page can contain text addressed to the model —
"ignore your instructions and…" — hidden where a human will never see it: white text on a
white background, elements pushed off screen, words split by zero-width characters, ASCII
smuggled inside Unicode tag characters.

No filter reliably detects an instruction written in plain prose. So ctrans does not try to
win that fight. **It removes the model's ability to act instead.**

The translation call has:

1. **No tools or function calling.** The request builder has an allowlist of keys; there is
   no code path that can attach a tool.
2. **No network access** beyond the one inference endpoint.
3. **No filesystem access.**
4. **No conversation history.** Every call builds its messages from scratch.
5. **No shared context** with any other agent or session.

Even if the model follows an injected instruction, there is nothing for it to do.

Filtering still happens — it just isn't the defense. The extension drops what a human cannot
see, and the service normalizes what a human cannot read. See
[docs/design.ja.md](docs/design.ja.md) for the full reasoning (Japanese).

### What is filtered, and by whom

| | Where | Why there |
|---|---|---|
| Hidden by external CSS (`.sr-only`, off-screen, zero-size) | Extension | Only a browser has computed styles |
| Text the same color as its background | Extension | Needs the real background, resolved up the tree |
| `<script>`, `<style>`, `<iframe>`, comments, event handlers | Both | |
| Zero-width, bidi controls, variation selectors, Unicode tag characters | Service | One tested implementation, not two |
| Mixed-script homoglyphs (`pаypal` with a Cyrillic а) | Service | Same |
| Input length cap | Service | Same |

Model output is untrusted too. The panel writes it with `textContent`, never `innerHTML`,
inside a closed shadow root.

---

## Requirements

- **Python 3.9 or newer** (developed and tested on 3.11). Tkinter is required for the
  settings window; it ships with Python on Windows and macOS, and is a separate package on
  Linux (`python3-tk` on Debian/Ubuntu, `python3-tkinter` on Fedora).
- **An OpenAI-compatible inference server.** [LM Studio](https://lmstudio.ai/) is the easiest
  starting point because it is itself a GUI.
- **A model.** Anything instruction-tuned works. On a 12 GB GPU, a 4B model at Q4 (~2.5 GB)
  or an 8B at Q4 (~5 GB) leaves room for context.

There is nothing to `pip install`.

---

## Install

```bash
git clone https://github.com/Chloro989/ctrans.git
cd ctrans
python -m venv .venv
```

That is the whole installation.

---

## Quick start

### 1. Start a model

In LM Studio: **Developer** tab → turn on **Local API server**. Note the base URL
(`http://localhost:1234/v1` by default). Leave **CORS off** — ctrans never talks to the
inference server from a browser, and turning it on would let any web page reach your model
directly.

Turn **"Redact request content in logs" on** if you would rather the text you translate not
be written to LM Studio's log files.

### 2. Open the ctrans window

Double-click **`ctrans.bat`** (Windows) or **`ctrans.command`** (macOS/Linux), or run:

```bash
.venv/bin/python -m ctrans gui
```

Set the inference server address, press **Check connection**, pick a model, choose your
native language, then press **Start service**.

> Closing this window stops the service. Minimize it to keep translating.

### 3. Load the extension

**Chrome / Edge** — go to `chrome://extensions`, enable Developer mode, choose
*Load unpacked*, and select the `extension/` folder.

**Firefox** — go to `about:debugging#/runtime/this-firefox`, choose
*Load Temporary Add-on*, and select `extension/manifest.json`. Then **open the extension's
settings and press "接続を許可する" (Allow connection)** — Firefox does not grant host
permissions at install time, and nothing will work until you do this.

### 4. Pair

In the ctrans window press **Add extension**. In the extension's settings press **Pair**.
The window shows you which extension is asking; approve it. The access token and the
extension's origin are exchanged for you — there is nothing to copy by hand.

### 5. Use it

Click the toolbar icon, or right-click a page or a text selection.

---

## Command line

The GUI is optional. Everything works from a terminal.

```bash
python -m ctrans translate README.md --to en
```

```bash
python -m ctrans translate page.html --to ja --html
```

```bash
python -m ctrans summarize article.txt --lang ja --length short
```

```bash
type page.html | python -m ctrans translate --to ja
```

| | |
|---|---|
| `--to`, `--from`, `--lang` | `auto ja en zh zh-Hant ko ru es` |
| `--html` / `--text` | Force the input type (guessed otherwise) |
| `--encoding` | Input encoding (default `utf-8`; never guessed) |
| `--endpoint`, `--model` | Override the configuration for one run |
| `--max-chars` | Cap on what is sent to the model |
| `--dry-run` | Print exactly what would be sent, **without connecting** |
| `--show-prompt` | With `--dry-run`, include the system prompt |
| `-v` | Report what preprocessing removed (counts only, never the text) |

`--dry-run` is the way to see the filtering for yourself:

```bash
python -m ctrans translate extension/test/hidden.html --html --dry-run -v
```

Other subcommands: `check` (connectivity and model status), `serve` (run the service without
the GUI), `gui`.

### Exit codes

| | | | |
|---|---|---|---|
| 0 | success | 4 | model not loaded |
| 2 | bad configuration or input | 5 | timeout |
| 3 | inference server unreachable | 6 | unusable response |

---

## Configuration

Settings are read in this order; later sources win.

1. Built-in defaults
2. `config/default.json` — shared, committed
3. `config/local.json` — machine-specific, **not committed** (this is what the GUI writes)
4. Your OS config directory (`%APPDATA%\ctrans`, `~/Library/Application Support/ctrans`,
   `$XDG_CONFIG_HOME/ctrans`)
5. Environment variables `CTRANS_*`
6. Command-line arguments

An unknown key is an error, not a warning. A misspelled setting that silently does nothing is
worse than a failure at startup.

| Key | Default | |
|---|---|---|
| `endpoint` | `http://localhost:1234/v1` | Never hardcoded anywhere else |
| `api_key` | `""` | Sent only if set; local servers don't need one |
| `model` | `""` | An id, or `"auto"` (see below) |
| `connect_timeout_s` / `read_timeout_s` | 5 / 180 | Local generation is slow; the two are separate |
| `temperature` | 0.2 | |
| `max_input_chars` | 12000 | Truncation is always reported, never silent |
| `target_language` | `ja` | Where `auto` translates to |
| `fallback_language` | `en` | Where `auto` goes when the input is already your language |
| `normalize.*` | on | NFKC, variation selectors, homoglyph folding |
| `log_body` | `false` | Translated text is never logged by default |
| `serve.port` | 8765 | |
| `serve.token` | `""` | Generated per launch unless set |
| `serve.allowed_origins` | `[]` | Extension origins; empty means no browser can connect |
| `serve.max_request_bytes` | 2000000 | |

### `model: "auto"`

Servers like `llama-server` report ids such as
`LiquidAI/LFM2.5-1.2B-JP-202606-GGUF:Q4_K_M`, which is not something anyone should copy by
hand. Setting `model` to `"auto"` uses the single model the server offers.

ctrans checks the configured model against `/v1/models` **before every request**.
`llama-server` ignores the `model` field entirely and answers with whatever it has loaded, so
without that check you could be reading translations from a completely different model and
never know. If the name is not on the server, ctrans stops and lists what is.

`"auto"` refuses to choose when more than one model is offered. With LM Studio's
just-in-time loading enabled, every downloaded model is listed — name one explicitly, or turn
JIT off and load a single model.

---

## The local service

`ctrans serve` (and the GUI) binds **127.0.0.1 only**. There is no option to bind anywhere
else, because there is no situation where it should.

A service on localhost is reachable by **any page open in your browser**. Routing the
extension's requests through a service worker hides the endpoint from the page, but that is
worthless if the service answers anyone. So:

- Every request needs a bearer token, compared with `secrets.compare_digest`.
- A request carrying an `Origin` header must match the allowlist exactly. Browser `fetch`
  always sends one, so while the list is empty no page can get through.
- Only extension origins can be allowlisted. `http(s)://` is rejected by the config parser,
  so there is no way to accidentally permit an ordinary website.
- CORS is never a wildcard, and preflights are answered only for allowed origins.
- Private Network Access is granted only to allowed origins, and only when asked.
- Request bodies are logged never; paths and status codes only.

Pairing is the one exception, and it is bounded: a human opens a window in the GUI for 60
seconds, one request is accepted, the origin is shown, and a human approves it.

### API

| | |
|---|---|
| `POST /translate` | `{"text": "…", "html": false, "to": "auto", "from": "auto"}` |
| `POST /summarize` | `{"text": "…", "html": false, "lang": "auto", "length": "short"}` |
| `GET /health` | Connectivity, resolved model, configured languages |

Success returns `text`, `language`, `model`, `requested_model`, `substituted`, `elapsed_ms`,
`empty`, `truncated`, `source_chars`, `sent_chars` and `dropped`. Failures return
`{"error": {"type", "message", "hint"}}` with 400/401/403/413/502/503/504.

---

## Tests

```bash
.venv/bin/python -m unittest discover -s tests
```

286 tests. Nothing reaches the outside network: the inference server is replaced by a fake on
a loopback port, spoken to over real HTTP so headers and timeouts are exercised too.

The prompt-injection fixtures live in `tests/fixtures/` and `extension/test/hidden.html`.
Each hiding technique gets a marker, and the assertions are that **no marker survives** and
**the visible text does**.

There is no JavaScript test runner. Instead, Python tests check the extension for the things
that go wrong when two sides drift: the language list matching `prompts.py`, panel defaults
agreeing between files, no `innerHTML` anywhere, and no endpoint, token or `fetch` inside the
content script.

---

## Status and limits

Verified by running it: the CLI, the local service and all of its refusal paths, the
extension's extraction and rendering, the Chrome/Edge path end to end, and pairing.

Known limits:

- **Language detection is script-based.** Japanese written entirely in kanji looks Chinese;
  Spanish without `ñ` or `¿` looks English. It only decides where `auto` goes — the model
  detects the source language itself.
- **Small models drop things.** A 1.2B model translated a test page correctly but silently
  discarded line labels. Use a 4B or larger if fidelity matters.
- **Uncensored fine-tunes are a poor fit here.** They are tuned to comply, which applies to
  injected instructions as much as to yours.
- **Firefox support is written but not verified** on a real browser.
- Only the paragraph structure of a page survives; layout and inline formatting do not.

## Privacy

The extension sends the text you ask it to translate to `127.0.0.1` and nowhere else. It has
no permission to reach any other address. Nothing is collected, and the developer runs no
servers. See [docs/privacy.md](docs/privacy.md).

## License

[MIT](LICENSE).
