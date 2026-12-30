import json
import re
import threading
import time
import urllib.parse
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import httpx
import yt_dlp

from services.meta_scorer import PROVIDER_PRESETS, _extract_json_block, _resolve_model_for_provider


VN_TZ = timezone(timedelta(hours=7))
REFRESH_INTERVAL_SECONDS = 3 * 3600  # 3 hours real-time refresh

TREND_CATEGORIES: Dict[str, Dict[str, Any]] = {
    "all": {
        "key": "all",
        "label": "🔥 Tất cả thời trang",
        "short_label": "Tất cả",
        "desc": "Tổng hợp xu hướng thời trang Việt Nam có bằng chứng video TikTok thật (lượt xem, tim, bình luận thật) và giá thị trường Shopee/VN",
        "serper_tiktok": [
            ("search", "site:tiktok.com/@ thời trang bán chạy xuhuong", "qdr:w"),
            ("videos", "site:tiktok.com thời trang mẫu mới review", "qdr:w"),
            ("search", "inurl:tiktok.com inurl:video quần áo bán chạy", "qdr:w"),
        ],
        "shopping_queries": [
            "quần áo váy áo khoác nữ bán chạy",
            "quần nỉ áo phao áo dài tết thời trang",
        ],
        "rss_queries": [
            "xu hướng thời trang Việt Nam",
            "thời trang bán chạy TikTok Shop",
        ],
    },
    "women": {
        "key": "women",
        "label": "👗 Thời trang nữ",
        "short_label": "Thời trang nữ",
        "desc": "Váy đầm, áo khoác nữ, đồ bộ mặc nhà, công sở, áo len, đồ lót nữ — kiểm chứng view thật từ TikTok VN",
        "serper_tiktok": [
            ("search", "site:tiktok.com/@ thời trang nữ mẫu mới bán chạy", "qdr:w"),
            ("videos", "site:tiktok.com váy áo khoác nữ review", "qdr:w"),
            ("search", "inurl:tiktok.com inurl:video đồ bộ nữ áo len nữ", "qdr:w"),
        ],
        "shopping_queries": [
            "váy đầm áo khoác nữ bán chạy",
            "đồ bộ nữ áo len thời trang nữ",
        ],
        "rss_queries": [
            "xu hướng thời trang nữ Việt Nam",
            "váy áo khoác nữ hot trend",
        ],
    },
    "kids": {
        "key": "kids",
        "label": "👶 Thời trang trẻ em",
        "short_label": "Trẻ em",
        "desc": "Đồ bộ bé trai/bé gái, áo phao trẻ em, set thu đông, đồ Tết cho bé — kiểm chứng view thật từ TikTok VN",
        "serper_tiktok": [
            ("search", "site:tiktok.com/@ quần áo trẻ em mẫu mới bán chạy", "qdr:w"),
            ("videos", "site:tiktok.com đồ bộ trẻ em set cho bé", "qdr:w"),
            ("search", "inurl:tiktok.com inurl:video thời trang trẻ em cho bé", "qdr:w"),
        ],
        "shopping_queries": [
            "quần áo trẻ em đồ bộ cho bé bán chạy",
            "set đồ thu đông áo phao trẻ em",
        ],
        "rss_queries": [
            "thời trang trẻ em xu hướng",
            "quần áo trẻ em bán chạy",
        ],
    },
    "men": {
        "key": "men",
        "label": "👔 Thời trang nam",
        "short_label": "Thời trang nam",
        "desc": "Áo khoác nam, quần nỉ, quần jean/kaki, hoodie, streetwear & công sở nam — kiểm chứng view thật từ TikTok VN",
        "serper_tiktok": [
            ("search", "site:tiktok.com/@ thời trang nam phối đồ bán chạy", "qdr:w"),
            ("videos", "site:tiktok.com áo khoác quần nỉ nam review", "qdr:w"),
            ("search", "inurl:tiktok.com inurl:video outfit nam quần áo nam", "qdr:w"),
        ],
        "shopping_queries": [
            "áo khoác nam quần nỉ nam bán chạy",
            "quần jean áo hoodie thời trang nam",
        ],
        "rss_queries": [
            "xu hướng thời trang nam Việt Nam",
            "phối đồ nam hot trend",
        ],
    },
    "seasonal": {
        "key": "seasonal",
        "label": "🗓️ Theo mùa / Dịp lễ",
        "short_label": "Theo mùa / Dịp lễ",
        "desc": "Sản phẩm ăn theo đúng thời tiết & dịp lễ sắp tới tại Việt Nam — kiểm chứng view thật từ TikTok VN",
        "serper_tiktok": [],
        "shopping_queries": [],
        "rss_queries": [],
    },
}


_CACHE_LOCK = threading.Lock()
_IN_FLIGHT_LOCKS: Dict[str, threading.Lock] = {k: threading.Lock() for k in TREND_CATEGORIES}
_REFRESHER_STARTED = False


def _now_vn() -> datetime:
    return datetime.now(VN_TZ)


def _season_context_vn(now_vn: datetime) -> Tuple[str, List[Tuple[str, str, str]], List[str], List[str]]:
    """Return real-time Vietnamese fashion season context + TikTok, Shopping, and RSS queries."""
    m = now_vn.month
    d = now_vn.day
    if m == 12 or (m == 1 and d <= 28):
        ctx = (
            f"Tháng {m}/{now_vn.year} — Cao điểm MÙA ĐÔNG (áo phao, quần nỉ lót lông, áo len, áo giữ nhiệt) "
            f"và cao điểm sắm ĐỒ TẾT (áo dài cách tân, váy đỏ, set đi chơi Tết cho nữ & bé)."
        )
        tt_q = [
            ("search", "site:tiktok.com/@ áo dài tết đồ đi chơi tết", "qdr:w"),
            ("videos", "site:tiktok.com quần áo mùa đông giữ ấm", "qdr:w"),
            ("search", "inurl:tiktok.com inurl:video quần nỉ lót lông áo khoác phao", "qdr:w"),
        ]
        shop_q = [
            "áo dài cách tân tết bán chạy",
            "áo khoác phao quần nỉ lót lông mùa đông",
        ]
        rss_q = ["thời trang mùa đông bán chạy", "áo dài Tết xu hướng"]
    elif m in {2, 3, 4}:
        ctx = f"Tháng {m}/{now_vn.year} — Thời trang ĐẦU XUÂN / GIAO MÙA & Du lịch lễ 30/4 (cardigan mỏng, váy hoa nhí, sơ mi kiểu, đồ đi biển sớm)."
        tt_q = [
            ("search", "site:tiktok.com/@ thời trang mùa xuân du lịch mẫu mới", "qdr:w"),
            ("videos", "site:tiktok.com váy đi du lịch phối đồ mùa xuân", "qdr:w"),
            ("search", "inurl:tiktok.com inurl:video sơ mi kiểu cardigan mỏng", "qdr:w"),
        ]
        shop_q = ["váy đi du lịch mùa xuân bán chạy", "áo cardigan sơ mi kiểu nữ"]
        rss_q = ["thời trang mùa xuân Việt Nam", "váy đi du lịch hot trend"]
    elif m in {5, 6, 7, 8}:
        ctx = f"Tháng {m}/{now_vn.year} — Cao điểm MÙA HÈ & ĐI BIỂN (áo chống nắng UV, váy maxi đi biển, đồ bộ lanh/cotton mát, quần short)."
        tt_q = [
            ("search", "site:tiktok.com/@ thời trang mùa hè đi biển chống nắng", "qdr:w"),
            ("videos", "site:tiktok.com váy đi biển áo chống nắng review", "qdr:w"),
            ("search", "inurl:tiktok.com inurl:video đồ bộ mùa hè cotton mát", "qdr:w"),
        ]
        shop_q = ["áo chống nắng UV váy maxi đi biển", "đồ bộ lanh cotton mùa hè bán chạy"]
        rss_q = ["thời trang mùa hè đi biển Việt Nam", "áo chống nắng xu hướng"]
    else:
        ctx = f"Tháng {m}/{now_vn.year} — Thời trang THU ĐÔNG & GIAO MÙA (áo len mỏng, cardigan, blazer, hoodie, quần ống rộng, set thu đông)."
        tt_q = [
            ("search", "site:tiktok.com/@ thời trang thu đông mẫu mới xu hướng", "qdr:w"),
            ("videos", "site:tiktok.com set đồ thu đông blazer hoodie", "qdr:w"),
            ("search", "inurl:tiktok.com inurl:video áo khoác thu đông bán chạy", "qdr:w"),
        ]
        shop_q = ["set đồ thu đông áo len mỏng bán chạy", "áo khoác blazer hoodie thu đông"]
        rss_q = ["thời trang thu đông Việt Nam", "áo khoác thu đông hot trend"]
    return ctx, tt_q, shop_q, rss_q


def _parse_vnd_price(price_str: str) -> Optional[int]:
    """Extract numeric VND integer from strings like '135.000 ₫' or '199,000 VND'."""
    if not price_str:
        return None
    s = re.sub(r"[^\d]", "", price_str)
    if not s:
        return None
    val = int(s)
    # Sanity check: realistic VN fashion item price 15,000 VND - 15,000,000 VND
    if 15_000 <= val <= 15_000_000:
        return val
    return None


def _fmt_vnd_short(amount: int) -> str:
    if amount >= 1_000_000:
        return f"{amount / 1_000_000:.2f}Tr".rstrip("0").rstrip(".") + "đ"
    return f"{int(round(amount / 1000))}K"


_TIKWM_TREND_LOCK = threading.Lock()
_TIKWM_TREND_LAST = 0.0


def _probe_tiktok_via_tikwm(item: Dict[str, str]) -> Optional[Dict[str, Any]]:
    """Zero-CPU, cloud-safe real TikTok metrics via TikWM JSON API (exact views, likes, comments, shares, upload date)."""
    global _TIKWM_TREND_LAST
    url = item.get("url") or ""
    if not url or "/photo/" in url.lower():
        return None
    data: Dict[str, Any] = {}
    for attempt in range(2):
        with _TIKWM_TREND_LOCK:
            wait = 1.1 - (time.monotonic() - _TIKWM_TREND_LAST)
            if wait > 0:
                time.sleep(wait)
            _TIKWM_TREND_LAST = time.monotonic()
            try:
                with httpx.Client(timeout=10.0, follow_redirects=True) as client:
                    resp = client.get(
                        "https://www.tikwm.com/api/",
                        params={"url": url},
                        headers={"User-Agent": "Mozilla/5.0"},
                    )
                if resp.status_code == 200:
                    payload = resp.json()
                    if payload.get("code") == 0 and isinstance(payload.get("data"), dict):
                        data = payload["data"]
                        break
            except Exception:
                pass
        time.sleep(1.2)
    if not data:
        return None

    views = int(data.get("play_count") or 0)
    likes = int(data.get("digg_count") or 0)
    comments = int(data.get("comment_count") or 0)
    reposts = int(data.get("share_count") or 0)
    duration = int(round(float(data.get("duration") or 0)))
    ts = data.get("create_time")
    upload_date_vn = ""
    age_days = 0
    if ts:
        try:
            dt = datetime.fromtimestamp(float(ts), tz=VN_TZ)
            upload_date_vn = dt.strftime("%d/%m/%Y")
            age_days = max(1, (_now_vn() - dt).days)
        except Exception:
            pass

    er = round(((likes + comments * 4 + reposts * 5) / max(views, 1)) * 100, 2) if views > 0 else 0.0
    views_per_day = int(round(views / max(age_days, 1))) if (views > 0 and age_days > 0) else views
    author = data.get("author") or {}
    uploader = (author.get("unique_id") or author.get("nickname") or "").strip()
    if uploader and not uploader.startswith("@"):
        uploader = f"@{uploader}"
    title = (data.get("title") or item.get("title") or "").strip()
    if not title:
        return None
    vid_m = re.search(r"/video/(\d+)", url)
    vid_id = str(data.get("id") or (vid_m.group(1) if vid_m else ""))
    return {
        "id": vid_id,
        "url": url,
        "title": title[:160],
        "description": title[:220],
        "uploader": uploader,
        "views": views,
        "likes": likes,
        "comments": comments,
        "reposts": reposts,
        "engagement_rate": er,
        "views_per_day": views_per_day,
        "duration": duration,
        "upload_date_vn": upload_date_vn,
        "age_days": age_days,
    }


def _probe_tiktok_real_metrics(item: Dict[str, str]) -> Optional[Dict[str, Any]]:
    """Fetch 100% REAL TikTok metrics: tries zero-CPU TikWM JSON API first (works reliably on Render 0.1 vCPU), falls back to yt-dlp."""
    res = _probe_tiktok_via_tikwm(item)
    if res and res.get("id"):
        return res
    url = item.get("url") or ""
    if not url or "/photo/" in url.lower():
        return None
    opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "socket_timeout": 10,
        "retries": 0,
        "extractor_retries": 0,
    }
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
        if not info:
            return None
        views = int(info.get("view_count") or 0)
        likes = int(info.get("like_count") or 0)
        comments = int(info.get("comment_count") or 0)
        reposts = int(info.get("repost_count") or 0)
        duration = int(round(float(info.get("duration") or 0)))
        ts = info.get("timestamp")
        upload_date_vn = ""
        age_days = 0
        if ts:
            try:
                dt = datetime.fromtimestamp(float(ts), tz=VN_TZ)
                upload_date_vn = dt.strftime("%d/%m/%Y")
                age_days = max(1, (_now_vn() - dt).days)
            except Exception:
                pass
        elif info.get("upload_date") and len(str(info["upload_date"])) == 8:
            ud = str(info["upload_date"])
            upload_date_vn = f"{ud[6:8]}/{ud[4:6]}/{ud[0:4]}"

        er = round(((likes + comments * 4 + reposts * 5) / max(views, 1)) * 100, 2) if views > 0 else 0.0
        views_per_day = int(round(views / max(age_days, 1))) if (views > 0 and age_days > 0) else views

        vid_m = re.search(r"/video/(\d+)", url)
        vid_id = str(info.get("id") or (vid_m.group(1) if vid_m else ""))
        uploader = (info.get("uploader") or info.get("creator") or "").strip()
        if uploader and not uploader.startswith("@"):
            uploader = f"@{uploader}"
        title = (info.get("title") or info.get("description") or item.get("title") or "").strip()
        desc = (info.get("description") or item.get("snippet") or "").strip()
        if not title:
            return None
        return {
            "id": vid_id,
            "url": url,
            "title": title[:160],
            "description": desc[:220],
            "uploader": uploader,
            "views": views,
            "likes": likes,
            "comments": comments,
            "reposts": reposts,
            "engagement_rate": er,
            "views_per_day": views_per_day,
            "duration": duration,
            "upload_date_vn": upload_date_vn,
            "age_days": age_days,
        }
    except Exception:
        return None


def _fetch_google_trends_vn(max_items: int = 12) -> List[Dict[str, str]]:
    """Fetch official real-time Google Trends Vietnam RSS feed (100% free, zero API key)."""
    out: List[Dict[str, str]] = []
    try:
        with httpx.Client(timeout=8.0, follow_redirects=True) as client:
            r = client.get("https://trends.google.com/trending/rss?geo=VN", headers={"User-Agent": "Mozilla/5.0"})
            if r.status_code != 200:
                return []
            root = ET.fromstring(r.text)
            ns = {"ht": "https://trends.google.com/trending/rss"}
            for item in root.findall(".//item")[:max_items]:
                title = (item.findtext("title") or "").strip()
                traffic = (item.findtext("ht:approx_traffic", namespaces=ns) or "").strip()
                if title:
                    out.append({"keyword": title, "traffic": traffic})
    except Exception:
        pass
    return out


def _fetch_google_news_rss(queries: List[str], max_items: int = 6) -> List[Dict[str, str]]:
    """100% free, unlimited real-time Vietnamese fashion news headlines via Google News RSS."""
    out: List[Dict[str, str]] = []
    seen_titles = set()
    with httpx.Client(timeout=8.0, follow_redirects=True) as client:
        for q in queries[:2]:
            try:
                url = f"https://news.google.com/rss/search?q={urllib.parse.quote_plus(q)}&hl=vi&gl=VN&ceid=VN:vi"
                r = client.get(url, headers={"User-Agent": "Mozilla/5.0"})
                if r.status_code != 200:
                    continue
                root = ET.fromstring(r.text)
                for item in root.findall(".//item")[:5]:
                    title = (item.findtext("title") or "").strip()
                    link = (item.findtext("link") or "").strip()
                    pub = (item.findtext("pubDate") or "").strip()
                    if title and title not in seen_titles:
                        seen_titles.add(title)
                        out.append({"title": title, "link": link, "published": pub})
                        if len(out) >= max_items:
                            return out
            except Exception:
                continue
    return out


def _fetch_real_vn_shopping_prices(
    queries: List[str],
    serper_key: str,
    max_items: int = 36,
) -> List[Dict[str, Any]]:
    """Fetch real Vietnamese market prices (Shopee, Lazada, TikTok Shop, VN brands) via Serper Google Shopping VN."""
    if not serper_key.strip():
        return []
    headers = {"X-API-KEY": serper_key.strip(), "Content-Type": "application/json"}
    products: List[Dict[str, Any]] = []
    seen = set()
    with httpx.Client(timeout=10.0) as client:
        for q in queries[:2]:
            try:
                r = client.post(
                    "https://google.serper.dev/shopping",
                    headers=headers,
                    json={"q": q, "gl": "vn", "hl": "vi"},
                )
                if r.status_code != 200:
                    continue
                for it in (r.json().get("shopping") or [])[:22]:
                    title = (it.get("title") or "").strip()
                    price_raw = (it.get("price") or "").strip()
                    price_vnd = _parse_vnd_price(price_raw)
                    source = (it.get("source") or "").strip()
                    link = (it.get("link") or "").strip()
                    if not title or not price_vnd:
                        continue
                    low_t = title.lower()
                    if any(bad in low_t for bad in ("nhẫn vàng", "dây chuyền", "bông tai", "lắc tay", "trang sức", "đồng hồ")):
                        continue
                    key = f"{title[:40].lower()}|{price_vnd}"
                    if key in seen:
                        continue
                    seen.add(key)
                    products.append({
                        "title": title[:110],
                        "price": price_raw,
                        "price_vnd": price_vnd,
                        "source": source or "Thị trường VN",
                        "link": link,
                    })
                    if len(products) >= max_items:
                        return products
            except Exception:
                continue
    return products


def _collect_verified_fashion_dataset(
    category: str,
    serper_key: str = "",
    tavily_key: str = "",
) -> Dict[str, Any]:
    """
    Collect 100% VERIFIED REAL DATA:
    1. Real TikTok VN videos from the past 7 days, probed in parallel for EXACT views, likes, comments, upload date, author.
    2. Real VN market prices (Shopee, Lazada, VN brands) via Serper Shopping VN.
    3. Official Google Trends VN RSS + Google News VN fashion headlines.
    """
    now_vn = _now_vn()
    season_ctx, season_tt, season_shop, season_rss = _season_context_vn(now_vn)
    cat_cfg = TREND_CATEGORIES.get(category, TREND_CATEGORIES["all"])

    tt_queries = season_tt if category == "seasonal" else list(cat_cfg["serper_tiktok"])
    shop_queries = season_shop if category == "seasonal" else list(cat_cfg["shopping_queries"])
    rss_queries = season_rss if category == "seasonal" else list(cat_cfg["rss_queries"])

    raw_tiktok_candidates: List[Dict[str, str]] = []
    seen_tt_urls = set()

    # 1. Discover real TikTok VN video URLs IN PARALLEL (~1-2s total!)
    if serper_key.strip():
        headers = {"X-API-KEY": serper_key.strip(), "Content-Type": "application/json"}

        def _fetch_serper_tt(ep_q_tbs):
            ep, q_str, tbs = ep_q_tbs
            out_batch = []
            try:
                with httpx.Client(timeout=8.0) as client:
                    r = client.post(
                        f"https://google.serper.dev/{ep}",
                        headers=headers,
                        json={"q": q_str, "gl": "vn", "hl": "vi", "tbs": tbs, "page": 1},
                    )
                    if r.status_code == 200:
                        body = r.json()
                        for it in (body.get("videos") or body.get("organic") or []):
                            link = (it.get("link") or "").strip()
                            m = re.search(r"(https?://(?:www\.|m\.)?tiktok\.com/@[A-Za-z0-9._-]+/video/(\d+))", link)
                            if m:
                                clean_u = m.group(1).replace("://m.tiktok.com/", "://www.tiktok.com/")
                                out_batch.append({
                                    "url": clean_u,
                                    "id": m.group(2),
                                    "title": (it.get("title") or "").replace(" | TikTok", "").strip(),
                                    "snippet": (it.get("snippet") or "").strip(),
                                })
            except Exception:
                pass
            return out_batch

        with ThreadPoolExecutor(max_workers=4) as ex:
            for batch in ex.map(_fetch_serper_tt, tt_queries[:3]):
                for cand in batch:
                    if cand["url"] not in seen_tt_urls:
                        seen_tt_urls.add(cand["url"])
                        raw_tiktok_candidates.append(cand)

    # Tavily supplement if fewer than 8 TikTok links found
    if len(raw_tiktok_candidates) < 8 and tavily_key.strip():
        try:
            with httpx.Client(timeout=9.0) as client:
                r = client.post(
                    "https://api.tavily.com/search",
                    json={
                        "api_key": tavily_key.strip(),
                        "query": f"{cat_cfg['short_label']} thời trang bán chạy tiktok Việt Nam",
                        "include_domains": ["tiktok.com"],
                        "max_results": 12,
                        "search_depth": "basic",
                        "days": 14,
                    },
                )
                if r.status_code == 200:
                    for it in r.json().get("results") or []:
                        link = (it.get("url") or "").strip()
                        m = re.search(r"(https?://(?:www\.|m\.)?tiktok\.com/@[A-Za-z0-9._-]+/video/(\d+))", link)
                        if not m:
                            continue
                        clean_u = m.group(1).replace("://m.tiktok.com/", "://www.tiktok.com/")
                        if clean_u in seen_tt_urls:
                            continue
                        seen_tt_urls.add(clean_u)
                        raw_tiktok_candidates.append({
                            "url": clean_u,
                            "id": m.group(2),
                            "title": (it.get("title") or "").replace(" | TikTok", "").strip(),
                            "snippet": (it.get("content") or "").strip(),
                        })
        except Exception:
            pass

    # 2. Run zero-CPU TikWM real-metrics probe (up to 10 videos) IN PARALLEL with Shopping, Google Trends VN & News RSS!
    verified_videos: List[Dict[str, Any]] = []
    shopping_items: List[Dict[str, Any]] = []
    google_trends_vn: List[Dict[str, str]] = []
    news_items: List[Dict[str, str]] = []

    def _probe_batch_tiktok(cands: List[Dict[str, str]]) -> List[Dict[str, Any]]:
        out_v: List[Dict[str, Any]] = []
        started = time.monotonic()
        for c in cands[:10]:
            if time.monotonic() - started > 28.0 and len(out_v) >= 5:
                break
            r = _probe_tiktok_real_metrics(c)
            if r and r.get("id"):
                out_v.append(r)
        return out_v

    with ThreadPoolExecutor(max_workers=4) as ex:
        vid_fut = ex.submit(_probe_batch_tiktok, raw_tiktok_candidates)
        shop_fut = ex.submit(_fetch_real_vn_shopping_prices, shop_queries, serper_key, 36)
        gt_fut = ex.submit(_fetch_google_trends_vn, 10)
        news_fut = ex.submit(_fetch_google_news_rss, rss_queries, 6)

        try:
            verified_videos = vid_fut.result(timeout=35.0) or []
        except Exception:
            verified_videos = []
        try:
            shopping_items = shop_fut.result(timeout=12.0) or []
        except Exception:
            shopping_items = []
        try:
            google_trends_vn = gt_fut.result(timeout=10.0) or []
        except Exception:
            google_trends_vn = []
        try:
            news_items = news_fut.result(timeout=10.0) or []
        except Exception:
            news_items = []

    # Sort verified videos by real viral score (views + engagement) descending!
    verified_videos.sort(
        key=lambda v: (v.get("views", 0) + v.get("likes", 0) * 5 + v.get("comments", 0) * 20),
        reverse=True,
    )

    return {
        "season_ctx": season_ctx,
        "verified_videos": verified_videos,
        "shopping_items": shopping_items,
        "google_trends_vn": google_trends_vn,
        "news_items": news_items,
    }


DEEP_TRENDS_SYSTEM_PROMPT = """Bạn là Giám đốc Phân tích Dữ liệu Thị trường Thời trang & Chuyên gia Chạy Meta Ads / TikTok Shop cấp cao tại Việt Nam.

NGUYÊN TẮC BẮT BUỘC — 100% DỮ LIỆU THẬT, TUYỆT ĐỐI KHÔNG BỊA ĐẶT:
1. Bạn sẽ được cung cấp:
   - Danh sách **VIDEO TIKTOK THẬT** vừa đo trực tiếp từ TikTok (mỗi video có mã `V1, V2, ...`, số lượt xem thật, tim thật, bình luận thật, ngày đăng thật, kênh thật, tiêu đề/caption thật).
   - Danh sách **GIÁ SẢN PHẨM THẬT** trên Shopee/Lazada/Thị trường VN (mỗi sản phẩm có mã `P1, P2, ...`, giá VND thật).
   - Tin thời trang VN mới nhất & bối cảnh mùa vụ thực tế.
2. Hãy phân tích sâu và gom nhóm thành **TOP 6 TREND THỜI TRANG THỰC CHIẾN NHẤT** cho phân mục được yêu cầu.
3. **BẮT BUỘC TRÍCH DẪN BẰNG CHỨNG THẬT:**
   - Mỗi trend PHẢI liệt kê `evidence_video_refs` (VD: `["V1", "V4"]`) chọn đúng các video thật trong danh sách đã cung cấp có liên quan trực tiếp đến trend đó (ưu tiên chọn video nhiều view thật nhất; KHÔNG bịa mã không tồn tại).
   - Mỗi trend nên liệt kê `evidence_price_refs` (VD: `["P2", "P7"]`) chọn các sản phẩm thật trong danh sách giá thị trường VN khớp nhất với trend đó để chứng minh giá bán thực tế.
4. **PHÂN TÍCH CỰC SÂU CHO NGƯỜI BÁN HÀNG & CHẠY META ADS:**
   - `why_trending`: giải thích cụ thể dựa trên tín hiệu thực tế (vì sao khách đang mua mạnh, yếu tố thời tiết/thời điểm/giá).
   - `buyer_insight`: nỗi đau & động lực khiến khách bấm nhắn tin/chốt đơn ngay.
   - `recommended_ads_price`: mức giá đề xuất chạy Meta Ads dễ ra tin nhắn rẻ nhất (dựa vào biên độ giá thật).
   - `script_15s`: kịch bản quay video 15 giây thực chiến gồm đúng 3 phần (`hook_0_3s`, `demo_3_10s`, `cta_10_15s`).
   - `meta_ads_targeting`: gợi ý target quảng cáo Meta cụ thể (độ tuổi, giới tính, khu vực, sở thích/hành vi).
   - `competition_warning`: mức độ cạnh tranh & cảnh báo rủi ro chính sách Meta Ads / điểm cần tránh.
5. `search_keyword` PHẢI ngắn gọn 2–5 từ tiếng Việt chuẩn để tìm ra nhiều video bán hàng thật trên TikTok.
6. Nếu phân mục là `"all"`, dàn trải đủ các ngách (`women`, `kids`, `men`, `seasonal`). Nếu là ngách riêng, TẤT CẢ 6 trend phải thuộc đúng ngách đó.
7. KHÔNG dùng dấu ngoặc kép thừa bên trong chuỗi giá trị JSON.

CHỈ TRẢ VỀ 1 OBJECT JSON HỢP LỆ DUY NHẤT:
{
  "summary": "2 câu tóm tắt sắc bén bức tranh thị trường thời trang VN hiện tại dựa trên dữ liệu thật vừa quét",
  "trends": [
    {
      "rank": 1,
      "name": "Tên sản phẩm / dòng hàng đang lên trend",
      "search_keyword": "từ khóa 2-5 từ quét TikTok",
      "category": "women | kids | men | seasonal",
      "heat": "BÙNG NỔ | ĐANG LÊN | NGÁCH TIỀM NĂNG",
      "why_trending": "Phân tích thực tế 1-2 câu vì sao đang hot dựa trên video & thị trường thật",
      "buyer_insight": "Nỗi đau & lý do khách hàng sẵn sàng rút ví mua ngay",
      "target_audience": "Tệp khách mua chính",
      "price_range": "Biên độ giá thị trường VN (VD: 129K - 249K)",
      "recommended_ads_price": "Giá chạy Ads ngọt nhất (VD: 169K freeship từ 2sp)",
      "script_15s": {
        "hook_0_3s": "0-3s: Quay cận cảnh gì / nói câu mở đầu gì để dừng ngón tay",
        "demo_3_10s": "3-10s: Chứng minh chất liệu, form dáng, ưu điểm thực tế ra sao",
        "cta_10_15s": "10-15s: Câu kêu gọi hành động kéo comment/inbox qua vòng test Meta"
      },
      "meta_ads_targeting": "Độ tuổi, giới tính, khu vực địa lý, sở thích/hành vi gợi ý chạy Ads",
      "competition_warning": "Đánh giá độ cạnh tranh & lưu ý tránh vi phạm chính sách Meta Ads",
      "hashtags": "#hashtag1 #hashtag2 #hashtag3",
      "evidence_video_refs": ["V1", "V3"],
      "evidence_price_refs": ["P1", "P4"]
    }
  ]
}"""


def _synthesize_deep_verified_trends(
    category: str,
    dataset: Dict[str, Any],
    cfg: Dict[str, Any],
) -> Dict[str, Any]:
    now_vn = _now_vn()
    cat_cfg = TREND_CATEGORIES.get(category, TREND_CATEGORIES["all"])
    verified_videos: List[Dict[str, Any]] = dataset.get("verified_videos") or []
    shopping_items: List[Dict[str, Any]] = dataset.get("shopping_items") or []
    google_trends_vn: List[Dict[str, str]] = dataset.get("google_trends_vn") or []
    news_items: List[Dict[str, str]] = dataset.get("news_items") or []
    season_ctx: str = dataset.get("season_ctx") or ""

    # Map V1..Vn and P1..Pm so backend attaches 100% VERIFIED numbers directly from Python!
    vid_map: Dict[str, Dict[str, Any]] = {}
    vid_lines: List[str] = []
    for idx, v in enumerate(verified_videos[:16], 1):
        ref = f"V{idx}"
        vid_map[ref] = v
        vid_lines.append(
            f"{ref} | {v['views']:,} view · {v['likes']:,} tim · {v['comments']:,} cmt · ER {v['engagement_rate']}% "
            f"· đăng {v['upload_date_vn'] or 'gần đây'} · {v['uploader']} | {v['title']}"
        )

    price_map: Dict[str, Dict[str, Any]] = {}
    price_lines: List[str] = []
    for idx, p in enumerate(shopping_items[:28], 1):
        ref = f"P{idx}"
        price_map[ref] = p
        price_lines.append(f"{ref} | {p['price']} ({p['source']}) | {p['title']}")

    news_lines = [f"- {n['title']}" for n in news_items[:6]]
    gt_lines = [f"- {g['keyword']} ({g['traffic']})" for g in google_trends_vn[:8]]

    user_prompt = f"""Thời điểm hiện tại (giờ Việt Nam): {now_vn.strftime('%H:%M ngày %d/%m/%Y')}
Bối cảnh mùa vụ Việt Nam: {season_ctx}
Phân mục đang phân tích: {cat_cfg['label']} (key: "{category}") — {cat_cfg['desc']}

=== DỮ LIỆU VIDEO TIKTOK THẬT ĐÃ ĐO CHỈ SỐ ({len(vid_lines)} video) ===
{chr(10).join(vid_lines) if vid_lines else '(Không có video TikTok khớp trực tiếp)'}

=== DỮ LIỆU GIÁ BÁN THẬT TRÊN SHOPEE / THỊ TRƯỜNG VN ({len(price_lines)} sản phẩm) ===
{chr(10).join(price_lines) if price_lines else '(Không có dữ liệu giá Shopping)'}

=== TIN THỜI TRANG VIỆT NAM MỚI NHẤT ===
{chr(10).join(news_lines) if news_lines else '(Không có)'}

=== TỪ KHÓA ĐANG NÓNG TRÊN GOOGLE TRENDS VN HÔM NAY ===
{chr(10).join(gt_lines) if gt_lines else '(Không có)'}

Hãy phân tích thật sâu thành đúng 6 Trend Thời Trang đáng bán & chạy Meta Ads nhất, BẮT BUỘC gắn đúng mã `evidence_video_refs` (V1..V{len(vid_lines)}) và `evidence_price_refs` (P1..P{len(price_lines)}) có thật ở trên!"""

    cur_prov = cfg.get("provider", "gemini")
    api_keys = cfg.get("api_keys") or {}
    order = [cur_prov] + [
        p for p in ("gemini", "groq", "github_meta", "nvidia_meta", "openrouter", "meta")
        if p != cur_prov and api_keys.get(p)
    ]

    last_err: Optional[Exception] = None
    for prov in order:
        key = (api_keys.get(prov) or "").strip()
        if not key:
            continue
        preset = PROVIDER_PRESETS.get(prov, PROVIDER_PRESETS["gemini"])
        chosen_model = _resolve_model_for_provider(
            prov,
            cfg.get("model_id", "") if prov == cur_prov else preset["default_model"],
        )
        try:
            if prov == "gemini":
                from google import genai

                client = genai.Client(api_key=key)
                interaction = client.interactions.create(
                    model=chosen_model,
                    system_instruction=DEEP_TRENDS_SYSTEM_PROMPT,
                    input=user_prompt,
                    generation_config={"thinking_level": "minimal"},
                    store=False,
                )
                text_out = interaction.output_text or ""
            else:
                base_url = (cfg.get("custom_base_url", "").strip() if prov == "custom" else preset["base_url"]).rstrip("/")
                headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
                payload: Dict[str, Any] = {
                    "model": chosen_model,
                    "temperature": 0.35,
                    "max_tokens": 1800 if prov == "groq" else 2800,
                    "messages": [
                        {"role": "system", "content": DEEP_TRENDS_SYSTEM_PROMPT},
                        {"role": "user", "content": user_prompt},
                    ],
                }
                if "qwen3" in chosen_model.lower():
                    payload["reasoning_effort"] = "none"
                if prov in {"groq", "openrouter"}:
                    payload["response_format"] = {"type": "json_object"}
                with httpx.Client(timeout=55.0) as client:
                    resp = client.post(f"{base_url}/chat/completions", headers=headers, json=payload)
                    if resp.status_code != 200:
                        raise RuntimeError(f"API lỗi ({resp.status_code}): {resp.text[:220]}")
                    text_out = (resp.json().get("choices") or [{}])[0].get("message", {}).get("content", "")

            parsed = _extract_json_block(text_out)
            raw_trends = parsed.get("trends") or []
            if not isinstance(raw_trends, list) or not raw_trends:
                raise RuntimeError("AI không trả về danh sách trend hợp lệ.")

            cat_label_map = {
                "women": "Thời trang nữ",
                "kids": "Thời trang trẻ em",
                "men": "Thời trang nam",
                "seasonal": "Theo mùa / Dịp lễ",
            }
            clean_trends: List[Dict[str, Any]] = []

            for idx, t in enumerate(raw_trends[:8], 1):
                if not isinstance(t, dict):
                    continue
                t_cat = str(t.get("category") or (category if category != "all" else "women")).lower().strip()
                if t_cat not in cat_label_map:
                    t_cat = category if category in cat_label_map else "women"

                # Attach 100% VERIFIED TikTok proof videos from Python vid_map (ZERO AI fabrication!)
                v_refs = t.get("evidence_video_refs") or []
                if isinstance(v_refs, str):
                    v_refs = [x.strip() for x in v_refs.split(",") if x.strip()]
                proof_videos: List[Dict[str, Any]] = []
                seen_pv = set()
                for ref in v_refs:
                    rk = str(ref).strip().upper()
                    if rk in vid_map and rk not in seen_pv:
                        seen_pv.add(rk)
                        proof_videos.append(vid_map[rk])

                # Compute REAL aggregate proof metrics directly in Python!
                real_views = sum(v.get("views", 0) for v in proof_videos)
                real_likes = sum(v.get("likes", 0) for v in proof_videos)
                real_comments = sum(v.get("comments", 0) for v in proof_videos)
                real_reposts = sum(v.get("reposts", 0) for v in proof_videos)
                real_er = round(((real_likes + real_comments * 4 + real_reposts * 5) / max(real_views, 1)) * 100, 2) if real_views > 0 else 0.0

                # Attach 100% VERIFIED VN Shopping prices from Python price_map!
                p_refs = t.get("evidence_price_refs") or []
                if isinstance(p_refs, str):
                    p_refs = [x.strip() for x in p_refs.split(",") if x.strip()]
                market_prices: List[Dict[str, Any]] = []
                seen_mp = set()
                for ref in p_refs:
                    rk = str(ref).strip().upper()
                    if rk in price_map and rk not in seen_mp:
                        seen_mp.add(rk)
                        market_prices.append(price_map[rk])

                # Compute REAL verified price range in VND whenever real market listings matched!
                verified_price_range = str(t.get("price_range") or "").strip()
                if market_prices:
                    p_vals = sorted(p["price_vnd"] for p in market_prices if p.get("price_vnd"))
                    if len(p_vals) >= 2:
                        verified_price_range = f"{_fmt_vnd_short(p_vals[0])} – {_fmt_vnd_short(p_vals[-1])} (từ {len(p_vals)} shop thật)"
                    elif len(p_vals) == 1:
                        verified_price_range = f"~{_fmt_vnd_short(p_vals[0])} ({market_prices[0]['source']})"

                # Compute objective data-driven heat_score from real TikTok views & ER + proof count!
                if real_views >= 200_000:
                    data_heat = 96 + min(3, int(real_er >= 3.0) + len(proof_videos))
                elif real_views >= 50_000:
                    data_heat = 90 + min(5, int(real_views // 35_000) + int(real_er >= 2.5))
                elif real_views >= 10_000:
                    data_heat = 83 + min(6, int(real_views // 8_000) + int(real_er >= 3.0))
                elif real_views > 0:
                    data_heat = 74 + min(8, int(real_views // 1_500) + int(real_er >= 3.5))
                else:
                    data_heat = 72
                data_heat = max(68, min(99, data_heat))

                heat = str(t.get("heat") or "").upper().strip()
                if real_views >= 80_000:
                    heat = "BÙNG NỔ"
                elif heat not in {"BÙNG NỔ", "ĐANG LÊN", "NGÁCH TIỀM NĂNG"}:
                    heat = "ĐANG LÊN" if real_views >= 5_000 else "NGÁCH TIỀM NĂNG"

                script_obj = t.get("script_15s") if isinstance(t.get("script_15s"), dict) else {}
                hook_0_3 = str(script_obj.get("hook_0_3s") or t.get("hook_idea") or "").strip()
                demo_3_10 = str(script_obj.get("demo_3_10s") or "").strip()
                cta_10_15 = str(script_obj.get("cta_10_15s") or "").strip()

                clean_trends.append({
                    "rank": idx,
                    "name": str(t.get("name") or "").strip(),
                    "search_keyword": str(t.get("search_keyword") or t.get("name") or "").strip(),
                    "category": t_cat,
                    "category_label": cat_label_map[t_cat],
                    "heat": heat,
                    "heat_score": data_heat,
                    "verified_metrics": {
                        "video_count": len(proof_videos),
                        "total_views": real_views,
                        "total_likes": real_likes,
                        "total_comments": real_comments,
                        "engagement_rate": real_er,
                        "price_samples": len(market_prices),
                    },
                    "proof_videos": proof_videos[:3],
                    "market_prices": market_prices[:3],
                    "sample_url": proof_videos[0]["url"] if proof_videos else "",
                    "why_trending": str(t.get("why_trending") or "").strip(),
                    "buyer_insight": str(t.get("buyer_insight") or "").strip(),
                    "target_audience": str(t.get("target_audience") or "").strip(),
                    "price_range": verified_price_range,
                    "recommended_ads_price": str(t.get("recommended_ads_price") or "").strip(),
                    "hook_idea": hook_0_3,
                    "script_15s": {
                        "hook_0_3s": hook_0_3,
                        "demo_3_10s": demo_3_10,
                        "cta_10_15s": cta_10_15,
                    },
                    "meta_ads_targeting": str(t.get("meta_ads_targeting") or "").strip(),
                    "competition_warning": str(t.get("competition_warning") or "").strip(),
                    "hashtags": str(t.get("hashtags") or "").strip(),
                })

            # Sort trends so verified high-view trends always rise to top!
            clean_trends.sort(
                key=lambda x: (
                    1 if x["verified_metrics"]["video_count"] > 0 else 0,
                    x["verified_metrics"]["total_views"],
                    x["heat_score"],
                ),
                reverse=True,
            )
            for new_rank, item in enumerate(clean_trends, 1):
                item["rank"] = new_rank

            total_audited_views = sum(v.get("views", 0) for v in verified_videos)
            next_vn = now_vn + timedelta(seconds=REFRESH_INTERVAL_SECONDS)
            return {
                "category": category,
                "category_label": cat_cfg["label"],
                "updated_at": now_vn.isoformat(),
                "updated_ts": time.time(),
                "updated_vn": now_vn.strftime("%H:%M · %d/%m/%Y"),
                "next_update_ts": time.time() + REFRESH_INTERVAL_SECONDS,
                "next_update_vn": next_vn.strftime("%H:%M · %d/%m/%Y"),
                "season_note": season_ctx,
                "summary": str(parsed.get("summary") or "").strip(),
                "trends": clean_trends,
                "audit_stats": {
                    "verified_videos_count": len(verified_videos),
                    "total_audited_views": total_audited_views,
                    "shopping_items_count": len(shopping_items),
                    "news_items_count": len(news_items),
                    "google_trends_count": len(google_trends_vn),
                },
                "raw_audit": {
                    "top_videos": verified_videos[:12],
                    "top_prices": shopping_items[:12],
                    "news": news_items[:6],
                },
                "sources_count": len(verified_videos) + len(shopping_items) + len(news_items),
                "model_used": f"{prov.upper()} · {chosen_model}",
            }
        except Exception as exc:
            last_err = exc
            continue

    raise RuntimeError(f"Không tổng hợp được Trend Thời Trang: {last_err or 'Chưa cấu hình API Key AI'}")


def _cache_file(data_dir: Path) -> Path:
    return data_dir / "fashion_trends.json"


def _load_cache(data_dir: Path) -> Dict[str, Any]:
    fp = _cache_file(data_dir)
    with _CACHE_LOCK:
        if fp.exists():
            try:
                raw = json.loads(fp.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    return raw
            except Exception:
                pass
    return {}


def _save_cache_entry(data_dir: Path, category: str, entry: Dict[str, Any]) -> None:
    fp = _cache_file(data_dir)
    with _CACHE_LOCK:
        data: Dict[str, Any] = {}
        if fp.exists():
            try:
                loaded = json.loads(fp.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    data = loaded
            except Exception:
                data = {}
        data[category] = entry
        fp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _is_fresh(entry: Optional[Dict[str, Any]]) -> bool:
    if not entry or not entry.get("trends"):
        return False
    # Require new verified audit schema so old v129 shallow cache automatically upgrades!
    if "audit_stats" not in entry:
        return False
    updated_ts = float(entry.get("updated_ts") or 0)
    if updated_ts <= 0:
        return False
    age = time.time() - updated_ts
    if age >= REFRESH_INTERVAL_SECONDS:
        return False
    try:
        upd_day = datetime.fromtimestamp(updated_ts, tz=VN_TZ).date()
        if upd_day != _now_vn().date():
            return False
    except Exception:
        pass
    return True


def get_fashion_trends(
    data_dir: Path,
    cfg: Dict[str, Any],
    category: str = "all",
    force: bool = False,
) -> Dict[str, Any]:
    """Return cached (3h TTL) or freshly verified deep real-time fashion trends for `category`."""
    cat = category if category in TREND_CATEGORIES else "all"
    cache = _load_cache(data_dir)
    existing = cache.get(cat)

    if not force and _is_fresh(existing):
        out = dict(existing)
        out["from_cache"] = True
        out["next_update_in_minutes"] = max(1, int((float(out.get("next_update_ts", 0)) - time.time()) // 60))
        out["categories"] = [
            {"key": c["key"], "label": c["label"], "short_label": c["short_label"], "desc": c["desc"]}
            for c in TREND_CATEGORIES.values()
        ]
        return out

    lock = _IN_FLIGHT_LOCKS.setdefault(cat, threading.Lock())
    with lock:
        if not force:
            recheck = _load_cache(data_dir).get(cat)
            if _is_fresh(recheck):
                out = dict(recheck)
                out["from_cache"] = True
                out["next_update_in_minutes"] = max(1, int((float(out.get("next_update_ts", 0)) - time.time()) // 60))
                out["categories"] = [
                    {"key": c["key"], "label": c["label"], "short_label": c["short_label"], "desc": c["desc"]}
                    for c in TREND_CATEGORIES.values()
                ]
                return out

        try:
            dataset = _collect_verified_fashion_dataset(
                category=cat,
                serper_key=cfg.get("serper_api_key", ""),
                tavily_key=cfg.get("tavily_api_key", ""),
            )
            fresh = _synthesize_deep_verified_trends(
                category=cat,
                dataset=dataset,
                cfg=cfg,
            )
            _save_cache_entry(data_dir, cat, fresh)
            out = dict(fresh)
            out["from_cache"] = False
            out["next_update_in_minutes"] = int(REFRESH_INTERVAL_SECONDS // 60)
            out["categories"] = [
                {"key": c["key"], "label": c["label"], "short_label": c["short_label"], "desc": c["desc"]}
                for c in TREND_CATEGORIES.values()
            ]
            return out
        except Exception as exc:
            if existing and existing.get("trends"):
                out = dict(existing)
                out["from_cache"] = True
                out["warning"] = f"Tạm dùng bản Trend gần nhất ({str(exc)[:100]})"
                out["next_update_in_minutes"] = 15
                out["categories"] = [
                    {"key": c["key"], "label": c["label"], "short_label": c["short_label"], "desc": c["desc"]}
                    for c in TREND_CATEGORIES.values()
                ]
                return out
            raise


def start_trends_background_refresher(data_dir: Path, load_config_fn: Callable[[], Dict[str, Any]]) -> None:
    """Daemon thread that automatically keeps fashion trends verified & fresh every 3 hours (real-time)."""
    global _REFRESHER_STARTED
    if _REFRESHER_STARTED:
        return
    _REFRESHER_STARTED = True

    def _loop():
        time.sleep(8.0)
        while True:
            try:
                cfg = load_config_fn()
                has_key = bool(cfg.get("api_key") or (cfg.get("api_keys") or {}))
                if has_key:
                    cache = _load_cache(data_dir)
                    # Pre-warm & maintain ALL 5 fashion categories every 3 hours so every tab loads instantaneously!
                    cats_to_check = ["all", "women", "kids", "men", "seasonal"]
                    for cat in cats_to_check:
                        if not _is_fresh(cache.get(cat)):
                            try:
                                get_fashion_trends(data_dir=data_dir, cfg=cfg, category=cat, force=False)
                            except Exception:
                                pass
                            time.sleep(3.0)
            except Exception:
                pass
            time.sleep(900.0)

    t = threading.Thread(target=_loop, daemon=True, name="fashion-trends-3h-refresher")
    t.start()
