"""設定と起動の画面。

## 何のためにあるか

端末を使わない人が、ここだけで一通り済ませられるようにするため。
これが無いと、越えなければならない壁が三つ残る。

    1. config/local.json を手で編集する（JSON の文法）
    2. 端末に出た token を拡張機能に貼る
    3. 拡張機能の ID を設定に写す

三つとも、写し間違えたときに何も言わずに 401 か 403 になるだけで、
どこを直せばよいか分からない。ここで消す。

## Tkinter を選んだ理由

標準ライブラリに入っており、外部依存が増えない。
ただし Linux では別パッケージ（python3-tk 等）のことがあるので、
起動時に確かめて、無ければ何が足りないかを言って止まる。
黙って CLI に落とすようなことはしない（CLAUDE.md 第3節）。
"""

import queue
import sys
import threading

from . import prompts
from .client import InferenceClient
from .config import load, write_local
from .errors import ConfigError, TranslatorError
from .serve import build_server

PAIRING_SECONDS = 60.0


def require_tkinter():
    """Tkinter の有無を先に確かめる。無いときは何を入れればよいかを言う。"""
    try:
        import tkinter  # noqa: F401
        from tkinter import ttk  # noqa: F401
    except ImportError as exc:
        hint = "Python を入れ直すと同梱されます。"
        if sys.platform.startswith("linux"):
            hint = ("Linux では別のパッケージです。"
                    "Debian/Ubuntu なら `sudo apt install python3-tk`、"
                    "Fedora なら `sudo dnf install python3-tkinter`。")
        raise ConfigError(f"画面を出す Tkinter が見つかりません（{exc}）", hint)


class Application:
    """画面。推論も通信もしない — 状態を見せ、設定を書き、serve を起こすだけ。"""

    def __init__(self, config, *, repo_dir=None, user_dir=None):
        import tkinter as tk
        from tkinter import ttk

        self.tk = tk
        self.ttk = ttk
        self.config = config
        # 差し替えられるようにしてある。試験が本物の local.json を書き潰さないため
        self.repo_dir = repo_dir
        self.user_dir = user_dir
        self.server = None
        self.thread = None
        self.results = queue.Queue()   # 別スレッドからの報告

        self.root = tk.Tk()
        self.root.title("ctrans")
        self.root.minsize(460, 560)
        self._build()
        self._refresh_status()
        self.root.after(200, self._tick)
        # モデル欄の選択肢を最初から埋めておく。空の一覧が開くと、
        # 何を選べばよいのか分からない
        self.root.after(300, self.check_now)

    # -- 組み立て --------------------------------------------------------

    def _section(self, parent, text):
        frame = self.ttk.LabelFrame(parent, text=text, padding=10)
        frame.pack(fill="x", padx=12, pady=(10, 0))
        return frame

    def _build(self):
        tk, ttk = self.tk, self.ttk
        root = self.root

        # --- 状態
        status = self._section(root, "状態")
        self.status_inference = ttk.Label(status, text="…")
        self.status_inference.pack(anchor="w")
        self.status_model = ttk.Label(status, text="…")
        self.status_model.pack(anchor="w")
        self.status_service = ttk.Label(status, text="停止中")
        self.status_service.pack(anchor="w", pady=(6, 0))
        ttk.Label(
            status,
            text="この画面を閉じるとサービスも止まります。"
                 "使い続けるときは、閉じずに最小化しておいてください。",
            foreground="#666", wraplength=400,
        ).pack(anchor="w", pady=(4, 0))

        buttons = ttk.Frame(status)
        buttons.pack(fill="x", pady=(8, 0))
        self.start_button = ttk.Button(buttons, text="サービスを開始", command=self.start_service)
        self.start_button.pack(side="left")
        self.stop_button = ttk.Button(
            buttons, text="停止", command=self.stop_service, state="disabled"
        )
        self.stop_button.pack(side="left", padx=(8, 0))
        ttk.Button(buttons, text="接続を確かめる", command=self.check_now).pack(side="right")

        # --- 推論先
        where = self._section(root, "推論サーバー")
        ttk.Label(where, text="アドレス").grid(row=0, column=0, sticky="w")
        self.endpoint_var = tk.StringVar(value=self.config.endpoint)
        ttk.Entry(where, textvariable=self.endpoint_var, width=38).grid(
            row=0, column=1, sticky="we", padx=(8, 0))
        ttk.Label(where, text="モデル").grid(row=1, column=0, sticky="w", pady=(6, 0))
        self.model_var = tk.StringVar(value=self.config.model)
        self.model_box = ttk.Combobox(where, textvariable=self.model_var, width=36)
        self.model_box.grid(row=1, column=1, sticky="we", padx=(8, 0), pady=(6, 0))
        ttk.Label(
            where, text='"auto" にすると、繋いだ先が一つだけ提供しているモデルを使います。',
            foreground="#666", wraplength=400,
        ).grid(row=2, column=0, columnspan=2, sticky="w", pady=(6, 0))
        where.columnconfigure(1, weight=1)

        # --- ことば
        language = self._section(root, "ことば")
        codes = list(prompts.LANGUAGE_NAMES)
        labels = [prompts.LANGUAGE_LABELS[c] for c in codes]
        self._codes = codes

        ttk.Label(language, text="母語（「自動」の訳し先）").grid(row=0, column=0, sticky="w")
        self.target_var = tk.StringVar(value=prompts.LANGUAGE_LABELS[self.config.target_language])
        ttk.Combobox(language, textvariable=self.target_var, values=labels,
                     state="readonly", width=18).grid(row=0, column=1, sticky="w", padx=(8, 0))

        ttk.Label(language, text="母語だったときの訳し先").grid(
            row=1, column=0, sticky="w", pady=(6, 0))
        self.fallback_var = tk.StringVar(
            value=prompts.LANGUAGE_LABELS[self.config.fallback_language])
        ttk.Combobox(language, textvariable=self.fallback_var, values=labels,
                     state="readonly", width=18).grid(
            row=1, column=1, sticky="w", padx=(8, 0), pady=(6, 0))

        ttk.Label(language, text="一度に送る上限（文字）").grid(
            row=2, column=0, sticky="w", pady=(6, 0))
        self.limit_var = tk.StringVar(value=str(self.config.max_input_chars))
        ttk.Entry(language, textvariable=self.limit_var, width=10).grid(
            row=2, column=1, sticky="w", padx=(8, 0), pady=(6, 0))

        # --- 拡張機能
        extensions = self._section(root, "つないだ拡張機能")
        self.origin_list = tk.Listbox(extensions, height=4)
        self.origin_list.pack(fill="x")
        row = ttk.Frame(extensions)
        row.pack(fill="x", pady=(8, 0))
        self.pair_button = ttk.Button(row, text="拡張機能を追加", command=self.begin_pairing)
        self.pair_button.pack(side="left")
        ttk.Button(row, text="選んだものを外す", command=self.remove_origin).pack(
            side="left", padx=(8, 0))
        self.pair_status = ttk.Label(extensions, text="", foreground="#666", wraplength=400)
        self.pair_status.pack(anchor="w", pady=(6, 0))
        self._reload_origins()

        # --- 保存
        bottom = self.ttk.Frame(root)
        bottom.pack(fill="x", padx=12, pady=12)
        ttk.Button(bottom, text="設定を保存", command=self.save).pack(side="left")
        self.message = ttk.Label(bottom, text="", wraplength=320)
        self.message.pack(side="left", padx=(12, 0))

    # -- 表示 ------------------------------------------------------------

    def say(self, text, bad=False):
        self.message.configure(text=text, foreground="#a00" if bad else "#060")

    def _reload_origins(self):
        self.origin_list.delete(0, "end")
        for origin in sorted(self.config.serve.allowed_origins):
            self.origin_list.insert("end", origin)

    def _refresh_status(self):
        self.status_inference.configure(text=f"推論サーバー   {self.config.endpoint}")
        self.status_model.configure(text=f"モデル         {self.config.model or '(未設定)'}")
        running = self.server is not None
        self.status_service.configure(
            text=("サービス       動作中  http://127.0.0.1:%d" % self.server.server_address[1])
            if running else "サービス       停止中"
        )
        self.start_button.configure(state="disabled" if running else "normal")
        self.stop_button.configure(state="normal" if running else "disabled")
        self.pair_button.configure(state="normal" if running else "disabled")

    # -- 設定 ------------------------------------------------------------

    def _code_of(self, label):
        for code, text in prompts.LANGUAGE_LABELS.items():
            if text == label:
                return code
        return "ja"

    def collect(self):
        """画面の値を設定の形にする。数の検査もここで行う。"""
        try:
            limit = int(self.limit_var.get())
        except ValueError:
            raise ConfigError("上限は数で入れてください")
        return {
            "endpoint": self.endpoint_var.get().strip(),
            "model": self.model_var.get().strip(),
            "target_language": self._code_of(self.target_var.get()),
            "fallback_language": self._code_of(self.fallback_var.get()),
            "max_input_chars": limit,
            "serve": {"allowed_origins": list(self.origin_list.get(0, "end"))},
        }

    def _persist(self):
        """画面の値を書いて読み直す。失敗は例外で返す。"""
        path = write_local(self.collect(), repo_dir=self.repo_dir)
        self.config = load(repo_dir=self.repo_dir, user_dir=self.user_dir)
        return path

    def save(self):
        """保存する。動いているサービスがあれば入れ直す。

        入れ直さないと、待ち受けは起動時の設定を抱えたままになる。
        モデルを選び直したのに "auto" のままだ、という形で実際に出た。
        """
        try:
            path = self._persist()
        except TranslatorError as exc:
            self.say(str(exc), bad=True)
            return

        if self.server:
            try:
                self._restart_service()
            except (TranslatorError, OSError) as exc:
                self.say(f"保存しましたが、サービスを入れ直せません: {exc}", bad=True)
                return
            self._refresh_status()
            self.say(f"保存し、サービスに反映しました（{path.name}）")
            return

        self._refresh_status()
        self.say(f"保存しました（{path.name}）")

    def remove_origin(self):
        selected = self.origin_list.curselection()
        if not selected:
            self.say("外すものを選んでください", bad=True)
            return
        self.origin_list.delete(selected[0])
        self.say("「設定を保存」を押すと反映されます")

    # -- 推論サーバー ----------------------------------------------------

    def check_now(self):
        """別スレッドで確かめる。画面を固めないため。"""
        self.say("確かめています…")

        def work(config):
            try:
                models = InferenceClient(config).list_models()
                self.results.put(("models", models))
            except TranslatorError as exc:
                self.results.put(("error", str(exc)))

        try:
            config = load(overrides=self.collect())
        except TranslatorError as exc:
            self.say(str(exc), bad=True)
            return
        threading.Thread(target=work, args=(config,), daemon=True).start()

    # -- サービス --------------------------------------------------------

    def _launch(self):
        """待ち受けを作って走らせる。token は入れ直しても変わらないよう引き継ぐ。"""
        keep = self.server.token if self.server else None
        origins = sorted(self.server.allowed_origins) if self.server else None
        self.server = build_server(self.config, token=keep, allowed_origins=origins)
        self.thread = threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True
        )
        self.thread.start()

    def _restart_service(self):
        """設定を反映するために入れ直す。

        token は変えない。変えると、繋いである拡張機能が黙って 401 になる。
        """
        keep = self.server.token
        origins = set(self.server.allowed_origins) | set(self.config.serve.allowed_origins)
        self.server.pairing.close()
        self.server.shutdown()
        self.server.server_close()
        self.server = build_server(
            self.config, token=keep, allowed_origins=sorted(origins)
        )
        self.thread = threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True
        )
        self.thread.start()

    def start_service(self):
        try:
            self._persist()
            self._launch()
        except TranslatorError as exc:
            self.say(str(exc), bad=True)
            return
        except OSError as exc:
            self.say(f"待ち受けを開始できません: {exc}", bad=True)
            return
        self._refresh_status()
        self.say("サービスを開始しました")

    def stop_service(self):
        if self.server:
            self.server.pairing.close()
            self.server.shutdown()
            self.server.server_close()
            self.server = None
            self.thread = None
        self._refresh_status()
        self.say("サービスを停止しました")

    # -- ペアリング ------------------------------------------------------

    def begin_pairing(self):
        if not self.server:
            self.say("先にサービスを開始してください", bad=True)
            return
        self.server.pairing.open(PAIRING_SECONDS)
        self.pair_status.configure(
            text=f"受付中（残り {int(PAIRING_SECONDS)} 秒）。"
                 "ブラウザの拡張機能の設定を開いて「ペアリング」を押してください。"
        )

    def _ask_about(self, origin):
        from tkinter import messagebox

        approved = messagebox.askyesno(
            "拡張機能からの求め",
            f"次の拡張機能を許可しますか？\n\n{origin}\n\n"
            "心当たりが無ければ「いいえ」を選んでください。",
            parent=self.root,
        )
        self.server.pairing.decide(approved)
        if not approved:
            self.pair_status.configure(text="拒否しました")
            return

        if origin not in self.origin_list.get(0, "end"):
            self.origin_list.insert("end", origin)

        # ここでは書くだけ。サービスは入れ直さない —
        # 相手はいま token を受け取っている最中で、待ち受けを畳むと応答が切れる。
        # Origin は _do_pair が動いている側にも既に足してある
        try:
            self._persist()
        except TranslatorError as exc:
            self.pair_status.configure(text=f"つながりましたが、保存できません: {exc}")
            return
        self.pair_status.configure(text=f"つながりました: {origin}")

    # -- 時計 ------------------------------------------------------------

    def _tick(self):
        """別スレッドからの報告と、ペアリングの求めを拾う。"""
        while True:
            try:
                kind, payload = self.results.get_nowait()
            except queue.Empty:
                break
            if kind == "models":
                self.model_box.configure(values=payload)
                if not payload:
                    self.say("繋がりましたが、モデルがロードされていません", bad=True)
                elif self.model_var.get() == "auto" and len(payload) == 1:
                    # "auto" が実際に何を指すのかを見せる
                    self.say(f"繋がりました。auto → {payload[0]}")
                elif self.model_var.get() == "auto":
                    self.say(f"モデルが {len(payload)} 個あります。"
                             "auto では選べないので、どれかを指定してください", bad=True)
                elif self.model_var.get() not in payload:
                    self.say(f"{self.model_var.get()!r} はこのサーバーにありません", bad=True)
                else:
                    self.say(f"繋がりました（{len(payload)} モデル）")
            else:
                self.say(payload, bad=True)

        if self.server:
            origin = self.server.pairing.pending_origin()
            if origin:
                self._ask_about(origin)
            else:
                left = self.server.pairing.seconds_left()
                if left > 0:
                    self.pair_status.configure(
                        text=f"受付中（残り {int(left)} 秒）。"
                             "拡張機能の設定で「ペアリング」を押してください。"
                    )

        self.root.after(200, self._tick)

    # -- 入口 ------------------------------------------------------------

    def run(self):
        self.root.protocol("WM_DELETE_WINDOW", self._close)
        self.root.mainloop()
        return 0

    def _close(self):
        """閉じたらサービスも止める。

        黙って裏に残さない。端末を見ない人にとって、
        見えないところで待ち受けている物は、止め方の分からない物である。
        動かし続けたい人は最小化する（あるいは `ctrans serve` を使う）。
        """
        if self.server:
            from tkinter import messagebox

            keep = messagebox.askokcancel(
                "ctrans を閉じる",
                "サービスも停止します。拡張機能はそれ以降つながりません。\n\n"
                "動かしたままにするには、閉じずに最小化してください。\n\n"
                "閉じますか？",
                parent=self.root,
            )
            if not keep:
                return
        self.stop_service()
        self.root.destroy()


def gui(config):
    require_tkinter()
    return Application(config).run()
