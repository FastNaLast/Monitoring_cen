@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo Создаю виртуальное окружение...
    py -3 -m venv .venv 2>nul || python -m venv .venv
)

".venv\Scripts\python.exe" -c "import streamlit" >nul 2>&1
if errorlevel 1 (
    echo Устанавливаю зависимости. Первый запуск может занять несколько минут...
    ".venv\Scripts\python.exe" -m pip install --upgrade pip
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
)

echo.
echo Открываю приложение: http://localhost:8501
echo Чтобы остановить — закройте это окно или нажмите Ctrl+C.
echo.
".venv\Scripts\python.exe" -m streamlit run app.py
pause
