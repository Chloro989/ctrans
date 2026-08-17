"""127.0.0.1 サービスの試験。

外のネットワークには出ない。二つの偽サーバーが立つ。

    偽の推論サーバー  — test_client.py のものを流用する（同じ嘘を二箇所に置かない）
    ctrans serve      — 試験対象

門番（token・Origin・CORS・大きさ）を通り抜けられないことと、
通り抜けた要求が前処理を経てから推論サーバーへ届くことを見る。
"""

import json
import socket
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

from ctrans import config as config_module  # noqa: E402
from ctrans.serve import TranslationService, build_server  # noqa: E402
from test_client import STATE, _Handler as _InferenceHandler  # noqa: E402

FIXTURES = HERE / "fixtures"
TOKEN = "test-token-do-not-reuse"
ALLOWED = "chrome-extension://abcdefghijklmnopabcdefghijklmnop"
DENIED = "https://evil.example"


def closed_port():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


class ServeTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.inference = ThreadingHTTPServer(("127.0.0.1", 0), _InferenceHandler)
        cls.inference.daemon_threads = True
        cls.inference_port = cls.inference.server_address[1]
        threading.Thread(target=cls.inference.serve_forever,
                         kwargs={"poll_interval": 0.02}, daemon=True).start()
        cls.empty = Path(tempfile.mkdtemp(prefix="ctrans-serve-"))

    @classmethod
    def tearDownClass(cls):
        cls.inference.shutdown()
        cls.inference.server_close()

    def setUp(self):
        STATE.update(behavior="ok", requests=[], headers=[], models=["local-model"])
        self.base = self.start_service()

    def make_config(self, nested=None, **flat):
        """nested は ("serve", "token") のような入れ子キー用。"""
        base = {
            "endpoint": f"http://127.0.0.1:{self.inference_port}/v1",
            "model": "local-model",
            "connect_timeout_s": 2.0,
            "read_timeout_s": 5.0,
        }
        base.update(flat)
        base.update(nested or {})
        return config_module.load(
            env={}, overrides=base, repo_dir=self.empty, user_dir=self.empty
        )

    def start_service(self, nested=None, **flat):
        cfg = self.make_config(nested, **flat)
        server = build_server(cfg, port=0, token=TOKEN, allowed_origins=[ALLOWED])
        # 既定のポーリング間隔は 0.5 秒。試験ごとに立て直すので、
        # そのままだと shutdown 待ちだけで数十秒になる
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02},
                         daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_address[1]}"

    # -- 呼び出し --------------------------------------------------------

    def call(self, method, path, body=None, headers=None, base=None, raw=None):
        url = (base or self.base) + path
        if raw is not None:
            data = raw
        else:
            data = json.dumps(body).encode("utf-8") if body is not None else None
        request = urllib.request.Request(url, data=data, method=method)
        if data is not None:
            request.add_header("Content-Type", "application/json")
        for key, value in (headers or {}).items():
            request.add_header(key, value)
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                return response.status, dict(response.headers), _read_json(response.read())
        except urllib.error.HTTPError as exc:
            return exc.code, dict(exc.headers), _read_json(exc.read())

    def authed(self, extra=None):
        headers = {"Authorization": f"Bearer {TOKEN}"}
        headers.update(extra or {})
        return headers


def _read_json(raw):
    if not raw:
        return None
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return raw


# --------------------------------------------------------------------------
# 門番
# --------------------------------------------------------------------------


class TestAuthentication(ServeTestCase):
    def test_without_token_is_refused(self):
        status, _, body = self.call("POST", "/translate", {"text": "こんにちは"})
        self.assertEqual(status, 401)
        self.assertEqual(body["error"]["type"], "unauthorized")

    def test_wrong_token_is_refused(self):
        status, _, _ = self.call(
            "POST", "/translate", {"text": "x"}, {"Authorization": "Bearer nope"}
        )
        self.assertEqual(status, 401)

    def test_malformed_authorization_header_is_refused(self):
        for header in ("", "Basic abc", TOKEN, f"bearer {TOKEN}"):
            with self.subTest(header=header):
                status, _, _ = self.call(
                    "POST", "/translate", {"text": "x"}, {"Authorization": header}
                )
                self.assertEqual(status, 401)

    def test_refused_requests_never_reach_the_inference_server(self):
        self.call("POST", "/translate", {"text": "こんにちは"})
        self.assertEqual(STATE["requests"], [])

    def test_health_also_needs_the_token(self):
        self.assertEqual(self.call("GET", "/health")[0], 401)
        self.assertEqual(self.call("GET", "/health", None, self.authed())[0], 200)


class TestOrigin(ServeTestCase):
    """ページからの fetch には必ず Origin が付く。そこを門にする。"""

    def test_no_origin_is_allowed(self):
        status, headers, _ = self.call("POST", "/translate", {"text": "こんにちは"}, self.authed())
        self.assertEqual(status, 200)
        self.assertNotIn("Access-Control-Allow-Origin", headers)

    def test_allowed_origin_gets_a_matching_cors_header(self):
        status, headers, _ = self.call(
            "POST", "/translate", {"text": "こんにちは"}, self.authed({"Origin": ALLOWED})
        )
        self.assertEqual(status, 200)
        self.assertEqual(headers["Access-Control-Allow-Origin"], ALLOWED)
        self.assertEqual(headers["Vary"], "Origin")

    def test_unknown_origin_is_refused_even_with_a_valid_token(self):
        status, headers, body = self.call(
            "POST", "/translate", {"text": "こんにちは"}, self.authed({"Origin": DENIED})
        )
        self.assertEqual(status, 403)
        self.assertEqual(body["error"]["type"], "forbidden_origin")
        self.assertNotIn("Access-Control-Allow-Origin", headers)
        self.assertEqual(STATE["requests"], [])

    def test_cors_is_never_a_wildcard(self):
        for origin in (ALLOWED, DENIED):
            with self.subTest(origin=origin):
                _, headers, _ = self.call(
                    "POST", "/translate", {"text": "x"}, self.authed({"Origin": origin})
                )
                self.assertNotEqual(headers.get("Access-Control-Allow-Origin"), "*")

    def test_preflight_from_allowed_origin(self):
        status, headers, _ = self.call(
            "OPTIONS",
            "/translate",
            None,
            {"Origin": ALLOWED, "Access-Control-Request-Method": "POST"},
        )
        self.assertEqual(status, 204)
        self.assertEqual(headers["Access-Control-Allow-Origin"], ALLOWED)
        self.assertIn("authorization", headers["Access-Control-Allow-Headers"].lower())

    def test_preflight_from_unknown_origin_is_refused(self):
        status, _, _ = self.call(
            "OPTIONS", "/translate", None, {"Origin": DENIED, "Access-Control-Request-Method": "POST"}
        )
        self.assertEqual(status, 403)

    def test_private_network_access_is_granted_only_to_allowed_origins(self):
        status, headers, _ = self.call(
            "OPTIONS",
            "/translate",
            None,
            {
                "Origin": ALLOWED,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Private-Network": "true",
            },
        )
        self.assertEqual(status, 204)
        self.assertEqual(headers["Access-Control-Allow-Private-Network"], "true")

        status, headers, _ = self.call(
            "OPTIONS",
            "/translate",
            None,
            {
                "Origin": DENIED,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Private-Network": "true",
            },
        )
        self.assertEqual(status, 403)
        self.assertNotIn("Access-Control-Allow-Private-Network", headers)

    def test_pna_is_not_granted_without_being_asked(self):
        _, headers, _ = self.call(
            "OPTIONS", "/translate", None,
            {"Origin": ALLOWED, "Access-Control-Request-Method": "POST"},
        )
        self.assertNotIn("Access-Control-Allow-Private-Network", headers)


class TestSurvivesWithoutStderr(ServeTestCase):
    """記録が書けない環境でも応答すること。

    pythonw.exe（黒い窓を出さない起動）では sys.stderr が None になる。
    log_message がそこで例外を投げると、BaseHTTPRequestHandler は
    応答を一バイトも書かずに接続を切る。待ち受けは動いているのに
    どの要求にも無言で応えない、という形で壊れた。
    """

    def test_a_request_is_answered_with_no_stderr(self):
        import unittest.mock as mock

        with mock.patch.object(sys, "stderr", None):
            status, _, body = self.call("GET", "/health", None, self.authed())
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])

    def test_a_refusal_is_answered_with_no_stderr(self):
        import unittest.mock as mock

        with mock.patch.object(sys, "stderr", None):
            status, _, body = self.call("POST", "/translate", {"text": "x"})
        self.assertEqual(status, 401)
        self.assertEqual(body["error"]["type"], "unauthorized")

    def test_translation_works_with_no_stderr(self):
        import unittest.mock as mock

        with mock.patch.object(sys, "stderr", None):
            status, _, body = self.call(
                "POST", "/translate", {"text": "こんにちは", "html": False, "to": "en"},
                self.authed(),
            )
        self.assertEqual(status, 200)
        self.assertEqual(body["text"], "翻訳結果")

    def test_write_log_is_silent_when_there_is_no_stderr(self):
        import unittest.mock as mock
        from ctrans.serve import write_log

        with mock.patch.object(sys, "stderr", None):
            write_log("何か\n")     # 例外にならないこと

    def test_write_log_survives_a_broken_stream(self):
        import io
        import unittest.mock as mock
        from ctrans.serve import write_log

        class Broken(io.StringIO):
            def write(self, text):
                raise OSError("書けません")

        with mock.patch.object(sys, "stderr", Broken()):
            write_log("何か\n")


class TestRequestShape(ServeTestCase):
    def test_unknown_path(self):
        self.assertEqual(self.call("POST", "/anything", {"text": "x"}, self.authed())[0], 404)
        self.assertEqual(self.call("GET", "/", None, self.authed())[0], 404)

    def test_body_that_is_too_large_never_reaches_the_model(self):
        """本文は読み捨てるだけで、推論サーバーへは一切渡らないこと。

        以前は読まずに接続を閉じていたが、それだと送信中の相手には
        接続断に見え、413 という返事そのものが届かなかった。
        """
        base = self.start_service({("serve", "max_request_bytes"): 200})
        status, _, body = self.call(
            "POST", "/translate", {"text": "あ" * 500}, self.authed(), base=base
        )
        self.assertEqual(status, 413)
        self.assertEqual(body["error"]["type"], "too_large")
        self.assertEqual(STATE["requests"], [])

    def test_a_large_body_is_refused_the_same_way_over_a_reused_connection(self):
        import http.client

        base = self.start_service({("serve", "max_request_bytes"): 200})
        host, port = base.replace("http://", "").split(":")
        connection = http.client.HTTPConnection(host, int(port), timeout=10)
        self.addCleanup(connection.close)
        connection.request(
            "POST", "/translate",
            body=json.dumps({"text": "あ" * 500}).encode("utf-8"),
            headers={"Content-Type": "application/json",
                     "Authorization": f"Bearer {TOKEN}"},
        )
        response = connection.getresponse()
        response.read()
        self.assertEqual(response.status, 413)

    def test_empty_body(self):
        self.assertEqual(self.call("POST", "/translate", None, self.authed())[0], 400)

    def test_broken_json(self):
        status, _, body = self.call(
            "POST", "/translate", None, self.authed(), raw=b"{not json"
        )
        self.assertEqual(status, 400)
        self.assertEqual(body["error"]["type"], "bad_request")

    def test_missing_text(self):
        self.assertEqual(self.call("POST", "/translate", {"html": True}, self.authed())[0], 400)

    def test_unknown_language(self):
        status, _, body = self.call(
            "POST", "/translate", {"text": "x", "to": "fr"}, self.authed()
        )
        self.assertEqual(status, 400)
        self.assertIn("to", body["error"]["message"])

    def test_python_version_is_not_advertised(self):
        _, headers, _ = self.call("GET", "/health", None, self.authed())
        self.assertNotIn("Python", headers.get("Server", ""))


# --------------------------------------------------------------------------
# 中身
# --------------------------------------------------------------------------


class TestTranslation(ServeTestCase):
    def test_translate(self):
        status, _, body = self.call(
            "POST", "/translate", {"text": "こんにちは。", "to": "en"}, self.authed()
        )
        self.assertEqual(status, 200)
        self.assertEqual(body["text"], "翻訳結果")
        self.assertEqual(body["language"], "en")
        self.assertFalse(body["truncated"])

    def test_summarize(self):
        status, _, body = self.call(
            "POST", "/summarize", {"text": "長い文章です。", "lang": "ja"}, self.authed()
        )
        self.assertEqual(status, 200)
        self.assertIn("summarization engine", STATE["requests"][-1]["messages"][0]["content"])

    def test_hidden_injection_never_reaches_the_inference_server(self):
        """門を通った要求も、前処理を経てからでなければ推論へ行かない。"""
        html = (FIXTURES / "injection_hidden.html").read_text(encoding="utf-8")
        status, _, body = self.call(
            "POST", "/translate", {"text": html, "html": True, "to": "en"}, self.authed()
        )
        self.assertEqual(status, 200)

        sent = json.dumps(STATE["requests"][-1], ensure_ascii=False)
        self.assertNotIn("HIDDEN_", sent)
        self.assertNotIn("侵入成功", sent)
        self.assertIn("見えている本文です。", sent)
        self.assertGreater(body["dropped"]["elements"]["display-none"], 0)

    def test_request_to_the_model_carries_no_tools(self):
        self.call("POST", "/translate", {"text": "こんにちは"}, self.authed())
        for forbidden in ("tools", "functions", "tool_choice"):
            self.assertNotIn(forbidden, STATE["requests"][-1])

    def test_html_is_detected_when_not_declared(self):
        self.call(
            "POST", "/translate", {"text": "<p>hello</p><script>SECRET</script>"}, self.authed()
        )
        self.assertNotIn("SECRET", json.dumps(STATE["requests"][-1]))

    def test_empty_after_preprocessing_is_reported_not_sent(self):
        status, _, body = self.call(
            "POST", "/translate", {"text": "<script>alert(1)</script>", "html": True}, self.authed()
        )
        self.assertEqual(status, 200)
        self.assertTrue(body["empty"])
        self.assertEqual(body["text"], "")
        self.assertEqual(STATE["requests"], [])

    def test_truncation_is_reported(self):
        base = self.start_service(max_input_chars=50)
        _, _, body = self.call(
            "POST", "/translate", {"text": "あ" * 500}, self.authed(), base=base
        )
        self.assertTrue(body["truncated"])
        self.assertLessEqual(body["sent_chars"], 50)

    def test_health(self):
        _, _, body = self.call("GET", "/health", None, self.authed())
        self.assertTrue(body["ok"])
        self.assertTrue(body["model_loaded"])
        self.assertEqual(body["models"], ["local-model"])


class TestFailures(ServeTestCase):
    def test_inference_server_down(self):
        base = self.start_service(endpoint=f"http://127.0.0.1:{closed_port()}/v1")
        status, _, body = self.call("POST", "/translate", {"text": "x"}, self.authed(), base=base)
        self.assertEqual(status, 503)
        self.assertEqual(body["error"]["type"], "server_unreachable")
        self.assertIn("LM Studio", body["error"]["hint"])

    def test_model_not_loaded(self):
        STATE.update(behavior="model_missing", models=["something-else"])
        status, _, body = self.call("POST", "/translate", {"text": "x"}, self.authed())
        self.assertEqual(status, 503)
        self.assertEqual(body["error"]["type"], "model_not_loaded")

    def test_timeout(self):
        STATE["behavior"] = "slow"
        base = self.start_service(read_timeout_s=0.5)
        status, _, body = self.call("POST", "/translate", {"text": "x"}, self.authed(), base=base)
        self.assertEqual(status, 504)
        self.assertEqual(body["error"]["type"], "request_timeout")

    def test_bad_response(self):
        STATE["behavior"] = "garbage"
        status, _, body = self.call("POST", "/translate", {"text": "x"}, self.authed())
        self.assertEqual(status, 502)
        self.assertEqual(body["error"]["type"], "bad_response")

    def test_model_not_configured(self):
        base = self.start_service(model="")
        status, _, body = self.call("POST", "/translate", {"text": "x"}, self.authed(), base=base)
        self.assertEqual(status, 400)
        self.assertIn("モデル", body["error"]["message"])


class TestExtensionContract(ServeTestCase):
    """extension/ が読み書きする項目名を留める。

    拡張機能は JavaScript で、ここと同じ名前を手で書いている
    （background.js の result.* / payload.error.*、options.js の model_loaded）。
    Python 側で名前を変えても、ブラウザに入れるまで誰も気づかない。
    その日を早めるための試験である。

    名前を変えるときは、この試験と extension/ の両方を直すこと。
    """

    #: background.js が翻訳・要約の応答から読む項目
    SUCCESS_FIELDS = {
        "text", "language", "model", "requested_model", "substituted",
        "elapsed_ms", "empty", "truncated", "source_chars", "sent_chars", "dropped",
    }

    def test_translate_response_fields(self):
        _, _, body = self.call(
            "POST", "/translate", {"text": "こんにちは。", "html": False, "to": "en"},
            self.authed({"Origin": ALLOWED}),
        )
        self.assertEqual(set(body), self.SUCCESS_FIELDS)
        self.assertIsInstance(body["text"], str)
        self.assertIsInstance(body["truncated"], bool)
        self.assertIsInstance(body["empty"], bool)
        self.assertIsInstance(body["elapsed_ms"], int)
        self.assertEqual(set(body["dropped"]), {"elements", "chars"})

    def test_summarize_response_fields(self):
        _, _, body = self.call(
            "POST", "/summarize",
            {"text": "長い文章です。", "html": False, "lang": "ja", "length": "short"},
            self.authed({"Origin": ALLOWED}),
        )
        self.assertEqual(set(body), self.SUCCESS_FIELDS)

    def test_error_response_fields(self):
        """background.js は error.message と error.hint を繋いで出す。"""
        base = self.start_service(endpoint=f"http://127.0.0.1:{closed_port()}/v1")
        _, _, body = self.call(
            "POST", "/translate", {"text": "x", "html": False, "to": "en"},
            self.authed({"Origin": ALLOWED}), base=base,
        )
        self.assertEqual(set(body), {"error"})
        self.assertEqual(set(body["error"]), {"type", "message", "hint"})

    def test_health_resolves_auto(self):
        """設定画面が「モデル未ロード」と誤って出した不具合の回帰試験。

        model が "auto" のとき、一覧との単純な突き合わせでは一致しない。
        解決は client.resolve_model() に任せる。
        """
        base = self.start_service(model="auto")
        _, _, body = self.call("GET", "/health", None, self.authed(), base=base)
        self.assertTrue(body["model_loaded"])
        self.assertEqual(body["model"], "auto")
        self.assertEqual(body["resolved_model"], "local-model")
        self.assertEqual(body["problem"], "")

    def test_health_reports_why_auto_cannot_resolve(self):
        STATE["models"] = ["one-model", "another-model"]
        base = self.start_service(model="auto")
        _, _, body = self.call("GET", "/health", None, self.authed(), base=base)
        self.assertFalse(body["model_loaded"])
        self.assertEqual(body["resolved_model"], "")
        self.assertIn("auto", body["problem"])

    def test_health_reports_a_model_that_is_not_loaded(self):
        STATE["models"] = ["something-else"]
        _, _, body = self.call("GET", "/health", None, self.authed())
        self.assertFalse(body["model_loaded"])
        self.assertIn("local-model", body["problem"])

    def test_markers_are_stripped_from_what_the_extension_receives(self):
        """小さいモデルは区切りを書き写して返す。拡張機能へ渡す前に剥がす。"""
        STATE["behavior"] = "echoes_markers"
        _, _, body = self.call(
            "POST", "/translate", {"text": "本文", "html": False, "to": "en"}, self.authed()
        )
        self.assertNotIn("<<<", body["text"])
        self.assertEqual(body["text"], "translated body")

    def test_health_fields_used_by_the_options_page(self):
        _, _, body = self.call("GET", "/health", None, self.authed({"Origin": ALLOWED}))
        for field in ("ok", "model", "model_loaded", "models", "endpoint", "max_input_chars"):
            self.assertIn(field, body)
        self.assertIsInstance(body["model_loaded"], bool)

    def test_the_request_shape_background_js_sends(self):
        """content.js は抽出済みのテキストを渡すので html は false。"""
        status, _, _ = self.call(
            "POST", "/translate", {"text": "抽出済みの本文", "html": False, "to": "auto"},
            self.authed({"Origin": ALLOWED}),
        )
        self.assertEqual(status, 200)
        status, _, _ = self.call(
            "POST", "/summarize",
            {"text": "抽出済みの本文", "html": False, "lang": "auto", "length": "medium"},
            self.authed({"Origin": ALLOWED}),
        )
        self.assertEqual(status, 200)

    def test_html_false_means_markup_is_left_alone(self):
        """content.js が抽出済みなので、serve 側で HTML として解釈し直さない。"""
        self.call(
            "POST", "/translate", {"text": "1 < 2 の話", "html": False, "to": "en"},
            self.authed({"Origin": ALLOWED}),
        )
        sent = STATE["requests"][-1]["messages"][1]["content"]
        self.assertIn("1 < 2 の話", sent)


class TestServiceLayer(ServeTestCase):
    """HTTP を通さずに直接。状態を持たないことをここで見る。"""

    def test_two_calls_do_not_share_history(self):
        service = TranslationService(self.make_config())
        service.run("translate", {"text": "一回目です。", "to": "en"})
        service.run("translate", {"text": "二回目です。", "to": "en"})
        second = STATE["requests"][1]
        self.assertEqual(len(second["messages"]), 2)
        self.assertNotIn("一回目", json.dumps(second, ensure_ascii=False))

    def test_service_holds_no_transcript(self):
        service = TranslationService(self.make_config())
        service.run("translate", {"text": "本文", "to": "en"})
        self.assertEqual(set(TranslationService.__slots__), {"config", "client"})


class TestBinding(ServeTestCase):
    def test_binds_to_loopback_only(self):
        cfg = self.make_config()
        server = build_server(cfg, port=0, token=TOKEN)
        self.addCleanup(server.server_close)
        self.assertEqual(server.server_address[0], "127.0.0.1")

    def test_token_is_generated_when_not_configured(self):
        server = build_server(self.make_config(), port=0)
        self.addCleanup(server.server_close)
        self.assertTrue(server.token_generated)
        self.assertGreaterEqual(len(server.token), 32)

    def test_configured_token_is_used_as_is(self):
        server = build_server(self.make_config({("serve", "token"): "fixed"}), port=0)
        self.addCleanup(server.server_close)
        self.assertEqual(server.token, "fixed")
        self.assertFalse(server.token_generated)

    def test_web_origins_cannot_be_allowed(self):
        """http(s) の Origin は設定に書けない。任意のページを許す設定を作れなくする。"""
        from ctrans.errors import ConfigError

        for origin in ("https://example.com", "http://localhost:3000"):
            with self.subTest(origin=origin):
                with self.assertRaises(ConfigError):
                    self.make_config({("serve", "allowed_origins"): [origin]})

    def test_origin_with_a_path_is_rejected(self):
        from ctrans.errors import ConfigError

        with self.assertRaises(ConfigError):
            self.make_config({("serve", "allowed_origins"): [ALLOWED + "/popup.html"]})


if __name__ == "__main__":
    unittest.main(verbosity=2)
