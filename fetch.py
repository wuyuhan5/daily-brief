import datetime
import email.utils
import html
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

try:
    import trafilatura
except ImportError:
    trafilatura = None

# ---------------- 配置区 ----------------
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite"
DATA_PATH = Path("data.json")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9,ja;q=0.8,en;q=0.7",
}

WAF_SKIP_DOMAINS = (
    "news.google.com/rss/articles/",
    "36kr.com/",
)

WAF_BLOCK_KEYWORDS = (
    "火山引擎",
    "网络安全检测",
    "安全验证",
    "人机验证",
    "访问验证",
    "请耐心等待几秒",
    "verify you are human",
    "checking your browser",
    "just a moment",
    "enable javascript",
    "access denied",
    "attention required",
    "cloudflare",
    "captcha",
)

TZ_CN = datetime.timezone(datetime.timedelta(hours=8))
NOW_UTC = datetime.datetime.now(datetime.timezone.utc)
NOW_CN = NOW_UTC.astimezone(TZ_CN)
CUTOFF_24H = NOW_UTC - datetime.timedelta(hours=24)
CUTOFF_36H = NOW_UTC - datetime.timedelta(hours=36)


def gnews_search(query: str, lang: str = "zh") -> str:
    q = urllib.parse.quote(query)
    if lang == "en":
        return f"https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en"
    if lang == "ja":
        return f"https://news.google.com/rss/search?q={q}&hl=ja&gl=JP&ceid=JP:ja"
    return f"https://news.google.com/rss/search?q={q}&hl=zh-CN&gl=CN&ceid=CN:zh-Hans"


CATEGORY_SPECS = [
    {
        "name": "全球24小时热点",
        "target_count": 10,
        "criteria": (
            "挑选过去24小时内全球范围影响力最大、关注度最高的10条重大新闻"
            "（涵盖国际地缘政治、全球宏观经济、重大科技/产业事件、突发公共事件）。"
            "同一事件若被多个中英文媒体同时报道，请合并去重，只保留最权威或信息最完整的一条。"
            "所有非中文标题必须翻译为自然、准确的简体中文。"
        ),
        "sources": [
            ("Google News 全球中文", "https://news.google.com/rss/headlines/section/topic/WORLD?hl=zh-CN&gl=CN&ceid=CN:zh-Hans", "rss"),
            ("Google News 全球英文", "https://news.google.com/rss/headlines/section/topic/WORLD?hl=en-US&gl=US&ceid=US:en", "rss"),
            ("BBC中文", "https://feeds.bbci.co.uk/zhongwen/simp/rss.xml", "rss"),
            ("Reuters", gnews_search("site:reuters.com when:1d", "en"), "rss"),
            ("联合早报", gnews_search("site:zaobao.com.sg when:1d", "zh"), "rss"),
        ],
    },
    {
        "name": "AI与大模型热点",
        "target_count": 5,
        "criteria": (
            "挑选过去24小时内AI人工智能与大模型领域最受关注的5条重磅新闻"
            "（优先大模型发布/升级、头部AI公司动向、AI芯片与算力、现象级开源项目或行业重磅事件；"
            "可参考 Hacker News 的点赞数 points 与多源共同报道情况，过滤普通教程或营销软文）。"
            "同一事件请跨中英文源合并去重，所有英文标题必须翻译为准确、地道的简体中文。"
        ),
        "sources": [
            ("量子位", "https://www.qbitai.com/feed", "rss"),
            ("Google News AI中文", gnews_search("人工智能 OR 大模型 OR OpenAI OR DeepSeek OR Claude OR Gemini when:1d", "zh"), "rss"),
            ("Google News AI英文", gnews_search("AI OR LLM OR OpenAI OR Anthropic OR DeepMind OR NVIDIA when:1d", "en"), "rss"),
            ("Hacker News", "hn_ai", "hn"),
            ("TechCrunch AI", "https://techcrunch.com/category/artificial-intelligence/feed/", "rss"),
        ],
    },
    {
        "name": "日本24小时热点",
        "target_count": 10,
        "avoid_overlap_with": "全球24小时热点",
        "criteria": (
            "挑选过去24小时内日本最受关注的10条热点新闻"
            "（涵盖日本社会民生、政经财经、科技产业、演艺娱乐、交通与天气灾害等各类热点；"
            "但必须严格剔除所有体育类新闻，包括棒球/NPB/MLB、足球/J联赛、相扑、网球、羽毛球、花滑、奥运、运动员动态与比赛战报）。"
            "同一事件若被多个日本媒体重复报道，请合并去重只保留信息最完整的一条。"
            "所有日文标题和梗概必须统一翻译为自然、准确的简体中文。"
        ),
        "sources": [
            ("Yahoo!日本", "https://news.yahoo.co.jp/rss/topics/top-picks.xml", "rss"),
            ("Google News 日本头条", "https://news.google.com/rss?hl=ja&gl=JP&ceid=JP:ja", "rss"),
            ("Google News 日本国内", "https://news.google.com/rss/headlines/section/topic/NATION?hl=ja&gl=JP&ceid=JP:ja", "rss"),
            ("NHK", gnews_search("site:nhk.or.jp when:1d", "ja"), "rss"),
        ],
    },
    {
        "name": "深圳24小时热点",
        "target_count": 10,
        "criteria": (
            "挑选过去24小时内与深圳强相关的10条最热点本地新闻"
            "（优先重大政策、城市交通与民生、科技/产业/财经要闻、社会突发或高关注度公共事件；"
            "剔除企业普通公关软文、商业促销通稿或与深圳关系极弱的新闻）。"
            "同一事件合并去重，优先保留南方都市报、深圳新闻网、澎湃新闻、财联社、第一财经等主流媒体报道。"
        ),
        "sources": [
            ("Google News 深圳频道", "https://news.google.com/rss/headlines/section/geo/Shenzhen?hl=zh-CN&gl=CN&ceid=CN:zh-Hans", "rss"),
            ("Google News 深圳热点", gnews_search("深圳 when:1d", "zh"), "rss"),
            ("Google News 深圳重点", gnews_search("深圳 (政策 OR 民生 OR 交通 OR 科技 OR 财经 OR 突发) when:1d", "zh"), "rss"),
        ],
    },
]


# ---------------- 工具函数 ----------------
def http_get(url: str, timeout: int = 20, extra_headers: dict | None = None) -> bytes:
    headers = dict(HEADERS)
    if extra_headers:
        headers.update(extra_headers)
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def http_post_json(url: str, payload: dict, timeout: int = 45, extra_headers: dict | None = None) -> dict:
    headers = {"Content-Type": "application/json", "User-Agent": HEADERS["User-Agent"]}
    if extra_headers:
        headers.update(extra_headers)
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def strip_html(text: str) -> str:
    if not text:
        return ""
    text = html.unescape(text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def is_waf_or_block_text(text: str) -> bool:
    if not text:
        return False
    low = text.lower()
    return any(kw in low for kw in WAF_BLOCK_KEYWORDS)


def parse_dt(date_str: str) -> datetime.datetime | None:
    if not date_str:
        return None
    s = date_str.strip()
    try:
        dt = email.utils.parsedate_to_datetime(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return dt.astimezone(datetime.timezone.utc)
    except Exception:
        pass
    try:
        dt = datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=TZ_CN)
        return dt.astimezone(datetime.timezone.utc)
    except Exception:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            dt = datetime.datetime.strptime(s, fmt).replace(tzinfo=TZ_CN)
            return dt.astimezone(datetime.timezone.utc)
        except Exception:
            continue
    return None


def clean_google_title(title: str, fallback_source: str) -> tuple[str, str]:
    source = fallback_source
    if fallback_source.startswith("Google News") and " - " in title:
        parts = title.rsplit(" - ", 1)
        if 1 <= len(parts[1].strip()) <= 28:
            title, source = parts[0].strip(), parts[1].strip()
    elif fallback_source == "NHK" and " - " in title:
        parts = title.rsplit(" - ", 1)
        if len(parts[1].strip()) <= 20:
            title = parts[0].strip()
    return title, source


def norm_title_key(title: str) -> str:
    return re.sub(r"[\W_]+", "", title.lower())[:28]


# ---------------- 早晚报版本与历史对比 ----------------
def get_current_edition_meta(now_cn: datetime.datetime) -> tuple[str, str]:
    slot = "morning" if now_cn.hour < 15 else "evening"
    slot_cn = "早报" if slot == "morning" else "晚报"
    edition_id = f"{now_cn.strftime('%Y-%m-%d')}-{slot}"
    edition_label = f"{now_cn.month}月{now_cn.day}日 {slot_cn}"
    return edition_id, edition_label


def load_previous_editions(path: Path) -> list[dict]:
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []

    if isinstance(raw.get("editions"), list) and raw["editions"]:
        return [e for e in raw["editions"] if isinstance(e, dict) and e.get("categories")]

    if isinstance(raw.get("categories"), list) and raw["categories"]:
        updated = raw.get("updated_at") or ""
        return [
            {
                "id": f"legacy-{updated}",
                "label": "上一期",
                "updated_at": updated,
                "curated_by": raw.get("curated_by") or "",
                "categories": raw["categories"],
            }
        ]
    return []


def build_seen_lookup(prev_edition: dict | None) -> tuple[set[str], set[str]]:
    seen_urls: set[str] = set()
    seen_titles: set[str] = set()
    if not prev_edition:
        return seen_urls, seen_titles
    for cat in prev_edition.get("categories") or []:
        for item in cat.get("items") or []:
            u = (item.get("url") or "").strip()
            t = norm_title_key(item.get("title") or "")
            if u:
                seen_urls.add(u)
            if t:
                seen_titles.add(t)
    return seen_urls, seen_titles


def mark_new_and_reorder(sections: list[dict], prev_edition: dict | None) -> None:
    if not prev_edition:
        for sec in sections:
            for item in sec["items"]:
                item["is_new"] = False
        return

    seen_urls, seen_titles = build_seen_lookup(prev_edition)
    for sec in sections:
        for item in sec["items"]:
            url = (item.get("url") or "").strip()
            tkey = norm_title_key(item.get("title") or "")
            is_seen = (url in seen_urls) or (bool(tkey) and tkey in seen_titles)
            item["is_new"] = not is_seen

        if sec["name"] != "36氪今日热点":
            new_items = [x for x in sec["items"] if x.get("is_new")]
            old_items = [x for x in sec["items"] if not x.get("is_new")]
            sec["items"] = new_items + old_items


# ---------------- 36氪热榜抓取 ----------------
def fetch_36kr_hotlist(limit: int = 10) -> list[dict]:
    # 第一优先：36氪移动端实时 24 小时热榜接口
    try:
        gw_url = "https://gateway.36kr.com/api/mis/nav/home/nav/rank/hot"
        body = {
            "partner_id": "wap",
            "param": {"siteId": 1, "platformId": 2},
            "timestamp": int(time.time() * 1000),
        }
        resp = http_post_json(gw_url, body, timeout=15)
        rows = (resp.get("data") or {}).get("hotRankList") or []
        items = []
        for idx, row in enumerate(rows[:limit], start=1):
            mat = row.get("templateMaterial") or {}
            title = (mat.get("widgetTitle") or "").strip()
            item_id = row.get("itemId") or mat.get("itemId")
            if not title or not item_id:
                continue
            pub_ms = mat.get("publishTime")
            dt = (
                datetime.datetime.fromtimestamp(pub_ms / 1000, tz=datetime.timezone.utc)
                if isinstance(pub_ms, (int, float))
                else NOW_UTC
            )
            author = (mat.get("authorName") or "").strip()
            summary = strip_html(mat.get("summary") or "")
            if is_waf_or_block_text(summary):
                summary = ""
            items.append(
                {
                    "category": "36氪今日热点",
                    "rank": idx,
                    "source": f"36氪 · {author}" if author and author != "36氪" else "36氪",
                    "title": title,
                    "summary": summary[:260],
                    "url": f"https://36kr.com/p/{item_id}",
                    "published_at": dt.isoformat(),
                }
            )
        if items:
            print(f"[OK] 36氪今日热点 (gateway realtime): {len(items)} items")
            return items
    except Exception as e:
        print(f"[WARN] 36kr gateway realtime failed: {e}")

    # 第二兜底：36氪按日 24 小时热榜静态快照
    today_cn = NOW_CN.date()
    for delta in (0, 1):
        date_str = (today_cn - datetime.timedelta(days=delta)).isoformat()
        url = f"https://openclaw.36krcdn.com/media/hotlist/{date_str}/24h_hot_list.json"
        try:
            raw = http_get(url, timeout=15)
            payload = json.loads(raw.decode("utf-8"))
            rows = payload.get("data") or []
            if not rows:
                continue
            rows.sort(key=lambda x: x.get("rank", 999))
            items = []
            for idx, row in enumerate(rows[:limit], start=1):
                title = (row.get("title") or "").strip()
                link = (row.get("url") or "").strip()
                if not title or not link:
                    continue
                link = link.split("?channel=")[0]
                dt = parse_dt(row.get("publishTime") or "") or NOW_UTC
                content = strip_html(row.get("content") or "")
                if content.isdigit() or is_waf_or_block_text(content):
                    content = ""
                author = (row.get("author") or "").strip()
                source_label = f"36氪 · {author}" if author and author != "36氪" else "36氪"
                items.append(
                    {
                        "category": "36氪今日热点",
                        "rank": int(row.get("rank") or idx),
                        "source": source_label,
                        "title": title,
                        "summary": content[:260],
                        "url": link,
                        "published_at": dt.isoformat(),
                    }
                )
            if items:
                print(f"[OK] 36氪今日热点 (openclaw fallback {date_str}): {len(items)} items")
                return items
        except Exception as e:
            print(f"[WARN] 36kr openclaw fallback {date_str} failed: {e}")

    try:
        raw = http_get("https://36kr.com/feed", timeout=20)
        parsed = parse_rss(raw, "36氪", "36氪今日热点")[:limit]
        for idx, art in enumerate(parsed, start=1):
            art["rank"] = idx
        print(f"[OK] 36氪今日热点 (RSS fallback): {len(parsed)} items")
        return parsed
    except Exception as e:
        print(f"[WARN] 36kr RSS fallback failed: {e}")
        return []


# ---------------- RSS 与 Hacker News 抓取 ----------------
def parse_rss(xml_bytes: bytes, source_name: str, category: str) -> list[dict]:
    items = []
    root = ET.fromstring(xml_bytes)

    for idx, item in enumerate(root.findall(".//item"), start=1):
        raw_title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        desc = strip_html(item.findtext("description") or "")
        dt = parse_dt(item.findtext("pubDate") or "")
        if not raw_title or not link:
            continue
        title, real_source = clean_google_title(raw_title, source_name)
        if desc == title or (len(title) >= 12 and desc.startswith(title[:16])):
            desc = ""
        items.append(
            {
                "category": category,
                "source": real_source,
                "feed_name": source_name,
                "feed_rank": idx,
                "title": title,
                "summary": desc[:320],
                "url": link,
                "published_at": dt.isoformat() if dt else "",
                "_dt": dt,
            }
        )

    if items:
        return items

    ns = {"atom": "http://www.w3.org/2005/Atom"}
    for idx, entry in enumerate(root.findall(".//atom:entry", ns), start=1):
        raw_title = (entry.findtext("atom:title", default="", namespaces=ns) or "").strip()
        link_el = entry.find("atom:link", ns)
        link = link_el.attrib.get("href", "").strip() if link_el is not None else ""
        desc = strip_html(
            entry.findtext("atom:summary", default="", namespaces=ns)
            or entry.findtext("atom:content", default="", namespaces=ns)
            or ""
        )
        dt = parse_dt(
            entry.findtext("atom:updated", default="", namespaces=ns)
            or entry.findtext("atom:published", default="", namespaces=ns)
            or ""
        )
        if not raw_title or not link:
            continue
        items.append(
            {
                "category": category,
                "source": source_name,
                "feed_name": source_name,
                "feed_rank": idx,
                "title": raw_title,
                "summary": desc[:320],
                "url": link,
                "published_at": dt.isoformat() if dt else "",
                "_dt": dt,
            }
        )
    return items


def fetch_hn_ai(category: str) -> list[dict]:
    since_ts = int(CUTOFF_24H.timestamp())
    url = (
        "https://hn.algolia.com/api/v1/search?"
        f"tags=story&numericFilters=created_at_i>{since_ts},points>30&hitsPerPage=60"
    )
    raw = http_get(url, timeout=20)
    hits = json.loads(raw.decode("utf-8")).get("hits") or []
    ai_pattern = re.compile(
        r"\b(ai|llm|gpt|openai|anthropic|claude|gemini|deepseek|qwen|llama|mistral|"
        r"nvidia|gpu|agent|agentic|diffusion|transformer|robotics|model|inference|cuda)\b",
        re.I,
    )
    items = []
    hits.sort(key=lambda h: int(h.get("points") or 0), reverse=True)
    for idx, h in enumerate(hits, start=1):
        title = (h.get("title") or "").strip()
        if not title or not ai_pattern.search(title):
            continue
        link = (h.get("url") or f"https://news.ycombinator.com/item?id={h.get('objectID')}").strip()
        dt = parse_dt(h.get("created_at") or "") or NOW_UTC
        pts = int(h.get("points") or 0)
        cmts = int(h.get("num_comments") or 0)
        items.append(
            {
                "category": category,
                "source": f"Hacker News ({pts}赞)",
                "feed_name": "Hacker News",
                "feed_rank": idx,
                "hn_points": pts,
                "hn_comments": cmts,
                "title": title,
                "summary": "",
                "url": link,
                "published_at": dt.isoformat(),
                "_dt": dt,
            }
        )
    return items[:20]


def collect_candidates(spec: dict) -> list[dict]:
    cat_name = spec["name"]
    all_items = []
    seen = set()

    for source_name, url_or_key, kind in spec["sources"]:
        try:
            if kind == "hn":
                parsed = fetch_hn_ai(cat_name)
            else:
                raw = http_get(url_or_key, timeout=20)
                parsed = parse_rss(raw, source_name, cat_name)
            kept = 0
            for art in parsed[:25]:
                key = norm_title_key(art["title"])
                if not key or key in seen:
                    continue
                seen.add(key)
                all_items.append(art)
                kept += 1
            print(f"[OK] {cat_name} / {source_name}: {kept} candidates")
        except Exception as e:
            print(f"[WARN] {cat_name} / {source_name} failed: {e}")

    fresh_24 = [x for x in all_items if x.get("_dt") and x["_dt"] >= CUTOFF_24H]
    if len(fresh_24) >= spec["target_count"]:
        pool = fresh_24
    else:
        pool = [x for x in all_items if x.get("_dt") and x["_dt"] >= CUTOFF_36H]
        if len(pool) < spec["target_count"]:
            pool = all_items

    pool.sort(key=lambda x: (x.get("feed_rank", 99), -(x["_dt"].timestamp() if x.get("_dt") else 0)))
    return pool[:48]


# ---------------- 原文片段抽取 ----------------
def fetch_article_excerpt(url: str, max_chars: int = 900) -> str:
    if not trafilatura or not url:
        return ""
    low_url = url.lower()
    if any(dom in low_url for dom in WAF_SKIP_DOMAINS):
        return ""
    try:
        raw = http_get(url, timeout=8)
        html_text = raw.decode("utf-8", errors="ignore")
        extracted = trafilatura.extract(
            html_text, include_comments=False, include_tables=False, favor_recall=False
        )
        if not extracted:
            return ""
        cleaned = re.sub(r"\s+", " ", extracted).strip()
        if is_waf_or_block_text(cleaned):
            return ""
        return cleaned[:max_chars]
    except Exception:
        return ""


# ---------------- Gemini API 调用 ----------------
def call_gemini_json(prompt: str, max_retries: int = 3) -> dict | list | None:
    if not GEMINI_API_KEY:
        return None
    endpoint = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{urllib.parse.quote(GEMINI_MODEL)}:generateContent"
    )
    payload = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
        },
    }
    retryable_codes = {429, 500, 502, 503, 504}
    for attempt in range(1, max_retries + 1):
        try:
            data = http_post_json(
                endpoint,
                payload,
                timeout=65,
                extra_headers={"x-goog-api-key": GEMINI_API_KEY},
            )
            candidates = data.get("candidates") or []
            if not candidates:
                raise ValueError("Empty Gemini candidates")
            parts = (candidates[0].get("content") or {}).get("parts") or []
            text = "".join(p.get("text", "") for p in parts).strip()
            if not text:
                raise ValueError("Empty Gemini response text")
            if text.startswith("```"):
                text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.S)
            return json.loads(text)
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="ignore")[:300]
            print(f"[WARN] Gemini HTTP {e.code} (attempt {attempt}/{max_retries}): {err_body}")
            if e.code in retryable_codes and attempt < max_retries:
                retry_after = e.headers.get("Retry-After") if e.headers else None
                try:
                    wait_s = max(float(retry_after), 3.0) if retry_after else (5.0 * (2 ** (attempt - 1)))
                except ValueError:
                    wait_s = 5.0 * (2 ** (attempt - 1))
                time.sleep(min(wait_s, 30.0))
                continue
            return None
        except Exception as e:
            print(f"[WARN] Gemini call failed (attempt {attempt}/{max_retries}): {e}")
            if attempt < max_retries:
                time.sleep(3.0 * (2 ** (attempt - 1)))
                continue
            return None
    return None


def curate_with_gemini(
    spec: dict, candidates: list[dict], exclude_titles: list[str] | None = None
) -> list[dict]:
    target = spec["target_count"]
    if not candidates:
        return []
    if not GEMINI_API_KEY:
        print(f"[INFO] GEMINI_API_KEY 未设置，{spec['name']} 使用规则兜底")
        return fallback_select(candidates, target)

    compact_list = []
    for idx, art in enumerate(candidates):
        row = {
            "id": idx,
            "source": art["source"],
            "feed": art.get("feed_name", ""),
            "rank_in_feed": art.get("feed_rank", 99),
            "published_at": art.get("published_at", ""),
            "title": art["title"],
        }
        if art.get("hn_points"):
            row["hn_points"] = art["hn_points"]
        if art.get("summary"):
            row["snippet"] = art["summary"][:220]
        compact_list.append(row)

    dedup_note = ""
    if exclude_titles:
        dedup_note = (
            "\n4. 以下新闻已入选其他板块，请尽量避免重复选取相同事件：\n"
            + "\n".join(f"   - {t}" for t in exclude_titles[:12])
        )

    prompt = f"""你是资深中文新闻主编。请从下面的候选新闻列表中，为「{spec['name']}」板块筛选出最热点的 {target} 条新闻。

筛选要求：
1. {spec['criteria']}
2. 严格按热度/重要性从高到低排序，输出正好 {min(target, len(candidates))} 条（如果有效候选不足则尽量选满）。
3. 每条新闻输出：
   - id: 候选列表中的整数 id（必须原样对应，不可编造）
   - title_zh: 简体中文标题（原文已是中文可保持或微调去冗余，英文或日文必须准确翻译为流畅简体中文）
   - summary_zh: 55~85字的简体中文核心梗概。只根据提供的 title 和 snippet 提炼客观事实，严禁编造未提及的数据或细节；如果该条目没有 snippet 且标题信息量极少，summary_zh 可返回空字符串 ""。{dedup_note}

严格返回 JSON 对象，格式如下：
{{"selected": [{{"id": 0, "title_zh": "...", "summary_zh": "..."}}]}}

候选新闻列表：
{json.dumps(compact_list, ensure_ascii=False)}
"""

    result = call_gemini_json(prompt)
    selected_rows = result.get("selected") if isinstance(result, dict) else None
    if not isinstance(selected_rows, list) or not selected_rows:
        print(f"[WARN] {spec['name']} Gemini 返回异常，回退规则筛选")
        return fallback_select(candidates, target)

    chosen = []
    used_ids = set()
    for row in selected_rows:
        if not isinstance(row, dict):
            continue
        cid = row.get("id")
        if not isinstance(cid, int) or cid < 0 or cid >= len(candidates) or cid in used_ids:
            continue
        used_ids.add(cid)
        base = candidates[cid]
        chosen.append(
            {
                "category": spec["name"],
                "source": base["source"],
                "title": (row.get("title_zh") or base["title"]).strip(),
                "summary": (row.get("summary_zh") or base.get("summary") or "").strip(),
                "url": base["url"],
                "published_at": base.get("published_at") or NOW_UTC.isoformat(),
                "_raw_snippet": base.get("summary") or "",
            }
        )
        if len(chosen) >= target:
            break

    return chosen if chosen else fallback_select(candidates, target)


def enrich_summaries_with_gemini(all_sections: list[dict]) -> None:
    if not GEMINI_API_KEY:
        return

    need_enrich = []
    for sec_idx, sec in enumerate(all_sections):
        is_36kr = sec["name"] == "36氪今日热点"
        for item_idx, item in enumerate(sec["items"]):
            raw_snip = item.get("_raw_snippet") or item.get("summary") or ""
            if is_waf_or_block_text(raw_snip):
                raw_snip = ""
                item["summary"] = ""

            if is_36kr:
                # 36氪原文页常触发火山引擎反爬拦截，直接基于热榜自带简介润色（不爬正文）
                if len(raw_snip) > 95:
                    need_enrich.append(
                        {
                            "key": f"{sec_idx}:{item_idx}",
                            "title": item["title"],
                            "material": raw_snip[:850],
                        }
                    )
                continue

            if len(item.get("summary") or "") < 35:
                excerpt = fetch_article_excerpt(item["url"])
                material = excerpt or raw_snip
                if material and not is_waf_or_block_text(material):
                    need_enrich.append(
                        {
                            "key": f"{sec_idx}:{item_idx}",
                            "title": item["title"],
                            "material": material[:850],
                        }
                    )

    if not need_enrich:
        return

    prompt = f"""请根据每条新闻提供的真实正文片段（material），为其撰写一段 55~85 字的简体中文核心梗概。
要求：
1. 客观凝练，点出“谁/做了什么/核心影响或数据”，不要用“本文介绍了”“文章指出”等套话；外文素材须全部用流畅简体中文表达。
2. 严禁编造 material 中未出现的事实。如果 material 是验证码/安全检测/无法访问提示，请返回空字符串 ""。
3. 严格返回 JSON 对象：{{"summaries": {{"key": "梗概文本"}}}}

待处理新闻：
{json.dumps(need_enrich, ensure_ascii=False)}
"""
    time.sleep(3.5)
    result = call_gemini_json(prompt)
    summaries = result.get("summaries") if isinstance(result, dict) else None
    if not isinstance(summaries, dict):
        return

    for sec_idx, sec in enumerate(all_sections):
        for item_idx, item in enumerate(sec["items"]):
            val = summaries.get(f"{sec_idx}:{item_idx}")
            if isinstance(val, str) and val.strip() and not is_waf_or_block_text(val):
                item["summary"] = val.strip()


def fallback_select(candidates: list[dict], target: int) -> list[dict]:
    chosen = []
    for art in candidates[:target]:
        summary = art.get("summary") or ""
        if len(summary) > 100:
            summary = summary[:100].rstrip("，。；、 ") + "…"
        chosen.append(
            {
                "category": art["category"],
                "source": art["source"],
                "title": art["title"],
                "summary": summary,
                "url": art["url"],
                "published_at": art.get("published_at") or NOW_UTC.isoformat(),
            }
        )
    return chosen


def clean_internal_fields(sections: list[dict]) -> list[dict]:
    cleaned = []
    for sec in sections:
        items = []
        for it in sec["items"]:
            entry = {
                "category": sec["name"],
                "source": it["source"],
                "title": it["title"],
                "summary": it.get("summary") or "",
                "url": it["url"],
                "published_at": it.get("published_at") or NOW_UTC.isoformat(),
                "is_new": bool(it.get("is_new", False)),
            }
            if "rank" in it:
                entry["rank"] = it["rank"]
            items.append(entry)
        cleaned.append({"name": sec["name"], "items": items})
    return cleaned


def main():
    edition_id, edition_label = get_current_edition_meta(NOW_CN)
    existing_editions = load_previous_editions(DATA_PATH)
    prev_edition = next((e for e in existing_editions if e.get("id") != edition_id), None)

    sections = []
    selected_by_name: dict[str, list[dict]] = {}

    kr_items = fetch_36kr_hotlist(limit=10)
    sections.append({"name": "36氪今日热点", "items": kr_items})
    selected_by_name["36氪今日热点"] = kr_items

    for spec in CATEGORY_SPECS:
        candidates = collect_candidates(spec)
        overlap_src = spec.get("avoid_overlap_with")
        exclude_titles = (
            [x["title"] for x in selected_by_name.get(overlap_src, [])]
            if overlap_src
            else None
        )
        selected = curate_with_gemini(spec, candidates, exclude_titles=exclude_titles)
        sections.append({"name": spec["name"], "items": selected})
        selected_by_name[spec["name"]] = selected
        if GEMINI_API_KEY:
            time.sleep(3.5)

    enrich_summaries_with_gemini(sections)
    mark_new_and_reorder(sections, prev_edition)

    now_cn_str = NOW_CN.strftime("%Y-%m-%d %H:%M")
    curated_by = GEMINI_MODEL if GEMINI_API_KEY else "rule-fallback"
    clean_sections = clean_internal_fields(sections)

    current_edition = {
        "id": edition_id,
        "label": edition_label,
        "updated_at": now_cn_str,
        "curated_by": curated_by,
        "categories": clean_sections,
    }

    editions = [current_edition]
    if prev_edition:
        editions.append(prev_edition)

    output = {
        "updated_at": now_cn_str,
        "edition_label": edition_label,
        "curated_by": curated_by,
        "categories": clean_sections,
        "editions": editions,
    }

    DATA_PATH.write_text(
        json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"Saved data.json ({edition_label}) at {now_cn_str} (CST), curated_by={curated_by}")


if __name__ == "__main__":
    main()
