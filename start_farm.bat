@echo off
chcp 65001 > nul
title Reels Factory Control Center
cd /d "%~dp0"
echo ======================================================
echo    🚀 REELS FACTORY - Запуск фабрики автоматизации
echo ======================================================
echo Веб-интерфейс Студии: http://127.0.0.1:8080
echo.
call .venv\Scripts\activate.bat
python main.py
pause
