@echo off
setlocal
cd /d "%~dp0" || exit /b 1
python -X utf8 scripts\offline.py local %*
set "rc=%errorlevel%"
if not "%rc%"=="0" if not defined SEC_AGENT_NO_PAUSE pause
exit /b %rc%
