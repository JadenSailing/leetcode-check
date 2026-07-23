@echo off
REM Stop the LeetCode watcher (pythonw process by PID file)
cd /d D:\Jaden\Git\leetcode-check
if not exist leetcode_daily.pid (
  echo No PID file found. Watcher may not be running.
  pause
  exit /b 1
)
set /p PID=<leetcode_daily.pid
echo Stopping watcher PID %PID% ...
taskkill /F /PID %PID% >nul 2>&1
if errorlevel 1 (
  echo Process not found, may have already exited.
) else (
  echo Stopped.
)
del leetcode_daily.pid
pause
