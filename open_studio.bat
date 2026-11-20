@echo off
chcp 65001 >nul
title Reels Factory — Apple Settings Studio

echo ========================================================
echo   Запуск Visual Settings Studio (Reels Factory)
echo ========================================================
echo.
echo Открытие веб-интерфейса: http://127.0.0.1:8080
echo Для остановки нажмите Ctrl+C
echo.

start http://127.0.0.1:8080
.\.venv\Scripts\python.exe -m modules.studio_ui
pause
