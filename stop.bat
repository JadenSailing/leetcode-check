@echo off
REM Stop the hidden LeetCode watcher process (by PID file)
cd /d c:\Jaden\svn\leetcode-check
if not exist leetcode_daily.pid (
  echo No PID file found. Process may not be running.
  pause
  exit /b 1
)
set /p PID=<leetcode_daily.pid
echo Stopping PID %PID% ...
taskkill /F /PID %PID%
del leetcode_daily.pid
