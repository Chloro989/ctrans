"""推論クライアントの試験。

外のネットワークには一切出ない。127.0.0.1 の空きポートに偽の推論サーバーを立て、
そこへ往復させる。urlopen を差し替えるのではなく実際に HTTP を喋らせているのは、
ヘッダやタイムアウトの扱いまで含めて確かめたいため。

（Windows のファイアウォールは、ループバックだけを聴く待ち受けには通常確認を出さない。
  もし出たら「キャンセル」で構わない — 外部からの接続は使っていない。）
"""

import json
import socket
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from ctrans import config as config_module  # noqa: E402
from ctrans.client import InferenceClient, build_payload  # noqa: E402
from ctrans.errors import (  # noqa: E402
    BadResponse,
    ConfigError,
    ModelNotLoaded,
    RequestTimeout,
    ServerUnreachable,
)

STATE = {
    "behavior": "ok",
    "requests": [],
    "headers": [],
    "models": ["local-model"],
}


def _ok_body():
    return {
        "id": "chatcmpl-1",
        "model": "local-model",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": "翻訳結果"}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, *args):
        pass

    def log_error(self, *args):
        pass

    def _send(self, status, payload, content_type="application/json"):
        body = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        try:
            if STATE["behavior"] == "models_broken":
                self._send(500, {"error": {"message": "models is down"}})
                return
            self._send(200, {"object": "list", "data": [{"id": m} for m in STATE["models"]]})
        except OSError:
            pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length)
        try:
            STATE["requests"].append(json.loads(raw.decode("utf-8")))
        except ValueError:
            STATE["requests"].append(None)
        STATE["headers"].append({k.lower(): v for k, v in self.headers.items()})

        behavior = STATE["behavior"]
        try:
            if behavior == "slow":
                time.sleep(3.0)
                self._send(200, _ok_body())
            elif behavior == "model_missing":
                self._send(404, {"error": {"message": "Model 'x' is not loaded"}})
            elif behavior == "loading":
                # llama-server が読み込み中に返す形
                self._send(
                    503,
                    {"error": {"code": 503, "message": "Loading model",
                               "type": "unavailable_error"}},
                )
            elif behavior == "garbage":
                self._send(200, b"<html>not json at all</html>", "text/html")
            elif behavior == "no_choices":
                self._send(200, {"model": "local-model", "choices": []})
            elif behavior == "different_model":
                # llama-server は要求の model 欄を見ない。自分の名前で答える
                body = _ok_body()
                body["model"] = "a-completely-different-model"
                self._send(200, body)
            elif behavior == "echoes_markers":
                # 実機の LFM2.5-1.2B がこう返した
                body = _ok_body()
                body["choices"][0]["message"]["content"] = (
                    "<<<BEGIN_DATA_abcd1234>>>\ntranslated body\n<<<END_DATA_abcd1234>>>"
                )
                self._send(200, body)
            elif behavior == "content_not_string":
                self._send(200, {"choices": [{"message": {"content": {"oops": 1}}}]})
            elif behavior == "server_error":
                self._send(500, {"error": {"message": "internal failure"}})
            else:
                self._send(200, _ok_body())
        except OSError:
            # 相手が待つのをやめて切った場合（タイムアウトの試験）
            pass


class ClientTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        cls.server.daemon_threads = True
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.empty = Path(tempfile.mkdtemp(prefix="ctrans-test-"))

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        STATE.update(behavior="ok", requests=[], headers=[], models=["local-model"])

    def make_config(self, **overrides):
        base = {
            "endpoint": f"http://127.0.0.1:{self.port}/v1",
            "model": "local-model",
            "connect_timeout_s": 2.0,
            "read_timeout_s": 5.0,
        }
        base.update(overrides)
        # 実マシンの設定ファイルを読ませない。空のディレクトリを指す
        return config_module.load(
            env={}, overrides=base, repo_dir=self.empty, user_dir=self.empty
        )

    def client(self, **overrides):
        return InferenceClient(self.make_config(**overrides))


# --------------------------------------------------------------------------


class TestPayload(unittest.TestCase):
    """CLAUDE.md 第4節 1. ツール／関数呼び出しを一切与えない。"""

    def test_payload_never_carries_tools(self):
        payload = build_payload("m", "system", "user", 0.2)
        self.assertEqual(set(payload), {"model", "messages", "temperature", "stream"})
        for forbidden in ("tools", "functions", "tool_choice", "function_call"):
            self.assertNotIn(forbidden, payload)

    def test_payload_is_two_messages_only(self):
        payload = build_payload("m", "S", "U", 0.0)
        self.assertEqual(
            payload["messages"],
            [{"role": "system", "content": "S"}, {"role": "user", "content": "U"}],
        )

    def test_streaming_is_off(self):
        self.assertIs(build_payload("m", "S", "U", 0.0)["stream"], False)


class TestHappyPath(ClientTestCase):
    def test_returns_content(self):
        result = self.client().complete("system", "user")
        self.assertEqual(result.text, "翻訳結果")
        self.assertEqual(result.model, "local-model")
        self.assertEqual(result.usage["total_tokens"], 15)
        self.assertGreaterEqual(result.elapsed_ms, 0)

    def test_request_has_no_tools(self):
        self.client().complete("system", "user")
        sent = STATE["requests"][-1]
        for forbidden in ("tools", "functions", "tool_choice"):
            self.assertNotIn(forbidden, sent)

    def test_client_is_stateless_between_calls(self):
        """CLAUDE.md 第4節 4. 会話履歴・メモリを持たせない。"""
        client = self.client()
        client.complete("system", "一回目")
        client.complete("system", "一回目")
        self.assertEqual(STATE["requests"][0], STATE["requests"][1])

        client.complete("system", "二回目")
        third = STATE["requests"][2]
        self.assertEqual(len(third["messages"]), 2)
        self.assertNotIn("一回目", json.dumps(third, ensure_ascii=False))

    def test_no_authorization_header_when_key_is_empty(self):
        self.client().complete("system", "user")
        self.assertNotIn("authorization", STATE["headers"][-1])

    def test_authorization_header_when_key_is_set(self):
        self.client(api_key="dummy-key").complete("system", "user")
        self.assertEqual(STATE["headers"][-1]["authorization"], "Bearer dummy-key")

    def test_list_models(self):
        STATE["models"] = ["a-model", "b-model"]
        self.assertEqual(self.client().list_models(), ["a-model", "b-model"])


class TestModelResolution(ClientTestCase):
    """llama-server は1プロセス1モデルで、要求の model 欄を見ない。

    GGUF のパスや HF のリポジトリ名を設定へ書き写させないための "auto"。
    """

    def test_named_model_is_sent_as_written(self):
        self.client(model="local-model").complete("system", "user")
        self.assertEqual(STATE["requests"][-1]["model"], "local-model")

    def test_auto_asks_the_server_and_sends_what_it_finds(self):
        STATE["models"] = ["C:\\models\\Qwen3-4B-Instruct-Q4_K_M.gguf"]
        self.client(model="auto").complete("system", "user")
        self.assertEqual(
            STATE["requests"][-1]["model"], "C:\\models\\Qwen3-4B-Instruct-Q4_K_M.gguf"
        )

    def test_auto_refuses_to_choose_between_several(self):
        """黙って一つ目を使わない。別のモデルで翻訳されたことに気づけなくなる。"""
        STATE["models"] = ["first-model", "second-model"]
        with self.assertRaises(ConfigError) as caught:
            self.client(model="auto").complete("system", "user")
        self.assertIn("first-model", caught.exception.hint)
        self.assertIn("second-model", caught.exception.hint)
        self.assertEqual(STATE["requests"], [])

    def test_auto_with_nothing_loaded(self):
        STATE["models"] = []
        with self.assertRaises(ModelNotLoaded):
            self.client(model="auto").complete("system", "user")

    def test_auto_does_not_misreport_a_4xx_as_a_name_mismatch(self):
        STATE.update(behavior="model_missing", models=["whatever-is-loaded"])
        with self.assertRaises(BadResponse):
            self.client(model="auto").complete("system", "user")

    def test_resolve_model_does_not_cache(self):
        """クライアントに状態を持たせない。属性は config だけのまま。"""
        client = self.client(model="auto")
        STATE["models"] = ["first"]
        self.assertEqual(client.resolve_model(), "first")
        STATE["models"] = ["second"]
        self.assertEqual(client.resolve_model(), "second")
        self.assertEqual(set(type(client).__slots__), {"config"})


class TestModelResolution(ClientTestCase):
    """指定した物と違うモデルで訳されるのを防ぐ。

    llama-server は要求の model 欄を見ない。突き合わせないと、
    設定に書いた名前と違うモデルが黙って答える。
    """

    def test_an_explicit_name_that_the_server_has(self):
        STATE["models"] = ["local-model", "other-model"]
        self.assertEqual(self.client().resolve_model(), "local-model")

    def test_an_explicit_name_the_server_does_not_have(self):
        STATE["models"] = ["something-else"]
        with self.assertRaises(ModelNotLoaded) as caught:
            self.client().resolve_model()
        self.assertIn("something-else", caught.exception.hint)
        self.assertIn("auto", caught.exception.hint)

    def test_auto_with_exactly_one_model(self):
        STATE["models"] = ["the-only-one"]
        self.assertEqual(self.client(model="auto").resolve_model(), "the-only-one")

    def test_auto_with_several_models_refuses_to_guess(self):
        STATE["models"] = ["one", "two"]
        with self.assertRaises(ConfigError) as caught:
            self.client(model="auto").resolve_model()
        self.assertIn("one", caught.exception.hint)
        self.assertIn("two", caught.exception.hint)

    def test_auto_with_no_models(self):
        STATE["models"] = []
        with self.assertRaises(ModelNotLoaded):
            self.client(model="auto").resolve_model()

    def test_an_explicit_name_with_no_models_loaded(self):
        STATE["models"] = []
        with self.assertRaises(ModelNotLoaded):
            self.client().resolve_model()

    def test_an_empty_model_is_refused(self):
        with self.assertRaises(ConfigError):
            self.client(model="").resolve_model()

    def test_an_explicit_name_survives_a_server_without_a_model_list(self):
        """一覧を出さないサーバーもある。明示された名前は尊重する（代替はしない）。"""
        STATE["behavior"] = "models_broken"
        self.assertEqual(self.client().resolve_model(), "local-model")

    def test_auto_cannot_work_without_a_model_list(self):
        STATE["behavior"] = "models_broken"
        with self.assertRaises(BadResponse):
            self.client(model="auto").resolve_model()

    def test_a_wrong_model_is_refused_before_anything_is_sent(self):
        STATE["models"] = ["something-else"]
        with self.assertRaises(ModelNotLoaded):
            self.client().complete("system", "user")
        self.assertEqual(STATE["requests"], [])

    def test_the_answering_model_is_reported_next_to_the_requested_one(self):
        result = self.client().complete("system", "user")
        self.assertEqual(result.requested_model, "local-model")
        self.assertEqual(result.model, "local-model")
        self.assertFalse(result.substituted)

    def test_a_different_answering_model_is_flagged(self):
        STATE["behavior"] = "different_model"
        result = self.client().complete("system", "user")
        self.assertTrue(result.substituted)
        self.assertEqual(result.requested_model, "local-model")
        self.assertEqual(result.model, "a-completely-different-model")


class TestErrors(ClientTestCase):
    def test_server_unreachable(self):
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        closed_port = sock.getsockname()[1]
        sock.close()

        client = self.client(endpoint=f"http://127.0.0.1:{closed_port}/v1")
        with self.assertRaises(ServerUnreachable) as caught:
            client.complete("system", "user")
        self.assertIn("LM Studio", caught.exception.hint)
        self.assertEqual(caught.exception.exit_code, 3)

    def test_unresolvable_host(self):
        client = self.client(endpoint="http://this-host-does-not-exist.invalid/v1")
        with self.assertRaises(ServerUnreachable):
            client.complete("system", "user")

    def test_model_not_loaded_is_distinguished_from_other_4xx(self):
        STATE["behavior"] = "model_missing"
        STATE["models"] = ["some-other-model"]
        with self.assertRaises(ModelNotLoaded) as caught:
            self.client().complete("system", "user")
        self.assertEqual(caught.exception.exit_code, 4)
        self.assertIn("some-other-model", caught.exception.hint)

    def test_no_model_loaded_at_all(self):
        STATE["behavior"] = "model_missing"
        STATE["models"] = []
        with self.assertRaises(ModelNotLoaded) as caught:
            self.client().complete("system", "user")
        self.assertIn("一つもロードされていません", caught.exception.message)

    def test_4xx_with_the_model_present_is_not_reported_as_unloaded(self):
        STATE["behavior"] = "model_missing"
        STATE["models"] = ["local-model"]
        with self.assertRaises(BadResponse):
            self.client().complete("system", "user")

    def test_model_still_loading_is_not_reported_as_a_missing_model(self):
        """待てば終わる状態と、ロードし忘れは、打つ手が違う。"""
        STATE["behavior"] = "loading"
        with self.assertRaises(ModelNotLoaded) as caught:
            self.client().complete("system", "user")
        self.assertIn("読み込み中", caught.exception.message)
        self.assertIn("待って", caught.exception.hint)

    def test_read_timeout(self):
        STATE["behavior"] = "slow"
        with self.assertRaises(RequestTimeout) as caught:
            self.client(read_timeout_s=0.5).complete("system", "user")
        self.assertEqual(caught.exception.phase, "read")
        self.assertEqual(caught.exception.exit_code, 5)

    def test_non_json_response(self):
        STATE["behavior"] = "garbage"
        with self.assertRaises(BadResponse):
            self.client().complete("system", "user")

    def test_empty_choices(self):
        STATE["behavior"] = "no_choices"
        with self.assertRaises(BadResponse):
            self.client().complete("system", "user")

    def test_content_is_not_a_string(self):
        STATE["behavior"] = "content_not_string"
        with self.assertRaises(BadResponse):
            self.client().complete("system", "user")

    def test_server_error(self):
        STATE["behavior"] = "server_error"
        with self.assertRaises(BadResponse) as caught:
            self.client().complete("system", "user")
        self.assertIn("500", str(caught.exception))

    def test_models_endpoint_failure_is_reported(self):
        STATE["behavior"] = "models_broken"
        with self.assertRaises(BadResponse):
            self.client().list_models()

    def test_errors_carry_a_next_step(self):
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        closed_port = sock.getsockname()[1]
        sock.close()
        client = self.client(endpoint=f"http://127.0.0.1:{closed_port}/v1")
        try:
            client.complete("system", "user")
        except ServerUnreachable as exc:
            self.assertTrue(exc.hint, "hint が空だと、利用者は次に何をすればよいか分からない")


if __name__ == "__main__":
    unittest.main(verbosity=2)
