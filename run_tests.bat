@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo Создаю виртуальное окружение...
    py -3 -m venv .venv 2>nul || python -m venv .venv
)

".venv\Scripts\python.exe" -c "import pytest" >nul 2>&1
if errorlevel 1 (
    echo Устанавливаю зависимости для тестов...
    ".venv\Scripts\python.exe" -m pip install -r requirements-dev.txt
)

".venv\Scripts\python.exe" -m pytest tests -v
pause
