@echo off
rem 命令行模式：读 prompt_in.txt，输出 H3 六段式提示词
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 (
    echo [!] 没找到 python。请先安装 Python 3.9+ 并勾选 "Add python.exe to PATH"。
    pause
    exit /b 1
)
python "rh_prompt.py" %*
echo.
pause
