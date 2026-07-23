# LeetCode 中文站每日自动打卡

每天 **00:10** 和 **23:50** 检查你的 LeetCode（leetcode.cn）每日一题是否完成；若未完成，自动抓取题解中第一段 C++ 代码并提交。

## 原理

完全通过官方接口操作，不模拟浏览器：

| 步骤 | 接口 |
|------|------|
| 获取今日每日一题 | GraphQL `queryQuestionOfToday`（`todayRecord`，回退 `dailyQuestionRecords`） |
| 检查是否已完成 | GraphQL `submissionList` —— 该题是否存在 `AC` 提交 |
| 抓取 C++ 题解代码 | GraphQL `solutionArticles` —— 解析文章里第一个带 `cpp` 标签的代码块 |
| 提交 | `POST /problems/{slug}/submit/`（body: `question_id`/`lang`/`typed_code`） |
| 轮询判题结果 | `GET /submissions/detail/{id}/check/` |

认证：浏览器登录后的 cookie（`LEETCODE_SESSION` + `csrftoken`）。

## 准备 cookie

1. 用 Chrome 登录 https://leetcode.cn
2. F12 → Application/应用 → Cookies → `https://leetcode.cn`
3. 复制两个值：
   - `LEETCODE_SESSION`（很长的一串）
   - `csrftoken`
4. 复制 `config.example.json` 为 `config.json`，填入这两个值。

## 安装依赖

```bash
pip install requests
```

## 运行

单次执行（检查 + 必要时提交）：

```bash
python leetcode_daily.py
```

测试配置是否正确，可以先跑一次，看 `leetcode_daily.log`。

## 定时（两种方式任选其一）

### 方式 A：Windows 任务计划程序（推荐，重启不丢失）

用管理员身份运行 CMD，注册两个任务：

```bat
schtasks /create /tn "LeetCodeDaily_AM" /tr "c:\Jaden\svn\leetcode-check\run_daily.bat" /sc daily /st 00:10 /rl HIGHEST /f
schtasks /create /tn "LeetCodeDaily_PM" /tr "c:\Jaden\svn\leetcode-check\run_daily.bat" /sc daily /st 23:50 /rl HIGHEST /f
```

删除任务：
```bat
schtasks /delete /tn "LeetCodeDaily_AM" /f
schtasks /delete /tn "LeetCodeDaily_PM" /f
```

### 方式 B：进程内守护（简单，但关机/重启后需手动重启）

```bash
python leetcode_daily.py --watch
```

进程内每天 00:10 和 23:50 各触发一次 `run_once`。

## 注意事项

- **cookie 会过期**：`LEETCODE_SESSION` 一般有效数天到数周，过期后需重新复制到 `config.json`。日志出现 `LOGIN_REQUIRED`/未登录类报错时即需更新。
- 提交语言默认 `cpp`，可在 `config.json` 改 `lang`。
- 题解代码解析：优先匹配带 `cpp`/`c++` 语言标签的代码块；找不到时回退取第一篇题解的第一个代码块（日志会警告）。
- 该脚本会真实提交代码到你账号，提交记录会出现在你的提交列表里。

## 文件

- `leetcode_daily.py` —— 主脚本
- `config.example.json` —— 配置模板（复制为 `config.json`）
- `run_daily.bat` —— 任务计划程序调用的入口
- `leetcode_daily.log` —— 运行日志
