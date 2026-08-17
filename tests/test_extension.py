"""拡張機能と Python の食い違いを見つける試験。

JavaScript は動かせない（この環境に Node が無い）。動かせないなら、
せめて**両側に手で書いてある同じもの**が一致していることは見ておく。
言語の一覧を片方だけ増やす、というのが一番起きやすい。
"""

import json
import re
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from ctrans import prompts  # noqa: E402

EXTENSION = HERE.parent / "extension"


def read(name):
    return (EXTENSION / name).read_text(encoding="utf-8")


def code_only(source):
    """注釈を落として、実際に動く部分だけを残す。

    「content.js に 127.0.0.1 を書かない」を確かめたいのであって、
    「なぜ書かないか」の説明まで禁じたいわけではない。

    最初は `//` と `/* */` をどこにあっても落としていた。それだと

        return `${parsed.protocol}//${parsed.host}/*`;

    のような実在するコードまで消える。実際に消え、試験が「書かれていない」
    という嘘の結果を返した。**コードを消す検査は、危険を見逃す検査である。**

    そこで、落とすのは**行頭から始まる注釈だけ**にした。行末に付けた注釈は
    残るが、この用途では足りる。文字列やテンプレートリテラルの途中に
    現れる `//` や `/*` は行頭に来ないので、巻き添えにならない。
    """
    kept = []
    in_block = False
    for line in source.split("\n"):
        head = line.lstrip()
        if in_block:
            if "*/" in line:
                in_block = False
            continue
        if head.startswith("/*"):
            if "*/" not in head[2:]:
                in_block = True
            continue
        if head.startswith("//"):
            continue
        kept.append(line)
    return "\n".join(kept)


class TestLanguageList(unittest.TestCase):
    def test_popup_offers_exactly_the_supported_languages(self):
        html = read("popup.html")
        block = re.search(r'<select id="to">(.*?)</select>', html, re.S)
        self.assertIsNotNone(block, "popup.html に出力言語の選択肢が見つからない")
        offered = set(re.findall(r'<option value="([^"]+)"', block.group(1)))
        expected = {"auto"} | set(prompts.LANGUAGE_NAMES)
        self.assertEqual(
            offered, expected,
            "popup.html の選択肢と LANGUAGE_NAMES がずれています。"
            "片方だけ増やすと、選べるのに serve が 400 を返す組み合わせができます。",
        )

    def test_every_language_has_a_display_label(self):
        self.assertEqual(set(prompts.LANGUAGE_LABELS), set(prompts.LANGUAGE_NAMES))


class TestPanelSettings(unittest.TestCase):
    """枠の設定は background.js と options.js の両方に既定値が書いてある。"""

    def _defaults(self, source):
        block = re.search(r"const DEFAULTS = \{(.*?)\n\};", source, re.S)
        self.assertIsNotNone(block)
        return dict(re.findall(r"(\w+):\s*([^,\n]+)", block.group(1)))

    def test_background_and_options_agree_on_panel_defaults(self):
        background = self._defaults(read("background.js"))
        options = self._defaults(read("options.js"))
        for key in ("panelWidth", "panelHeight", "panelFontSize", "panelTheme"):
            with self.subTest(key=key):
                self.assertIn(key, background)
                self.assertIn(key, options)
                self.assertEqual(background[key], options[key])

    def test_shared_keys_do_not_disagree(self):
        background = self._defaults(read("background.js"))
        options = self._defaults(read("options.js"))
        for key in set(background) & set(options):
            with self.subTest(key=key):
                self.assertEqual(background[key], options[key])


class TestManifest(unittest.TestCase):
    def test_manifest_is_valid_json(self):
        json.loads(read("manifest.json"))

    def test_host_permission_matches_the_default_service_url(self):
        manifest = json.loads(read("manifest.json"))
        hosts = manifest["host_permissions"]
        default_url = re.search(r'url:\s*"([^"]+)"', read("background.js")).group(1)
        self.assertTrue(
            any(host.startswith(default_url) for host in hosts),
            f"host_permissions {hosts} が既定の接続先 {default_url} を覆っていません",
        )

    def test_only_loopback_hosts_are_permitted(self):
        manifest = json.loads(read("manifest.json"))
        for host in manifest["host_permissions"]:
            self.assertTrue(host.startswith("http://127.0.0.1"), host)

    def test_no_broad_content_scripts(self):
        """全ページに自動注入しない。activeTab で押されたときだけ入る。"""
        manifest = json.loads(read("manifest.json"))
        self.assertNotIn("content_scripts", manifest)
        self.assertIn("activeTab", manifest["permissions"])


class TestTheme(unittest.TestCase):
    """配色は結果の枠だけでなく、拡張機能の画面すべてに効くこと。

    「明るい」を選んだのに設定画面が暗いままだと、
    設定が効いていないと読まれる。実際にそう報告された。
    """

    def test_both_pages_load_the_shared_theme_script(self):
        for page in ("options.html", "popup.html"):
            with self.subTest(page=page):
                self.assertIn('src="theme.js"', read(page))

    def test_theme_script_runs_before_the_page_script(self):
        for page, script in (("options.html", "options.js"), ("popup.html", "popup.js")):
            with self.subTest(page=page):
                html = read(page)
                self.assertLess(html.index('src="theme.js"'), html.index(f'src="{script}"'))

    def test_pages_define_both_palettes(self):
        for page in ("options.html", "popup.html"):
            with self.subTest(page=page):
                html = read(page)
                self.assertIn(":root {", html)
                self.assertIn(':root[data-theme="dark"]', html)

    def test_pages_do_not_hardcode_the_old_os_following_scheme(self):
        """color-scheme: light dark を書いたままだと OS に引きずられる。"""
        for page in ("options.html", "popup.html"):
            with self.subTest(page=page):
                self.assertNotIn("color-scheme: light dark", read(page))


class TestContextMenu(unittest.TestCase):
    def test_the_permission_is_declared(self):
        manifest = json.loads(read("manifest.json"))
        self.assertIn("contextMenus", manifest["permissions"])

    def test_the_three_entries_exist(self):
        source = read("background.js")
        for menu_id in ("ctrans-translate-selection", "ctrans-translate-page",
                        "ctrans-summarize-page"):
            with self.subTest(menu_id=menu_id):
                self.assertIn(menu_id, source)

    def test_menus_are_cleared_before_being_rebuilt(self):
        """作り直しのたびに増えていかないこと。"""
        self.assertIn("contextMenus.removeAll", read("background.js"))

    def test_the_selection_entry_appears_only_on_a_selection(self):
        source = read("background.js")
        self.assertIn('contexts: ["selection"]', source)


class TestIcons(unittest.TestCase):
    """ストアはアイコンが無いと受け付けない。参照と実体がずれないよう留める。"""

    #: Chrome は 16/32/48/128、Firefox は 48/96 を使う
    REQUIRED = (16, 32, 48, 96, 128)

    def test_every_declared_icon_exists(self):
        manifest = json.loads(read("manifest.json"))
        for group in ("icons", "action"):
            declared = manifest["icons"] if group == "icons" \
                else manifest["action"]["default_icon"]
            for size, path in declared.items():
                with self.subTest(group=group, size=size):
                    self.assertTrue((EXTENSION / path).exists(), path)

    def test_the_sizes_the_stores_ask_for_are_present(self):
        manifest = json.loads(read("manifest.json"))
        for size in self.REQUIRED:
            with self.subTest(size=size):
                self.assertIn(str(size), manifest["icons"])

    def test_the_files_are_real_pngs_of_the_right_size(self):
        import struct

        manifest = json.loads(read("manifest.json"))
        for size, path in manifest["icons"].items():
            with self.subTest(size=size):
                raw = (EXTENSION / path).read_bytes()
                self.assertEqual(raw[:8], b"\x89PNG\r\n\x1a\n", "PNG ではない")
                width, height = struct.unpack(">II", raw[16:24])
                self.assertEqual((width, height), (int(size), int(size)))

    def test_they_can_be_regenerated(self):
        """図柄を変えたくなったときのために、作り方を残してある。"""
        self.assertTrue((EXTENSION.parent / "tools" / "make_icons.py").exists())


class TestStoreReadiness(unittest.TestCase):
    """ストアに出せる状態を保つ。

    権限を足したのに説明を書き忘れる、というのが一番起きやすい。
    書き忘れたまま申請すると差し戻される。
    """

    def _submission(self):
        return (EXTENSION.parent / "docs" / "store-submission.md").read_text(encoding="utf-8")

    def test_every_permission_has_a_written_justification(self):
        manifest = json.loads(read("manifest.json"))
        notes = self._submission()
        for permission in manifest["permissions"]:
            with self.subTest(permission=permission):
                self.assertIn(f"`{permission}`", notes,
                              f"{permission} の用途説明が docs/store-submission.md にありません")

    def test_the_host_permission_is_justified(self):
        manifest = json.loads(read("manifest.json"))
        notes = self._submission()
        for host in manifest["host_permissions"]:
            with self.subTest(host=host):
                self.assertIn(host, notes)

    def test_the_privacy_policy_lists_the_same_permissions(self):
        manifest = json.loads(read("manifest.json"))
        policy = (EXTENSION.parent / "docs" / "privacy.md").read_text(encoding="utf-8")
        for permission in manifest["permissions"]:
            with self.subTest(permission=permission):
                self.assertIn(f"`{permission}`", policy)

    def test_the_version_is_a_plain_three_part_number(self):
        version = json.loads(read("manifest.json"))["version"]
        self.assertRegex(version, r"^\d+\.\d+\.\d+$")

    def test_the_readme_points_at_the_privacy_policy(self):
        readme = (EXTENSION.parent / "README.md").read_text(encoding="utf-8")
        self.assertIn("docs/privacy.md", readme)


class TestPackaging(unittest.TestCase):
    """ストアに上げる zip の中身。

    ファイルを足したのに同梱し忘れる、あるいは開発用の物が混ざる、
    のどちらも起こさないための見張り。
    """

    def _packager(self):
        sys.path.insert(0, str(EXTENSION.parent / "tools"))
        import make_package

        return make_package

    def test_every_file_is_either_included_or_excluded(self):
        """決めていないファイルがあれば、パッケージ作成は止まるべき。"""
        packager = self._packager()
        included, excluded = packager.collect()      # 例外が出ないこと
        self.assertTrue(included)
        self.assertTrue(
            set(p.as_posix() for p in included).isdisjoint(
                p.as_posix() for p in excluded))

    def test_everything_the_manifest_references_is_included(self):
        packager = self._packager()
        included, _ = packager.collect()
        version = packager.check_manifest_references(included)
        self.assertEqual(version, json.loads(read("manifest.json"))["version"])

    def test_the_manifest_lands_at_the_archive_root(self):
        """extension/ ごと圧縮すると弾かれる。相対の起点が正しいこと。"""
        packager = self._packager()
        included, _ = packager.collect()
        self.assertIn("manifest.json", [p.as_posix() for p in included])

    def test_development_files_are_left_out(self):
        packager = self._packager()
        _, excluded = packager.collect()
        names = [p.as_posix() for p in excluded]
        self.assertIn("README.md", names)
        self.assertIn("test/hidden.html", names)


class TestFirefox(unittest.TestCase):
    """Chrome と Firefox で振る舞いが違うところ。

    片方でしか試せないので、せめて「違いを踏んだ書き方になっていないか」を留める。
    """

    def test_the_gecko_id_is_declared(self):
        manifest = json.loads(read("manifest.json"))
        gecko = manifest["browser_specific_settings"]["gecko"]
        self.assertIn("id", gecko)
        self.assertIn("strict_min_version", gecko)

    def test_data_collection_is_declared(self):
        """AMO は新しい拡張機能にこの申告を要求する。無いと検証で落ちる。

        ctrans は端末の外へ何も出さないので "none"。
        もし将来 telemetry のような物を足したら、ここも変えなければならない。
        """
        gecko = json.loads(read("manifest.json"))["browser_specific_settings"]["gecko"]
        self.assertEqual(gecko["data_collection_permissions"], {"required": ["none"]})

    def test_nothing_in_the_extension_talks_to_a_remote_host(self):
        """"none" と申告した以上、外へ出る先が無いことを見張る。"""
        manifest = json.loads(read("manifest.json"))
        for host in manifest["host_permissions"]:
            self.assertTrue(host.startswith("http://127.0.0.1"), host)
        for name in ("background.js", "content.js", "popup.js", "options.js", "theme.js"):
            with self.subTest(script=name):
                source = code_only(read(name))
                self.assertNotIn("https://", source)

    def test_background_is_declared_for_both_engines(self):
        """Chrome は service_worker、Firefox は scripts しか見ない。両方書く。"""
        background = json.loads(read("manifest.json"))["background"]
        self.assertIn("service_worker", background)
        self.assertIn("scripts", background)
        self.assertEqual(background["scripts"], [background["service_worker"]])

    def test_context_menus_are_not_built_from_a_callback_only(self):
        """Firefox の browser.* は Promise を返し、コールバックを呼ばない。

        コールバックだけに頼ると、Firefox でメニューが一つも作られない。
        """
        source = code_only(read("background.js"))
        self.assertIn("removeAllMenus", source)
        self.assertIn("typeof maybe.then", source,
                      "Promise で返る場合を受け止めていない")

    def test_every_script_uses_the_cross_browser_shim(self):
        """browser（Firefox）と chrome（Chrome）の両方を受ける。"""
        for name in ("background.js", "content.js", "popup.js", "options.js", "theme.js"):
            with self.subTest(script=name):
                source = read(name)
                self.assertIn("globalThis.browser ?? globalThis.chrome", source)

    def test_the_host_permission_can_be_asked_for_at_runtime(self):
        """Firefox MV3 は host_permissions を導入時に与えない。

        与えられるまで 127.0.0.1 への fetch は全部失敗するので、
        設定画面から求められる必要がある。
        """
        source = code_only(read("options.js"))
        self.assertIn("permissions.request", source)
        self.assertIn("permissions.contains", source)
        self.assertIn('id="grant"', read("options.html"))

    def test_moz_extension_origins_are_accepted_by_the_server(self):
        from ctrans.config import validate_origin

        validate_origin("moz-extension://12345678-90ab-cdef-1234-567890abcdef")


class TestOutputIsNeverHtml(unittest.TestCase):
    """LLM の出力を HTML として解釈させない (CLAUDE.md 第4節)。"""

    def test_no_innerhtml_anywhere_in_the_extension(self):
        # 失敗時に本文を丸ごと吐かせない。どのファイルの何が悪いかだけ出す
        for path in sorted(EXTENSION.rglob("*.js")):
            source = code_only(path.read_text(encoding="utf-8"))
            for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML",
                              "document.write", "eval("):
                with self.subTest(file=path.name, forbidden=forbidden):
                    self.assertTrue(
                        forbidden not in source,
                        f"{path.name} に {forbidden} が書かれています",
                    )

    def test_content_script_writes_the_result_with_textcontent(self):
        source = read("content.js")
        self.assertIn("view.body.textContent = state.text", source)


class TestContentScriptStaysDumb(unittest.TestCase):
    """content.js はページと同じ世界で動く。推論サーバーの在処を持たせない。"""

    def test_no_fetch_in_the_content_script(self):
        self.assertTrue("fetch(" not in code_only(read("content.js")),
                        "content.js が自分で通信しようとしています")

    def test_no_endpoint_in_the_content_script(self):
        source = code_only(read("content.js"))
        for forbidden in ("127.0.0.1", "localhost", "8765", "8081"):
            with self.subTest(forbidden=forbidden):
                self.assertTrue(forbidden not in source,
                                f"content.js に {forbidden} が書かれています")

    def test_no_token_in_the_content_script(self):
        self.assertTrue("token" not in code_only(read("content.js")),
                        "content.js が token を扱っています")


if __name__ == "__main__":
    unittest.main(verbosity=2)
