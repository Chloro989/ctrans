# Store listing copy

Paste-ready text for the Chrome Web Store and Firefox AMO. Kept here so the wording lives
under version control and can be corrected in one place.

English only for now. Both stores support additional locales; a Japanese translation can be
added later without changing anything else.

---

## Name

```
ctrans
```

AMO also asks for an add-on name; use the same.

---

## Chrome — short description (132 characters max)

```
Translate and summarize pages with a local LLM. Nothing leaves your computer. Requires the ctrans companion app.
```

112 characters.

---

## AMO — summary (250 characters max)

```
Translate or summarize any page with a language model running on your own computer. The text goes to 127.0.0.1 and nowhere else: no cloud, no account, no limits, works offline. Requires the ctrans companion app, which you run yourself.
```

235 characters.

---

## Full description (both stores)

The first paragraph is not negotiable. An extension that silently needs a companion app earns
one-star reviews and reviewer suspicion; saying so first costs a few installs and saves both.

```
REQUIRES A COMPANION APP

ctrans is the browser half of a two-part tool. You also need to run the ctrans service and a
local language model on the same computer. Setup takes a few minutes and is described at
https://github.com/Chloro989/ctrans — if you are not willing to do that, this extension will
not work for you.

WHAT IT DOES

Translate or summarize a whole page, or just the part you selected, using a language model
running on your own machine. Click the toolbar icon or use the right-click menu. The result
appears in a panel you can move and resize; the page itself is never modified.

Languages: Japanese, English, Simplified Chinese, Traditional Chinese, Korean, Russian,
Spanish.

No cloud service. No account. No API key. No usage limits. It keeps working with the network
unplugged.

WHERE YOUR DATA GOES

To 127.0.0.1 — your own computer — and nowhere else.

The extension holds no permission to reach any other address, and its settings page refuses
any address whose host is not 127.0.0.1. It reads a page only when you invoke it, never in the
background. No analytics, no telemetry, no accounts, and the developer operates no servers and
receives nothing.

BUILT FOR HOSTILE PAGES

A web page can contain text aimed at the language model rather than at you, hidden where you
will never see it: white text on a white background, elements pushed off screen, words split
by invisible characters, instructions smuggled inside Unicode control characters.

ctrans removes what you cannot see before anything is sent, and normalizes what you cannot
read. But filtering is not the defense, because no filter reliably detects an instruction
written in ordinary prose.

The defense is the shape of the request. The translation call is built with no tools, no
function calling, no conversation history, no filesystem access, and no network access beyond
the one local endpoint. A model that does follow an injected instruction has nothing to act
on.

The model's output is treated as untrusted in turn: it is rendered as plain text inside a
closed shadow root, never as HTML.

OPEN SOURCE

MIT licensed. https://github.com/Chloro989/ctrans
```

---

## AMO — privacy policy field

**AMO wants the policy text, not a URL.** (Chrome wants a URL —
<https://github.com/Chloro989/ctrans/blob/main/docs/privacy.md>.) Paste this:

```
ctrans does not collect, transmit or store any personal data. The developer operates no
servers and receives nothing.

WHAT THE EXTENSION READS

Only when you invoke it — by clicking the toolbar icon or choosing an entry from the
right-click menu — the extension reads the visible text of the page or selection you invoked
it on. This uses the activeTab permission, which grants access to that one tab at that moment
because you asked for it. The extension is not injected into pages you have not acted on and
does not run while you browse.

WHERE THAT TEXT GOES

To the address you configured, which must be on 127.0.0.1; the extension refuses any other
host. That address is a service running on your own computer, which passes the text to a local
language model you started yourself. The text does not leave your computer.

WHAT IS STORED

In the browser's local extension storage, on your machine only: the address of your local
service, the access token for it, your preferred output language, the summary length, and the
size, font size and color scheme of the result panel. No page content and no translation
results are stored. Uninstalling the extension removes all of it.

LOGGING

The local service records only the HTTP method, path and status code of each request, for
example: "POST /translate HTTP/1.1" 200. The text you translate is never written to its log.

Your inference server is separate software with its own settings; if it is configured to log
request contents, that is outside this extension's control.

PERMISSIONS

activeTab — read the text of the tab you invoked the extension on.
scripting — run the text-extraction and result-display code in that tab.
storage — remember the settings listed above.
contextMenus — add the right-click entries.
http://127.0.0.1:8765/* — reach the service on your own computer. This is the only network
destination the extension is permitted to use; it has no host permission for any website.

THIRD PARTIES

None. No analytics, no telemetry, no crash reporting, no advertising, no third-party services
of any kind.

CHILDREN

ctrans collects no data from anyone, including children.

CONTACT

https://github.com/Chloro989/ctrans/issues
```

---

## AMO — data collection disclosure

The manifest declares `data_collection_permissions: { required: ["none"] }`. If AMO also asks
in the submission form, the answer is the same: **no data collected**. Page text is sent to the
user's own machine only, which is not collection by the developer.

---

## Chrome — the privacy form

Every field caps at 1,000 characters. All of these are well under.

### Single purpose

```
ctrans translates or summarizes the web page — or the part of it the user selected — that the
user explicitly asks about, using a language model running on the user's own computer.

That is its only function. It does not modify pages, inject content, alter search results,
show advertising, or act on any page the user has not invoked it on. There is no remote server
component: the extension sends the text to a service the user runs at 127.0.0.1 and displays
what comes back.
```

### Why activeTab is needed

```
To translate a page, the extension must read its text. activeTab grants access to a single tab
at the moment the user invokes the extension — by clicking the toolbar icon or choosing a
ctrans entry from the right-click menu — and at no other time.

The extension declares no content_scripts, so it is never injected into pages the user has not
acted on. It reads only text nodes that are actually visible on the page; it does not read
form values, cookies, or storage.
```

### Why scripting is needed

```
The extension has no persistent content script, so it uses scripting.executeScript to inject
two things into the tab the user invoked it on: the routine that extracts the visible text, and
the panel that displays the result. Both are files inside the package; no code is fetched at
runtime.

This happens only after the user clicks the toolbar icon or a context-menu entry. Using
scripting this way, instead of declaring a content script, is what keeps the extension out of
every other page the user visits.
```

### Why storage is needed

```
storage.local holds the user's settings so they persist between sessions: the address of their
local ctrans service, the access token that service issued, the preferred output language, the
summary length, and the result panel's size, font size and color scheme.

No page content and no translation results are stored — a result is displayed and then
discarded. Nothing is synchronized; storage.sync is not used.
```

### Why contextMenus is needed

```
Adds three entries to the right-click menu: translate the selection, translate the page,
summarize the page. This is the primary way users invoke the extension; without it, every
action requires opening the toolbar popup first. The selection entry appears only when text is
selected.
```

### Why the host permission is needed

```
The extension sends the extracted text to the ctrans service the user runs on their own
computer, and reads the translation back. The single declared pattern is
http://127.0.0.1:8765/* — the loopback address, which is the user's own machine.

This grants no access to any remote server, and the extension declares no host permission for
any website. Its settings page rejects any address whose host is not 127.0.0.1, so the user
cannot be talked into pointing it at a remote endpoint either.

The extension cannot function without this permission: the translation is performed by the
local service, not by the extension itself.
```

### Remote code

**No.** Answer「いいえ、リモートコードを使用していません」.

Every script is in the package. There are no external `<script>` sources, no remote modules,
no `eval()`, and no `new Function()`. A test in `tests/test_extension.py` fails the build if
`eval(`, `innerHTML`, `document.write` or an `https://` destination appears in any extension
script, so this answer stays true.

### Data use — which boxes to tick

Tick **ウェブサイトのコンテンツ (Website content)**. Leave the other nine unticked.

The extension reads the text of the page the user asks about, and transmits it — to
`127.0.0.1`, the user's own machine, and nowhere else. Google's definition of handling user
data covers transmission, and it does not carve out loopback destinations in so many words.
Over-disclosing costs nothing; under-disclosing is a policy violation. The privacy policy
explains where the text actually goes.

Do **not** tick: personally identifying information, health, financial, authentication,
personal communications, location, web history, user activity.

Then tick all three certifications at the bottom — each is true:

- not selling or transferring user data to third parties beyond approved uses (nothing is
  transferred at all)
- not using or transferring user data for purposes unrelated to the single purpose
- not using or transferring user data to determine creditworthiness or for lending

> **Note the difference from AMO.** Firefox's `data_collection_permissions` is declared as
> `none`, because Mozilla's framing is about data leaving the device to the developer or a
> third party, and nothing here does. Chrome's form asks a broader question about handling.
> The two answers describe the same behavior under two different definitions; if a reviewer
> ever asks, that is the explanation.

---

## Categories and tags

| | |
|---|---|
| Chrome category | Productivity → Tools |
| AMO category | Language support (secondary: Privacy & Security) |
| Tags / keywords | translate, translation, summarize, local, offline, privacy, LLM, self-hosted |

---

## Notes for whoever fills the forms

- Chrome's privacy tab asks you to tick which user data is collected. Tick **nothing**, and
  put the "single purpose" as: *translate or summarize the page the user asks about, using a
  language model on the user's own computer.*
- Chrome asks to justify each permission separately. The answers are in
  [store-submission.md](store-submission.md).
- Under the EU DSA, Chrome asks whether the publisher is a trader. A free, unmonetized
  personal project is a **non-trader**. Declaring trader publishes your name and address on
  the listing.
- The AMO warning about `background.service_worker` being ignored is expected: Chrome reads
  only that key, Firefox reads only `background.scripts`, and both are declared on purpose.
