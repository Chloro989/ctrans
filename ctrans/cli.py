"""コマンドライン。標準入力またはファイルを受け、標準出力へ返す。

    python -m ctrans translate README.md --to en
    type page.html | python -m ctrans translate --html --to ja
    python -m ctrans summarize article.txt --lang ja --length short
    python -m ctrans translate page.html --html --dry-run
    python -m ctrans check

標準出力に出るのは結果本文だけにしてある。診断は標準エラーへ回す —
パイプで次のコマンドへ繋いだときに、警告が本文に混ざらないようにするため。

--dry-run はネットワークに一切触れない。前処理が効いているかを目で確かめるための口で、
LLM に渡る直前の文字列をそのまま出す。
"""

import argparse
import sys

from . import config as config_module
from . import prompts
from .client import InferenceClient
from .errors import ConfigError, TranslatorError
from .preprocess import looks_like_html, preprocess


def _force_utf8():
    """Windows の既定コードページ (cp932) で日本語が落ちるのを防ぐ。

    OS 判定を書かずに済ませている。UTF-8 で困る環境が無いため、無条件に揃える。
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass


def _warn(message):
    print(f"ctrans: {message}", file=sys.stderr)


# --------------------------------------------------------------------------
# 入力
# --------------------------------------------------------------------------


def _read_source(path, encoding):
    """ファイルまたは標準入力からテキストを読む。

    文字コードを推測して黙って読み替えることはしない。
    化けた本文をそのまま翻訳に流すと、原因の分からない出力になる。
    """
    if path in (None, "-"):
        data = sys.stdin.buffer.read()
        origin = "標準入力"
    else:
        try:
            with open(path, "rb") as handle:
                data = handle.read()
        except OSError as exc:
            raise ConfigError(f"入力を読めません: {path}", str(exc))
        origin = path

    try:
        return data.decode(encoding)
    except UnicodeDecodeError as exc:
        raise ConfigError(
            f"{origin} を {encoding} として読めませんでした（{exc.start} バイト目）",
            "--encoding で文字コードを指定してください（例: --encoding cp932）。",
        )


def _is_html(args, path, text):
    if args.html:
        return True
    if args.text:
        return False
    if path and path != "-" and path.lower().endswith((".html", ".htm", ".xhtml")):
        return True
    return looks_like_html(text)


# --------------------------------------------------------------------------
# 引数
# --------------------------------------------------------------------------


def _common(parser):
    parser.add_argument("path", nargs="?", help="入力ファイル。省略または - で標準入力")
    parser.add_argument("--encoding", default="utf-8", help="入力の文字コード（既定 utf-8）")

    group = parser.add_mutually_exclusive_group()
    group.add_argument("--html", action="store_true", help="入力を HTML として扱う")
    group.add_argument("--text", action="store_true", help="入力をプレーンテキストとして扱う")

    parser.add_argument("--config", help="設定ファイルのパス")
    parser.add_argument("--endpoint", help="推論エンドポイント（設定を上書き）")
    parser.add_argument("--model", help="モデル ID（設定を上書き）")
    parser.add_argument("--connect-timeout", type=float, dest="connect_timeout")
    parser.add_argument("--read-timeout", type=float, dest="read_timeout")
    parser.add_argument("--temperature", type=float)
    parser.add_argument("--max-chars", type=int, dest="max_chars", help="LLM に渡す最大文字数")

    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="LLM に渡る直前のテキストだけを出力する（通信しない）",
    )
    parser.add_argument(
        "--show-prompt",
        action="store_true",
        help="--dry-run のとき、システムプロンプトも出力する",
    )
    parser.add_argument("--nonce", help="区切りの id を固定する（再現性が要るとき用）")
    parser.add_argument("-v", "--verbose", action="store_true", help="前処理の内訳を標準エラーへ")


def _build_parser():
    parser = argparse.ArgumentParser(
        prog="ctrans",
        description="ローカル LLM で翻訳・要約する。",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    languages = ["auto"] + list(prompts.LANGUAGE_NAMES)

    translate = subparsers.add_parser("translate", help="翻訳する")
    translate.add_argument(
        "--to",
        default="auto",
        choices=languages,
        help="出力言語。auto は、入力が target_language ならその控えへ、"
             "そうでなければ target_language へ（設定で決まる）",
    )
    translate.add_argument("--from", dest="source", default="auto", choices=languages)
    _common(translate)

    summarize = subparsers.add_parser("summarize", help="要約する")
    summarize.add_argument("--lang", default="auto", choices=languages, help="出力言語")
    summarize.add_argument("--length", default="short", choices=["short", "medium", "long"])
    _common(summarize)

    check = subparsers.add_parser("check", help="設定と推論サーバーの疎通を確かめる")
    check.add_argument("--config")
    check.add_argument("--endpoint")
    check.add_argument("--model")

    serve = subparsers.add_parser(
        "serve", help="127.0.0.1 にだけ開くサービスを起動する（ブラウザ拡張の相手）"
    )
    serve.add_argument("--config")
    serve.add_argument("--endpoint")
    serve.add_argument("--model")
    serve.add_argument("--port", type=int, help="待ち受けポート（既定 8765）")
    serve.add_argument("--token", help="固定の token。省略すると起動のたびに生成する")
    serve.add_argument(
        "--allow-origin",
        action="append",
        dest="allow_origin",
        metavar="ORIGIN",
        help="受け付ける拡張機能の Origin。複数回指定できる",
    )

    window = subparsers.add_parser(
        "gui", help="設定と起動の画面を開く（端末を使わずに一通り済ませる）"
    )
    window.add_argument("--config")

    return parser


def _overrides(args):
    mapping = {
        "endpoint": ("endpoint",),
        "model": ("model",),
        "connect_timeout": ("connect_timeout_s",),
        "read_timeout": ("read_timeout_s",),
        "temperature": ("temperature",),
        "max_chars": ("max_input_chars",),
    }
    result = {}
    for attribute, path in mapping.items():
        value = getattr(args, attribute, None)
        if value is not None:
            result[path] = value
    return result


# --------------------------------------------------------------------------
# サブコマンド
# --------------------------------------------------------------------------


def _run_task(args, cfg):
    source_text = _read_source(args.path, args.encoding)
    is_html = _is_html(args, args.path, source_text)

    extracted = preprocess(source_text, is_html=is_html, options=cfg.normalize)

    if extracted.truncated:
        _warn(
            f"入力が上限 {cfg.max_input_chars} 文字を超えたため切り詰めました"
            "（--max-chars で変更できます）"
        )
    if args.verbose:
        _warn(f"入力 {extracted.source_chars} 文字 → {len(extracted.text)} 文字"
              f"（{'HTML' if is_html else 'テキスト'}）")
        _warn(f"除去: {extracted.stats.summary()}")

    if not extracted.text:
        _warn("前処理の結果、本文が空になりました")
        return 0

    if args.command == "translate":
        target = args.to
        if target == "auto":
            target = prompts.choose_target(
                extracted.text, cfg.target_language, cfg.fallback_language
            )
        system, user = prompts.build_translate(
            extracted.text, target=target, source=args.source, nonce=args.nonce
        )
    else:
        target = args.lang
        if target == "auto":
            target = prompts.detect_language(extracted.text)
        system, user = prompts.build_summarize(
            extracted.text, target=target, length=args.length, nonce=args.nonce
        )

    if args.dry_run:
        # ここより先へは進まない。クライアントを作らないので通信も起きない
        if args.show_prompt:
            print("=== system ===")
            print(system)
            print()
            print("=== user ===")
        print(user if args.show_prompt else extracted.text)
        return 0

    if not cfg.model:
        raise ConfigError(
            "モデルが指定されていません",
            "config/local.json の model を設定するか、--model を渡してください。"
            "使えるモデルは `python -m ctrans check` で確認できます。",
        )

    client = InferenceClient(cfg)
    result = client.complete(system, user)

    if result.substituted:
        # 突き合わせを通ってもなお食い違ったとき。黙って通さない
        _warn(
            f"要求したモデルは {result.requested_model!r} ですが、"
            f"サーバーは {result.model!r} と名乗りました"
        )
    if args.verbose:
        _warn(f"{result.model} / {result.elapsed_ms} ms")

    # LLM の出力もまた信頼できない (CLAUDE.md 第4節)。
    # ここでは標準出力へ書くだけで、解釈も実行もしない。
    # clean_output はこちらが付けた区切りを剥がすだけで、中身には触らない
    print(prompts.clean_output(result.text))
    return 0


def _run_check(args, cfg):
    print("設定の出どころ:")
    for source in cfg.sources:
        print(f"  - {source}")
    print(f"endpoint : {cfg.endpoint}")
    print(f"model    : {cfg.model or '(未設定)'}")
    print(f"timeout  : 接続 {cfg.connect_timeout_s}s / 読み取り {cfg.read_timeout_s}s")
    print(f"入力上限 : {cfg.max_input_chars} 文字")

    client = InferenceClient(cfg)
    models = client.list_models()
    print(f"疎通     : OK（{len(models)} モデル）")
    for name in models:
        mark = " *" if name == cfg.model else "  "
        print(f" {mark} {name}")

    if not models:
        print("  モデルがロードされていません。")
        print("  LM Studio でロードするか、llama-server を起動してください。")
        return 4

    if cfg.model == "auto":
        if len(models) > 1:
            print('  model が "auto" ですが、候補が複数あります。どれかを明示してください。')
            return 4
        print(f'  model は "auto"。上の {models[0]!r} を使います。')
        return 0

    if not cfg.model:
        print("  model が未設定です。上の一覧から選んで config/local.json に書いてください。")
        return 4

    if cfg.model not in models:
        print(f"  設定のモデル {cfg.model!r} は一覧にありません。")
        if len(models) == 1:
            # llama-server は要求の model 欄を見ない。名前を書き写させるより auto が楽
            print('  単一モデルのサーバーのようです。model を "auto" にするか、')
            print(f"  上の {models[0]!r} をそのまま書いてください。")
        return 4
    return 0


# --------------------------------------------------------------------------
# 入口
# --------------------------------------------------------------------------


def main(argv=None):
    _force_utf8()
    args = _build_parser().parse_args(argv)

    try:
        cfg = config_module.load(explicit_path=args.config, overrides=_overrides(args))
        if args.command == "check":
            return _run_check(args, cfg)
        if args.command == "gui":
            # 翻訳だけ使う人に Tkinter を読み込ませない
            from .gui import gui

            return gui(cfg)
        if args.command == "serve":
            # ここで初めて読み込む。翻訳だけ使う人に HTTP の口を持ち込まない
            from .serve import serve

            return serve(
                cfg,
                port=args.port,
                token=args.token,
                allowed_origins=args.allow_origin,
            )
        return _run_task(args, cfg)
    except TranslatorError as exc:
        _warn(str(exc))
        return exc.exit_code
    except KeyboardInterrupt:
        _warn("中断しました")
        return 130
