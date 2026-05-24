"""
热点选题抓取工具 — 从中文社交媒体抓取热搜话题。

用法:
    python tools/trending.py --platforms baidu,weibo --limit 10
    python tools/trending.py --platforms all --output trends.json

支持的平台: baidu(百度), weibo(微博), bilibili(B站), douyin(抖音-需Playwright)
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path
from urllib.parse import quote

try:
    import requests
except ImportError:
    print("需要安装 requests: pip install requests")
    sys.exit(1)


PLATFORMS = ["baidu", "weibo", "bilibili", "douyin"]

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}


def fetch_baidu_hot(limit: int = 30) -> list[dict]:
    """抓取百度热搜榜。"""
    url = "https://top.baidu.com/board?tab=realtime"
    try:
        resp = requests.get(url, headers=HEADERS, timeout=15)
        resp.encoding = "utf-8"
        # 从页面提取 JSON 数据: <!--s-data:...-->
        match = re.search(r"<!--s-data:(.*?)-->", resp.text, re.DOTALL)
        if not match:
            print("[百度] 未找到热搜数据，页面结构可能已变化")
            return []
        data = json.loads(match.group(1))
        cards = data.get("data", {}).get("cards", [])
        items = []
        for card in cards:
            for item in card.get("content", []):
                items.append({
                    "title": item.get("word", item.get("query", "")),
                    "hot_score": item.get("hotScore", item.get("hot_score", 0)),
                    "url": item.get("url", item.get("rawUrl", "")),
                    "platform": "baidu",
                    "rank": item.get("index", len(items) + 1),
                    "description": item.get("desc", ""),
                })
                if len(items) >= limit:
                    return items
        return items[:limit]
    except Exception as e:
        print(f"[百度] 抓取失败: {e}")
        return []


def fetch_weibo_hot(limit: int = 30) -> list[dict]:
    """抓取微博热搜榜。使用微博公开 API，无需登录。"""
    url = "https://weibo.com/ajax/side/hotSearch"
    try:
        resp = requests.get(url, headers={**HEADERS, "Referer": "https://weibo.com"}, timeout=15)
        data = resp.json()
        items = []
        raw_list = (
            data.get("data", {}).get("realtime", [])
            if isinstance(data, dict)
            else []
        )
        for i, entry in enumerate(raw_list[:limit]):
            word = entry.get("word", entry.get("note", ""))
            raw_hot = entry.get("num", entry.get("raw_hot", 0))
            items.append({
                "title": re.sub(r"<[^>]+>", "", word),
                "hot_score": raw_hot if isinstance(raw_hot, (int, float)) else 0,
                "url": f"https://s.weibo.com/weibo?q={quote(word)}" if word else "",
                "platform": "weibo",
                "rank": i + 1,
                "description": entry.get("category", ""),
            })
        return items
    except Exception as e:
        print(f"[微博] 抓取失败: {e}")
        return []


def fetch_bilibili_hot(limit: int = 30) -> list[dict]:
    """抓取 B站热门视频。使用 B站公开 API。"""
    url = "https://api.bilibili.com/x/web-interface/popular?ps=50"
    try:
        resp = requests.get(url, headers={
            **HEADERS,
            "Referer": "https://www.bilibili.com",
        }, timeout=15)
        data = resp.json()
        items = []
        raw_list = data.get("data", {}).get("list", [])
        for entry in raw_list[:limit]:
            items.append({
                "title": entry.get("title", ""),
                "hot_score": entry.get("stat", {}).get("view", 0),
                "url": entry.get("short_link_v2", f"https://www.bilibili.com/video/{entry.get('bvid', '')}"),
                "platform": "bilibili",
                "rank": len(items) + 1,
                "description": entry.get("owner", {}).get("name", ""),
                "extra": {
                    "bvid": entry.get("bvid", ""),
                    "danmaku": entry.get("stat", {}).get("danmaku", 0),
                    "likes": entry.get("stat", {}).get("like", 0),
                },
            })
        return items
    except Exception as e:
        print(f"[B站] 抓取失败: {e}")
        return []


def fetch_douyin_hot(limit: int = 30) -> list[dict]:
    """抖音热榜 — 反爬严格，建议使用 Playwright MCP 手动抓取。

    返回提示信息，引导用户通过 Playwright MCP 获取。
    """
    print("[抖音] 抖音热榜需要浏览器操作，建议使用 Playwright MCP:")
    print("  1. 浏览器打开: https://www.douyin.com/hot")
    print("  2. 等待页面加载，获取 .hot-list 内容")
    print("  3. 用 browser_evaluate 提取热搜标题列表")
    print()
    return []


def normalize_item(item: dict, platform: str) -> dict:
    """统一各平台数据格式。"""
    return {
        "title": item.get("title", "").strip(),
        "hot_score": item.get("hot_score", 0),
        "url": item.get("url", ""),
        "platform": platform,
        "rank": item.get("rank", 0),
        "description": item.get("description", ""),
    }


def main():
    parser = argparse.ArgumentParser(description="热点选题抓取工具")
    parser.add_argument("--platforms", default="baidu",
                        help=f"平台列表，逗号分隔。可选: {','.join(PLATFORMS)}, all")
    parser.add_argument("--output", "-o", help="输出 JSON 文件路径")
    parser.add_argument("--limit", type=int, default=15, help="每个平台抓取条数")
    parser.add_argument("--json", action="store_true", help="以 JSON 流式输出")
    parser.add_argument("--dry-run", action="store_true")

    args = parser.parse_args()

    platform_str = args.platforms.lower()
    if platform_str == "all":
        selected = PLATFORMS
    else:
        selected = [p.strip() for p in platform_str.split(",") if p.strip() in PLATFORMS]

    if not selected:
        print(f"错误: 无效平台。可选: {', '.join(PLATFORMS)}")
        sys.exit(1)

    if args.dry_run:
        print(f"[dry-run] 平台: {', '.join(selected)}, 每平台 {args.limit} 条")
        return

    # 抓取
    fetchers = {
        "baidu": fetch_baidu_hot,
        "weibo": fetch_weibo_hot,
        "bilibili": fetch_bilibili_hot,
        "douyin": fetch_douyin_hot,
    }

    all_results = []
    for p in selected:
        print(f"[{p}] 正在抓取...")
        results = fetchers[p](args.limit)
        normalized = [normalize_item(r, p) for r in results]
        all_results.extend(normalized)
        print(f"[{p}] 获取 {len(normalized)} 条")

    # 按热度排序
    all_results.sort(key=lambda x: x.get("hot_score", 0), reverse=True)

    if args.json or not args.output:
        print(json.dumps(all_results, ensure_ascii=False, indent=2))

    if args.output:
        Path(args.output).write_text(
            json.dumps(all_results, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"已保存到: {args.output}")


if __name__ == "__main__":
    main()
