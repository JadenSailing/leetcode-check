# -*- coding: utf-8 -*-
"""
LeetCode 中文站每日自动打卡脚本

功能：
  1. 读取当前登录 cookie，查询今天的「每日一题」。
  2. 检查当前账号今天是否已经 AC 过该题（submissionList 中存在 AC 记录）。
  3. 若未完成，则抓取该题题解中第一段 C++ 代码，自动提交。

认证方式：使用浏览器登录后的 cookie（LEETCODE_SESSION + csrftoken），
         通过官方 GraphQL / REST 接口操作，无需模拟浏览器。

使用：
  1. 复制 config.example.json 为 config.json，填入 cookie。
  2. 直接运行：  python leetcode_daily.py            # 执行一次检查 + 提交
  3. 守护模式：  python leetcode_daily.py --watch     # 进程内定时，每天 00:10 / 23:50 触发
  （推荐用 Windows 任务计划程序做定时，见 README.md）
"""

import argparse
import datetime
import json
import logging
import os
import re
import sys
import time
from html import unescape

import requests

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------
BASE = "https://leetcode.cn"
GRAPHQL = BASE + "/graphql/"
SCHEDULE_TIMES = ["16:00", "21:50"]  # 每天 0 点 10 分 和 23 点 50 分
HEARTBEAT_SECONDS = 300  # 守护空闲时每 5 分钟打一次心跳日志

CONFIG_PATH = "config.json"
LOG_PATH = "leetcode_daily.log"
PID_PATH = "leetcode_daily.pid"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
      "AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/124.0.0.0 Safari/537.36")

_handlers = [logging.FileHandler(LOG_PATH, encoding="utf-8")]
# 没有控制台（如被 pythonw 隐藏启动）时，不要加 StreamHandler，否则日志写入会报错
if sys.stdout is not None and hasattr(sys.stdout, "write"):
    _handlers.append(logging.StreamHandler(sys.stdout))
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=_handlers,
)
log = logging.getLogger("leetcode")


# ---------------------------------------------------------------------------
# 配置 & 请求封装
# ---------------------------------------------------------------------------
class LeetCode:
    def __init__(self, config):
        self.session = config.get("LEETCODE_SESSION", "").strip()
        self.csrftoken = config.get("csrftoken", "").strip()
        self.extra = config.get("extra_cookies", "")  # 形如 "key=val; key2=val2"
        self.lang = config.get("lang", "cpp")
        if not self.session:
            raise RuntimeError("config.json 缺少 LEETCODE_SESSION，请先填入登录 cookie")

        self.s = requests.Session()
        self.s.headers.update({
            "User-Agent": UA,
            "Content-Type": "application/json",
            "Origin": BASE,
            "Referer": BASE + "/",
            "x-csrftoken": self.csrftoken,
            "x-requested-with": "XMLHttpRequest",
        })
        cookie = f"LEETCODE_SESSION={self.session}"
        if self.csrftoken:
            cookie += f"; csrftoken={self.csrftoken}"
        if self.extra:
            cookie += f"; {self.extra}"
        self.s.headers["Cookie"] = cookie

    # ---- GraphQL 通用请求 ----
    def gql(self, operation, query, variables=None):
        payload = {"query": query, "operationName": operation, "variables": variables or {}}
        r = self.s.post(GRAPHQL, json=payload, timeout=30)
        # 先把响应体读出来再判断状态，方便定位 400 等错误的真实原因
        try:
            body = r.json()
        except ValueError:
            body = {"_raw": r.text}
        if not r.ok:
            raise RuntimeError(f"GraphQL {operation} HTTP {r.status_code}: {body}")
        if "errors" in body and body["errors"]:
            raise RuntimeError(f"GraphQL {operation} 报错: {body['errors']}")
        return body["data"]

    # ---- 今天的每日一题 ----
    def today_question(self):
        """返回 dict: {slug, question_id, frontend_id, title}。优先用已确认可用的
        dailyQuestionRecords 按日期匹配，todayRecord 作为兜底。"""
        now = datetime.datetime.now()
        q = """
        query dailyQuestionRecords($year: Int!, $month: Int!) {
          dailyQuestionRecords(year: $year, month: $month) {
            date
            userStatus
            question {
              questionId
              questionFrontendId
              titleSlug
              translatedTitle
              title
            }
          }
        }
        """
        try:
            data = self.gql("dailyQuestionRecords", q, {"year": now.year, "month": now.month})
            recs = (data or {}).get("dailyQuestionRecords") or []
            for r in recs:
                d = str(r.get("date", ""))
                # 兼容 "2026-7-17" / "2026-07-17" 等多种格式
                if d.endswith(f"-{now.month:02d}-{now.day:02d}") or d.endswith(f"-{now.month}-{now.day}"):
                    q0 = r["question"]
                    return {
                        "slug": q0["titleSlug"],
                        "question_id": q0["questionId"],
                        "frontend_id": q0["questionFrontendId"],
                        "title": q0.get("translatedTitle") or q0.get("title"),
                    }
        except Exception as e:
            log.warning("dailyQuestionRecords 查询失败，回退 todayRecord：%s", e)

        # 兜底
        q2 = """
        query queryQuestionOfToday {
          todayRecord {
            date
            userStatus
            question {
              questionId
              questionFrontendId
              titleSlug
              translatedTitle
              title
            }
          }
        }
        """
        data = self.gql("queryQuestionOfToday", q2)
        rec = (data or {}).get("todayRecord") or []
        if not rec:
            raise RuntimeError("无法获取今日每日一题")
        q0 = rec[0]["question"]
        return {
            "slug": q0["titleSlug"],
            "question_id": q0["questionId"],
            "frontend_id": q0["questionFrontendId"],
            "title": q0.get("translatedTitle") or q0.get("title"),
        }

    # ---- 是否当天已完成（今天 AC 过该题）----
    def is_done(self, slug):
        """当天是否已经 AC 过该题（每日签到要求「当天」完成，而非历史曾 AC）。

        判定：存在一条 status==10（Accepted）且提交时间在今天的提交。
        时间判定用 timestamp（秒）与今天本地 0 点比较，并用 date 字符串前缀兜底。
        """
        q = """
        query submissionList($questionSlug: String!, $offset: Int!, $limit: Int!) {
          submissionList(questionSlug: $questionSlug, offset: $offset, limit: $limit) {
            submissions { id status statusDisplay lang timestamp }
            lastKey
          }
        }
        """
        data = self.gql("submissionList", q, {"questionSlug": slug, "offset": 0, "limit": 30})
        subs = (((data or {}).get("submissionList")) or {}).get("submissions") or []

        now = datetime.datetime.now()
        today_midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        today_start_epoch = int(today_midnight.timestamp())

        today_subs = []
        for s in subs:
            status = s.get("status")
            disp = str(s.get("statusDisplay") or "")
            ts = s.get("timestamp")

            is_today = False
            if ts is not None and str(ts).isdigit():
                is_today = int(ts) >= today_start_epoch

            if not is_today:
                continue
            today_subs.append((status, disp, ts))
            du = disp.upper()
            if str(status) == "10" or du in ("AC", "ACCEPTED") or "通过" in disp:
                return True
        log.info("is_done 检查：今天提交 %d 条=%s → 未发现今日 AC",
                 len(today_subs), today_subs)
        return False

    # ---- 抓取题解中所有合法 C++ 代码（按顺序去重）----
    def get_cpp_solutions(self, slug):
        """返回候选 C++ 代码列表。每段都通过 _is_valid_cpp 校验（含 class Solution），
        避免抓到题解里的示意/伪代码片段。"""
        q = """
        query questionSolutionList($questionSlug: String!, $first: Int!, $skip: Int!) {
          questionSolutionArticles(questionSlug: $questionSlug, first: $first, skip: $skip) {
            totalNum
            edges { node { title slug summary content } }
          }
        }
        """
        data = self.gql("questionSolutionList", q, {
            "questionSlug": slug, "first": 10, "skip": 0,
        })
        edges = (((data or {}).get("questionSolutionArticles")) or {}).get("edges") or []
        nodes = [e.get("node") for e in edges if e.get("node")]

        # 列表接口的 content 有时为 null，需要按文章 slug 单独取详情
        for n in nodes:
            if not n.get("content"):
                try:
                    n["content"] = self._article_detail(n["slug"])
                except Exception as e:
                    log.warning("取题解《%s》详情失败：%s", n.get("title"), e)

        if not nodes:
            raise RuntimeError("未找到任何题解文章")

        cpp_patterns = [
            re.compile(r"```(?:cpp|c\+\+|cxx)\b(.*?)```", re.S),     # markdown ```cpp
            re.compile(r'<pre[^>]*>\s*<code[^>]*class="[^"]*(?:cpp|c\+\+|cxx)[^"]*"[^>]*>(.*?)</code>', re.S),
        ]
        any_md_re = re.compile(r"```(?:[a-zA-Z0-9+#]+)?\b(.*?)```", re.S)
        any_html_re = re.compile(r"<pre[^>]*>\s*<code[^>]*>(.*?)</code>", re.S)

        candidates = []
        seen = set()

        def add(code, src):
            if not code:
                return
            key = code.strip()
            if key in seen:
                return
            if not self._is_valid_cpp(code):
                log.info("跳过非完整代码（无 class Solution，%d 字符，来源《%s》）",
                         len(code), src)
                return
            seen.add(key)
            candidates.append(code)
            log.info("从题解《%s》提取到合法 C++ 代码（%d 字符）", src, len(code))

        # 第一轮：所有带 cpp 标签的代码块
        for node in nodes:
            content = node.get("content") or ""
            if not content:
                continue
            for pat in cpp_patterns:
                for m in pat.finditer(content):
                    add(_clean_code(m.group(1)), node.get("title", "?"))

        # 第二轮兜底：任意语言代码块里含 class Solution 的
        if not candidates:
            for node in nodes:
                content = node.get("content") or ""
                for pat in (any_md_re, any_html_re):
                    for m in pat.finditer(content):
                        add(_clean_code(m.group(1)), node.get("title", "?") + "(fallback)")

        if not candidates:
            raise RuntimeError("未能从题解中找到包含 class Solution 的完整 C++ 代码")
        return candidates

    @staticmethod
    def _is_valid_cpp(code):
        """合法的 LeetCode C++ 提交必须含 class Solution。"""
        return bool(re.search(r"class\s+Solution\b", code))

    def _article_detail(self, article_slug):
        """按题解文章 slug 取正文 content（列表接口 content 为 null 时用）。
        solutionArticle(slug:) 直接返回 SolutionArticleNode，content 是其直属字段。"""
        q = """
        query solutionDetail($slug: String!) {
          solutionArticle(slug: $slug) {
            title
            content
          }
        }
        """
        data = self.gql("solutionDetail", q, {"slug": article_slug})
        sa = (data or {}).get("solutionArticle") or {}
        return sa.get("content") or ""

    # ---- 提交 ----
    def submit(self, slug, question_id, code):
        url = f"{BASE}/problems/{slug}/submit/"
        self.s.headers["Referer"] = f"{BASE}/problems/{slug}/"
        payload = {
            "lang": self.lang,
            "question_id": int(question_id) if str(question_id).isdigit() else question_id,
            "test_judger": "",
            "test_mode": False,
            "typed_code": code,
        }
        r = self.s.post(url, json=payload, timeout=30)
        r.raise_for_status()
        body = r.json()
        sid = body.get("submission_id") or body.get("submissionId")
        if not sid:
            raise RuntimeError(f"提交失败，未返回 submission_id：{body}")
        log.info("提交已受理，submission_id=%s，等待判题结果...", sid)
        return self._poll(sid)

    def _poll(self, submission_id, timeout=60):
        url = f"{BASE}/submissions/detail/{submission_id}/check/"
        start = time.time()
        while time.time() - start < timeout:
            r = self.s.get(url, timeout=30)
            r.raise_for_status()
            body = r.json()
            state = str(body.get("state") or body.get("status") or "")
            # 未就绪：继续轮询
            if state in ("STARTED", "PENDING", ""):
                time.sleep(2)
                continue
            if state in ("SUCCESS", "FAILED", "CHECKED"):
                status_code = body.get("status_code")
                total_correct = body.get("total_correct") or 0
                total_cases = body.get("total_testcases") or 0
                # status_code == 10 表示 AC；或 total_correct > 0 且全部通过
                ok = (str(status_code) == "10") or (total_cases and total_correct == total_cases and total_correct > 0)
                log.info("判题完成：state=%s status_code=%s 通过=%s/%s",
                         state, status_code, total_correct, total_cases)
                return ok
            time.sleep(2)
        raise RuntimeError(f"判题超时（{timeout}s）")


def _clean_code(raw):
    """清理从题解 markdown/HTML 中抠出的代码块。

    关键：不能盲目删除 <...>，否则会把 C++ 模板里的 vector<int>、pair<int,int>
    当成 HTML 标签误删。这里只做：换行还原、HTML 实体反转义、剥离题解里的
    语言标记行（如 [sol-C++]）与首尾空白。
    """
    if not raw:
        return ""
    txt = raw
    txt = re.sub(r"<br\s*/?>", "\n", txt, flags=re.I)   # <br> → 换行
    txt = unescape(txt)                                   # &lt; → < 等
    lines = txt.splitlines()
    # 去掉题解里的语言标记行，如 "[sol-C++]"、"[sol-Python3]"
    lines = [ln for ln in lines if not re.match(r"\s*\[sol-[\w+#]+\]\s*$", ln)]
    # 去掉可能残留的 ``` 围栏行
    lines = [ln for ln in lines if ln.strip() != "```"]
    lines = [ln.rstrip() for ln in lines]
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def run_once(config):
    lc = LeetCode(config)
    info = lc.today_question()
    log.info("今日每日一题：#%s %s (slug=%s, qid=%s)",
             info["frontend_id"], info["title"], info["slug"], info["question_id"])

    if lc.is_done(info["slug"]):
        log.info("今日已完成，无需操作。")
        return True

    log.info("今日尚未完成，开始抓取题解 C++ 代码...")
    candidates = lc.get_cpp_solutions(info["slug"])
    log.info("共找到 %d 个候选 C++ 题解，最多尝试 %d 个", len(candidates), min(5, len(candidates)))

    ok = False
    for idx, code in enumerate(candidates[:5]):
        # 在第一行加上自动提交标记注释
        stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        full = f"//auto submit by script {stamp}\n" + code
        log.info("尝试第 %d/%d 个候选（前 200 字预览）：\n%s",
                 idx + 1, min(5, len(candidates)), full[:200])
        try:
            ok = lc.submit(info["slug"], info["question_id"], full)
        except Exception as e:
            log.warning("第 %d 个候选提交异常：%s", idx + 1, e)
            ok = False
        if ok:
            break
        log.warning("第 %d 个候选未通过，尝试下一个...", idx + 1)
        time.sleep(3)  # 避免提交过快触发限流

    log.info("提交结束，结果：%s", "✅ AC" if ok else "❌ 所有候选均未通过")
    return ok


def load_config(path=CONFIG_PATH):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


# ---- 进程内守护模式：每天 SCHEDULE_TIMES 触发 ----
def watch_mode(config):
    """进程内守护：每天 SCHEDULE_TIMES 各触发一次 run_once。"""
    # 写入 PID 文件，便于 stop.bat 精确结束本进程
    try:
        with open(PID_PATH, "w", encoding="utf-8") as f:
            f.write(str(os.getpid()))
    except Exception as e:
        log.warning("写入 PID 文件失败：%s", e)
    log.info("进入守护模式（PID=%s），每日触发时间：%s",
             os.getpid(), ", ".join(SCHEDULE_TIMES))

    # 启动时立即执行一次检查；失败不阻断后续守护
    log.info("启动时立即执行一次检查...")
    try:
        run_once(config)
    except Exception as e:
        log.exception("启动检查失败：%s", e)

    last_triggered = {}  # {date_str: set(times)}，防止同一时刻重复触发
    # 标记今天已过的调度时刻为“已触发”，避免与刚执行的启动检查重复
    now = datetime.datetime.now()
    today_set = last_triggered.setdefault(now.strftime("%Y-%m-%d"), set())
    for t in SCHEDULE_TIMES:
        hh, mm = [int(x) for x in t.split(":")]
        tgt = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if now >= tgt:
            today_set.add(t)

    while True:
        now = datetime.datetime.now()
        date_str = now.strftime("%Y-%m-%d")
        today = last_triggered.setdefault(date_str, set())

        # 检查所有“时间已到、今天尚未触发”的时刻
        fired = False
        for t in SCHEDULE_TIMES:
            if t in today:
                continue
            hh, mm = [int(x) for x in t.split(":")]
            tgt = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
            if now >= tgt:
                today.add(t)
                fired = True
                try:
                    run_once(config)
                except Exception as e:
                    log.exception("执行出错：%s", e)

        if fired:
            continue

        # 计算下一个触发时刻
        next_run = None
        for t in SCHEDULE_TIMES:
            hh, mm = [int(x) for x in t.split(":")]
            tgt = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
            if now >= tgt:
                tgt = tgt + datetime.timedelta(days=1)
            if next_run is None or tgt < next_run:
                next_run = tgt
        # 分段休眠，每 HEARTBEAT_SECONDS 秒打一次心跳：距下次触发还有多少秒
        while True:
            now = datetime.datetime.now()
            remaining = (next_run - now).total_seconds()
            if remaining <= 0:
                break
            log.info("距下次触发 %s 还有 %.0f 秒",
                     next_run.strftime("%Y-%m-%d %H:%M"), remaining)
            time.sleep(min(HEARTBEAT_SECONDS, remaining))


def main():
    ap = argparse.ArgumentParser(description="LeetCode 中文站每日自动打卡")
    ap.add_argument("--config", default=CONFIG_PATH, help="配置文件路径")
    ap.add_argument("--watch", action="store_true", help="进程内守护定时模式")
    args = ap.parse_args()

    config = load_config(args.config)
    if args.watch:
        watch_mode(config)
    else:
        try:
            run_once(config)
        except Exception as e:
            log.exception("执行失败：%s", e)
            sys.exit(1)


if __name__ == "__main__":
    main()
