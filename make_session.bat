@echo off
cd /d "%~dp0"
title Telegram Session Generator

if not exist ".venv\Scripts\python.exe" goto :no_venv

".venv\Scripts\python.exe" "scripts\make_tg_session.py"
goto :done

:no_venv
echo [ERROR] Virtual environment .venv not found!
echo Please run start_farm.bat first.

:done
echo.
pause
