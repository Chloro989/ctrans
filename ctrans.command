#!/bin/sh
# ctrans の画面を開く（macOS / Linux）。二重クリックで起動できるようにするためのもの。
#
# 使う前に一度だけ実行権限を付ける:
#     chmod +x ctrans.command

HERE=$(cd "$(dirname "$0")" && pwd)

if [ ! -x "$HERE/.venv/bin/python" ]; then
  echo
  echo "仮想環境が見つかりません: $HERE/.venv"
  echo
  echo "  この場所で次を一度だけ実行してください:"
  echo "    python3 -m venv .venv"
  echo
  read -r _
  exit 1
fi

exec "$HERE/.venv/bin/python" -m ctrans gui
