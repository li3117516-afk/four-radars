#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
开源雷达（独立代码版）

每天通过 GitHub 公开 Search API 按 5 条查询通道捞仓库，去重入库；
已收录项目的 star 数每轮更新，增长由相邻两轮的真实计数相减得出。

用法：在本文件夹里运行 `python3 radar.py`
产物：state.json（历史状态）、output/index.html（榜单页）
可选环境变量：GITHUB_TOKEN —— 提高 GitHub API 限额，不设也能跑。

只用 Python 3 标准库。数据全部来自 GitHub 官方 API，抓不到就如实记录，
绝不编造。方法来源见仓库根目录 SETUP.md「开源雷达」一节。
"""

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATE_PATH = os.path.join(BASE_DIR, "state.json")
OUTPUT_PATH = os.path.join(BASE_DIR, "output", "index.html")
BJ = timezone(timedelta(hours=8))
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
TIMEOUT = 20

TOPIC_POOL = ["llm", "ai-agents", "developer-tools", "cli",
              "self-hosted", "machine-learning", "automation", "devops"]


def now_bj():
    return datetime.now(BJ)


def date_days_ago(n):
    return (now_bj() - timedelta(days=n)).strftime("%Y-%m-%d")


def fetch_json(url):
    """GET JSON，失败重试一次；仍失败抛异常。"""
    headers = {"User-Agent": UA, "Accept": "application/vnd.github+json"}
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = "Bearer " + token
    last_err = None
    for attempt in range(2):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                return json.loads(resp.read().decode("utf-8", "replace"))
        except Exception as e:  # 网络/限流/解析错误都重试一次
            last_err = e
            if attempt == 0:
                time.sleep(2)
    raise last_err


def build_channels():
    """按 SETUP.md 的五条查询通道构造 (通道名, query, per_page)。"""
    day_idx = now_bj().timetuple().tm_yday % len(TOPIC_POOL)
    topic_a = TOPIC_POOL[day_idx]
    topic_b = TOPIC_POOL[(day_idx + 3) % len(TOPIC_POOL)]
    return [
        ("新星", "created:>%s stars:>=15" % date_days_ago(14), 25),
        ("飙升新仓", "created:>%s stars:>=400" % date_days_ago(90), 25),
        ("活跃老仓", "stars:>=3000 pushed:>%s" % date_days_ago(10), 20),
        ("主题·%s" % topic_a,
         "topic:%s pushed:>%s stars:>=150" % (topic_a, date_days_ago(30)), 15),
        ("主题·%s" % topic_b,
         "topic:%s pushed:>%s stars:>=150" % (topic_b, date_days_ago(30)), 15),
    ]


def load_state():
    if os.path.exists(STATE_PATH):
        try:
            with open(STATE_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and "projects" in data:
                return data
        except Exception:
            pass
    return {"projects": {}, "runs": []}


def save_state(state):
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)
    os.replace(tmp, STATE_PATH)


def esc(s):
    return (str(s or "").replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def run():
    state = load_state()
    projects = state["projects"]
    run_start = now_bj().strftime("%Y-%m-%d %H:%M:%S")
    channels = build_channels()
    channel_notes = []
    seen_this_run = set()
    new_count = 0
    update_count = 0
    ok_channels = 0

    for idx, (name, query, per_page) in enumerate(channels):
        if idx > 0:
            # 未授权 Search API 限速每分钟 10 次，通道间停顿约 1.2 秒
            time.sleep(1.2)
        url = ("https://api.github.com/search/repositories?q=%s"
               "&sort=stars&order=desc&per_page=%d"
               % (urllib.parse.quote(query), per_page))
        try:
            data = fetch_json(url)
            items = data.get("items") or []
        except Exception as e:
            channel_notes.append("%s: 失败（%s）" % (name, str(e)[:80]))
            continue
        ok_channels += 1
        channel_notes.append("%s: %d 条" % (name, len(items)))
        for it in items:
            full_name = it.get("full_name")
            if not full_name:
                continue
            stars = it.get("stargazers_count") or 0
            entry = projects.get(full_name)
            if entry is None:
                entry = {
                    "full_name": full_name,
                    "name": it.get("name") or "",
                    "owner_login": (it.get("owner") or {}).get("login") or "",
                    "description": it.get("description") or "",
                    "html_url": it.get("html_url") or
                                ("https://github.com/" + full_name),
                    "language": it.get("language") or "",
                    "topics": it.get("topics") or [],
                    "stars": stars,
                    "forks": it.get("forks_count") or 0,
                    "open_issues": it.get("open_issues_count") or 0,
                    "license": ((it.get("license") or {}).get("spdx_id")
                                or ""),
                    "repo_created_at": (it.get("created_at") or "")[:10],
                    "pushed_at": (it.get("pushed_at") or "")[:10],
                    "stars_at_first_seen": stars,
                    "prev_stars": stars,
                    "first_seen_at": run_start,
                    "last_seen_at": run_start,
                }
                projects[full_name] = entry
                new_count += 1
            else:
                if full_name not in seen_this_run:
                    # prev_stars 每轮只向前滚动一次，保证 growth_prev
                    # 永远表示「与上一轮相比」
                    entry["prev_stars"] = entry["stars"]
                    update_count += 1
                entry.update({
                    "description": it.get("description") or "",
                    "language": it.get("language") or "",
                    "topics": it.get("topics") or [],
                    "stars": stars,
                    "forks": it.get("forks_count") or 0,
                    "open_issues": it.get("open_issues_count") or 0,
                    "license": ((it.get("license") or {}).get("spdx_id")
                                or ""),
                    "pushed_at": (it.get("pushed_at") or "")[:10],
                    "last_seen_at": run_start,
                })
            seen_this_run.add(full_name)

    status = "ok" if ok_channels == len(channels) else (
        "partial" if ok_channels > 0 else "failed")
    state["runs"].append({
        "started_at": run_start,
        "status": status,
        "channels": [c[0] for c in channels],
        "new": new_count,
        "updated": update_count,
        "note": "；".join(channel_notes),
    })
    state["runs"] = state["runs"][-30:]
    save_state(state)
    render(state)
    print("[开源雷达] %s 新增 %d，更新 %d，累计 %d。%s"
          % (status, new_count, update_count, len(projects),
             "；".join(channel_notes)))
    return 0 if ok_channels > 0 else 1


def render(state):
    projects = list(state["projects"].values())
    for p in projects:
        p["_growth_prev"] = p["stars"] - p["prev_stars"]
        p["_growth_total"] = p["stars"] - p["stars_at_first_seen"]
    # 排序：先比自上次扫描增长，再比总增长（与 SETUP.md 口径一致）
    projects.sort(key=lambda p: (p["_growth_prev"], p["_growth_total"],
                                 p["stars"]), reverse=True)
    last_run = state["runs"][-1] if state["runs"] else {}
    today = now_bj().strftime("%Y-%m-%d")

    def is_new_repo(p):
        try:
            created = datetime.strptime(p["repo_created_at"], "%Y-%m-%d")
            return (now_bj().replace(tzinfo=None) - created).days <= 30
        except Exception:
            return False

    rows = []
    for i, p in enumerate(projects, 1):
        badges = []
        if p["_growth_prev"] > 0:
            badges.append('<span class="up">+%d 自上次扫描</span>'
                          % p["_growth_prev"])
        if p["_growth_total"] > 0:
            badges.append('<span class="tot">总 +%d</span>'
                          % p["_growth_total"])
        if is_new_repo(p):
            badges.append('<span class="new">新仓</span>')
        topics = " ".join('<span class="topic">%s</span>' % esc(t)
                          for t in (p["topics"] or [])[:5])
        rows.append(
            '<div class="card"><div class="head">'
            '<span class="rank">%d</span>'
            '<a class="name" href="%s" target="_blank" rel="noopener">%s</a>'
            '%s</div>'
            '<div class="desc">%s</div>'
            '<div class="meta">★ %d · Fork %d · %s · 建仓 %s · 最近推送 %s %s'
            '</div></div>'
            % (i, esc(p["html_url"]), esc(p["full_name"]),
               " ".join(badges), esc(p["description"]),
               p["stars"], p["forks"], esc(p["language"] or "—"),
               esc(p["repo_created_at"]), esc(p["pushed_at"]), topics))

    run_rows = []
    for r in reversed(state["runs"][-10:]):
        run_rows.append("<li>%s · %s · 新增 %d / 更新 %d · %s</li>"
                        % (esc(r["started_at"]), esc(r["status"]),
                           r.get("new", 0), r.get("updated", 0),
                           esc(r.get("note", ""))))

    html = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>🌟 开源雷达（独立代码版）</title>
<style>
body{font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;
margin:0;background:#f6f7f9;color:#1f2328}
.wrap{max-width:860px;margin:0 auto;padding:20px 14px 48px}
h1{font-size:22px;margin:8px 0 4px}
.sub{color:#57606a;font-size:13px;margin-bottom:16px}
.card{background:#fff;border:1px solid #e3e6ea;border-radius:10px;
padding:12px 14px;margin-bottom:10px}
.head{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.rank{color:#9a6700;font-weight:700}
.name{font-weight:600;color:#0969da;text-decoration:none;font-size:16px}
.up{color:#cf222e;font-weight:600;font-size:13px}
.tot{color:#57606a;font-size:13px}
.new{background:#fff8c5;border:1px solid #d4a72c;color:#7d4e00;
border-radius:4px;padding:0 5px;font-size:12px}
.desc{margin:6px 0;color:#333;font-size:14px}
.meta{color:#57606a;font-size:13px}
.topic{background:#ddf4ff;border-radius:8px;padding:0 6px;margin-left:4px;
font-size:12px;color:#0550ae}
.runs{color:#57606a;font-size:13px}
</style></head><body><div class="wrap">
<h1>🌟 开源雷达（独立代码版）</h1>
<div class="sub">上次扫描：%s · 累计收录 %d 个项目 · 数据来源：GitHub 公开
Search API（真实计数，增长为相邻两轮相减；首轮只有基准，第二轮起才有增长数）</div>
%s
<h3>扫描记录</h3><ul class="runs">%s</ul>
<div class="sub">本页由 radar.py 自动生成，生成日期 %s。</div>
</div></body></html>""" % (
        esc(last_run.get("started_at", "—")), len(projects),
        "\n".join(rows) or "<p>暂无数据。</p>", "\n".join(run_rows), today)

    os.makedirs(os.path.dirname(OUTPUT_PATH), exist_ok=True)
    with open(OUTPUT_PATH, "w", encoding="utf-8") as f:
        f.write(html)


if __name__ == "__main__":
    sys.exit(run())
