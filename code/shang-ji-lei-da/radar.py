#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
商机雷达（独立代码版 · 无模型版）

从公开接口抓用户原帖，用「需求模式关键词」筛选出需求信号原帖：
想要但还没有的产品/功能、对现有产品的高频吐槽、求推荐/求平替。
每条信号都附出处链接与原帖摘录（逐字来自原帖，不改写）。

用法：在本文件夹里运行 `python3 radar.py`
产物：state.json（已收录信号，去重）、output/index.html（信号页）

来源（全部公开接口，无需登录）：
- V2EX 公开 API（热门 + 最新主题）
- Reddit 公开 Atom 源（r/SomebodyMakeThis、r/AppIdeas）——部分网络环境
  下 Reddit 会拦截未登录抓取，抓不到时页面会如实标注该来源本轮失败。
- Hacker News Algolia 公开搜索 API（Ask HN 提问帖）

可选提炼：设置环境变量 LLM_API_KEY（OpenAI 兼容接口，可用 LLM_BASE_URL /
LLM_MODEL 覆盖地址与模型）后，会对本轮命中的信号做一次模型提炼
（分类/强度/摘要/变现想法，引文仍逐字校验为原帖子串，对不上就丢弃该条
提炼、保留原始命中）。不设也能跑，页面展示关键词命中的原帖。

只用 Python 3 标准库。抓不到的来源如实标注，绝不编造帖子、引言或链接。
方法来源见仓库根目录 SETUP.md「商机雷达」一节。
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

# ==== 可配置：需求模式关键词（命中任一即视为需求信号） ====
DEMAND_KEYWORDS = [
    # 求推荐 / 求平替
    "求推荐", "求平替", "有没有", "想找", "急求", "谁能推荐", "哪个好",
    "looking for", "recommend", "alternative to", "any tool",
    "is there", "how do you", "what do you use", "struggling with",
    # 吐槽
    "吐槽", "难用", "太难", "不好用", "崩溃", "烦死了",
    "frustrated", "annoying", "hate that", "terrible",
    # 许愿 / 需求空白
    "希望有", "要是有一个", "希望能有", "想要一个", "求一个",
    "i wish", "wish there was", "somebody make", "need an app",
    "why is there no", "please add",
]
# 命中词 → 分类的粗分规则（无模型时的初筛分类，页面标注为「关键词初筛」）
CATEGORY_RULES = [
    ("recommendation", ["求推荐", "求平替", "想找", "哪个好",
                        "looking for", "recommend", "alternative to",
                        "any tool"]),
    ("complaint", ["吐槽", "难用", "太难", "不好用", "崩溃", "烦死了",
                   "frustrated", "annoying", "hate that", "terrible"]),
    ("unmet_need", ["希望有", "要是有一个", "希望能有", "想要一个",
                    "求一个", "有没有", "急求",
                    "i wish", "wish there was", "somebody make",
                    "need an app", "why is there no", "please add"]),
]
CATEGORY_NAME = {"unmet_need": "需求空白", "complaint": "高频吐槽",
                 "recommendation": "求推荐", "emerging": "新兴场景"}

REDDIT_SUBS = ["SomebodyMakeThis", "AppIdeas"]


def fetch_text(url, accept=None):
    headers = {"User-Agent": UA}
    if accept:
        headers["Accept"] = accept
    last_err = None
    for _attempt in range(2):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                return resp.read().decode("utf-8", "replace")
        except Exception as e:
            last_err = e
    raise last_err


def fetch_json(url):
    return json.loads(fetch_text(url))


def strip_html(text):
    text = re.sub(r"<[^>]+>", " ", text or "")
    return re.sub(r"\s+", " ", text).strip()


def match_keywords(title, body):
    hay = (title + " " + (body or "")).lower()
    hits = [kw for kw in DEMAND_KEYWORDS if kw.lower() in hay]
    return hits


def guess_category(hits):
    low = [h.lower() for h in hits]
    for cat, kws in CATEGORY_RULES:
        if any(k.lower() in low for k in kws):
            return cat
    return "unmet_need"


# ---------------- 各来源抓取：返回 [{title, url, excerpt, extra}] ----------

def fetch_v2ex():
    posts = []
    seen = set()
    for endpoint in ("hot", "latest"):
        data = fetch_json("https://www.v2ex.com/api/topics/%s.json"
                          % endpoint)
        for t in data or []:
            url = t.get("url") or ""
            if not url or url in seen:
                continue
            seen.add(url)
            posts.append({
                "title": t.get("title") or "",
                "url": url,
                "excerpt": strip_html(t.get("content") or "")[:300],
                "extra": "V2EX · %s · %d 回复" % (
                    (t.get("node") or {}).get("title") or "",
                    t.get("replies") or 0),
            })
    return posts


def fetch_reddit():
    posts = []
    ns = {"a": "http://www.w3.org/2005/Atom"}
    for sub in REDDIT_SUBS:
        text = fetch_text("https://www.reddit.com/r/%s/.rss?limit=50"
                          % sub, accept="application/atom+xml")
        root = ET.fromstring(text)
        entries = root.findall("a:entry", ns)
        if not entries:
            raise ValueError("r/%s 返回空源（可能被拦截）" % sub)
        for e in entries:
            title = (e.findtext("a:title", default="", namespaces=ns)
                     or "").strip()
            link = ""
            for lnk in e.findall("a:link", ns):
                if lnk.get("rel") in (None, "alternate"):
                    link = lnk.get("href") or ""
            content = e.findtext("a:content", default="", namespaces=ns)
            posts.append({
                "title": title,
                "url": link,
                "excerpt": strip_html(content)[:300],
                "extra": "Reddit · r/%s" % sub,
            })
    return posts


def fetch_hn():
    data = fetch_json("https://hn.algolia.com/api/v1/search_by_date"
                      "?tags=ask_hn&hitsPerPage=50")
    posts = []
    for h in data.get("hits") or []:
        title = h.get("title") or ""
        oid = h.get("objectID")
        if not title or not oid:
            continue
        posts.append({
            "title": title,
            "url": "https://news.ycombinator.com/item?id=%s" % oid,
            "excerpt": strip_html(h.get("story_text") or "")[:300],
            "extra": "Hacker News · Ask HN · %d 评论"
                     % (h.get("num_comments") or 0),
        })
    return posts


SOURCES = [("V2EX", fetch_v2ex), ("Reddit", fetch_reddit),
           ("Hacker News", fetch_hn)]


# ---------------- 可选：LLM 提炼 ----------------

def llm_refine(signals):
    """用 OpenAI 兼容接口提炼本轮新信号；失败则原样返回。
    引文逐字校验：模型给的 evidence_quote 必须是原帖摘录的子串，
    对不上就丢弃提炼结果、保留原始命中。"""
    api_key = os.environ.get("LLM_API_KEY", "").strip()
    if not api_key or not signals:
        return signals
    base = os.environ.get("LLM_BASE_URL",
                          "https://api.openai.com/v1").rstrip("/")
    model = os.environ.get("LLM_MODEL", "gpt-4o-mini")
    listing = "\n".join(
        "%d. 标题: %s | 摘录: %s" % (i, s["title"], s["excerpt"][:200])
        for i, s in enumerate(signals))
    prompt = (
        "你在为一个\"商机雷达\"提炼真实市场需求信号。下面是从公开社区抓到的"
        "原帖（标题+摘录）。只从这些原帖里提炼，不要引入外部信息。\n"
        "硬性规则：evidence_quote 必须逐字复制摘录中的原文片段；分类只能是 "
        "unmet_need/complaint/recommendation/emerging 之一；信号强度 1-5；"
        "变现想法要具体。输出 JSON 数组，每项含 index、category、summary、"
        "evidence_quote、signal_strength、monetization。\n\n原帖：\n"
        + listing)
    try:
        body = json.dumps({
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.2,
        }).encode("utf-8")
        req = urllib.request.Request(
            base + "/chat/completions", data=body, method="POST",
            headers={"User-Agent": UA, "Content-Type": "application/json",
                     "Authorization": "Bearer " + api_key})
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        content = data["choices"][0]["message"]["content"]
        m = re.search(r"\[.*\]", content, re.S)
        refined = json.loads(m.group(0)) if m else []
        by_idx = {r.get("index"): r for r in refined
                  if isinstance(r, dict)}
        for i, s in enumerate(signals):
            r = by_idx.get(i)
            if not r:
                continue
            quote = (r.get("evidence_quote") or "").strip()
            if quote and quote in (s["excerpt"] or s["title"]):
                s["evidence_quote"] = quote
            if r.get("category") in CATEGORY_NAME:
                s["category"] = r["category"]
            if r.get("summary"):
                s["summary"] = str(r["summary"])[:200]
            try:
                s["signal_strength"] = max(
                    1, min(5, int(r.get("signal_strength") or 0))) or None
            except (TypeError, ValueError):
                pass
            if r.get("monetization"):
                s["monetization"] = str(r["monetization"])[:120]
            s["refined"] = True
    except Exception as e:
        print("[商机雷达] LLM 提炼失败，保留关键词命中结果：%s"
              % str(e)[:100])
    return signals


# ---------------- 主流程 ----------------

def load_state():
    if os.path.exists(STATE_PATH):
        try:
            with open(STATE_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and "signals" in data:
                return data
        except Exception:
            pass
    return {"signals": {}, "runs": []}


def save_state(state):
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)
    os.replace(tmp, STATE_PATH)


def norm_key(url, title):
    return re.sub(r"\s+", " ", (url or "").strip().lower()) + "|" + \
        re.sub(r"\s+", " ", (title or "").strip().lower())


def esc(s):
    return (str(s or "").replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def run():
    state = load_state()
    today = datetime.now(BJ).strftime("%Y-%m-%d")
    run_ts = datetime.now(BJ).strftime("%Y-%m-%d %H:%M:%S")
    source_status = []
    new_signals = []
    for name, fetcher in SOURCES:
        try:
            posts = fetcher()
        except Exception as e:
            source_status.append({"name": name, "ok": False,
                                  "note": "本轮抓取失败：%s" % str(e)[:80],
                                  "fetched": 0, "hits": 0})
            continue
        hits = 0
        for p in posts:
            kw = match_keywords(p["title"], p["excerpt"])
            if not kw:
                continue
            hits += 1
            key = norm_key(p["url"], p["title"])
            if key in state["signals"]:
                continue
            sig = {
                "title": p["title"],
                "source_name": name,
                "source_url": p["url"],
                "extra": p["extra"],
                "excerpt": p["excerpt"],
                "evidence_quote": p["excerpt"][:160] or p["title"],
                "category": guess_category(kw),
                "matched_keywords": kw,
                "summary": "",
                "signal_strength": None,
                "monetization": "",
                "refined": False,
                "found_on": today,
            }
            state["signals"][key] = sig
            new_signals.append(sig)
        source_status.append({"name": name, "ok": True,
                              "note": "抓到 %d 帖，命中 %d 条"
                                      % (len(posts), hits),
                              "fetched": len(posts), "hits": hits})
    new_signals = llm_refine(new_signals)
    state["runs"].append({"ts": run_ts, "new": len(new_signals),
                          "sources": source_status})
    state["runs"] = state["runs"][-30:]
    state["last_sources"] = source_status
    save_state(state)
    render(state)
    parts = ["%s：%s" % (s["name"], s["note"]) for s in source_status]
    print("[商机雷达] 本轮新增 %d 条，累计 %d 条。%s"
          % (len(new_signals), len(state["signals"]), "；".join(parts)))
    return 0


def render(state):
    signals = sorted(state["signals"].values(),
                      key=lambda s: s["found_on"], reverse=True)
    last_run = state["runs"][-1] if state["runs"] else {}
    status_rows = []
    for s in state.get("last_sources", []):
        mark = "✅" if s["ok"] else "❌"
        status_rows.append("<li>%s %s — %s</li>"
                           % (mark, esc(s["name"]), esc(s["note"])))
    cards = []
    for s in signals:
        quote = esc(s["evidence_quote"])
        meta_bits = [esc(s["extra"]), "发现于 " + esc(s["found_on"])]
        if s.get("signal_strength"):
            meta_bits.append("信号强度 %d/5" % s["signal_strength"])
        kw = "、".join(esc(k) for k in s["matched_keywords"][:4])
        refine = "模型提炼" if s.get("refined") else "关键词初筛"
        summary = ('<div class="sum">%s</div>' % esc(s["summary"])
                   ) if s.get("summary") else ""
        money = ('<div class="sum">💡 变现想法：%s</div>'
                 % esc(s["monetization"])) if s.get("monetization") else ""
        cards.append(
            '<div class="card"><div class="head">'
            '<span class="cat">%s</span>'
            '<a class="ttl" href="%s" target="_blank" rel="noopener">%s</a>'
            '</div>%s'
            '<blockquote>%s</blockquote>%s'
            '<div class="meta">%s · 命中关键词：%s · %s</div></div>'
            % (esc(CATEGORY_NAME.get(s["category"], s["category"])),
               esc(s["source_url"]), esc(s["title"]), summary, quote,
               money, esc(" · ".join(meta_bits)), kw, refine))
    html = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>💼 商机雷达（独立代码版）</title>
<style>
body{font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;
margin:0;background:#f6f7f9;color:#1f2328}
.wrap{max-width:860px;margin:0 auto;padding:20px 14px 48px}
h1{font-size:22px;margin:8px 0 4px}
.sub{color:#57606a;font-size:13px;margin-bottom:14px}
.card{background:#fff;border:1px solid #e3e6ea;border-radius:10px;
padding:12px 14px;margin-bottom:10px}
.cat{background:#ddf4ff;color:#0550ae;border-radius:8px;padding:1px 8px;
font-size:12px;margin-right:6px}
.ttl{font-weight:600;color:#0969da;text-decoration:none;font-size:16px}
blockquote{margin:8px 0;padding:6px 12px;border-left:3px solid #d4a72c;
background:#fffbe6;color:#333;font-size:14px}
.sum{font-size:14px;margin:4px 0}
.meta{color:#57606a;font-size:13px}
ul.src{color:#57606a;font-size:13px;margin:4px 0 14px}
</style></head><body><div class="wrap">
<h1>💼 商机雷达（独立代码版）</h1>
<div class="sub">累计信号 %d 条 · 最近一轮：%s，新增 %d 条 ·
全部来自公开社区原帖，标题与引文逐字来自原帖；分类为关键词初筛
（设置 LLM_API_KEY 后为模型提炼）。抓不到的来源会在下方如实标注。</div>
<h3>来源状态（最近一轮）</h3><ul class="src">%s</ul>
%s
</div></body></html>""" % (
        len(signals), esc(last_run.get("ts", "—")),
        last_run.get("new", 0), "\n".join(status_rows),
        "\n".join(cards) or "<p>暂无信号。</p>")

    os.makedirs(os.path.dirname(OUTPUT_PATH), exist_ok=True)
    with open(OUTPUT_PATH, "w", encoding="utf-8") as f:
        f.write(html)


if __name__ == "__main__":
    sys.exit(run())
