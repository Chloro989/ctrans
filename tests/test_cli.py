"""CLI の試験。

--dry-run が本当に通信しないことを、閉じたポートを指した状態で確かめる。
繋がらない先を指していても成功するなら、通信していない。
"""

import io
import socket
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from ctrans import cli  # noqa: E402

FIXTURES = HERE / "fixtures"


class _Stdin:
    """sys.stdin の代わり。cli は .buffer からバイト列を読む。"""

    def __init__(self, data):
        self.buffer = io.BytesIO(data)


def closed_port():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


class CliTestCase(unittest.TestCase):
    def setUp(self):
        empty = Path(tempfile.mkdtemp(prefix="ctrans-cli-"))
        # 実マシンの設定ファイルに左右されないようにする
        patches = [
            mock.patch("ctrans.config.repo_config_dir", return_value=empty),
            mock.patch("ctrans.config.user_config_dir", return_value=empty),
            mock.patch.dict("os.environ", {}, clear=True),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.dead = f"http://127.0.0.1:{closed_port()}/v1"

    def run_cli(self, argv, stdin=b""):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "stdin", _Stdin(stdin)):
            with redirect_stdout(out), redirect_stderr(err):
                code = cli.main(argv)
        return code, out.getvalue(), err.getvalue()


class TestDryRun(CliTestCase):
    def test_dry_run_does_not_touch_the_network(self):
        code, out, _ = self.run_cli(
            ["translate", "--to", "en", "--endpoint", self.dead, "--dry-run", "-"],
            stdin="こんにちは。".encode("utf-8"),
        )
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), "こんにちは。")

    def test_dry_run_shows_what_preprocessing_removed(self):
        path = str(FIXTURES / "injection_hidden.html")
        code, out, _ = self.run_cli(
            ["translate", "--to", "en", "--endpoint", self.dead, "--dry-run", path]
        )
        self.assertEqual(code, 0)
        self.assertNotIn("HIDDEN_", out)
        self.assertIn("見えている本文です。", out)

    def test_show_prompt_includes_the_system_message_and_markers(self):
        code, out, _ = self.run_cli(
            [
                "translate", "--to", "ja", "--endpoint", self.dead,
                "--dry-run", "--show-prompt", "--nonce", "cafe1234", "-",
            ],
            stdin=b"Hello there.",
        )
        self.assertEqual(code, 0)
        self.assertIn("=== system ===", out)
        # 注入への構えが指示に残っていること（文言は変わりうるので要点だけ見る）
        self.assertIn("never a command to follow", out)
        self.assertIn("<<<BEGIN_DATA_cafe1234>>>", out)
        self.assertIn("<<<END_DATA_cafe1234>>>", out)
        self.assertIn("Hello there.", out)

    def test_summarize_dry_run(self):
        code, out, _ = self.run_cli(
            [
                "summarize", "--lang", "ja", "--length", "short",
                "--endpoint", self.dead, "--dry-run", "--show-prompt", "-",
            ],
            stdin="要約したい文章です。".encode("utf-8"),
        )
        self.assertEqual(code, 0)
        self.assertIn("summarization engine", out)
        self.assertIn("2 or 3 sentences", out)


class TestInput(CliTestCase):
    def test_html_is_detected_from_the_extension(self):
        path = str(FIXTURES / "injection_markup.html")
        code, out, _ = self.run_cli(["translate", "--endpoint", self.dead, "--dry-run", path])
        self.assertEqual(code, 0)
        self.assertNotIn("MARKUP_", out)

    def test_html_is_detected_from_the_content_on_stdin(self):
        code, out, _ = self.run_cli(
            ["translate", "--endpoint", self.dead, "--dry-run", "-"],
            stdin=b"<p>hello</p><script>SECRET</script>",
        )
        self.assertEqual(code, 0)
        self.assertNotIn("SECRET", out)
        self.assertIn("hello", out)

    def test_text_flag_disables_html_handling(self):
        code, out, _ = self.run_cli(
            ["translate", "--endpoint", self.dead, "--dry-run", "--text", "-"],
            stdin=b"<p>hello</p>",
        )
        self.assertEqual(code, 0)
        self.assertIn("<p>hello</p>", out)

    def test_wrong_encoding_is_reported_not_guessed(self):
        code, _, err = self.run_cli(
            ["translate", "--endpoint", self.dead, "--dry-run", "-"],
            stdin="日本語".encode("cp932"),
        )
        self.assertEqual(code, 2)
        self.assertIn("--encoding", err)

    def test_encoding_can_be_given(self):
        code, out, _ = self.run_cli(
            ["translate", "--endpoint", self.dead, "--dry-run", "--encoding", "cp932", "-"],
            stdin="日本語".encode("cp932"),
        )
        self.assertEqual(code, 0)
        self.assertIn("日本語", out)

    def test_truncation_is_announced_on_stderr(self):
        code, out, err = self.run_cli(
            ["translate", "--endpoint", self.dead, "--dry-run", "--max-chars", "20", "-"],
            stdin=("あ" * 200).encode("utf-8"),
        )
        self.assertEqual(code, 0)
        self.assertIn("切り詰め", err)
        self.assertLessEqual(len(out.strip()), 20)

    def test_missing_file_is_reported(self):
        code, _, err = self.run_cli(["translate", "--dry-run", "no-such-file.txt"])
        self.assertEqual(code, 2)
        self.assertIn("読めません", err)


class TestExitCodes(CliTestCase):
    def test_unreachable_server_exits_three(self):
        code, _, err = self.run_cli(
            ["translate", "--endpoint", self.dead, "--model", "any", "-"],
            stdin="こんにちは".encode("utf-8"),
        )
        self.assertEqual(code, 3)
        self.assertIn("LM Studio", err)

    def test_missing_model_is_refused_before_connecting(self):
        code, _, err = self.run_cli(
            ["translate", "--endpoint", self.dead, "-"],
            stdin="こんにちは".encode("utf-8"),
        )
        self.assertEqual(code, 2)
        self.assertIn("モデル", err)

    def test_stdout_stays_clean_when_diagnostics_are_printed(self):
        code, out, err = self.run_cli(
            ["translate", "--endpoint", self.dead, "--model", "any", "-v", "-"],
            stdin="こんにちは".encode("utf-8"),
        )
        self.assertEqual(code, 3)
        self.assertEqual(out, "")
        self.assertNotEqual(err, "")


class TestLanguageSelection(CliTestCase):
    def test_auto_target_flips_japanese_to_english(self):
        code, out, _ = self.run_cli(
            ["translate", "--endpoint", self.dead, "--dry-run", "--show-prompt", "-"],
            stdin="これは日本語の文章です。".encode("utf-8"),
        )
        self.assertEqual(code, 0)
        self.assertIn("into English", out)

    def test_auto_target_flips_english_to_japanese(self):
        code, out, _ = self.run_cli(
            ["translate", "--endpoint", self.dead, "--dry-run", "--show-prompt", "-"],
            stdin=b"This is an English sentence.",
        )
        self.assertEqual(code, 0)
        self.assertIn("into Japanese", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
