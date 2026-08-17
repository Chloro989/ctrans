"""127.0.0.1 にだけ開く小さなサービス。

ブラウザ拡張はここへ話しかける。**拡張から LM Studio を直接叩かせない。**
前処理と、制約された LLM 呼び出しを、試験のある一箇所に留めるため。

## localhost に開くことの危うさ

127.0.0.1 で待つサービスは、ブラウザで開いている**任意のページ**からも fetch で叩ける。
拡張の service worker を経由させてページから隠したつもりでも、
サービス側が誰でも受け付けるなら、悪意あるページが直接ここを叩けてしまう。
推論サーバーを隠した意味が消える。

なので次を最初から入れてある。

    * 待ち受けは 127.0.0.1 に固定。設定でも引数でも外へ開けない
    * 起動時に生成した token を Authorization: Bearer で要求する
    * Origin が付いた要求は、許可リストと完全一致しなければ拒否する
      （ページからの fetch には必ず Origin が付く。許可リストが空なら全部落ちる）
    * CORS はワイルドカードにしない。プリフライトも許可 Origin にのみ応答する
    * Private Network Access の許可も、許可 Origin にのみ返す
    * 本文はログに残さない

## 翻訳経路の絶対条件について

ここは HTTP の口が増えるだけで、第4節の条件は client.py のまま保たれる。
InferenceClient は設定しか持たないので、複数の要求で共有しても
会話履歴が混ざりようがない — 要求ごとに messages を組み立て直す。
"""

import json
import re
import secrets
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from . import prompts
from .client import InferenceClient
from .config import validate_origin
from .errors import ConfigError, TranslatorError
from .preprocess import looks_like_html, preprocess

#: 待ち受け先。設定にも引数にも出さない
LOOPBACK = "127.0.0.1"

#: 例外の終了コード → HTTP の状態
_STATUS = {
    2: 400,   # ConfigError      要求か設定が悪い
    3: 503,   # ServerUnreachable 推論サーバーが落ちている
    4: 503,   # ModelNotLoaded
    5: 504,   # RequestTimeout
    6: 502,   # BadResponse
    7: 413,   # InputTooLarge
}


def write_log(line):
    """記録を一行書く。書けない環境でも落ちないこと。

    pythonw.exe で起動すると sys.stderr が None になる。
    そこで例外を投げると、BaseHTTPRequestHandler は応答ヘッダを
    一バイトも書かないまま接続を切る。待ち受けは存在するのに
    どの要求にも無言で応えない、という最悪の形の壊れ方をする。
    GUI から起動したときに実際にそうなった。
    """
    stream = sys.stderr
    if stream is None:
        return
    try:
        stream.write(line)
        stream.flush()
    except Exception:
        # 記録が取れないことを、仕事が止まる理由にしない
        pass


def _snake(name):
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


def _error(kind, message, hint=""):
    return {"error": {"type": kind, "message": message, "hint": hint}}


def _error_from(exc):
    return _error(_snake(type(exc).__name__), exc.message, exc.hint)


# --------------------------------------------------------------------------
# ペアリング
# --------------------------------------------------------------------------


class Pairing:
    """拡張機能に token を渡し、その Origin を許可リストへ入れるための受付。

    ## なぜ要るか

    拡張機能には token が要る。serve には拡張機能の Origin が要る。
    どちらも相手を先に知らないと始まらない。これを人が端末とブラウザの間で
    文字列を写して解いていたのが、非プログラマにとって一番高い壁だった。

    ## どう安全側に倒すか

    受付は**人が GUI で開いた数十秒だけ**開く。それ以外の時間は、
    /pair も他の経路と同じく token と Origin の門で落ちる。

    窓が開いている間に、別のページが先に /pair を叩く競合はありうる。
    だから**承認するのは人**である。GUI に Origin をそのまま出し、
    見知らぬものが出たら拒否できるようにしてある。自動では通さない。

    同時に受け付けるのは一件だけ。受け付けた時点で窓を閉じる。
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._open_until = 0.0
        self._window = 0.0
        self._pending = None      # {"origin":…, "event": Event, "approved": bool}

    # -- GUI 側から ------------------------------------------------------

    def open(self, seconds=60.0):
        with self._lock:
            self._window = seconds
            self._open_until = time.monotonic() + seconds
        return seconds

    def close(self):
        with self._lock:
            self._open_until = 0.0
            pending = self._pending
        if pending:
            pending["approved"] = False
            pending["event"].set()

    def seconds_left(self):
        with self._lock:
            return max(0.0, self._open_until - time.monotonic())

    def is_open(self):
        return self.seconds_left() > 0

    def pending_origin(self):
        with self._lock:
            return self._pending["origin"] if self._pending else None

    def decide(self, approved):
        """人が押した結果を、待っている HTTP の側へ渡す。"""
        with self._lock:
            pending = self._pending
            self._open_until = 0.0
        if not pending:
            return False
        pending["approved"] = bool(approved)
        pending["event"].set()
        return True

    # -- HTTP 側から -----------------------------------------------------

    def submit(self, origin, timeout=180.0):
        """人が決めるまで待つ。戻り値は True(許可) / False(拒否) / None(受付が閉じている)。"""
        event = threading.Event()
        with self._lock:
            if self._open_until - time.monotonic() <= 0:
                return None
            if self._pending is not None:
                raise RuntimeError("busy")
            self._pending = {"origin": origin, "event": event, "approved": False}
            # 一件受け付けたら窓を閉じる。人が決めるまで次は受けない
            self._open_until = 0.0

        event.wait(timeout)

        with self._lock:
            pending = self._pending
            self._pending = None
        return bool(pending and pending["approved"])


# --------------------------------------------------------------------------
# 中身
# --------------------------------------------------------------------------


class TranslationService:
    """HTTP を知らない層。試験はここを直接叩ける。"""

    __slots__ = ("config", "client")

    def __init__(self, config):
        self.config = config
        # 状態を持たないので、要求ごとに作り直す必要がない
        self.client = InferenceClient(config)

    def health(self):
        models = self.client.list_models()

        # "auto" の解決は client 側にしかない判断なので、ここで書き直さない。
        # 突き合わせを二度書くと、片方だけ直る
        resolved, problem = "", ""
        try:
            resolved = self.client.resolve_model()
            if not resolved:
                problem = "model が設定されていません"
            elif resolved not in models:
                problem = f"モデル {resolved!r} は一覧にありません"
                resolved = ""
        except TranslatorError as exc:
            problem = exc.message

        return {
            "ok": True,
            "endpoint": self.config.endpoint,
            "model": self.config.model,
            "resolved_model": resolved,
            "model_loaded": bool(resolved),
            "problem": problem,
            "models": models,
            "max_input_chars": self.config.max_input_chars,
            # 拡張機能の「自動」がどこへ訳すかは、こちらの設定で決まる。
            # 向こうに同じ設定を持たせず、聞きに来てもらう
            "target_language": self.config.target_language,
            "fallback_language": self.config.fallback_language,
        }

    @staticmethod
    def _choice(payload, key, allowed, default):
        value = payload.get(key, default)
        if value not in allowed:
            raise ConfigError(
                f"{key} には {'/'.join(allowed)} のいずれかを指定してください"
                f"（受け取った値: {value!r}）"
            )
        return value

    def run(self, task, payload):
        if not isinstance(payload, dict):
            raise ConfigError("JSON の object を送ってください")

        text = payload.get("text")
        if not isinstance(text, str):
            raise ConfigError("text に文字列を入れてください")

        flag = payload.get("html")
        if flag is None:
            is_html = looks_like_html(text)
        elif isinstance(flag, bool):
            is_html = flag
        else:
            raise ConfigError("html には真偽値を入れてください")

        extracted = preprocess(text, is_html=is_html, options=self.config.normalize)

        report = {
            "truncated": extracted.truncated,
            "source_chars": extracted.source_chars,
            "sent_chars": len(extracted.text),
            "dropped": {
                "elements": dict(extracted.stats.elements),
                "chars": dict(extracted.stats.chars),
            },
        }

        if not extracted.text.strip():
            # 無言で成功にしない。何も送らなかったことを呼び出し側に伝える
            return dict(report, text="", empty=True, model="", requested_model="",
                        substituted=False, elapsed_ms=0, language="")

        if not self.config.model:
            raise ConfigError(
                "モデルが指定されていません",
                "config/local.json の model を設定してください。",
            )

        languages = ("auto",) + tuple(prompts.LANGUAGE_NAMES)

        if task == "translate":
            target = self._choice(payload, "to", languages, "auto")
            source = self._choice(payload, "from", languages, "auto")
            if target == "auto":
                target = prompts.choose_target(
                    extracted.text, self.config.target_language, self.config.fallback_language
                )
            system, user = prompts.build_translate(
                extracted.text, target=target, source=source
            )
        elif task == "summarize":
            target = self._choice(payload, "lang", languages, "auto")
            length = self._choice(
                payload, "length", tuple(prompts.SUMMARY_LENGTHS), "short"
            )
            if target == "auto":
                # 要約は原文の言語のままが自然。訳し分けたいときは明示する
                target = prompts.detect_language(extracted.text)
            system, user = prompts.build_summarize(
                extracted.text, target=target, length=length
            )
        else:
            raise ConfigError(f"知らない仕事です: {task}")

        result = self.client.complete(system, user)

        # 返すのは文字列だけ。受け取る側は textContent 相当で描くこと
        return dict(
            report,
            text=prompts.clean_output(result.text),
            empty=False,
            language=target,
            model=result.model,
            requested_model=result.requested_model,
            substituted=result.substituted,
            elapsed_ms=result.elapsed_ms,
        )


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------


class _Handler(BaseHTTPRequestHandler):
    server_version = "ctrans"
    sys_version = ""            # Python のバージョンを名乗らない
    protocol_version = "HTTP/1.1"

    # -- 応答 ------------------------------------------------------------

    def _respond(self, status, payload, close=False):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        origin = self.headers.get("Origin")
        # /pair だけは、まだ許可していない Origin にも CORS を返す。
        # 返さないとブラウザ側が本文を読めず、断られた理由が拡張機能に伝わらない
        pairing_route = urlparse(self.path).path == "/pair"
        if origin and (origin in self.server.allowed_origins or pairing_route):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
        if close:
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    # -- 門番 ------------------------------------------------------------

    def _origin_allowed(self):
        """Origin が付いていないか、許可リストに完全一致するか。

        ブラウザのページからの fetch には必ず Origin が付く。
        つまり許可リストが空のあいだ、ページからの要求は一つも通らない。
        curl のような道具は Origin を付けないので、手元からは試せる。
        """
        origin = self.headers.get("Origin")
        return origin is None or origin in self.server.allowed_origins

    def _token_ok(self):
        header = self.headers.get("Authorization", "")
        prefix = "Bearer "
        if not header.startswith(prefix):
            return False
        # 文字列比較の時間差から token を推測されないようにする
        return secrets.compare_digest(header[len(prefix):], self.server.token)

    def _guard(self):
        if not self._origin_allowed():
            self._respond(
                403,
                _error(
                    "forbidden_origin",
                    "この Origin からは受け付けません",
                    "拡張機能の Origin を serve.allowed_origins に登録してください。",
                ),
                close=True,
            )
            return False
        if not self._token_ok():
            self._respond(
                401,
                _error(
                    "unauthorized",
                    "token が違います",
                    "ctrans serve が起動時に表示した token を "
                    "Authorization: Bearer で送ってください。",
                ),
                close=True,
            )
            return False
        return True

    # -- 経路 ------------------------------------------------------------

    def do_OPTIONS(self):
        origin = self.headers.get("Origin")
        # ペアリングの窓が開いている間は、まだ許可されていない Origin の
        # プリフライトも通す。通さないと /pair 本体が飛んでこない
        if origin and urlparse(self.path).path == "/pair" and self.server.pairing.is_open():
            self._preflight(origin)
            return
        if not origin or origin not in self.server.allowed_origins:
            self._respond(403, _error("forbidden_origin", "この Origin からは受け付けません"),
                          close=True)
            return
        self._preflight(origin)

    def _preflight(self, origin):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header("Vary", "Origin")
        self.send_header("Access-Control-Allow-Methods", "POST, GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "authorization, content-type")
        self.send_header("Access-Control-Max-Age", "600")
        if self.headers.get("Access-Control-Request-Private-Network") == "true":
            # 私設網への要求を許すのも、許可した Origin に対してだけ
            self.send_header("Access-Control-Allow-Private-Network", "true")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        if urlparse(self.path).path != "/health":
            self._respond(404, _error("not_found", "そのような経路はありません"), close=True)
            return
        if not self._guard():
            return
        try:
            self._respond(200, self.server.service.health())
        except TranslatorError as exc:
            self._respond(_STATUS.get(exc.exit_code, 500), _error_from(exc))

    #: 読み捨てる上限。これを超える申告は、付き合わずに切る
    DRAIN_LIMIT = 8 * 1024 * 1024
    DRAIN_CHUNK = 64 * 1024

    def _drain(self, length):
        """大きすぎる本文を、溜めずに読み捨てる。

        目的は「本文を LLM へ渡さない」ことと「メモリに溜めない」ことであって、
        受け取らないこと自体ではない。区切って捨てれば両方満たせる。
        """
        remaining = min(length, self.DRAIN_LIMIT)
        try:
            while remaining > 0:
                chunk = self.rfile.read(min(self.DRAIN_CHUNK, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
        except OSError:
            pass

    def _do_pair(self):
        """token を持たない要求を、人が開けた窓の間だけ受ける唯一の経路。

        本文は do_POST が既に読み切っている。中身は見ない。
        """
        origin = self.headers.get("Origin")
        if not origin:
            self._respond(400, _error("bad_request", "Origin がありません"), close=True)
            return
        try:
            validate_origin(origin)
        except TranslatorError as exc:
            self._respond(400, _error_from(exc), close=True)
            return

        try:
            decision = self.server.pairing.submit(origin)
        except RuntimeError:
            self._respond(
                409,
                _error("busy", "別のペアリングを処理中です", "少し待ってからやり直してください。"),
                close=True,
            )
            return

        if decision is None:
            self._respond(
                403,
                _error(
                    "pairing_closed",
                    "ペアリングを受け付けていません",
                    "ctrans の画面で「拡張機能を追加」を押してから、もう一度どうぞ。",
                ),
                close=True,
            )
            return
        if not decision:
            self._respond(
                403,
                _error("pairing_denied", "許可されませんでした", "画面で拒否されたか、時間切れです。"),
                close=True,
            )
            return

        self.server.allowed_origins.add(origin)
        # この経路だけは接続を使い回さない。人の応答を待つあいだに時間が空くうえ、
        # ここが壊れると「繋がりません」としか見えない形で失敗する
        self._respond(
            200, {"ok": True, "token": self.server.token, "origin": origin}, close=True
        )

    def do_POST(self):
        """本文は、断る場合でも必ず先に読み切る。

        読まずに応答して閉じると、まだ送信中の相手には接続断に見え、
        こちらが返した 401 も 403 も 413 も届かない。
        拡張機能からは「サービスに繋がりません」としか見えなくなる —
        実際にはきちんと断っているのに、である。
        """
        path = urlparse(self.path).path

        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0

        if length > self.server.max_request_bytes:
            self._drain(length)    # 溜めずに捨てる
            self._respond(
                413,
                _error(
                    "too_large",
                    f"本文が大きすぎます（上限 {self.server.max_request_bytes} バイト）",
                    "serve.max_request_bytes で変えられます。",
                ),
                close=True,
            )
            return

        raw = self.rfile.read(length) if length > 0 else b""

        if path == "/pair":
            # ここだけ token を求めない。理由は Pairing の説明を参照
            self._do_pair()
            return
        if path not in ("/translate", "/summarize"):
            self._respond(404, _error("not_found", "そのような経路はありません"), close=True)
            return
        if not self._guard():
            return
        if not raw:
            self._respond(400, _error("bad_request", "本文がありません"), close=True)
            return

        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            self._respond(400, _error("bad_request", "JSON として読めません"), close=True)
            return

        task = "translate" if path == "/translate" else "summarize"
        try:
            result = self.server.service.run(task, payload)
        except TranslatorError as exc:
            self._respond(_STATUS.get(exc.exit_code, 500), _error_from(exc))
            return
        self._respond(200, result)

    # -- 記録 ------------------------------------------------------------

    def log_message(self, fmt, *args):
        # 既定の書式には本文が入らない。経路と状態だけが残る（第5節）
        write_log("ctrans serve: %s\n" % (fmt % args))

    def log_error(self, fmt, *args):
        write_log("ctrans serve: %s\n" % (fmt % args))

    def handle_one_request(self):
        """記録の失敗で接続を落とさないための囲い。

        log_message は上で守ってあるが、他にも標準エラーへ書く経路がある
        （BaseHTTPRequestHandler 自身の例外報告など）。
        待ち受けが無言で死ぬ壊れ方を二度と作らないよう、ここで受け止める。
        """
        try:
            super().handle_one_request()
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except Exception:
            self.close_connection = True
            write_log("ctrans serve: 要求の処理に失敗しました\n")


# --------------------------------------------------------------------------
# 起動
# --------------------------------------------------------------------------


def build_server(config, *, port=None, token=None, allowed_origins=None):
    """待ち受けを用意して返す。まだ受け付けは始めない（試験のため）。"""
    if allowed_origins:
        for origin in allowed_origins:
            validate_origin(origin)
        origins = tuple(allowed_origins)
    else:
        origins = config.serve.allowed_origins

    explicit = token or config.serve.token
    resolved = explicit or secrets.token_urlsafe(32)

    server = ThreadingHTTPServer(
        (LOOPBACK, config.serve.port if port is None else port), _Handler
    )
    server.daemon_threads = True
    server.service = TranslationService(config)
    server.token = resolved
    server.token_generated = not explicit
    # ペアリングで増えるので集合。frozenset にしない
    server.allowed_origins = set(origins)
    server.max_request_bytes = config.serve.max_request_bytes
    server.pairing = Pairing()
    return server


def serve(config, *, port=None, token=None, allowed_origins=None, stream=None):
    """受け付けを始める。Ctrl-C まで戻らない。"""
    server = build_server(
        config, port=port, token=token, allowed_origins=allowed_origins
    )
    host, bound = server.server_address[0], server.server_address[1]

    def say(line):
        if stream is None:
            write_log(f"ctrans serve: {line}\n")   # 書けない環境では黙る
        else:
            stream.write(f"ctrans serve: {line}\n")

    say(f"http://{host}:{bound} で待ち受けます（{LOOPBACK} のみ。外へは開きません）")
    say(f"推論先 {config.endpoint} / モデル {config.model or '(未設定)'}")
    if server.token_generated:
        say(f"token: {server.token}")
        say("  ↑ 拡張機能の設定に貼ってください。起動のたびに変わります。")
        say("  固定したいときは config/local.json の serve.token に書きます。")
    else:
        say("token: 設定から読みました")
    if server.allowed_origins:
        for origin in sorted(server.allowed_origins):
            say(f"許可 Origin: {origin}")
    else:
        say("許可 Origin: 未設定 — Origin の付いた要求（ブラウザ）はすべて拒否します")

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        say("止めます")
    finally:
        server.shutdown()
        server.server_close()
    return 0
