import datetime
import email.utils
import html
import json
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

FEEDS = {
    "AI与科技": [
        ("36氪", "https://36kr.com/feed"),
        ("少数派", "https://sspai.com/feed"),
        (
            "Google News",
            "https://news.google.com/rss/search?q="
            + urllib.parse.quote("人工智能 OR 大模型 OR AI芯片")
            + "&hl=zh-CN&gl=CN&ceid=CN:zh-Hans",
        ),
    ],
    "智能汽车": [
        (
            "Google News",
            "https://news.google.com/rss/search?q="
            + urllib.parse.quote("智能汽车 OR 自动驾驶 OR 新能源汽车 OR 特斯拉 OR 比亚迪")
            + "&hl=zh-CN&gl=CN&ceid=CN:zh-Hans",
        ),
        ("Electrek", "https://electrek.co/feed"),
    ],
    "深圳本地大事件": [
        (
            "Google News",
            "https://news.google.com/rss/search?q="
            + urllib.parse.quote("深圳 (重大项目 OR 政策 OR 科技 OR 财经 OR 民生)")
            + "&hl=zh-CN&gl=CN&ceid=CN:zh-Hans",
        ),
    ],
    "国际大事件": [
        ("BBC中文", "https://feeds.bbci.co.uk/zhongwen/simp/rss.xml"),
        (
            "Google News",
            "https://news.google.com/rss/search?q="
            + urllib.parse.quote("国际局势 OR 全球经济 OR 美联储 OR 半导体")
            + "&hl=zh-CN&gl=CN&ceid=CN:zh-Hans",
        ),
    ],
}

MAX_PER_CATEGORY = 16
HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; PersonalDailyBrief/1.0; +https://github.com)"
}


def strip_html(text: str) -> str:
    if not text:
        return ""
    text = html.unescape(text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def parse_date(date_str: str) -> str:
    if not date_str:
        return datetime.datetime.now(datetime.timezone.utc).isoformat()
    date_str = date_str.strip()
    try:
        dt = email.utils.parsedate_to_datetime(date_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return dt.astimezone(datetime.timezone.utc).isoformat()
    except Exception:
        pass
    try:
        dt = datetime.datetime.fromisoformat(date_str.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return dt.astimezone(datetime.timezone.utc).isoformat()
    except Exception:
        return datetime.datetime.now(datetime.timezone.utc).isoformat()


def clean_google_title(title: str, fallback_source: str):
    source = fallback_source
    if fallback_source == "Google News" and " - " in title:
        parts = title.rsplit(" - ", 1)
        if len(parts[1]) <= 24:
            title, source = parts[0].strip(), parts[1].strip()
    return title, source


def parse_feed(xml_bytes: bytes, source_name: str, category: str):
    items = []
    root = ET.fromstring(xml_bytes)

    # RSS 2.0
    for item in root.findall(".//item"):
        raw_title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        desc = strip_html(item.findtext("description") or "")
        pub = parse_date(item.findtext("pubDate") or "")
        if not raw_title or not link:
            continue
        title, real_source = clean_google_title(raw_title, source_name)
        if desc == title or desc.startswith(title[:16]):
            desc = ""
        if len(desc) > 120:
            desc = desc[:120].rstrip("，。；、 ") + "…"
        items.append(
            {
                "category": category,
                "source": real_source,
                "title": title,
                "summary": desc,
                "url": link,
                "published_at": pub,
            }
        )

    if items:
        return items

    # Atom fallback
    ns = {"atom": "http://www.w3.org/2005/Atom"}
    for entry in root.findall(".//atom:entry", ns):
        raw_title = (entry.findtext("atom:title", default="", namespaces=ns) or "").strip()
        link_el = entry.find("atom:link", ns)
        link = link_el.attrib.get("href", "").strip() if link_el is not None else ""
        desc = strip_html(
            entry.findtext("atom:summary", default="", namespaces=ns)
            or entry.findtext("atom:content", default="", namespaces=ns)
            or ""
        )
        pub = parse_date(
            entry.findtext("atom:updated", default="", namespaces=ns)
            or entry.findtext("atom:published", default="", namespaces=ns)
            or ""
        )
        if not raw_title or not link:
            continue
        if len(desc) > 120:
            desc = desc[:120].rstrip("，。；、 ") + "…"
        items.append(
            {
                "category": category,
                "source": source_name,
                "title": raw_title,
                "summary": desc,
                "url": link,
                "published_at": pub,
            }
        )
    return items


def fetch_url(url: str) -> bytes:
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=20) as resp:
        return resp.read()


def main():
    categories = []
    for cat_name, sources in FEEDS.items():
        collected = []
        seen_titles = set()
        for source_name, url in sources:
            try:
                raw = fetch_url(url)
                parsed = parse_feed(raw, source_name, cat_name)
                for art in parsed:
                    key = re.sub(r"[\W_]+", "", art["title"].lower())[:28]
                    if key in seen_titles:
                        continue
                    seen_titles.add(key)
                    collected.append(art)
                print(f"[OK] {cat_name} / {source_name}: {len(parsed)} items")
            except Exception as e:
                print(f"[WARN] {cat_name} / {source_name} failed: {e}")

        collected.sort(key=lambda x: x["published_at"], reverse=True)
        categories.append({"name": cat_name, "items": collected[:MAX_PER_CATEGORY]})

    tz_cn = datetime.timezone(datetime.timedelta(hours=8))
    now_cn = datetime.datetime.now(tz_cn).strftime("%Y-%m-%d %H:%M")

    output = {
        "updated_at": now_cn,
        "categories": categories,
    }
    Path("data.json").write_text(
        json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"Saved data.json at {now_cn} (CST)")


if __name__ == "__main__":
    main()
