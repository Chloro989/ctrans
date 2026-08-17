"""ストアに上げる zip を作る。

    python tools/make_package.py

## 気をつける点

**manifest.json が zip の直下に来ていないと、どちらのストアも弾く。**
`extension/` というフォルダごと圧縮すると `extension/manifest.json` になってしまう。
手で圧縮するとこれを間違えるので、スクリプトにしてある。

開発用のファイルは入れない。審査する人には中身が全部見えるので、
試験用のページや開発者向けの README が混ざっていると、何のための物か問われる。

## 知らないファイルが増えたとき

含めるとも除くとも決めていないファイルを見つけたら、**止まる。**
黙って落とすと、必要な物が入らないまま出来上がった zip を疑わずに上げてしまう。
黙って含めると、出すつもりのない物が公開される。どちらも困る。
"""

import json
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SOURCE = ROOT / "extension"
DIST = ROOT / "dist"

#: 同梱するもの
INCLUDE = (
    "manifest.json",
    "background.js",
    "content.js",
    "theme.js",
    "popup.html",
    "popup.js",
    "options.html",
    "options.js",
)
INCLUDE_TREES = ("icons",)

#: 同梱しないもの（開発用）
EXCLUDE = ("README.md",)
EXCLUDE_TREES = ("test",)


def _classify(relative):
    top = relative.parts[0]
    name = relative.as_posix()
    if name in INCLUDE or top in INCLUDE_TREES:
        return "include"
    if name in EXCLUDE or top in EXCLUDE_TREES:
        return "exclude"
    return "unknown"


def collect():
    """(同梱する並び, 除いた並び) を返す。知らないものがあれば例外。"""
    included, excluded, unknown = [], [], []
    for path in sorted(SOURCE.rglob("*")):
        if path.is_dir():
            continue
        relative = path.relative_to(SOURCE)
        verdict = _classify(relative)
        {"include": included, "exclude": excluded, "unknown": unknown}[verdict].append(relative)

    if unknown:
        listing = "\n".join(f"     extension/{p.as_posix()}" for p in unknown)
        raise SystemExit(
            "同梱するか除くか決まっていないファイルがあります:\n"
            f"{listing}\n"
            "   tools/make_package.py の INCLUDE か EXCLUDE に足してください。"
        )
    return included, excluded


def check_manifest_references(included):
    """manifest が指しているファイルが、全部入っているか。"""
    manifest = json.loads((SOURCE / "manifest.json").read_text(encoding="utf-8"))
    names = {p.as_posix() for p in included}
    referenced = set()

    for group in ("icons",):
        referenced.update(manifest.get(group, {}).values())
    action = manifest.get("action", {})
    referenced.update(action.get("default_icon", {}).values())
    if action.get("default_popup"):
        referenced.add(action["default_popup"])
    if manifest.get("options_ui", {}).get("page"):
        referenced.add(manifest["options_ui"]["page"])
    background = manifest.get("background", {})
    if background.get("service_worker"):
        referenced.add(background["service_worker"])
    referenced.update(background.get("scripts", []))

    missing = sorted(referenced - names)
    if missing:
        raise SystemExit(
            "manifest が指しているのに同梱されないファイルがあります:\n"
            + "\n".join(f"     {name}" for name in missing)
        )
    return manifest["version"]


def main():
    included, excluded = collect()
    version = check_manifest_references(included)

    DIST.mkdir(exist_ok=True)
    target = DIST / f"ctrans-extension-{version}.zip"
    if target.exists():
        target.unlink()

    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for relative in included:
            # arcname を extension/ からの相対にする。
            # これで manifest.json が zip の直下に来る
            archive.write(SOURCE / relative, relative.as_posix())

    print(f"作成: {target.relative_to(ROOT)}  ({target.stat().st_size} bytes)")
    print(f"版  : {version}")
    print("\n同梱:")
    for relative in included:
        print(f"  {relative.as_posix()}")
    if excluded:
        print("\n除外（開発用）:")
        for relative in excluded:
            print(f"  {relative.as_posix()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
