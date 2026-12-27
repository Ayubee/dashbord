@echo off
(
chcp 65001 >nul
cd /d "%~dp0"
title Davomat - ofis dasturi. Bu oynani yopmang
set GIT_TERMINAL_PROMPT=0
echo Yangi versiya tekshirilmoqda...
git fetch -q origin main && git merge -q --ff-only origin/main || echo Yangilab bo'lmadi, bor versiya ishga tushadi.
python server.py
pause
exit /b
)
