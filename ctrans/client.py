"""OpenAI 互換エンドポイントへの薄い往復。

CLAUDE.md 第4節「翻訳経路の絶対条件」をこの層で守る。

    1. ツール／関数呼び出しを与えない
       — build_payload が組み立てるキーは allowlist で固定してあり、
         tools を足そうとするとその場で落ちる。「渡さない」ではなく「渡す口が無い」
    2. ネットワークアクセスを持たせない
    3. ファイルシステムへのアクセスを持たせない
       — この module が触る外界は、設定された推論エンドポイント一つだけ
    4. 会話履歴・メモリを持たせない
       — InferenceClient の属性は config のみ（__slots__ で固定）。
         complete() は毎回 messages を組み立て直し、結果をどこにも溜めない
    5. 他のセッションと推論コンテキストを共有しない
       — 共有しているのはサーバーのアドレスまで

依存は標準ライブラリのみ。requests は入っているが、
持ち運ぶ先の環境に何が入っているか分からないので使わない。
"""

import json
import re
import socket
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from urllib.parse import urlparse

from .errors import (
    BadResponse,
    ConfigError,
    ModelNotLoaded,
    RequestTimeout,
    ServerUnreachable,
    TranslatorError,
)

#: リクエストボディに載せてよいキー。ここに tools / functions / tool_choice は無い。
#: 増やすときは、それが第4節の条件を破らないかを必ず確認すること
_ALLOWED_PAYLOAD_KEYS = frozenset({"model", "messages", "temperature", "stream"})

_ERROR_BODY_LIMIT = 2048

#: llama-server が読み込み中に返す本文。待てば終わる状態を、ロード忘れと混同しない
_LOADING = re.compile(r"loading model|model is loading|読み込み中", re.IGNORECASE)


@dataclass(frozen=True)
class ChatResult:
    text: str
    #: サーバーが名乗ったモデル
    model: str
    #: こちらが要求したモデル。食い違ったら呼び出し側が知らせる
    requested_model: str
    usage: dict
    elapsed_ms: int

    @property
    def substituted(self):
        """要求と違うモデルが答えたか。"""
        return bool(self.model) and self.model != self.requested_model


class _HttpFailure(Exception):
    """内部用。HTTP のステータスとボディを呼び出し元まで運ぶだけ。"""

    def __init__(self, status, body):
        super().__init__(f"HTTP {status}")
        self.status = status
        self.body = body


def build_payload(model, system, user, temperature):
    """リクエストボディを組み立てる。純粋関数。

    最後の検査は形骸ではない。将来ここに tools を足す変更が入ったとき、
    試験を通す前にこの関数自身が落ちる。
    """
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": temperature,
        "stream": False,
    }
    extra = set(payload) - _ALLOWED_PAYLOAD_KEYS
    if extra:
        raise AssertionError(
            f"翻訳経路に許されないキーが混ざっています: {sorted(extra)} "
            "(CLAUDE.md 第4節)"
        )
    return payload


def _extract_message(body):
    """サーバーのエラーボディから、人が読める一行を取り出す。"""
    try:
        data = json.loads(body)
    except (ValueError, TypeError):
        return body.strip()[:200]
    error = data.get("error") if isinstance(data, dict) else None
    if isinstance(error, dict):
        return str(error.get("message", ""))[:200]
    if isinstance(error, str):
        return error[:200]
    return body.strip()[:200]


class InferenceClient:
    """ステートレス。呼ぶたびに一往復し、何も覚えない。"""

    __slots__ = ("config",)

    def __init__(self, config):
        self.config = config

    # -- 接続 ------------------------------------------------------------

    def _probe(self):
        """TCP が繋がるかだけを、短いタイムアウトで先に確かめる。

        urllib のタイムアウトは接続と読み取りを区別しない。
        ローカル生成は読み取りに数分かかることがあるので読み取り側は長く取るが、
        その値で接続まで待つと、サーバーが落ちているときに何分も無反応になる。
        先に TCP だけ叩いて分けておく。
        """
        parsed = urlparse(self.config.endpoint)
        host = parsed.hostname or "localhost"
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        try:
            socket.create_connection((host, port), timeout=self.config.connect_timeout_s).close()
        except socket.timeout:
            raise RequestTimeout(
                f"{host}:{port} への接続が {self.config.connect_timeout_s} 秒で完了しませんでした",
                "connect_timeout_s を伸ばすか、エンドポイントの宛先を確認してください。",
                phase="connect",
            )
        except socket.gaierror as exc:
            raise ServerUnreachable(
                f"ホスト名を解決できません: {host}",
                f"endpoint の綴りを確認してください（{exc}）。",
            )
        except OSError as exc:
            # どの実装を指しているかは endpoint からは分からない。両方の起こし方を出す
            raise ServerUnreachable(
                f"推論サーバーに接続できません: {host}:{port}",
                "推論サーバーが起動しているか確認してください。"
                "LM Studio なら Developer タブでサーバーを開始、"
                f"llama-server なら --port {port} を付けて起動します。"
                f"（{exc.__class__.__name__}: {exc}）",
            )

    def _open(self, url, payload=None):
        """一往復して JSON を返す。HTTP のエラーは _HttpFailure として投げ直す。"""
        self._probe()

        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        request = urllib.request.Request(url, data=data, method="POST" if data else "GET")
        request.add_header("Accept", "application/json")
        if data is not None:
            request.add_header("Content-Type", "application/json")
        if self.config.api_key:
            # LM Studio は鍵を見ないが、互換のために送れるようにしてある
            request.add_header("Authorization", f"Bearer {self.config.api_key}")

        try:
            with urllib.request.urlopen(request, timeout=self.config.read_timeout_s) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            body = ""
            try:
                body = exc.read()[:_ERROR_BODY_LIMIT].decode("utf-8", "replace")
            except Exception:
                pass
            raise _HttpFailure(exc.code, body)
        except urllib.error.URLError as exc:
            reason = exc.reason
            if isinstance(reason, (socket.timeout, TimeoutError)):
                raise RequestTimeout(
                    f"応答が {self.config.read_timeout_s} 秒で返りませんでした",
                    "モデルが大きいか、入力が長すぎます。read_timeout_s を伸ばすか、"
                    "max_input_chars を下げてください。",
                    phase="read",
                )
            raise ServerUnreachable(
                f"推論サーバーへの要求が失敗しました: {url}", str(reason)
            )
        except (socket.timeout, TimeoutError):
            raise RequestTimeout(
                f"応答が {self.config.read_timeout_s} 秒で返りませんでした",
                "モデルが大きいか、入力が長すぎます。read_timeout_s を伸ばしてください。",
                phase="read",
            )

        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise BadResponse(
                f"応答を JSON として読めませんでした: {url}",
                f"OpenAI 互換のエンドポイントを指しているか確認してください（{exc}）。",
            )

    # -- 公開 ------------------------------------------------------------

    def list_models(self):
        """/v1/models が返すモデル ID の一覧。"""
        try:
            data = self._open(self.config.models_url)
        except _HttpFailure as failure:
            raise BadResponse(
                f"モデル一覧を取得できませんでした (HTTP {failure.status})",
                _extract_message(failure.body),
            )
        entries = data.get("data") if isinstance(data, dict) else None
        if not isinstance(entries, list):
            raise BadResponse("モデル一覧の形式が OpenAI 互換ではありません")
        return [str(e.get("id")) for e in entries if isinstance(e, dict) and e.get("id")]

    def resolve_model(self):
        """要求に載せるモデル名を決める。毎回サーバーに尋ねて突き合わせる。

        ## なぜ突き合わせるのか

        **llama-server は要求の model 欄を見ない。** 1プロセス1モデルなので、
        何を書いて送っても、ロードしている物で答える。
        つまり設定に Qwen3-4B と書いてあっても、実際に載っているのが
        LFM2.5-1.2B なら、黙って 1.2B が訳す。エラーは出ない。

        これは第5節の「無言の失敗を作らない」に反する。
        だから送る前に /v1/models と突き合わせ、無ければ止める。
        loopback への GET が一回増えるが、生成に数百ミリ秒かかる相手なので釣り合う。

        ## "auto" は何をするか

        あちらの /v1/models が返す id は、既定で GGUF のパスや HF のリポジトリ名になる。
        `LiquidAI/LFM2.5-1.2B-JP-202606-GGUF:Q4_K_M` のような文字列を
        設定へ書き写させるのは筋が悪いので、"auto" と書けば
        **提供されている唯一のモデル**を使う、という逃げ道を用意してある。

        暗黙の代替ではない。"auto" と書いた人だけがこの経路に入る。
        候補が複数あるときは選ばずに落とす — 黙って一つ目を使うと、
        別のモデルで訳されていたことに気づけない。

        ここで覚えて使い回さないのは、クライアントに状態を持たせないため。
        """
        wanted = self.config.model
        if not wanted:
            raise ConfigError(
                "モデルが指定されていません",
                'config/local.json の model を設定するか、"auto" と書いてください。',
            )

        try:
            available = self.list_models()
        except TranslatorError:
            # 一覧を出さないサーバーもありうる。"auto" は成り立たないので落とし、
            # 名前を明示した人の指定はそのまま尊重する（代替はしない）
            if wanted == "auto":
                raise
            return wanted

        if not available:
            raise ModelNotLoaded(
                "推論サーバーにモデルが一つもロードされていません",
                "LM Studio でモデルをロードするか、llama-server を起動してください。",
            )

        if wanted == "auto":
            if len(available) > 1:
                listed = "\n     ".join(available[:10])
                raise ConfigError(
                    f'model が "auto" ですが、サーバーは {len(available)} 個のモデルを提供しています',
                    "どれを使うかは選べません。model に次のいずれかを書いてください:\n"
                    f"     {listed}",
                )
            return available[0]

        if wanted not in available:
            listed = "\n     ".join(available[:10])
            raise ModelNotLoaded(
                f"モデル {wanted!r} は、この推論サーバーにありません",
                "指定した物と違うモデルで訳されるのを避けるため、ここで止めています。\n"
                '   model を "auto" にするか、次のいずれかを書いてください:\n'
                f"     {listed}",
            )
        return wanted

    def complete(self, system, user):
        """一往復。履歴は持たない — messages はこの呼び出しの中だけで作られる。"""
        requested = self.resolve_model()
        payload = build_payload(requested, system, user, self.config.temperature)

        started = time.monotonic()
        try:
            data = self._open(self.config.chat_url, payload)
        except _HttpFailure as failure:
            raise self._classify(failure)
        elapsed_ms = int((time.monotonic() - started) * 1000)

        choices = data.get("choices") if isinstance(data, dict) else None
        if not isinstance(choices, list) or not choices:
            raise BadResponse(
                "応答に choices がありません",
                "OpenAI 互換のチャット API を指しているか確認してください。",
            )
        message = choices[0].get("message") or {}
        text = message.get("content")
        if not isinstance(text, str):
            raise BadResponse("応答の message.content が文字列ではありません")

        return ChatResult(
            text=text,
            model=str(data.get("model") or requested),
            requested_model=requested,
            usage=data.get("usage") or {},
            elapsed_ms=elapsed_ms,
        )

    # -- エラーの切り分け --------------------------------------------------

    def _classify(self, failure):
        """HTTP エラーを、利用者が打つ手の違う型へ振り分ける。

        モデル未ロードとそれ以外の 4xx は、ステータスだけでは区別できない。
        LM Studio が実際に返す本文は未確認（サーバーを起動しないと分からない）のため、
        /v1/models と突き合わせて判定している — 一覧に無ければモデル未ロード。
        """
        detail = _extract_message(failure.body)

        if failure.status in (400, 404, 422, 503):
            # llama-server は読み込み中に 503 と "Loading model" を返す。
            # これは「ロードし忘れ」ではなく「待てば終わる」ので、打つ手が違う
            if _LOADING.search(detail):
                raise ModelNotLoaded(
                    "推論サーバーがモデルを読み込み中です",
                    "読み込みが終わるまで待ってから、もう一度実行してください。",
                )

            try:
                available = self.list_models()
            except Exception:
                available = None

            if available is not None:
                if not available:
                    raise ModelNotLoaded(
                        "推論サーバーにモデルが一つもロードされていません",
                        "LM Studio または llama-server でモデルをロードしてください。",
                    )
                # "auto" のときは一覧から選んで送っている。名前の不一致では説明がつかない
                if self.config.model != "auto" and self.config.model not in available:
                    listed = "\n     ".join(available[:10])
                    raise ModelNotLoaded(
                        f"モデル {self.config.model!r} は使える状態にありません",
                        "ロードするか、設定の model を次のいずれかにしてください"
                        "（単一モデルのサーバーなら \"auto\" でも構いません）:\n"
                        f"     {listed}",
                    )

        if failure.status >= 500:
            raise BadResponse(
                f"推論サーバーが {failure.status} を返しました", detail
            )
        raise BadResponse(f"要求が拒否されました (HTTP {failure.status})", detail)
