#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
羊毛雷达（独立代码版 · 订阅源驱动）

从下方 FEEDS 列表的 RSS/Atom 公开源抓取条目，用福利关键词过滤出
免费福利/优惠活动，按「来源 URL + 标题」去重存入 state.json；
有明确截止日期的活动，截止过去 3 天后自动删除（与 SETUP.md 口径一致）。

用法：在本文件夹里运行 `python3 radar.py`
产物：state.json（活动库 + 最近 20 条运行记录）、output/index.html

源列表在脚本顶部 FEEDS，可自由增删、替换成你自己的源。
截止日期只在条目原文里出现明确公历日期时才记录，解析不到就留空、
不猜。抓不到的源会在页面与日志里如实标注。只用 Python 3 标准库。
方法来源见仓库根目录 SETUP.md「羊毛雷达」一节。
"""

import json
import os
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATE_PATH = os.path.join(BASE_DIR, "state.json")
OUTPUT_PATH = os.path.join(BASE_DIR, "output", "index.html")
BJ = timezone(timedelta(hours=8))
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
TIMEOUT = 15

# ==== 可配置：订阅源列表（RSS/Atom 公开源，可替换成你自己的源） ====
FEEDS = [
    {"name": "什么值得买", "url": "https://www.smzdm.com/rss"},
    {"name": "小众软件", "url": "https://www.appinn.com/feed/"},
    {"name": "异次元软件世界", "url": "https://www.iplaysoft.com/feed"},
    {"name": "少数派", "url": "https://sspai.com/feed"},
    {"name": "Ghacks", "url": "https://www.ghacks.net/feed/"},
]

# ==== 可配置：福利关键词（标题或摘要命中任一即收） ====
DEAL_KEYWORDS = [
    "免费", "赠送", "抽奖", "立减", "0元", "0 元", "领取", "限免",
    "试用", "红包", "补贴", "白嫖", "优惠", "秒杀", "会员免费",
    "free", "giveaway", "deal", "discount", "% off", "freebie",
]
# 分类粗分规则（按关键词命中）
CATEGORY_RULES = [
    ("银行支付", ["银行", "支付", "立减金", "红包", "云闪付", "信用卡"]),
    ("抽奖赠品", ["抽奖", "赠送", "免费送"]),
    ("免费试用", ["试用", "体验版", "限免"]),
    ("会员权益", ["会员"]),
    ("平台补贴", ["补贴", "秒杀", "优惠", "deal", "discount"]),
]
CATEGORIES = ["银行支付", "平台补贴", "免费试用", "抽奖赠品",
              "会员权益", "其他"]

NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "content": "http://purl.org/rss/1.0/modules/content/",
    "dc": "http://purl.org/dc/elements/1.1/",
}


def fetch_text(url):
    last_err = None
    for _attempt in range(2):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                return resp.read().decode("utf-8", "replace")
        except Exception as e:
            last_err = e
    raise last_err


def strip_html(text):
    text = re.sub(r"<[^>]+>", " ", text or "")
    return re.sub(r"\s+", " ", text).strip()


def parse_feed(xml_text):
    """解析 RSS 2.0 / Atom，返回 [{title, url, summary, date}]。"""
    root = ET.fromstring(xml_text)
    items = []
    if root.tag.endswith("feed"):  # Atom
        for e in root.findall("atom:entry", NS):
            title = (e.findtext("atom:title", default="",
                                namespaces=NS) or "").strip()
            url = ""
            for lnk in e.findall("atom:link", NS):
                if lnk.get("rel") in (None, "alternate"):
                    url = lnk.get("href") or ""
            summ = e.findtext("atom:summary", default="",
                              namespaces=NS) or \
                e.findtext("atom:content", default="", namespaces=NS)
            date = e.findtext("atom:updated", default="",
                              namespaces=NS) or \
                e.findtext("atom:published", default="", namespaces=NS)
            items.append({"title": strip_html(title), "url": url,
                          "summary": strip_html(summ)[:400],
                          "date": (date or "")[:10]})
    else:  # RSS
        channel = root.find("channel") if root.tag == "rss" else root
        if channel is None:
            channel = root
        for it in channel.findall("item"):
            title = (it.findtext("title") or "").strip()
            url = (it.findtext("link") or "").strip()
            summ = it.findtext("description") or \
                it.findtext("content:encoded", namespaces=NS) or ""
            date = it.findtext("pubDate") or \
                it.findtext("dc:date", namespaces=NS) or ""
            items.append({"title": strip_html(title), "url": url,
                          "summary": strip_html(summ)[:400],
                          "date": (date or "")[:10]})
    return [i for i in items if i["title"] and i["url"]]


DATE_RE = re.compile(r"(20\d{2})[-/年](\d{1,2})[-/月](\d{1,2})")


def parse_deadline(text):
    """只在原文出现明确公历日期时返回 (YYYY-MM-DD, 原文片段)，否则空。
    取文本中出现的、不早于 30 天前的最晚日期作为截止候选。"""
    today = datetime.now(BJ).date()
    found = []
    for m in DATE_RE.finditer(text or ""):
        try:
            d = datetime(int(m.group(1)), int(m.group(2)),
                         int(m.group(3))).date()
        except ValueError:
            continue
        if (today - d).days <= 30:
            found.append((d, m.group(0)))
    if not found:
        return "", ""
    d, raw = max(found)
    return d.strftime("%Y-%m-%d"), raw


def guess_category(title, summary):
    hay = title + " " + summary
    for cat, kws in CATEGORY_RULES:
        if any(k.lower() in hay.lower() for k in kws):
            return cat
    return "其他"


def norm_key(url, title):
    return re.sub(r"\s+", " ", (url or "").strip().lower()) + "|" + \
        re.sub(r"\s+", " ", (title or "").strip().lower())


def load_state():
    if os.path.exists(STATE_PATH):
        try:
            with open(STATE_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and "deals" in data:
                return data
        except Exception:
            pass
    return {"deals": {}, "runs": []}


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
    today = datetime.now(BJ).date()
    now_str = datetime.now(BJ).strftime("%Y-%m-%d %H:%M:%S")
    fetched_total = 0
    new_count = 0
    feed_status = []
    errors = []
    for feed in FEEDS:
        try:
            items = parse_feed(fetch_text(feed["url"]))
        except Exception as e:
            feed_status.append({"name": feed["name"], "ok": False,
                                "note": "抓取失败：%s" % str(e)[:80]})
            errors.append("%s: %s" % (feed["name"], str(e)[:80]))
            continue
        hits = 0
        for it in items:
            fetched_total += 1
            hay = (it["title"] + " " + it["summary"]).lower()
            if not any(k.lower() in hay for k in DEAL_KEYWORDS):
                continue
            hits += 1
            key = norm_key(it["url"], it["title"])
            if key in state["deals"]:
                continue
            deadline_date, deadline_raw = parse_deadline(
                it["title"] + " " + it["summary"])
            state["deals"][key] = {
                "title": it["title"],
                "category": guess_category(it["title"], it["summary"]),
                "value_text": it["summary"][:200],
                "deadline_text": ("原文日期：" + deadline_raw)
                                 if deadline_raw else "",
                "deadline_date": deadline_date,
                "source_name": feed["name"],
                "source_url": it["url"],
                "published": it["date"],
                "found_at": now_str,
            }
            new_count += 1
        feed_status.append({"name": feed["name"], "ok": True,
                            "note": "抓到 %d 条，命中 %d 条"
                                    % (len(items), hits)})
    # 过期清理：截止日期已过去 3 天以上的删除
    removed = 0
    for key in list(state["deals"].keys()):
        dd = state["deals"][key].get("deadline_date")
        if dd:
            try:
                d = datetime.strptime(dd, "%Y-%m-%d").date()
                if (today - d).days > 3:
                    del state["deals"][key]
                    removed += 1
            except ValueError:
                pass
    state["runs"].append({
        "ts": now_str, "status": "ok" if not errors else "partial",
        "fetched": fetched_total, "new": new_count, "removed": removed,
        "feeds": feed_status,
        "error": "；".join(errors),
    })
    state["runs"] = state["runs"][-20:]  # 运行记录只保留最近 20 条
    state["last_feeds"] = feed_status
    save_state(state)
    render(state)
    parts = ["%s：%s" % (f["name"], f["note"]) for f in feed_status]
    print("[羊毛雷达] 本轮新增 %d 条，清理过期 %d 条，库内共 %d 条。%s"
          % (new_count, removed, len(state["deals"]), "；".join(parts)))
    return 0


def render(state):
    today = datetime.now(BJ).date()
    deals = list(state["deals"].values())

    def days_left(d):
        if not d.get("deadline_date"):
            return None
        try:
            return (datetime.strptime(d["deadline_date"], "%Y-%m-%d")
                    .date() - today).days
        except ValueError:
            return None

    for d in deals:
        d["_days"] = days_left(d)
    # 快过期：有明确截止、未过期、最近到期的 3 条
    expiring = sorted([d for d in deals
                       if d["_days"] is not None and d["_days"] >= 0],
                      key=lambda d: d["_days"])[:3]
    # 列表：有日期的在前、越近越靠前；没日期的按入库时间倒序排最后
    with_date = sorted([d for d in deals if d["_days"] is not None],
                       key=lambda d: d["_days"])
    no_date = sorted([d for d in deals if d["_days"] is None],
                     key=lambda d: d["found_at"], reverse=True)
    ordered = with_date + no_date

    def card(d, hot=False):
        left = ""
        if d["_days"] is not None:
            left = ('<span class="left">剩 %d 天（%s 截止）</span>'
                    % (d["_days"], esc(d["deadline_date"])))
        return ('<div class="card%s"><div class="head">'
                '<span class="cat">%s</span>'
                '<a class="ttl" href="%s" target="_blank" '
                'rel="noopener">%s</a></div>'
                '<div class="val">%s</div>'
                '<div class="meta">来源：%s · 入库 %s %s</div></div>'
                % (" hot" if hot else "", esc(d["category"]),
                   esc(d["source_url"]), esc(d["title"]),
                   esc(d["value_text"]), esc(d["source_name"]),
                   esc(d["found_at"][:10]), left))

    status_rows = []
    for f in state.get("last_feeds", []):
        status_rows.append("<li>%s %s — %s</li>"
                           % ("✅" if f["ok"] else "❌",
                              esc(f["name"]), esc(f["note"])))
    html = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>🧧 羊毛雷达（独立代码版）</title>
<style>
body{font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;
margin:0;background:#f6f7f9;color:#1f2328}
.wrap{max-width:860px;margin:0 auto;padding:20px 14px 48px}
h1{font-size:22px;margin:8px 0 4px} h2{font-size:17px;margin:20px 0 8px}
.sub{color:#57606a;font-size:13px;margin-bottom:14px}
.card{background:#fff;border:1px solid #e3e6ea;border-radius:10px;
padding:12px 14px;margin-bottom:10px}
.card.hot{border-color:#d4a72c;background:#fffbe6}
.cat{background:#ffebe9;color:#cf222e;border-radius:8px;padding:1px 8px;
font-size:12px;margin-right:6px}
.ttl{font-weight:600;color:#0969da;text-decoration:none;font-size:16px}
.val{font-size:14px;margin:6px 0;color:#333}
.meta{color:#57606a;font-size:13px}
.left{color:#cf222e;font-weight:600}
ul.src{color:#57606a;font-size:13px}
</style></head><body><div class="wrap">
<h1>🧧 羊毛雷达（独立代码版）</h1>
<div class="sub">库内活动 %d 条 · 条目来自下方公开订阅源的原文，
经福利关键词过滤；截止日期只在原文写明公历日期时才有，过期 3 天自动
清理。活动细则以来源官方页面为准。</div>
<h3>订阅源状态（最近一轮）</h3><ul class="src">%s</ul>
%s
<h2>全部活动（按截止临近排序）</h2>
%s
</div></body></html>""" % (
        len(deals), "\n".join(status_rows),
        ("<h2>⏰ 快过期</h2>\n" + "\n".join(card(d, hot=True)
                                           for d in expiring))
        if expiring else "",
        "\n".join(card(d) for d in ordered) or "<p>暂无活动。</p>")

    os.makedirs(os.path.dirname(OUTPUT_PATH), exist_ok=True)
    with open(OUTPUT_PATH, "w", encoding="utf-8") as f:
        f.write(html)


if __name__ == "__main__":
    sys.exit(run())
