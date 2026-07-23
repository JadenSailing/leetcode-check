@echo off
REM LeetCode daily auto-checkin - launch hidden in background (no window)
cd /d c:\Jaden\svn\leetcode-check
start "" wscript.exe run_hidden.vbs
