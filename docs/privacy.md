# Privacy Policy — ctrans

**Last updated: 2026-08-17**

ctrans is a browser extension paired with a service you run on your own computer. It exists
so that translating a web page does not require sending that page to anyone.

## The short version

**ctrans does not send your data anywhere.** No servers are operated by the developer. There
is no analytics, no telemetry, no crash reporting, no account, and no third party of any
kind. Everything happens between the extension, a service listening on `127.0.0.1` on your
own machine, and a language model running on your own machine.

## What the extension reads

When — and only when — you invoke it by clicking the toolbar icon or choosing an entry from
the right-click menu, the extension reads the **visible text of the page or selection you
invoked it on**. It does this using the `activeTab` permission, which grants access to that
one tab, at that moment, because you asked.

The extension does not read pages you have not acted on. It is not injected into every page,
and it does not run in the background while you browse.

Text hidden from you — off-screen elements, zero-size elements, text the same color as its
background — is discarded before anything is sent, because it is not part of what you asked
to have translated.

## Where that text goes

To the address you configured, which must be on `127.0.0.1` (the extension refuses any other
host). That address is a service running on your own computer. It normalizes the text and
passes it to a local inference server — LM Studio, `llama-server`, or another
OpenAI-compatible server that you started yourself.

**The text does not leave your computer**, unless you have deliberately configured your local
inference server to forward requests elsewhere, which is outside this extension's control and
not something it does or encourages.

## What is stored, and where

In the browser's local extension storage (`storage.local`), on your machine only:

| | |
|---|---|
| Service address | e.g. `http://127.0.0.1:8765` |
| Access token | Used to authenticate to your own local service |
| Preferred output language | |
| Summary length | |
| Result panel size, font size and color scheme | |

**No page content and no translation results are stored.** Results are displayed and then
discarded when you close the panel or leave the page.

Uninstalling the extension removes all of it.

## Logging

The local service records only the HTTP method, path and status code of each request — for
example `"POST /translate HTTP/1.1" 200`. **The text you translate is never written to its
log**, and there is no option in the extension to change that.

Your inference server is separate software with its own settings. LM Studio, for instance,
can be configured to write request contents to its logs; if that matters to you, enable
"Redact request content in logs" in its settings.

## Permissions, and why each is needed

| Permission | Why |
|---|---|
| `activeTab` | Read the text of the tab you invoked the extension on. Granted per invocation, not permanently. |
| `scripting` | Run the text-extraction and result-display code in that tab. |
| `storage` | Remember the settings listed above. |
| `contextMenus` | Add the right-click entries. |
| `http://127.0.0.1:8765/*` | Talk to the service on your own machine. This is the only network destination the extension is permitted to reach. |

The extension cannot reach any other address. It has no host permission for any remote site.

## Children

ctrans collects no data from anyone, including children.

## Changes

Any change to this policy will appear in the repository's history at
<https://github.com/Chloro989/ctrans>.

## Contact

Open an issue at <https://github.com/Chloro989/ctrans/issues>.
