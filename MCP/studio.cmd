@echo off
setlocal
"%~dp0.venv\Scripts\python.exe" -I -B "%~dp0client.py" %*
exit /b %errorlevel%
