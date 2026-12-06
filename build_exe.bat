@echo off
rem 一键打包成单文件 exe，产物在 dist\ 下
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 (
    echo [!] 没找到 python，请先安装 Python 3.9+。
    pause
    exit /b 1
)
where pyinstaller >nul 2>nul
if errorlevel 1 (
    echo [*] 正在安装 pyinstaller ...
    python -m pip install -r requirements-dev.txt
)
python -m PyInstaller --noconfirm --clean --onefile --windowed ^
    --name "H3-Prompt-Studio" --icon icon.ico rh_app.pyw
if errorlevel 1 (
    echo [!] 打包失败，请把上面的错误发到 Issues。
    pause
    exit /b 1
)
echo.
echo [OK] 产物：dist\H3-Prompt-Studio.exe
pause
