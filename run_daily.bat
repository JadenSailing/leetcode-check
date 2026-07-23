@echo off
REM LeetCode daily auto-checkin - launch pythonw in background (no console window)
cd /d D:\Jaden\Git\leetcode-check
start "" C:\Python313\pythonw.exe leetcode_daily.py --watch
