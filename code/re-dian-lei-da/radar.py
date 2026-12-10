#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
热点雷达（独立代码版）

直接抓取百度、抖音、今日头条、Bilibili 四个平台的公开榜单接口
（不是网页搜索、不用模型提炼，拿到的就是各平台当期的原始榜单），
存成快照；按名次合并出「全网综合热榜」，并与上一期快照按标题比对涨跌。

用法：在本文件夹里运行 `python3 radar.py`
产物：state.json（近 7 天快照）、output/index.html（榜单页）

微博、知乎未纳入：这两家的热榜接口需要登录态，公开拿不到（详见
code/README.md）。只用 Python 3 标准库；某个平台抓失败不影响其他平台，
页面会回退展示该平台上一次成功的榜单并标注状态。方法来源见仓库根目录
SETUP.md「热点雷达」一节。
"""

import json
import os
import sys
import urllib.request
from datetime import datetime, timedelta, timezone

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATE_PATH = os.path.join(BASE_DIR, "state.json")
OUTPUT_PATH = os.path.join(BASE_DIR, "output", "index.html")
BJ = timezone(timedelta(hours=8))
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
TIMEOUT = 15
KEEP_DAYS = 7
TOP_N = 50

PLATFORMS = [
    ("baidu", "百度热搜"),
    ("douyin", "抖音热榜"),
    ("toutiao", "今日头条"),
    ("bilibili", "B站热门"),
]
PLATFORM_NAME = dict(PLATFORMS)


def fetch(url, referer=None):
    """GET，失败重试一次；返回文本。"""
    headers = {"User-Agent": UA}
    if referer:
        headers["Referer"] = referer
    last_err = None
    for attempt in range(2):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                return resp.read().decode("utf-8", "replace")
        except Exception as e:
            last_err = e
    raise last_err


def fmt_heat(v):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return ""
    if v >= 10000:
        return "%.1f万" % (v / 10000.0)
    return str(int(v))


def fetch_baidu():
    data = json.loads(fetch("https://top.baidu.com/api/board"
                            "?platform=pc&tab=realtime"))
    items = []
    cards = (data.get("data") or {}).get("cards") or []
    content = []
    for card in cards:
        if card.get("component") == "rankList" or card.get("content"):
            content = card.get("content") or []
            if content:
                break
    for it in content[:TOP_N]:
        title = it.get("word") or it.get("query") or ""
        if not title:
            continue
        items.append({
            "title": title,
            "heat": fmt_heat(it.get("hotScore")),
            "heat_label": "热度",
            "summary": it.get("desc") or "",
            "url": it.get("url") or it.get("appUrl") or "",
        })
    return items


def fetch_douyin():
    data = json.loads(fetch(
        "https://www.douyin.com/aweme/v1/web/hot/search/list/"
        "?device_platform=webapp&aid=6383&channel=channel_pc_web"
        "&detail_list=1",
        referer="https://www.douyin.com/"))
    items = []
    for it in ((data.get("data") or {}).get("word_list") or [])[:TOP_N]:
        title = it.get("word") or ""
        if not title:
            continue
        items.append({
            "title": title,
            "heat": fmt_heat(it.get("hot_value")),
            "heat_label": "热度",
            "summary": "",
            "url": "",  # 抖音条目通常没有单条链接，数据源本身如此
        })
    return items


def fetch_toutiao():
    data = json.loads(fetch("https://www.toutiao.com/hot-event/hot-board/"
                            "?origin=toutiao_pc"))
    items = []
    for it in (data.get("data") or [])[:TOP_N]:
        title = it.get("Title") or ""
        if not title:
            continue
        items.append({
            "title": title,
            "heat": fmt_heat(it.get("HotValue")),
            "heat_label": "热度",
            "summary": "",
            "url": it.get("Url") or "",
        })
    return items


def fetch_bilibili():
    data = json.loads(fetch("https://api.bilibili.com/x/web-interface/"
                            "popular?ps=50&pn=1"))
    items = []
    for it in ((data.get("data") or {}).get("list") or [])[:TOP_N]:
        title = it.get("title") or ""
        if not title:
            continue
        owner = (it.get("owner") or {}).get("name") or ""
        items.append({
            "title": title,
            "heat": fmt_heat((it.get("stat") or {}).get("view")),
            "heat_label": "播放",
            "summary": ("UP主 · " + owner) if owner else "",
            "url": ("https://www.bilibili.com/video/" + it["bvid"])
                   if it.get("bvid") else "",
        })
    return items


FETCHERS = {"baidu": fetch_baidu, "douyin": fetch_douyin,
            "toutiao": fetch_toutiao, "bilibili": fetch_bilibili}


def load_state():
    if os.path.exists(STATE_PATH):
        try:
            with open(STATE_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and "snapshots" in data:
                return data
        except Exception:
            pass
    return {"snapshots": []}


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
    ts = datetime.now(BJ).strftime("%Y-%m-%d %H:%M:%S")
    snapshot = {"ts": ts, "status": {}, "items": {}}
    summary = []
    for key, name in PLATFORMS:
        try:
            items = FETCHERS[key]()
            if not items:
                raise ValueError("接口返回空榜单")
            for i, it in enumerate(items, 1):
                it["rank"] = i
            snapshot["items"][key] = items
            snapshot["status"][key] = "ok"
            summary.append("%s %d 条" % (name, len(items)))
        except Exception as e:
            snapshot["items"][key] = []
            snapshot["status"][key] = "error"
            summary.append("%s 失败（%s）" % (name, str(e)[:60]))
    state["snapshots"].append(snapshot)
    # 快照只保留 7 天
    cutoff = (datetime.now(BJ) - timedelta(days=KEEP_DAYS)).strftime(
        "%Y-%m-%d %H:%M:%S")
    state["snapshots"] = [s for s in state["snapshots"]
                          if s["ts"] >= cutoff]
    save_state(state)
    render(state)
    print("[热点雷达] " + "；".join(summary))
    return 0


def last_ok_snapshot(state, platform, before_idx):
    """往前找该平台最近一次成功的快照，返回 (snapshot, items)。"""
    snaps = state["snapshots"]
    for i in range(before_idx, -1, -1):
        s = snaps[i]
        if s["status"].get(platform) == "ok" and s["items"].get(platform):
            return s, s["items"][platform]
    return None, []


def movement(platform, current_items, prev_items):
    """按标题比对涨跌，返回 {title: 标识文字}。"""
    prev_rank = {it["title"]: it["rank"] for it in prev_items}
    out = {}
    for it in current_items:
        t = it["title"]
        if t not in prev_rank:
            out[t] = '<span class="new">新</span>'
        else:
            d = prev_rank[t] - it["rank"]
            if d > 0:
                out[t] = '<span class="up">▲%d</span>' % d
            elif d < 0:
                out[t] = '<span class="down">▼%d</span>' % (-d)
            else:
                out[t] = '<span class="flat">—</span>'
    return out


def render(state):
    snaps = state["snapshots"]
    if not snaps:
        return
    cur_idx = len(snaps) - 1
    cur = snaps[cur_idx]
    ok_count = sum(1 for v in cur["status"].values() if v == "ok")
    total = sum(len(v) for v in cur["items"].values())

    # 综合榜：按标题跨平台合并，得分 = Σ(51 − 名次)，取前 10
    merged = {}
    for key, _name in PLATFORMS:
        _snap, items = last_ok_snapshot(state, key, cur_idx)
        for it in items:
            m = merged.setdefault(it["title"], {"title": it["title"],
                                                "score": 0, "badges": []})
            m["score"] += 51 - it["rank"]
            m["badges"].append("%s #%d" % (PLATFORM_NAME[key], it["rank"]))
    composite = sorted(merged.values(),
                       key=lambda m: m["score"], reverse=True)[:10]
    comp_rows = []
    for i, m in enumerate(composite, 1):
        badges = " ".join('<span class="badge">%s</span>' % esc(b)
                          for b in m["badges"])
        comp_rows.append('<div class="row"><span class="rk">%d</span>'
                         '<span class="tt">%s</span>%s</div>'
                         % (i, esc(m["title"]), badges))

    sections = []
    for key, name in PLATFORMS:
        snap_used, items = last_ok_snapshot(state, key, cur_idx)
        failed_now = cur["status"].get(key) != "ok"
        # 涨跌与「该平台上一期成功快照」比对
        prev_items = []
        if snap_used is not None:
            idx_used = snaps.index(snap_used)
            _s, prev_items = last_ok_snapshot(state, key, idx_used - 1)
        moves = movement(key, items, prev_items) if prev_items else {}
        rows = []
        for it in items:
            rk_cls = "rk top" if it["rank"] <= 3 else "rk"
            title_html = esc(it["title"])
            if it.get("url"):
                title_html = ('<a href="%s" target="_blank" '
                              'rel="noopener">%s</a>'
                              % (esc(it["url"]), title_html))
            heat = ""
            if it.get("heat"):
                heat = '<span class="heat">%s %s</span>' % (
                    esc(it["heat_label"]), esc(it["heat"]))
            summ = ('<div class="sum">%s</div>' % esc(it["summary"])
                    ) if it.get("summary") else ""
            rows.append('<div class="item"><span class="%s">%d</span>'
                        '<div class="body"><span class="tt">%s</span> %s %s'
                        '%s</div></div>'
                        % (rk_cls, it["rank"], title_html,
                           moves.get(it["title"], ""), heat, summ))
        note = ""
        if failed_now:
            note = ('<div class="warn">⚠️ 本期抓取失败，以下为该平台上一次'
                    '成功榜单（%s）</div>'
                    % esc(snap_used["ts"] if snap_used else "无"))
        elif snap_used is not None and snap_used is not cur:
            note = ('<div class="warn">以下为 %s 的榜单</div>'
                    % esc(snap_used["ts"]))
        sections.append('<h2>%s</h2>%s%s'
                        % (esc(name), note, "\n".join(rows)
                           or "<p>暂无数据。</p>"))

    html = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>🔥 热点雷达（独立代码版）</title>
<style>
body{font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;
margin:0;background:#f6f7f9;color:#1f2328}
.wrap{max-width:860px;margin:0 auto;padding:20px 14px 48px}
h1{font-size:22px;margin:8px 0 4px} h2{font-size:17px;margin:22px 0 8px}
.sub{color:#57606a;font-size:13px;margin-bottom:8px}
.row,.item{display:flex;gap:8px;padding:7px 10px;background:#fff;
border:1px solid #e3e6ea;border-radius:8px;margin-bottom:6px;
align-items:baseline}
.rk{font-weight:700;color:#57606a;min-width:22px}
.rk.top{color:#cf222e}
.tt{font-size:15px} .tt a{color:#0969da;text-decoration:none}
.badge{background:#fff8c5;border-radius:8px;padding:0 6px;font-size:12px;
color:#7d4e00}
.heat{color:#9a6700;font-size:13px}
.new{color:#cf222e;font-weight:600;font-size:13px}
.up{color:#cf222e;font-size:13px}.down{color:#1a7f37;font-size:13px}
.flat{color:#9aa0a6;font-size:13px}
.sum{color:#57606a;font-size:13px;margin-top:2px}
.warn{color:#9a6700;font-size:13px;margin-bottom:6px}
.body{flex:1}
</style></head><body><div class="wrap">
<h1>🔥 热点雷达（独立代码版）</h1>
<div class="sub">更新时间：%s · %d/%d 个平台抓取正常 · 本期共 %d 条 ·
数据为各平台公开榜单接口的原始榜单；涨跌与上一期按标题比对，
综合榜不显示涨跌。</div>
<h2>🏆 全网综合热榜 Top 10</h2>
%s
%s
<div class="sub">本页由 radar.py 自动生成。微博、知乎热榜接口需登录态，
未纳入。</div>
</div></body></html>""" % (
        esc(cur["ts"]), ok_count, len(PLATFORMS), total,
        "\n".join(comp_rows), "\n".join(sections))

    os.makedirs(os.path.dirname(OUTPUT_PATH), exist_ok=True)
    with open(OUTPUT_PATH, "w", encoding="utf-8") as f:
        f.write(html)


if __name__ == "__main__":
    sys.exit(run())
