"""画面の試験。

見た目は確かめられない。確かめるのは、画面の値が設定の形に正しく落ち、
それが load() で読み戻せることまで。ここが崩れると、
「保存したのに効かない」という一番たちの悪い形で出る。

画面を出せない環境（表示装置の無い Linux 等）では飛ばす。
"""

import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from ctrans import config as config_module, prompts  # noqa: E402
from ctrans.errors import ConfigError  # noqa: E402
from ctrans.gui import Application, require_tkinter  # noqa: E402


def _tk_or_skip():
    try:
        require_tkinter()
    except ConfigError as exc:
        raise unittest.SkipTest(str(exc))
    import tkinter
    try:
        tkinter.Tk().destroy()
    except Exception as exc:      # 表示装置が無い
        raise unittest.SkipTest(f"画面を開けません: {exc}")


class GuiTestCase(unittest.TestCase):
    def setUp(self):
        _tk_or_skip()
        self.repo = Path(tempfile.mkdtemp(prefix="ctrans-gui-"))
        self.empty = Path(tempfile.mkdtemp())
        self.config = config_module.load(
            env={}, repo_dir=self.repo, user_dir=self.empty,
            overrides={
                "endpoint": "http://127.0.0.1:8081/v1",
                "model": "auto",
                # 0 番で待ち受ける。本物の 8765 を奪わないため
                ("serve", "port"): 0,
            },
        )
        # 置き場を差し替える。試験が本物の config/local.json を書き潰さないため
        self.app = Application(self.config, repo_dir=self.repo, user_dir=self.empty)
        self.addCleanup(self.app.root.destroy)
        self.addCleanup(self.app.stop_service)


class TestBuild(GuiTestCase):
    def test_fields_start_from_the_configuration(self):
        self.assertEqual(self.app.endpoint_var.get(), "http://127.0.0.1:8081/v1")
        self.assertEqual(self.app.model_var.get(), "auto")
        self.assertEqual(self.app.limit_var.get(), "12000")

    def test_languages_are_shown_by_name_not_by_code(self):
        self.assertEqual(self.app.target_var.get(), prompts.LANGUAGE_LABELS["ja"])
        self.assertEqual(self.app.fallback_var.get(), prompts.LANGUAGE_LABELS["en"])

    def test_service_buttons_start_in_the_right_state(self):
        self.assertEqual(str(self.app.start_button["state"]), "normal")
        self.assertEqual(str(self.app.stop_button["state"]), "disabled")
        # サービスが動いていないうちはペアリングできない
        self.assertEqual(str(self.app.pair_button["state"]), "disabled")


class TestCollect(GuiTestCase):
    def test_screen_values_become_a_configuration(self):
        collected = self.app.collect()
        self.assertEqual(collected["target_language"], "ja")
        self.assertEqual(collected["fallback_language"], "en")
        self.assertEqual(collected["max_input_chars"], 12000)
        self.assertEqual(collected["serve"]["allowed_origins"], [])

    def test_changing_the_language_changes_the_code(self):
        self.app.target_var.set(prompts.LANGUAGE_LABELS["zh"])
        self.assertEqual(self.app.collect()["target_language"], "zh")

    def test_a_non_numeric_limit_is_refused(self):
        self.app.limit_var.set("たくさん")
        with self.assertRaises(ConfigError):
            self.app.collect()

    def test_what_the_screen_collects_can_be_saved_and_read_back(self):
        """画面 → local.json → load() が一周すること。"""
        self.app.target_var.set(prompts.LANGUAGE_LABELS["ko"])
        self.app.limit_var.set("8000")
        config_module.write_local(self.app.collect(), repo_dir=self.repo)

        reloaded = config_module.load(env={}, repo_dir=self.repo, user_dir=self.empty)
        self.assertEqual(reloaded.target_language, "ko")
        self.assertEqual(reloaded.max_input_chars, 8000)
        self.assertEqual(reloaded.normalize.max_chars, 8000)

    def test_every_language_label_maps_back_to_its_code(self):
        for code, label in prompts.LANGUAGE_LABELS.items():
            with self.subTest(code=code):
                self.assertEqual(self.app._code_of(label), code)


class TestOrigins(GuiTestCase):
    def test_origins_can_be_added_and_removed_through_the_list(self):
        origin = "chrome-extension://abcdefghijklmnopabcdefghijklmnop"
        self.app.origin_list.insert("end", origin)
        self.assertEqual(self.app.collect()["serve"]["allowed_origins"], [origin])

        self.app.origin_list.selection_set(0)
        self.app.remove_origin()
        self.assertEqual(self.app.collect()["serve"]["allowed_origins"], [])

    def test_a_web_origin_cannot_be_saved(self):
        self.app.origin_list.insert("end", "https://example.com")
        with self.assertRaises(ConfigError):
            config_module.write_local(self.app.collect(), repo_dir=self.repo)


class TestPairingNeedsTheService(GuiTestCase):
    def test_pairing_without_a_running_service_says_so(self):
        self.app.begin_pairing()
        self.assertIn("サービスを開始", self.app.message.cget("text"))


class TestSavingReachesTheRunningService(GuiTestCase):
    """動かしたまま設定を変えたら、動いている側にも届くこと。

    届いていなかったので、モデルを選び直しても
    「model が "auto" ですが」と言われ続けた。その回帰試験。
    """

    def setUp(self):
        super().setUp()
        self.app.model_var.set("auto")
        self.app.start_service()
        self.assertIsNotNone(self.app.server, self.app.message.cget("text"))

    def test_the_running_service_sees_the_new_model(self):
        self.assertEqual(self.app.server.service.config.model, "auto")

        self.app.model_var.set("4106c6bd@iq2_m")
        self.app.save()

        self.assertEqual(self.app.server.service.config.model, "4106c6bd@iq2_m")
        self.assertIn("反映", self.app.message.cget("text"))

    def test_the_token_survives_the_restart(self):
        """token が変わると、繋いである拡張機能が黙って 401 になる。"""
        before = self.app.server.token
        self.app.limit_var.set("9000")
        self.app.save()
        self.assertEqual(self.app.server.token, before)

    def test_the_paired_origins_survive_the_restart(self):
        origin = "chrome-extension://abcdefghijklmnopabcdefghijklmnop"
        self.app.server.allowed_origins.add(origin)
        self.app.origin_list.insert("end", origin)
        self.app.save()
        self.assertIn(origin, self.app.server.allowed_origins)

    def test_the_new_language_reaches_the_running_service(self):
        self.app.target_var.set(prompts.LANGUAGE_LABELS["ru"])
        self.app.save()
        self.assertEqual(self.app.server.service.config.target_language, "ru")

    def test_a_bad_value_does_not_take_the_service_down(self):
        self.app.limit_var.set("たくさん")
        self.app.save()
        self.assertIsNotNone(self.app.server)
        self.assertEqual(self.app.server.service.config.max_input_chars, 12000)


if __name__ == "__main__":
    unittest.main(verbosity=2)
