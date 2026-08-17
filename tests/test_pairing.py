"""ペアリングの試験。

token と Origin を人が写す作業を消すための仕掛けなので、
**消してはいけない門まで一緒に消えていないか**が見どころになる。
"""

import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

from ctrans import config as config_module  # noqa: E402
from ctrans.serve import Pairing, build_server  # noqa: E402

ALLOWED = "chrome-extension://abcdefghijklmnopabcdefghijklmnop"
NEWCOMER = "chrome-extension://zzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzz"
WEB = "https://evil.example"


class TestPairingState(unittest.TestCase):
    """HTTP を通さない、受付そのものの振る舞い。"""

    def test_closed_by_default(self):
        pairing = Pairing()
        self.assertFalse(pairing.is_open())
        self.assertIsNone(pairing.submit(NEWCOMER))

    def test_opens_for_a_while(self):
        pairing = Pairing()
        pairing.open(30)
        self.assertTrue(pairing.is_open())
        self.assertGreater(pairing.seconds_left(), 25)

    def test_close_gives_up_a_waiting_request(self):
        pairing = Pairing()
        pairing.open(30)
        answers = []
        thread = threading.Thread(target=lambda: answers.append(pairing.submit(NEWCOMER)))
        thread.start()
        _wait_for(lambda: pairing.pending_origin() == NEWCOMER)
        pairing.close()
        thread.join(timeout=5)
        self.assertEqual(answers, [False])

    def test_approval_reaches_the_waiting_request(self):
        pairing = Pairing()
        pairing.open(30)
        answers = []
        thread = threading.Thread(target=lambda: answers.append(pairing.submit(NEWCOMER)))
        thread.start()
        _wait_for(lambda: pairing.pending_origin() == NEWCOMER)
        pairing.decide(True)
        thread.join(timeout=5)
        self.assertEqual(answers, [True])

    def test_accepting_one_closes_the_window(self):
        """一件受け付けたら窓を閉じる。人が決めるまで次は入ってこない。"""
        pairing = Pairing()
        pairing.open(30)
        thread = threading.Thread(target=lambda: pairing.submit(NEWCOMER))
        thread.start()
        _wait_for(lambda: pairing.pending_origin() == NEWCOMER)

        self.assertFalse(pairing.is_open())
        self.assertIsNone(pairing.submit(WEB))      # 窓が閉じているので門前払い

        pairing.decide(False)
        thread.join(timeout=5)

    def test_a_second_request_while_one_is_pending_is_refused(self):
        """窓を開け直しても、決着していない一件があるうちは受けない。"""
        pairing = Pairing()
        pairing.open(30)
        thread = threading.Thread(target=lambda: pairing.submit(NEWCOMER))
        thread.start()
        _wait_for(lambda: pairing.pending_origin() == NEWCOMER)

        pairing.open(30)                            # 人がもう一度押した状況
        with self.assertRaises(RuntimeError):
            pairing.submit(WEB)

        pairing.decide(False)
        thread.join(timeout=5)

    def test_a_decision_without_a_request_does_nothing(self):
        pairing = Pairing()
        self.assertFalse(pairing.decide(True))


def _maybe_json(raw):
    """204 のように本文が無い応答もある。"""
    if not raw:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return None


def _wait_for(condition, timeout=5.0):
    import time
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    raise AssertionError("待っていた状態にならなかった")


class PairingOverHttp(unittest.TestCase):
    def setUp(self):
        self.empty = Path(tempfile.mkdtemp(prefix="ctrans-pair-"))
        config = config_module.load(
            env={}, repo_dir=self.empty, user_dir=self.empty,
            overrides={
                "model": "auto",
                ("serve", "allowed_origins"): [ALLOWED],
            },
        )
        self.server = build_server(config, port=0, token="pair-token")
        threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
        ).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def pair(self, origin, method="POST"):
        request = urllib.request.Request(
            self.base + "/pair", data=b"{}" if method == "POST" else None, method=method
        )
        request.add_header("Content-Type", "application/json")
        if origin:
            request.add_header("Origin", origin)
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                return response.status, dict(response.headers), _maybe_json(response.read())
        except urllib.error.HTTPError as exc:
            return exc.code, dict(exc.headers), _maybe_json(exc.read())

    # -- 閉じているとき --------------------------------------------------

    def test_refused_while_the_window_is_closed(self):
        status, _, body = self.pair(NEWCOMER)
        self.assertEqual(status, 403)
        self.assertEqual(body["error"]["type"], "pairing_closed")
        self.assertNotIn(NEWCOMER, self.server.allowed_origins)

    def test_closed_window_does_not_leak_the_token(self):
        _, _, body = self.pair(NEWCOMER)
        self.assertNotIn("pair-token", json.dumps(body))

    def test_other_routes_still_need_the_token_while_pairing_is_open(self):
        """受付を開けても、開くのは /pair だけ。他は今まで通り。"""
        self.server.pairing.open(30)
        request = urllib.request.Request(
            self.base + "/translate", data=b'{"text":"x"}', method="POST")
        request.add_header("Content-Type", "application/json")
        request.add_header("Origin", NEWCOMER)
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(request, timeout=10)
        self.assertIn(caught.exception.code, (401, 403))

    # -- 開いているとき --------------------------------------------------

    def test_approved_pairing_returns_the_token_and_registers_the_origin(self):
        self.server.pairing.open(30)
        answers = []
        thread = threading.Thread(target=lambda: answers.append(self.pair(NEWCOMER)))
        thread.start()
        _wait_for(lambda: self.server.pairing.pending_origin() == NEWCOMER)
        self.server.pairing.decide(True)
        thread.join(timeout=10)

        status, headers, body = answers[0]
        self.assertEqual(status, 200)
        self.assertEqual(body["token"], "pair-token")
        self.assertIn(NEWCOMER, self.server.allowed_origins)
        self.assertEqual(headers["Access-Control-Allow-Origin"], NEWCOMER)

    def test_denied_pairing_gives_nothing(self):
        self.server.pairing.open(30)
        answers = []
        thread = threading.Thread(target=lambda: answers.append(self.pair(NEWCOMER)))
        thread.start()
        _wait_for(lambda: self.server.pairing.pending_origin() == NEWCOMER)
        self.server.pairing.decide(False)
        thread.join(timeout=10)

        status, _, body = answers[0]
        self.assertEqual(status, 403)
        self.assertEqual(body["error"]["type"], "pairing_denied")
        self.assertNotIn(NEWCOMER, self.server.allowed_origins)
        self.assertNotIn("pair-token", json.dumps(body))

    # -- 誰でも通してはいけない ------------------------------------------

    def test_a_web_page_origin_is_refused_even_while_open(self):
        """窓が開いていても、ふつうの Web ページは対象外。"""
        self.server.pairing.open(30)
        status, _, body = self.pair(WEB)
        self.assertEqual(status, 400)
        self.assertIsNone(self.server.pairing.pending_origin())

    def test_a_request_without_an_origin_is_refused(self):
        self.server.pairing.open(30)
        status, _, body = self.pair(None)
        self.assertEqual(status, 400)

    def test_preflight_is_allowed_only_while_the_window_is_open(self):
        status, _, _ = self.pair(NEWCOMER, method="OPTIONS")
        self.assertEqual(status, 403)

        self.server.pairing.open(30)
        status, headers, _ = self.pair(NEWCOMER, method="OPTIONS")
        self.assertEqual(status, 204)
        self.assertEqual(headers["Access-Control-Allow-Origin"], NEWCOMER)


class TestKeepAlive(PairingOverHttp):
    """本文を読み切らないと、使い回された接続で次の要求が壊れる。

    実際に `Unsupported method ('{}POST')` として出た。
    読み残した `{}` が次の要求の先頭に混ざっていた。
    """

    def _conn(self):
        import http.client
        host, port = self.server.server_address
        connection = http.client.HTTPConnection(host, port, timeout=10)
        self.addCleanup(connection.close)
        return connection

    def _post_pair(self, connection, origin):
        connection.request(
            "POST", "/pair", body=b"{}",
            headers={"Content-Type": "application/json", "Origin": origin},
        )
        response = connection.getresponse()
        body = response.read()
        return response.status, body

    def test_two_pair_requests_on_one_connection(self):
        connection = self._conn()
        first, _ = self._post_pair(connection, NEWCOMER)
        second, _ = self._post_pair(connection, NEWCOMER)
        # どちらも「受付が閉じている」で断られる。501 になっていないこと
        self.assertEqual(first, 403)
        self.assertEqual(second, 403)

    def test_a_successful_pair_closes_its_connection_on_purpose(self):
        """/pair だけは接続を使い回さない。

        人の応答を待つあいだ時間が空く経路で、ここが壊れると
        拡張機能からは「繋がりません」としか見えなくなる。
        使い回さなければ、そもそも壊れようがない。
        """
        self.server.pairing.open(30)
        connection = self._conn()

        answers = []
        thread = threading.Thread(
            target=lambda: answers.append(self._post_pair(connection, NEWCOMER)))
        thread.start()
        _wait_for(lambda: self.server.pairing.pending_origin() == NEWCOMER)
        self.server.pairing.decide(True)
        thread.join(timeout=10)

        status, body = answers[0]
        self.assertEqual(status, 200)
        self.assertIn(b"pair-token", body)

        # 繋ぎ直せば、続けて話せること
        status, _ = self._post_pair(self._conn(), NEWCOMER)
        self.assertEqual(status, 403)


class TestWriteLocal(unittest.TestCase):
    """GUI が書く設定ファイル。人に JSON を触らせないための口。"""

    def setUp(self):
        self.repo = Path(tempfile.mkdtemp(prefix="ctrans-write-"))

    def read(self):
        return json.loads((self.repo / "local.json").read_text(encoding="utf-8"))

    def test_writes_only_what_differs_from_the_defaults(self):
        config_module.write_local({"model": "auto"}, repo_dir=self.repo)
        self.assertEqual(self.read(), {"model": "auto"})

    def test_keeps_keys_it_was_not_asked_about(self):
        config_module.write_local({"model": "auto"}, repo_dir=self.repo)
        config_module.write_local({"target_language": "zh"}, repo_dir=self.repo)
        written = self.read()
        self.assertEqual(written["model"], "auto")
        self.assertEqual(written["target_language"], "zh")

    def test_a_language_pair_that_cannot_work_is_refused(self):
        """母語と控えが同じだと "auto" の行き先が決まらない。書く前に落とす。"""
        with self.assertRaises(Exception):
            config_module.write_local({"target_language": "en"}, repo_dir=self.repo)
        self.assertFalse((self.repo / "local.json").exists())

    def test_the_result_can_be_loaded_back(self):
        config_module.write_local(
            {"model": "auto", "serve": {"allowed_origins": [ALLOWED]}}, repo_dir=self.repo
        )
        empty = Path(tempfile.mkdtemp())
        config = config_module.load(env={}, repo_dir=self.repo, user_dir=empty)
        self.assertEqual(config.model, "auto")
        self.assertEqual(config.serve.allowed_origins, (ALLOWED,))

    def test_bad_values_are_refused_before_anything_is_written(self):
        with self.assertRaises(Exception):
            config_module.write_local({"endpoint": "ftp://x/v1"}, repo_dir=self.repo)
        self.assertFalse((self.repo / "local.json").exists())

    def test_a_bad_origin_is_refused(self):
        with self.assertRaises(Exception):
            config_module.write_local(
                {"serve": {"allowed_origins": ["https://example.com"]}}, repo_dir=self.repo
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
