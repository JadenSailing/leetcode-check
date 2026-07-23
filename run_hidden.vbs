' LeetCode 每日打卡 - 后台静默启动（无窗口，仅任务管理器可见）
Set sh = CreateObject("WScript.Shell")
sh.CurrentDirectory = "c:\Jaden\svn\leetcode-check"
' 第二个参数 0 = 隐藏窗口；False = 不等待子进程
sh.Run "python leetcode_daily.py --watch", 0, False
