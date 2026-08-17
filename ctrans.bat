@echo off
rem ctrans の画面を開く。二重クリックで起動するためのもの。
rem pythonw.exe を使うのは、黒い窓を出さないため。
rem
rem このファイルは cp932 で保存すること。cmd.exe が OEM コードページで読むため、
rem UTF-8 で保存すると日本語のコメント行が壊れて解釈が崩れる。

setlocal
set "HERE=%~dp0"

if not exist "%HERE%.venv\Scripts\pythonw.exe" goto :novenv

start "" "%HERE%.venv\Scripts\pythonw.exe" -m ctrans gui
endlocal
exit /b 0

:novenv
echo.
echo 仮想環境が見つかりません:
echo   %HERE%.venv
echo.
echo この場所で次を一度だけ実行してください:
echo   python -m venv .venv
echo.
pause
endlocal
exit /b 1
