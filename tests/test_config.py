"""設定の読み込みの試験。

見ているのは主に二つ。優先順位が壊れていないことと、
書き間違えた設定が黙って無視されないこと。
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from ctrans import config as config_module  # noqa: E402
from ctrans.errors import ConfigError  # noqa: E402


class ConfigTestCase(unittest.TestCase):
    def setUp(self):
        self.repo = Path(tempfile.mkdtemp(prefix="ctrans-repo-"))
        self.user = Path(tempfile.mkdtemp(prefix="ctrans-user-"))

    def write(self, directory, name, payload):
        path = directory / name
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return path

    def load(self, **kwargs):
        kwargs.setdefault("env", {})
        kwargs.setdefault("repo_dir", self.repo)
        kwargs.setdefault("user_dir", self.user)
        return config_module.load(**kwargs)


class TestDefaults(ConfigTestCase):
    def test_works_with_no_files_at_all(self):
        cfg = self.load()
        self.assertEqual(cfg.endpoint, "http://localhost:1234/v1")
        self.assertEqual(cfg.model, "")
        self.assertEqual(cfg.api_key, "")

    def test_endpoint_is_not_hardcoded_elsewhere(self):
        """エンドポイントは設定から来る（CLAUDE.md 第2節）。"""
        self.write(self.repo, "default.json", {"endpoint": "http://192.168.0.5:8080/v1"})
        self.assertEqual(self.load().endpoint, "http://192.168.0.5:8080/v1")

    def test_urls_are_derived_from_endpoint(self):
        cfg = self.load()
        self.assertEqual(cfg.chat_url, "http://localhost:1234/v1/chat/completions")
        self.assertEqual(cfg.models_url, "http://localhost:1234/v1/models")


class TestPrecedence(ConfigTestCase):
    def test_local_overrides_default(self):
        self.write(self.repo, "default.json", {"model": "shared", "temperature": 0.5})
        self.write(self.repo, "local.json", {"model": "machine-specific"})
        cfg = self.load()
        self.assertEqual(cfg.model, "machine-specific")
        self.assertEqual(cfg.temperature, 0.5)      # 上書きされていない値は残る

    def test_user_directory_overrides_repo(self):
        self.write(self.repo, "local.json", {"model": "repo"})
        self.write(self.user, "config.json", {"model": "user-dir"})
        self.assertEqual(self.load().model, "user-dir")

    def test_environment_overrides_files(self):
        self.write(self.repo, "local.json", {"model": "from-file"})
        cfg = self.load(env={"CTRANS_MODEL": "from-env"})
        self.assertEqual(cfg.model, "from-env")

    def test_arguments_override_environment(self):
        cfg = self.load(env={"CTRANS_MODEL": "from-env"}, overrides={"model": "from-args"})
        self.assertEqual(cfg.model, "from-args")

    def test_explicit_path_is_read_last_among_files(self):
        self.write(self.repo, "local.json", {"model": "repo"})
        other = self.write(self.user, "other.json", {"model": "explicit"})
        self.assertEqual(self.load(explicit_path=str(other)).model, "explicit")

    def test_missing_explicit_path_is_an_error(self):
        with self.assertRaises(ConfigError):
            self.load(explicit_path=str(self.repo / "nope.json"))

    def test_sources_are_recorded(self):
        self.write(self.repo, "default.json", {"model": "x"})
        cfg = self.load(env={"CTRANS_MODEL": "y"})
        joined = " ".join(cfg.sources)
        self.assertIn("default.json", joined)
        self.assertIn("CTRANS_MODEL", joined)


class TestEnvironmentParsing(ConfigTestCase):
    def test_numbers_are_coerced(self):
        cfg = self.load(env={"CTRANS_READ_TIMEOUT_S": "42.5", "CTRANS_MAX_INPUT_CHARS": "500"})
        self.assertEqual(cfg.read_timeout_s, 42.5)
        self.assertEqual(cfg.max_input_chars, 500)

    def test_booleans_are_coerced(self):
        for raw, expected in (("1", True), ("true", True), ("on", True),
                              ("0", False), ("false", False), ("off", False)):
            with self.subTest(raw=raw):
                cfg = self.load(env={"CTRANS_LOG_BODY": raw})
                self.assertIs(cfg.log_body, expected)

    def test_nested_keys_can_be_set(self):
        cfg = self.load(env={"CTRANS_NORMALIZE_NFKC": "false"})
        self.assertFalse(cfg.normalize.nfkc)

    def test_bad_number_is_rejected(self):
        with self.assertRaises(ConfigError):
            self.load(env={"CTRANS_READ_TIMEOUT_S": "はやく"})

    def test_bad_boolean_is_rejected(self):
        with self.assertRaises(ConfigError):
            self.load(env={"CTRANS_LOG_BODY": "maybe"})

    def test_empty_environment_value_is_ignored(self):
        self.write(self.repo, "local.json", {"model": "from-file"})
        self.assertEqual(self.load(env={"CTRANS_MODEL": ""}).model, "from-file")


class TestNestedOverrides(ConfigTestCase):
    """節をまるごと渡したときに、隣のキーを巻き添えにしないこと。

    GUI が {"serve": {"allowed_origins": [...]}} を渡したとき、
    serve.port が消えて KeyError で落ちた。その回帰試験。
    """

    def test_a_nested_override_keeps_its_siblings(self):
        cfg = self.load(overrides={"serve": {"allowed_origins": []}})
        self.assertEqual(cfg.serve.port, 8765)
        self.assertEqual(cfg.serve.max_request_bytes, 2000000)

    def test_a_nested_override_still_applies(self):
        origin = "chrome-extension://abcdefghijklmnopabcdefghijklmnop"
        cfg = self.load(overrides={"serve": {"allowed_origins": [origin]}})
        self.assertEqual(cfg.serve.allowed_origins, (origin,))
        self.assertEqual(cfg.serve.port, 8765)

    def test_a_nested_override_does_not_erase_a_file_value(self):
        self.write(self.repo, "local.json", {"serve": {"port": 9999, "token": "fixed"}})
        cfg = self.load(overrides={"serve": {"allowed_origins": []}})
        self.assertEqual(cfg.serve.port, 9999)
        self.assertEqual(cfg.serve.token, "fixed")

    def test_normalize_can_be_overridden_the_same_way(self):
        cfg = self.load(overrides={"normalize": {"nfkc": False}})
        self.assertFalse(cfg.normalize.nfkc)
        self.assertTrue(cfg.normalize.mixed_script_fold)

    def test_a_scalar_where_a_table_belongs_is_refused(self):
        with self.assertRaises(ConfigError):
            self.load(overrides={"serve": 8765})

    def test_an_unknown_key_inside_a_nested_override_is_refused(self):
        with self.assertRaises(ConfigError):
            self.load(overrides={"serve": {"prot": 8765}})


class TestValidation(ConfigTestCase):
    def test_unknown_key_is_rejected(self):
        """綴り違いが黙って既定値のまま動くのを防ぐ（第5節）。"""
        self.write(self.repo, "local.json", {"endpiont": "http://x/v1"})
        with self.assertRaises(ConfigError) as caught:
            self.load()
        self.assertIn("endpiont", str(caught.exception))

    def test_unknown_nested_key_is_rejected(self):
        self.write(self.repo, "local.json", {"normalize": {"nfkd": True}})
        with self.assertRaises(ConfigError) as caught:
            self.load()
        self.assertIn("normalize.nfkd", str(caught.exception))

    def test_broken_json_reports_the_line(self):
        (self.repo / "local.json").write_text('{"model": }', encoding="utf-8")
        with self.assertRaises(ConfigError) as caught:
            self.load()
        self.assertIn("JSON", str(caught.exception))

    def test_endpoint_scheme_is_checked(self):
        for bad in ("localhost:1234", "file:///etc/passwd", "ftp://x/v1"):
            with self.subTest(endpoint=bad):
                with self.assertRaises(ConfigError):
                    self.load(overrides={"endpoint": bad})

    def test_timeouts_must_be_positive(self):
        for key in ("connect_timeout_s", "read_timeout_s"):
            with self.subTest(key=key):
                with self.assertRaises(ConfigError):
                    self.load(overrides={key: 0})

    def test_temperature_range(self):
        with self.assertRaises(ConfigError):
            self.load(overrides={"temperature": 9.0})

    def test_unknown_override_key_is_rejected(self):
        with self.assertRaises(ConfigError):
            self.load(overrides={"モデル": "x"})


class TestNormalizeOptions(ConfigTestCase):
    def test_options_carry_the_input_limit(self):
        cfg = self.load(overrides={"max_input_chars": 777})
        self.assertEqual(cfg.normalize.max_chars, 777)

    def test_options_reflect_the_file(self):
        self.write(self.repo, "local.json", {"normalize": {"mixed_script_fold": False}})
        cfg = self.load()
        self.assertFalse(cfg.normalize.mixed_script_fold)
        self.assertTrue(cfg.normalize.nfkc)


class TestPaths(unittest.TestCase):
    def test_user_config_dir_is_platform_specific(self):
        path = config_module.user_config_dir()
        self.assertEqual(path.name, "ctrans")
        self.assertTrue(path.is_absolute())

    def test_repo_config_dir_points_at_the_checkout(self):
        path = config_module.repo_config_dir()
        self.assertEqual(path.name, "config")
        self.assertTrue((path / "default.json").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
