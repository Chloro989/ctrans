# Store submission notes

Text and answers for the Chrome Web Store and Firefox AMO listings. Kept in the repository so
the wording and the code cannot drift apart.

Privacy policy URL:
<https://github.com/Chloro989/ctrans/blob/main/docs/privacy.md>

---

## The thing to be honest about, up front

**This extension does nothing on its own.** It requires a companion service, written in
Python, that the user starts on their own computer, plus a local language model. Reviewers
will find this out, and users who install it expecting a self-contained translator will leave
one-star reviews.

So the very first line of the description says so. Do not soften it.

---

## Short description (132 characters max, Chrome)

> Translate and summarize pages with a local LLM on your own machine. Requires the companion
> ctrans service — nothing is sent to any server.

(129 characters.)

---

## Full description

> **Requires a companion service.** ctrans is the browser half of a two-part tool. You also
> need to run the ctrans service and a local language model on the same computer. Setup takes
> a few minutes and is described at https://github.com/Chloro989/ctrans — if you are not
> willing to do that, this extension will not work for you.
>
> ---
>
> Translate or summarize a web page, or just the part you selected, using a language model
> running on your own machine. No cloud service, no account, no API key, no usage limits, and
> it keeps working with the network unplugged.
>
> Supported languages: Japanese, English, Simplified and Traditional Chinese, Korean,
> Russian, Spanish.
>
> **The page text never leaves your computer.** The extension talks only to 127.0.0.1 — it
> holds no permission to reach any other address, and it will refuse a setting that points
> anywhere else.
>
> **Built for hostile pages.** A web page can contain text aimed at the model rather than at
> you, hidden where you will never see it: white text on white, elements pushed off screen,
> words split by invisible characters. ctrans strips what you cannot see before anything is
> sent, and normalizes what you cannot read.
>
> More importantly, the translation request itself is built so that a model which *does*
> follow an injected instruction has nothing to act on: no tools, no function calling, no
> conversation history, no filesystem, and no network beyond the one local endpoint. That is
> the actual defense; the filtering is a courtesy.
>
> The model's output is treated as untrusted in turn — it is rendered as plain text inside a
> closed shadow root, never as HTML.
>
> Open source (MIT): https://github.com/Chloro989/ctrans

---

## Permission justifications

Chrome asks for these one at a time. Keep the answers this specific — vague answers get
rejected.

**`activeTab`**

> Reads the visible text of the tab the user invoked the extension on, so it can be
> translated. Access is granted per invocation, by the user clicking the toolbar icon or a
> context-menu entry. The extension is not injected into pages the user has not acted on.

**`scripting`**

> Injects the text-extraction routine into the active tab, and injects the panel that shows
> the result. Both run only after the user invokes the extension.

**`storage`**

> Stores the user's settings: the address of their local service, the access token for it,
> the preferred output language, summary length, and the size, font size and color scheme of
> the result panel. No page content is stored.

**`contextMenus`**

> Adds three right-click entries: translate the selection, translate the page, summarize the
> page.

**Host permission `http://127.0.0.1:8765/*`**

> The extension sends the extracted text to a service the user runs on their own computer,
> which performs the translation with a local language model. 127.0.0.1 is the loopback
> address — this permission grants no access to any remote server, and the extension holds no
> host permission for any website. The extension's own settings page rejects any address
> whose host is not 127.0.0.1.

**Remote code**

> None. The extension executes no code fetched at runtime. All scripts are in the package.

**Data collection disclosure**

> The extension collects nothing. It transmits the page text the user asked to translate to
> the user's own machine (127.0.0.1) and nowhere else. There is no analytics, telemetry or
> crash reporting, and the developer operates no servers.

---

## Screenshots

Chrome accepts up to 5 at 1280×800 or 640×400. AMO treats them as optional but they help.
Take them at 1280×800.

1. **The result panel over a real article.** A page in English with the Japanese translation
   in the panel, or the reverse. This is the one screenshot that shows what the product does
   — make it the first.
2. **The right-click menu**, open, with a paragraph selected and the three ctrans entries
   visible.
3. **The ctrans window** (`python -m ctrans gui`) with the service running and an extension
   paired. This sets the expectation that a companion app exists.
4. **The extension's settings page**, showing the 127.0.0.1 address, the pairing button and
   the panel appearance controls.
5. *(optional)* **`extension/test/hidden.html` translated**, as evidence that hidden text was
   dropped. Only worth including if it reads clearly at a glance.

Avoid: screenshots containing personal pages, bookmarks, tabs with identifying titles, or the
access token. **The token is visible in the settings page** — clear that field or blur it
before capturing shot 4.

---

## Building the upload

```bash
python tools/make_package.py
```

Writes `dist/ctrans-extension-<version>.zip`. **`manifest.json` ends up at the root of the
archive**, which is what both stores require — zipping the `extension/` folder itself produces
`extension/manifest.json` and gets rejected.

Development files are left out: `extension/README.md` and `extension/test/`. The script stops
if it finds a file it has not been told to include or exclude, so a new file cannot be
silently omitted from a release or silently shipped in one.

## Before uploading

- [ ] `manifest.json` version bumped (each upload needs a higher one)
- [ ] `python tools/make_package.py` run after the bump
- [ ] Chrome: one-time US$5 developer registration
- [ ] Firefox: AMO is free; a temporary add-on ID differs from the signed one, so re-pair
      after installing the signed build
- [ ] Verify the extension works from a clean profile with the service running

## Fixing screenshot dimensions

Chrome accepts **1280×800 or 640×400 only**, exactly. Whatever the capture came out as:

```bash
python tools/fit_screenshots.py path/to/shots
```

Writes `dist/screenshots/`. The aspect ratio is preserved and the remainder is padded —
stretching a screenshot of text non-proportionally makes it unreadable. Images that already
fit are not enlarged, because upscaled text is always blurry.

The pad color is taken from the four corners so the seam is invisible; override with
`--bg white`, `--bg black` or `--bg RRGGBB`. Use `--size 640x400` for the smaller format.
