"""設定の読み込み。

CLAUDE.md 第2節: エンドポイントは必ず外出しする。ハードコード禁止。
CLAUDE.md 第3節: マシン共通の部分と、マシン固有の部分を分ける。

読む順序は以下で、後のものが前のものを上書きする。

    1. このファイル内の DEFAULTS      — 設定ファイルが一つも無くても動くための最低限
    2. config/default.json           — マシン共通。VCS に入れる
    3. config/local.json             — マシン固有。VCS に入れない
    4. OS のユーザ設定ディレクトリ    — 複数のチェックアウトで共有したいとき
    5. 環境変数 CTRANS_*
    6. コマンドライン引数

パスは OS ごとに導出する。区切り文字もホームディレクトリの位置も直書きしない。

知らないキーが書かれていたらエラーにする。綴りを間違えた設定が黙って無視され、
既定値のまま動き続けるのが一番たちが悪い（第5節「無言の失敗を作らない」）。
"""

import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

from .errors import ConfigError
from .preprocess import Options
from .prompts import LANGUAGE_NAMES

APP_NAME = "ctrans"

DEFAULTS = {
    "endpoint": "http://localhost:1234/v1",
    "api_key": "",
    "model": "",
    "connect_timeout_s": 5.0,
    "read_timeout_s": 180.0,
    "temperature": 0.2,
    "max_input_chars": 12000,
    # 出力言語を "auto" にしたときの行き先。
    # 入力が target_language なら fallback_language へ、そうでなければ target_language へ
    "target_language": "ja",
    "fallback_language": "en",
    "normalize": {
        "nfkc": True,
        "strip_variation_selectors": True,
        "mixed_script_fold": True,
    },
    "log_body": False,
    "serve": {
        "port": 8765,
        # 空なら起動のたびに生成する。設定に書けば固定できる
        "token": "",
        # 空のままだと、Origin 付きの要求はすべて拒否される。
        # ブラウザのページからの fetch には必ず Origin が付くので、
        # 拡張の ID を登録するまでどのページからも通らない
        "allowed_origins": [],
        "max_request_bytes": 2000000,
    },
}

# キー名 → 期待する型。入れ子は dict で表す
_SCHEMA = {
    "endpoint": str,
    "api_key": str,
    "model": str,
    "connect_timeout_s": float,
    "read_timeout_s": float,
    "temperature": float,
    "max_input_chars": int,
    "log_body": bool,
    "target_language": str,
    "fallback_language": str,
    "normalize": {
        "nfkc": bool,
        "strip_variation_selectors": bool,
        "mixed_script_fold": bool,
    },
    "serve": {
        "port": int,
        "token": str,
        "allowed_origins": list,
        "max_request_bytes": int,
    },
}

# 環境変数名 → 設定のパス
_ENV = {
    "CTRANS_ENDPOINT": ("endpoint",),
    "CTRANS_API_KEY": ("api_key",),
    "CTRANS_MODEL": ("model",),
    "CTRANS_CONNECT_TIMEOUT_S": ("connect_timeout_s",),
    "CTRANS_READ_TIMEOUT_S": ("read_timeout_s",),
    "CTRANS_TEMPERATURE": ("temperature",),
    "CTRANS_MAX_INPUT_CHARS": ("max_input_chars",),
    "CTRANS_TARGET_LANGUAGE": ("target_language",),
    "CTRANS_FALLBACK_LANGUAGE": ("fallback_language",),
    "CTRANS_LOG_BODY": ("log_body",),
    "CTRANS_NORMALIZE_NFKC": ("normalize", "nfkc"),
    "CTRANS_NORMALIZE_STRIP_VARIATION_SELECTORS": ("normalize", "strip_variation_selectors"),
    "CTRANS_NORMALIZE_MIXED_SCRIPT_FOLD": ("normalize", "mixed_script_fold"),
    "CTRANS_SERVE_PORT": ("serve", "port"),
    "CTRANS_SERVE_TOKEN": ("serve", "token"),
    "CTRANS_SERVE_ALLOWED_ORIGINS": ("serve", "allowed_origins"),
    "CTRANS_SERVE_MAX_REQUEST_BYTES": ("serve", "max_request_bytes"),
}

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


# --------------------------------------------------------------------------
# 置き場所
# --------------------------------------------------------------------------


def repo_config_dir():
    """このチェックアウトに同梱された config/ の位置。"""
    return Path(__file__).resolve().parent.parent / "config"


def user_config_dir():
    """OS ごとのユーザ設定ディレクトリ。

    パスを直書きしないための一箇所。ここ以外で環境変数 APPDATA や
    ~/Library を参照しないこと。
    """
    if sys.platform == "win32":
        base = os.environ.get("APPDATA")
        root = Path(base) if base else Path.home() / "AppData" / "Roaming"
    elif sys.platform == "darwin":
        root = Path.home() / "Library" / "Application Support"
    else:
        base = os.environ.get("XDG_CONFIG_HOME")
        root = Path(base) if base else Path.home() / ".config"
    return root / APP_NAME


# --------------------------------------------------------------------------
# 組み立て
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class ServeOptions:
    """127.0.0.1 に開くサービスの設定。

    host を持たないのは意図的である。待ち受け先は 127.0.0.1 に固定してあり、
    設定でも引数でも外へ開けない。開けてよい場面が思いつかないものに
    つまみを付けると、いつか誰かが回す。
    """

    port: int = 8765
    #: 空なら起動のたびに生成する
    token: str = ""
    #: chrome-extension:// や moz-extension:// を完全一致で並べる
    allowed_origins: tuple = field(default_factory=tuple)
    max_request_bytes: int = 2000000


@dataclass(frozen=True)
class Config:
    endpoint: str
    api_key: str
    model: str
    connect_timeout_s: float
    read_timeout_s: float
    temperature: float
    max_input_chars: int
    log_body: bool
    target_language: str
    fallback_language: str
    normalize: Options
    serve: ServeOptions
    #: どのファイル・どの環境変数から読んだか。check サブコマンドが表示する
    sources: tuple = field(default_factory=tuple)

    @property
    def chat_url(self):
        return self.endpoint.rstrip("/") + "/chat/completions"

    @property
    def models_url(self):
        return self.endpoint.rstrip("/") + "/models"


def _deep_merge(base, overlay, path=()):
    """overlay を base に重ねる。知らないキーはエラー。"""
    merged = dict(base)
    for key, value in overlay.items():
        here = path + (key,)
        expected = _lookup_schema(here)
        if expected is None:
            dotted = ".".join(here)
            raise ConfigError(
                f"設定に知らないキーがあります: {dotted}",
                "綴りを確認してください。既知のキーは config/default.json を参照。",
            )
        if isinstance(expected, dict):
            if not isinstance(value, dict):
                raise ConfigError(f"設定 {'.'.join(here)} は table である必要があります")
            merged[key] = _deep_merge(base.get(key, {}), value, here)
        else:
            merged[key] = value
    return merged


def _lookup_schema(path):
    node = _SCHEMA
    for key in path:
        if not isinstance(node, dict) or key not in node:
            return None
        node = node[key]
    return node


def _coerce(path, raw):
    """環境変数の文字列を、スキーマの型へ寄せる。"""
    expected = _lookup_schema(path)
    dotted = ".".join(path)
    if expected is bool:
        low = raw.strip().lower()
        if low in _TRUE:
            return True
        if low in _FALSE:
            return False
        raise ConfigError(f"{dotted} には真偽値を指定してください（受け取った値: {raw!r}）")
    if expected is list:
        # 環境変数で並びを渡すときはコンマ区切り
        return [item.strip() for item in raw.split(",") if item.strip()]
    if expected is int:
        try:
            return int(raw)
        except ValueError:
            raise ConfigError(f"{dotted} には整数を指定してください（受け取った値: {raw!r}）")
    if expected is float:
        try:
            return float(raw)
        except ValueError:
            raise ConfigError(f"{dotted} には数値を指定してください（受け取った値: {raw!r}）")
    return raw


def _set_path(tree, path, value):
    node = tree
    for key in path[:-1]:
        node = node.setdefault(key, {})
    node[path[-1]] = value


def _get_path(tree, path):
    node = tree
    for key in path:
        if not isinstance(node, dict) or key not in node:
            return {}
        node = node[key]
    return node


def _read_json(path):
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"設定ファイルを読めません: {path}", str(exc))
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ConfigError(
            f"設定ファイルの JSON が壊れています: {path}",
            f"{exc.lineno} 行 {exc.colno} 桁: {exc.msg}",
        )
    if not isinstance(data, dict):
        raise ConfigError(f"設定ファイルの最上位は object である必要があります: {path}")
    return data


def _validate(tree):
    """型と値域。推論を始める前に落とす。"""
    scheme = urlparse(tree["endpoint"]).scheme
    if scheme not in ("http", "https"):
        raise ConfigError(
            f"endpoint は http か https である必要があります: {tree['endpoint']!r}",
            "例: http://localhost:1234/v1",
        )
    for key in ("connect_timeout_s", "read_timeout_s"):
        if not isinstance(tree[key], (int, float)) or tree[key] <= 0:
            raise ConfigError(f"{key} は正の数である必要があります（受け取った値: {tree[key]!r}）")
    if not isinstance(tree["max_input_chars"], int) or tree["max_input_chars"] < 0:
        raise ConfigError("max_input_chars は 0 以上の整数である必要があります")
    if not isinstance(tree["temperature"], (int, float)) or not 0.0 <= tree["temperature"] <= 2.0:
        raise ConfigError("temperature は 0.0〜2.0 の範囲で指定してください")

    for key in ("target_language", "fallback_language"):
        if tree[key] not in LANGUAGE_NAMES:
            listed = ", ".join(sorted(LANGUAGE_NAMES))
            raise ConfigError(
                f"{key} に使えない言語です: {tree[key]!r}",
                f"次のいずれかを指定してください: {listed}",
            )
    if tree["target_language"] == tree["fallback_language"]:
        raise ConfigError(
            "target_language と fallback_language が同じです",
            '出力言語を "auto" にしたとき、行き先が決まらなくなります。',
        )

    serve = tree["serve"]
    if not isinstance(serve["port"], int) or not 0 <= serve["port"] <= 65535:
        raise ConfigError("serve.port は 0〜65535 の整数である必要があります")
    if not isinstance(serve["max_request_bytes"], int) or serve["max_request_bytes"] <= 0:
        raise ConfigError("serve.max_request_bytes は正の整数である必要があります")
    if not isinstance(serve["allowed_origins"], list):
        raise ConfigError("serve.allowed_origins は文字列の並びである必要があります")
    for origin in serve["allowed_origins"]:
        validate_origin(origin)


#: 許可リストに書いてよい Origin の scheme。
#: http/https を含めていないのは、任意の Web ページを許可する設定を
#: うっかり書けないようにするため（拡張機能からのみ使う想定）
_ORIGIN_SCHEMES = ("chrome-extension", "moz-extension", "safari-web-extension")


def validate_origin(origin):
    """許可リストに書ける Origin かを確かめる。serve.py からも呼ぶ。"""
    if not isinstance(origin, str):
        raise ConfigError("serve.allowed_origins の要素は文字列である必要があります")
    parsed = urlparse(origin)
    if parsed.scheme not in _ORIGIN_SCHEMES:
        raise ConfigError(
            f"許可できない Origin です: {origin!r}",
            "拡張機能の Origin だけを書いてください"
            f"（{'://, '.join(_ORIGIN_SCHEMES)}://）。",
        )
    if not parsed.netloc or parsed.path or parsed.query or parsed.fragment:
        raise ConfigError(
            f"Origin は scheme://host の形で書いてください: {origin!r}",
            "末尾の / やパスを付けない。ブラウザが送る Origin と完全一致させます。",
        )
    # 拡張機能の ID は Chrome が [a-p]{32}、Firefox が UUID。どちらもこの字種に収まる。
    # 空白や日本語が通ると、雛形の「ここに ID」がそのまま設定に残り、
    # 一致しない許可が並んでいることに誰も気づかない
    if not re.fullmatch(r"[A-Za-z0-9._-]+", parsed.netloc):
        raise ConfigError(
            f"Origin のホスト部に使えない文字があります: {origin!r}",
            "拡張機能を読み込むと表示される ID を、そのまま貼ってください"
            "（設定画面にも出しています）。",
        )


def write_local(values, *, repo_dir=None):
    """マシン固有の設定を config/local.json へ書く。

    GUI から呼ぶ。人に JSON を書かせないための一箇所である。
    既にある内容へ重ねてから書き戻すので、GUI が知らないキーは消えない。

    書く前に load() と同じ検証を通す。壊れた値を書き込んでから
    次の起動で落ちる、という順序にしない。
    """
    repo_dir = repo_config_dir() if repo_dir is None else Path(repo_dir)
    path = repo_dir / "local.json"

    current = _read_json(path) if path.exists() else {}
    merged = _deep_merge(json.loads(json.dumps(DEFAULTS)), current)
    merged = _deep_merge(merged, values)
    _validate(merged)

    # 既定値と同じものまで書き戻さない。差分だけを残す
    written = _differences(json.loads(json.dumps(DEFAULTS)), _deep_merge(current, values))
    repo_dir.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(written, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return path


def _differences(defaults, tree):
    out = {}
    for key, value in tree.items():
        if isinstance(value, dict):
            inner = _differences(defaults.get(key, {}), value)
            if inner:
                out[key] = inner
        elif defaults.get(key) != value:
            out[key] = value
    return out


def load(*, explicit_path=None, env=None, overrides=None, repo_dir=None, user_dir=None):
    """設定を読む。

    引数はすべて差し替え可能にしてある — 試験が実際のホームディレクトリや
    環境変数に触れずに済むようにするため。
    """
    env = os.environ if env is None else env
    repo_dir = repo_config_dir() if repo_dir is None else Path(repo_dir)
    user_dir = user_config_dir() if user_dir is None else Path(user_dir)

    tree = json.loads(json.dumps(DEFAULTS))   # 深いコピー
    sources = ["組み込みの既定値"]

    candidates = [repo_dir / "default.json", repo_dir / "local.json", user_dir / "config.json"]
    if explicit_path is None and env.get("CTRANS_CONFIG"):
        explicit_path = env["CTRANS_CONFIG"]
    if explicit_path:
        path = Path(explicit_path)
        if not path.exists():
            raise ConfigError(f"指定された設定ファイルがありません: {path}")
        candidates.append(path)

    for path in candidates:
        if path.exists():
            tree = _deep_merge(tree, _read_json(path))
            sources.append(str(path))

    for name, path in _ENV.items():
        if name in env and env[name] != "":
            _set_path(tree, path, _coerce(path, env[name]))
            sources.append(f"環境変数 {name}")

    if overrides:
        for path, value in overrides.items():
            key = path if isinstance(path, tuple) else (path,)
            expected = _lookup_schema(key)
            if expected is None:
                raise ConfigError(f"知らない設定キーです: {'.'.join(key)}")
            if isinstance(expected, dict):
                # 節をまるごと渡されたときは重ねる。置き換えると、
                # 渡されなかった隣のキー（serve.port など）が消える
                if not isinstance(value, dict):
                    raise ConfigError(f"設定 {'.'.join(key)} は table である必要があります")
                _set_path(tree, key, _deep_merge(_get_path(tree, key), value, key))
            else:
                _set_path(tree, key, value)
            sources.append(f"コマンドライン引数 --{key[-1].replace('_', '-')}")

    _validate(tree)

    return Config(
        endpoint=tree["endpoint"],
        api_key=tree["api_key"],
        model=tree["model"],
        connect_timeout_s=float(tree["connect_timeout_s"]),
        read_timeout_s=float(tree["read_timeout_s"]),
        temperature=float(tree["temperature"]),
        max_input_chars=int(tree["max_input_chars"]),
        log_body=bool(tree["log_body"]),
        target_language=tree["target_language"],
        fallback_language=tree["fallback_language"],
        normalize=Options(
            nfkc=tree["normalize"]["nfkc"],
            strip_variation_selectors=tree["normalize"]["strip_variation_selectors"],
            mixed_script_fold=tree["normalize"]["mixed_script_fold"],
            max_chars=int(tree["max_input_chars"]),
        ),
        serve=ServeOptions(
            port=int(tree["serve"]["port"]),
            token=tree["serve"]["token"],
            allowed_origins=tuple(tree["serve"]["allowed_origins"]),
            max_request_bytes=int(tree["serve"]["max_request_bytes"]),
        ),
        sources=tuple(sources),
    )
