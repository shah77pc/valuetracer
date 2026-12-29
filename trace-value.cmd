@echo off
setlocal
if defined VIRTUAL_ENV if exist "%VIRTUAL_ENV%\Scripts\python.exe" goto :venv
py -3 -B -X utf8 "%~dp0trace_value.py" %*
exit /b %errorlevel%
:venv
"%VIRTUAL_ENV%\Scripts\python.exe" -B -X utf8 "%~dp0trace_value.py" %*
exit /b %errorlevel%
