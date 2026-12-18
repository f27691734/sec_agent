@echo off
setlocal
cd /d "%~dp0" || exit /b 1
rem A custom push.bat that drops arguments could accidentally run a full deploy.
findstr /L /C:" %%*" push.bat >nul 2>&1
if errorlevel 1 goto direct
call push.bat --frontend-only
exit /b %errorlevel%

:direct
python -X utf8 scripts\offline.py push --frontend-only
set "rc=%errorlevel%"
if not defined SEC_AGENT_NO_PAUSE pause
exit /b %rc%
