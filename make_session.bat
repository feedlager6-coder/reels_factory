@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Генератор сессии Telegram
echo ================================================================
echo   Генератор строки сессии Telegram (TG_SESSION_STRING)
echo ================================================================
echo.

if not exist ".venv\Scripts\python.exe" (
    echo [ОШИБКА] Виртуальное окружение .venv не найдено!
    echo Запустите сначала start_farm.bat для создания окружения.
    pause
    exit /b 1
)

.venv\Scripts\python.exe scripts\make_tg_session.py

echo.
pause
