@echo off
setlocal
python -B -X utf8 "%~dp0scripts\workbench.py" --serve --open
if errorlevel 1 pause
endlocal
